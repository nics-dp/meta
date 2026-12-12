"""Check which tag lib/go-version stamps into VERSION.

Run with: python3 .github/tests/test_go_version.py
Each case builds a scratch git repository with its own tags; the user's git
config is kept out so signing or hooks never run. Only release tags
(v<digit>...) name a version: the project-prefixed tags a monorepo keeps from
the repositories it absorbed (cli/v*, frontend/v*) and old tags such as 0.1.4
or Demo1 are ignored even when nearer. A pre-release tag counts. With no
release tag the abbreviated commit is used, outside a repository "dev", and a
VERSION set by the caller wins.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / ".mise/tasks/lib/go-version"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"


class GoVersionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.tmp),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
            "LC_ALL": "C",
        }

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            env=self.env, check=True, capture_output=True, text=True,
        ).stdout.strip()

    def init(self, commits):
        self.git("init", "-q")
        (self.repo / "go.mod").write_text("module ex.com/m\n\ngo 1.21\n")
        self.git("add", "go.mod")
        for n in range(commits):
            self.git("commit", "-q", "--allow-empty", "-m", f"c{n}")

    def tag(self, name, rev="HEAD"):
        self.git("tag", name, rev)

    def version(self, cwd=None, **extra):
        env = {**self.env, **extra}
        result = subprocess.run(
            [BASH, "-c", 'source "$1"; printf "%s\\n%s" "$VERSION" "$VERSION_LDFLAGS"',
             "go-version", str(HELPER)],
            cwd=cwd or self.repo, env=env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        version, ldflags = result.stdout.split("\n", 1)
        self.assertIn(f".Version={version} ", ldflags)
        return version

    def test_nearer_project_tags_lose_to_the_release_tag(self):
        self.init(2)
        self.tag("v1.2.0", "HEAD~1")
        self.tag("cli/v9.9.9")
        self.tag("frontend/v9.9.9")
        head = self.git("rev-parse", "--short", "HEAD")
        self.assertEqual(self.version(), f"v1.2.0-1-g{head}")

    def test_a_pre_release_tag_names_the_version(self):
        self.init(2)
        self.tag("v1.2.0", "HEAD~1")
        self.tag("v1.3.0-rc1")
        self.tag("cli/v9.9.9")
        self.assertEqual(self.version(), "v1.3.0-rc1")

    def test_old_unprefixed_tags_are_not_release_tags(self):
        self.init(3)
        self.tag("v0.3.3", "HEAD~2")
        for name in ("0.1.4", "Demo1", "2.7.2"):
            self.tag(name)
        head = self.git("rev-parse", "--short", "HEAD")
        self.assertEqual(self.version(), f"v0.3.3-2-g{head}")

    def test_no_release_tag_falls_back_to_the_commit(self):
        self.init(2)
        self.tag("cli/v1.0.0")
        self.tag("Demo1")
        self.assertEqual(self.version(), self.git("rev-parse", "--short", "HEAD"))

    def test_outside_a_repository_the_version_is_dev(self):
        outside = self.tmp / "plain"
        outside.mkdir()
        self.assertEqual(self.version(cwd=outside, GIT_CEILING_DIRECTORIES=str(self.tmp)), "dev")

    def test_a_caller_version_wins(self):
        self.init(1)
        self.tag("v1.0.0")
        self.assertEqual(self.version(VERSION="v2.0.0-local"), "v2.0.0-local")


if __name__ == "__main__":
    unittest.main()
