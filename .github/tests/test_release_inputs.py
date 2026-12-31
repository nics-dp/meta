"""Run the release workflows' input-validation steps against edge cases.

Run with: python3 .github/tests/test_release_inputs.py
Each test pulls a step's `run:` script out of the workflow file, so the cases
exercise the shell the runner executes: image-release's "Validate
dockerfile_path" and "Validate prebuilt_artifact_prefix", and go-release's
"Validate artifact_prefix" and "Validate readme_path". The path cases need GNU
`realpath -e` (as on the ubuntu runners) and are skipped without it.
ImageVersionTagsTest checks which versions image-release's tag rules take.
ImageTarballTest runs image-release's tarball export against a stand-in `docker`.
ArtifactsCommentTest compiles artifacts-comment's PREBUILT and BINARY patterns
as the workflow builds them and checks that they take the prefixes those steps
accept and match only go-release's artifact shapes.
"""

import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"


def step_script(workflow, name):
    lines = (WORKFLOWS / workflow).read_text().splitlines(keepends=True)
    marker = f"      - name: {name}\n"
    assert lines.count(marker) == 1, (workflow, name)
    i = lines.index(marker) + 1
    while lines[i] != "        run: |\n":
        assert not lines[i].startswith("      - "), (workflow, name, "no run block")
        i += 1
    body = []
    for line in lines[i + 1 :]:
        if line.strip() and not line.startswith("          "):
            break
        body.append(line)
    return textwrap.dedent("".join(body))


def has_gnu_realpath():
    result = subprocess.run(
        ["realpath", "-e", "--", "/"], capture_output=True, text=True
    )
    return result.returncode == 0


class DockerfilePathTest(unittest.TestCase):
    script = step_script("image-release.yml", "Validate dockerfile_path")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name).resolve()
        self.ws = tmp / "ws"
        (self.ws / "backend").mkdir(parents=True)
        (self.ws / "backend" / "Dockerfile").write_text("FROM scratch\n")
        outside = tmp / "outside"
        outside.mkdir()
        (outside / "Dockerfile").write_text("FROM scratch\n")
        (self.ws / "inner").symlink_to(self.ws / "backend")
        (self.ws / "escape").symlink_to(outside)
        (self.ws / "link.Dockerfile").symlink_to(self.ws / "backend" / "Dockerfile")

    def tearDown(self):
        self._tmp.cleanup()

    def check(self, path):
        env = dict(os.environ, DOCKERFILE_PATH=path, GITHUB_WORKSPACE=str(self.ws))
        return subprocess.run(
            ["bash", "-e", "-c", self.script],
            cwd=self.ws, env=env, capture_output=True, text=True,
        )

    @unittest.skipUnless(has_gnu_realpath(), "needs GNU realpath -e")
    def test_accepts_files_inside_the_workspace(self):
        for path in ["backend/Dockerfile", "./backend/Dockerfile", "inner/Dockerfile"]:
            with self.subTest(path=path):
                result = self.check(path)
                self.assertEqual(result.returncode, 0, result.stdout)

    @unittest.skipUnless(has_gnu_realpath(), "needs GNU realpath -e")
    def test_rejects_paths_that_leave_or_dodge_the_workspace(self):
        cases = {
            "/etc/hosts": "must be relative",
            "../outside/Dockerfile": "'..' path component",
            "backend/../backend/Dockerfile": "'..' path component",
            "b*/Dockerfile": "glob metacharacters",
            "link.Dockerfile": "not a symlink",
            "escape/Dockerfile": "resolves outside",
            "backend": "not found",
            "missing/Dockerfile": "not found",
        }
        for path, message in cases.items():
            with self.subTest(path=path):
                result = self.check(path)
                self.assertNotEqual(result.returncode, 0, path)
                self.assertIn(message, result.stdout)

    @unittest.skipUnless(has_gnu_realpath(), "needs GNU realpath -e")
    def test_escapes_newlines_in_the_error_message(self):
        result = self.check("/x\n::warning::injected")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("\n::warning::", result.stdout)
        self.assertIn("%0A::warning::injected", result.stdout)


class ReadmePathTest(unittest.TestCase):
    script = step_script("go-release.yml", "Validate readme_path")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name).resolve()
        self.ws = tmp / "ws"
        (self.ws / "cli").mkdir(parents=True)
        (self.ws / "cli" / "README.md").write_text("cli\n")
        outside = tmp / "outside"
        outside.mkdir()
        (outside / "README.md").write_text("outside\n")
        (self.ws / "escape").symlink_to(outside)
        (self.ws / "link.md").symlink_to(self.ws / "cli" / "README.md")

    def tearDown(self):
        self._tmp.cleanup()

    def check(self, path):
        env = dict(os.environ, README_PATH=path, GITHUB_WORKSPACE=str(self.ws))
        return subprocess.run(
            ["bash", "-e", "-c", self.script],
            cwd=self.ws, env=env, capture_output=True, text=True,
        )

    @unittest.skipUnless(has_gnu_realpath(), "needs GNU realpath -e")
    def test_accepts_a_file_in_the_repository(self):
        for path in ["cli/README.md", "./cli/README.md"]:
            with self.subTest(path=path):
                self.assertEqual(self.check(path).returncode, 0)

    @unittest.skipUnless(has_gnu_realpath(), "needs GNU realpath -e")
    def test_rejects_paths_outside_or_not_a_regular_file(self):
        for path in ["/etc/hosts", "../outside/README.md", "cli/../cli/README.md",
                     "cli/*.md", "link.md", "escape/README.md", "cli", "missing.md"]:
            with self.subTest(path=path):
                result = self.check(path)
                self.assertNotEqual(result.returncode, 0, path)
                self.assertIn("::error::readme_path", result.stdout)


class ArtifactPrefixTest(unittest.TestCase):
    steps = {
        "go-release": (
            step_script("go-release.yml", "Validate artifact_prefix"),
            "ARTIFACT_PREFIX",
        ),
        "image-release": (
            step_script("image-release.yml", "Validate prebuilt_artifact_prefix"),
            "PREFIX",
        ),
    }

    def check(self, step, value):
        script, var = self.steps[step]
        env = dict(os.environ, **{var: value})
        return subprocess.run(
            ["bash", "-e", "-c", script], env=env, capture_output=True, text=True
        )

    def test_accepts_separator_terminated_prefixes(self):
        for step in self.steps:
            for value in ["dcf-platform-cli_", "cli-", "A.b-c_"]:
                with self.subTest(step=step, value=value):
                    self.assertEqual(self.check(step, value).returncode, 0)

    def test_rejects_prefixes_another_call_could_match(self):
        bad = [
            "cli",  # no trailing separator
            "_cli_",  # leading separator
            "a b_",
            "a/b_",
            "a*_",
            "binary-x_",  # matched by an unprefixed call's binary-*
            "x_binary-y_",
            "prebuilt-x_",
            "x-prebuilt-",
            "cli_\n",
        ]
        for step in self.steps:
            for value in bad:
                with self.subTest(step=step, value=value):
                    result = self.check(step, value)
                    self.assertNotEqual(result.returncode, 0, value)
                    self.assertIn("::error::", result.stdout)


class ArtifactsCommentTest(unittest.TestCase):
    source = (WORKFLOWS / "artifacts-comment.yml").read_text()

    @classmethod
    def const(cls, name):
        found = re.findall(rf"const {name} = '([^']*)';", cls.source)
        assert len(found) == 1, name
        return found[0]

    @classmethod
    def regexp(cls, name, prefix, target):
        found = re.findall(rf"const {name} = new RegExp\(`([^`]*)`\);", cls.source)
        assert len(found) == 1, name
        return re.compile(found[0].replace("${PREFIX}", prefix).replace("${TARGET}", target))

    @classmethod
    def setUpClass(cls):
        prefix, target = cls.const("PREFIX"), cls.const("TARGET")
        cls.prebuilt = cls.regexp("PREBUILT", prefix, target)
        cls.binary = cls.regexp("BINARY", prefix, target)

    def test_prefix_is_the_rule_go_release_validates(self):
        rule = re.search(
            r'=~ \^(.*)\$ \|\|', step_script("go-release.yml", "Validate artifact_prefix")
        ).group(1)
        self.assertEqual(self.const("PREFIX"), rule)

    def test_hides_prebuilt_artifacts_of_go_release_shape_only(self):
        hidden = ["prebuilt-linux-amd64", "dcf-platform-cli_prebuilt-linux-amd64",
                  "cli-prebuilt-linux-arm-v7"]
        shown = ["my-prebuilt-notes", "cli_prebuilt-linux-amd64.tar", "coverage-report"]
        for name in hidden:
            with self.subTest(name=name):
                self.assertTrue(self.prebuilt.search(name))
        for name in shown:
            with self.subTest(name=name):
                self.assertFalse(self.prebuilt.search(name))

    def test_labels_binary_artifacts_by_target(self):
        cases = {
            "binary-linux-amd64": "linux-amd64",
            "binary-x": "x",
            "dcf-platform-cli_binary-linux-amd64": "linux-amd64",
            "dcf-platform-cli_binary-linux-arm-v7": "linux-arm-v7",
        }
        for name, target in cases.items():
            with self.subTest(name=name):
                m = self.binary.search(name)
                self.assertEqual(m.group(1) or m.group(2), target)
        for name in ["report-binary-size", "cli_binary-linux-amd64.zip", "sbom"]:
            with self.subTest(name=name):
                self.assertIsNone(self.binary.search(name))


class ImageVersionTagsTest(unittest.TestCase):
    def test_a_hotfix_version_gets_its_own_and_the_floating_tags(self):
        text = (WORKFLOWS / "image-release.yml").read_text()
        exact = re.search(r"type=match,pattern=([^,]+),", text)
        self.assertIsNotNone(exact, "no rule tags a version that is not semver")
        floating = re.findall(
            r"type=semver,pattern=(v\{\{major\}\}\S*?),match=([^,]+),", text
        )
        self.assertEqual(
            [pattern for pattern, _ in floating],
            ["v{{major}}.{{minor}}", "v{{major}}"],
        )
        for version in ("v0.3.3", "v0.3.3.1"):
            with self.subTest(version=version):
                self.assertEqual(re.search(exact[1], version)[0], version)
                for _, match in floating:
                    self.assertEqual(re.search(match, version)[1], "v0.3.3")
        self.assertIsNone(re.search(exact[1], "v0.4.0-rc.1"))


class ImageTarballTest(unittest.TestCase):
    script = step_script(
        "image-release.yml", "Export downloadable image tarballs (snapshot)"
    )
    # With the containerd image store, `docker save` without --platform fails for an
    # image pulled for another platform than the host's.
    docker = """#!/usr/bin/env bash
platform=
[[ "$2" == --platform ]] && platform=$3
[[ "$2 $3" == "--quiet --platform" ]] && platform=$4
case "$1" in
  pull) echo "$platform" > "$PULLED" ;;
  save)
    pulled=$(<"$PULLED")
    [[ "${platform:-linux/amd64}" == "$pulled" ]] || { echo "NotFound" >&2; exit 1; }
    echo "$pulled" ;;
esac
"""

    def test_every_platform_gets_its_own_tarball(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            docker = tmp / "bin" / "docker"
            docker.parent.mkdir()
            docker.write_text(self.docker)
            docker.chmod(0o755)
            env = dict(
                os.environ,
                PATH=f"{docker.parent}:{os.environ['PATH']}",
                PULLED=str(tmp / "pulled"),
                REF="registry.test/image@sha256:0",
                NAMED="registry.test/image:branch",
                PLATFORMS="linux/amd64,linux/arm64",
                OUT=str(tmp / "images"),
            )
            result = subprocess.run(
                ["bash", "-c", self.script], env=env, capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            for arch in ("amd64", "arm64"):
                saved = (tmp / "images" / f"image-linux-{arch}.tar").read_text()
                self.assertEqual(saved, f"linux/{arch}\n")


if __name__ == "__main__":
    unittest.main()
