"""Check which root, file and test command go:mutate hands to mutator.

Run with: python3 .github/tests/test_go_mutate_root.py
Needs a go toolchain on PATH: the atom writes real coverage with `go test`.
A stub uvx stands in for mutator and records its working directory and
arguments, so the cases check the call without downloading mutator. From a
project directory below the module's go.mod (a monorepo), mutator must get
the module root as --root, the file under the project directory and a test
command that starts in the project directory; from the module root, none of
that changes. A project directory more than two levels below the root stops
the atom (mutator reads no coverage there), as does a file in a nested module
that deep, while a deep nested module holding none of the files does not.
Below the module root, named files reach mutator in plain form however they
are spelled (x//y, ../<project>/x, an absolute path), even with CDPATH
exported, and a file outside the project directory or in a missing directory
stops the atom; from the module root they are passed as spelled. A go:embed
package is skipped without calling mutator. A profile left at the module root
is set aside while mutator runs and put back afterwards. Under --shard the
files are cut after they are normalized, so every spelling lands in the same
shard. The cases see no cgroup tree, so the test command is the plain one;
given a (fake) cgroup v2 tree with the memory controller, the whole command,
its `cd` included, runs behind lib/memory-cap. Each file runs with a GOCACHE
of its own that starts with the shared cache's entries and is gone once the
file is done, without touching the shared cache, and QUALITY_MUTATE_MAX_WORKERS reaches
mutator as --max-workers when it is a positive integer and stops the atom
otherwise. On a pull request mutator gets --lines with the lines it adds or
changes, a file it only deletes from is skipped, and named files get no
--lines.
"""

import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / ".mise/tasks/go/mutate"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"
STUB = """#!/usr/bin/env bash
while [ "$#" -gt 0 ] && [ "$1" != mutator ]; do shift; done
shift
printf '%s\\0' "$PWD" "$@" > "$STUB_UVX_LOG"
if [ -n "${STUB_CACHE_LOG:-}" ]; then
  if [ -e "$GOCACHE/seed" ]; then echo "$GOCACHE seeded"; elif [ -d "$GOCACHE" ]; then echo "$GOCACHE present"; else echo "$GOCACHE absent"; fi >> "$STUB_CACHE_LOG"
fi
if [ -n "${STUB_PROBE:-}" ]; then
  if [ -e "$STUB_PROBE" ]; then echo present; else echo absent; fi > "$STUB_PROBE_LOG"
fi
"""
CALC = """package calc

// Add returns a + b.
func Add(a, b int) int { return a + b }
"""
CALC_TEST = """package calc_test

import (
\t"testing"

\t"ex.com/m/{pkg}"
)

func TestAdd(t *testing.T) {{
\tif calc.Add(2, 3) != 5 {{
\t\tt.Fatal("add")
\t}}
}}
"""


@unittest.skipIf(shutil.which("go") is None, "go toolchain not on PATH")
def plain_test_command(args):
    """The --test-command mutator got, without quality_ascii_output's filter."""
    outer = shlex.split(args[args.index("--test-command") + 1])
    assert outer[:4] == ["bash", "-o", "pipefail", "-c"], outer
    inner = outer[4]
    assert inner.startswith("{ ") and "; } 2>&1 | LC_ALL=C tr " in inner, inner
    return inner[2 : inner.index("; } 2>&1 | LC_ALL=C tr ")]


class GoMutateRootTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "uvx").write_text(STUB)
        (self.bin / "uvx").chmod(0o755)
        self.log = self.tmp / "uvx.log"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        (self.repo / "go.mod").write_text("module ex.com/m\n\ngo 1.21\n")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def tearDown(self):
        self._tmp.cleanup()

    def project(self, prefix):
        base = self.repo / prefix if prefix else self.repo
        pkg = f"{prefix}/internal/calc" if prefix else "internal/calc"
        (base / "internal/calc").mkdir(parents=True)
        (base / "internal/calc/calc.go").write_text(CALC)
        (base / "test/internal/calc").mkdir(parents=True)
        (base / "test/internal/calc/calc_test.go").write_text(
            CALC_TEST.format(pkg=pkg)
        )
        return base, f"ex.com/m/{pkg.rsplit('/calc', 1)[0]}/..."

    def run_atom(self, cwd, coverpkg, expect=0, **extra):
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(
                ("GO_TEST_", "GO_COVERPKG", "GITHUB_", "usage_", "QUALITY_MUTATE_")
            )
        }
        env.update(
            PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            STUB_UVX_LOG=str(self.log),
            GOWORK="off",
            GOFLAGS="",
            GO_COVERPKG=coverpkg,
            usage_files="internal/calc/calc.go",
            # Preset revisions skip quality_resolve_heads' network lookup.
            QUALITY_CRAPPER_REV="0" * 40,
            QUALITY_MUTATOR_REV="0" * 40,
            # No cgroup tree: the call is checked uncapped whatever the host.
            QUALITY_MUTATE_CGROUP_ROOT=str(self.tmp / "no-cgroup"),
        )
        env.update(extra)
        result = subprocess.run(
            [BASH, str(ATOM)], cwd=cwd, env=env, capture_output=True, text=True
        )
        if expect is not None:
            self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        if expect != 0:
            return result
        cwd_seen, *args = self.log.read_text().rstrip("\0").split("\0")
        return Path(cwd_seen), args

    def test_project_dir_below_the_module_runs_from_the_module_root(self):
        project, coverpkg = self.project("backend")
        cwd_seen, args = self.run_atom(project, coverpkg)
        self.assertEqual(cwd_seen, project)
        self.assertEqual(args[args.index("--root") + 1], str(self.repo))
        self.assertEqual(args[-1], "backend/internal/calc/calc.go")
        test_cmd = plain_test_command(args)
        self.assertTrue(test_cmd.startswith("cd backend && go test "), test_cmd)
        self.assertTrue(
            (project / "target/coverage/go/coverage.out").is_file(),
            "coverage must sit where mutator's */target/coverage/go glob reads it",
        )

    def test_module_root_keeps_the_plain_call(self):
        project, coverpkg = self.project("")
        cwd_seen, args = self.run_atom(project, coverpkg)
        self.assertEqual(cwd_seen, self.repo)
        self.assertNotIn("--root", args)
        self.assertEqual(args[-1], "internal/calc/calc.go")
        test_cmd = plain_test_command(args)
        self.assertTrue(test_cmd.startswith("go test "), test_cmd)

    def test_memory_cap_wraps_the_test_command(self):
        project, coverpkg = self.project("backend")
        cgroot = self.tmp / "cgroup"
        cgroot.mkdir()
        (cgroot / "cgroup.subtree_control").write_text("memory\n")
        (self.bin / "sudo").write_text('#!/bin/sh\n[ "$1" = -n ] && shift\nexec "$@"\n')
        (self.bin / "sudo").chmod(0o755)
        _, args = self.run_atom(project, coverpkg, QUALITY_MUTATE_CGROUP_ROOT=str(cgroot),
                                QUALITY_MUTATE_MEMORY_MAX="2G")
        wrapped = shlex.split(plain_test_command(args))
        self.assertEqual(wrapped[:2], ["bash", str(ROOT / ".mise/tasks/lib/memory-cap")])
        self.assertTrue(wrapped[2].startswith(f"{cgroot}/quality-mutate-"), wrapped)
        self.assertEqual(wrapped[3], "2G")
        self.assertEqual(len(wrapped), 6, wrapped)
        self.assertTrue(wrapped[5].startswith("cd backend && go test "), wrapped[5])

    def test_each_file_runs_with_a_build_cache_of_its_own(self):
        project, coverpkg = self.project("backend")
        (project / "internal/calc/sub.go").write_text(
            "package calc\n\n// Sub returns a - b.\nfunc Sub(a, b int) int { return a - b }\n"
        )
        cache_log = self.tmp / "cache.log"
        shared = self.tmp / "shared-cache"
        shared.mkdir()
        (shared / "seed").write_text("built before\n")
        self.run_atom(project, coverpkg, STUB_CACHE_LOG=str(cache_log), GOCACHE=str(shared),
                      usage_files="internal/calc/calc.go internal/calc/sub.go")
        seen = [line.rsplit(" ", 1) for line in cache_log.read_text().splitlines()]
        self.assertEqual([state for _, state in seen], ["seeded", "seeded"], seen)
        caches = [Path(path) for path, _ in seen]
        self.assertNotEqual(caches[0], caches[1])
        self.assertNotIn(shared, caches)
        for cache in caches:
            self.assertFalse(cache.exists(), f"{cache} must be removed once its file is done")
        self.assertTrue((shared / "seed").exists(), "removing a private cache must leave the shared one")

    def test_pull_request_mutates_only_the_lines_it_changes(self):
        project, coverpkg = self.project("backend")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(self.repo)]
        (project / "internal/calc/gone.go").write_text("package calc\n\n// G returns 1.\n// It never changes.\nfunc G() int { return 1 }\n")
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-qm", "base"], check=True)
        subprocess.run(git + ["update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
        calc = project / "internal/calc/calc.go"
        calc.write_text(CALC.replace("// Add returns a + b.", "// Add returns the sum.") + "\n// One returns 1.\nfunc One() int { return 1 }\n")
        (project / "internal/calc/gone.go").write_text("package calc\n\n// G returns 1.\nfunc G() int { return 1 }\n")
        subprocess.run(git + ["commit", "-qam", "change"], check=True)
        result = self.run_atom(project, coverpkg, expect=None, usage_files="",
                               GITHUB_EVENT_NAME="pull_request", GITHUB_BASE_REF="main")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        _, *args = self.log.read_text().rstrip("\0").split("\0")
        self.assertEqual(args[args.index("--lines") + 1], "3,5,6,7", args)
        self.assertEqual(args[-1], "backend/internal/calc/calc.go")
        self.assertIn("internal/calc/gone.go: SKIPPED (no added or changed line)", result.stdout)
        _, args = self.run_atom(project, coverpkg)
        self.assertNotIn("--lines", args)
        # Marking Go files binary does not hide the changed lines.
        (self.repo / ".gitattributes").write_text("*.go -diff\n")
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-qm", "binary"], check=True)
        self.run_atom(project, coverpkg, expect=None, usage_files="",
                      GITHUB_EVENT_NAME="pull_request", GITHUB_BASE_REF="main")
        _, *args = self.log.read_text().rstrip("\0").split("\0")
        self.assertEqual(args[args.index("--lines") + 1], "3,5,6,7", args)

    def test_max_workers_reaches_mutator(self):
        project, coverpkg = self.project("backend")
        _, args = self.run_atom(project, coverpkg)
        self.assertNotIn("--max-workers", args)
        _, args = self.run_atom(project, coverpkg, QUALITY_MUTATE_MAX_WORKERS="2")
        self.assertEqual(args[args.index("--max-workers") + 1], "2")

    def test_max_workers_that_is_not_a_positive_integer_stops_the_atom(self):
        project, coverpkg = self.project("backend")
        for value in ["0", "-1", "two", "2 --verbose"]:
            with self.subTest(value=value):
                result = self.run_atom(project, coverpkg, expect=2, QUALITY_MUTATE_MAX_WORKERS=value)
                self.assertIn("is not a positive integer", result.stderr)
                self.assertFalse(self.log.exists(), "mutator must not run")

    def test_project_dir_too_deep_for_mutator_stops_the_atom(self):
        project, coverpkg = self.project("services/api/backend")
        result = self.run_atom(project, coverpkg, expect=2)
        self.assertIn("more than two levels below the module root", result.stderr)
        self.assertFalse(self.log.exists(), "mutator must not run")

    def test_module_root_profile_is_set_aside_during_the_run(self):
        project, coverpkg = self.project("backend")
        stale = self.repo / "coverage.out"
        stale.write_text("mode: set\nex.com/m/backend/internal/calc/calc.go:4.1,4.2 1 1\n")
        probe_log = self.tmp / "probe.log"
        self.run_atom(project, coverpkg, STUB_PROBE=str(stale), STUB_PROBE_LOG=str(probe_log))
        self.assertEqual(probe_log.read_text().strip(), "absent")
        self.assertTrue(stale.read_text().startswith("mode: set"), "profile must be put back")

    def nested_module(self, project, rel):
        d = project / rel
        d.mkdir(parents=True)
        (d / "go.mod").write_text("module ex.com/nested\n\ngo 1.21\n")
        (d / "nested.go").write_text("package nested\n\n// N returns 1.\nfunc N() int { return 1 }\n")
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)

    def test_unrelated_deep_nested_module_does_not_stop_the_atom(self):
        project, coverpkg = self.project("backend")
        self.nested_module(project, "tools/gen")
        cwd_seen, args = self.run_atom(project, coverpkg)
        self.assertEqual(args[-1], "backend/internal/calc/calc.go")

    def test_file_in_too_deep_nested_module_stops_the_atom(self):
        project, coverpkg = self.project("backend")
        self.nested_module(project, "a/b/c")
        for name in ["a/b/c/nested.go", "a//b/./c/nested.go", "../backend/a/b/c/nested.go",
                     str(project / "a/b/c/nested.go")]:
            with self.subTest(name=name):
                result = self.run_atom(project, coverpkg, expect=2, usage_files=name)
                self.assertIn("backend/a/b/c, more than two levels below", result.stderr)
                self.assertFalse(self.log.exists(), "mutator must not run")

    def test_file_names_reach_mutator_in_plain_form(self):
        project, coverpkg = self.project("backend")
        for name in ["./internal//calc/calc.go", "../backend/internal/calc/calc.go"]:
            with self.subTest(name=name):
                _, args = self.run_atom(project, coverpkg, usage_files=name)
                self.assertEqual(args[-1], "backend/internal/calc/calc.go")

    def test_file_names_survive_an_exported_cdpath(self):
        project, coverpkg = self.project("backend")
        _, args = self.run_atom(project, coverpkg, CDPATH=f".:{self.tmp}")
        self.assertEqual(args[-1], "backend/internal/calc/calc.go")

    def test_embed_package_is_skipped_under_any_spelling(self):
        project, coverpkg = self.project("backend")
        emb = project / "internal/emb"
        emb.mkdir(parents=True)
        (emb / "data.txt").write_text("x\n")
        (emb / "emb.go").write_text(
            'package emb\n\nimport _ "embed"\n\n//go:embed data.txt\nvar Data string\n'
        )
        for name in ["internal/emb/emb.go", "./internal//emb/emb.go"]:
            with self.subTest(name=name):
                result = self.run_atom(project, coverpkg, expect=None, usage_files=name)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("internal/emb/emb.go: SKIPPED", result.stdout)
                self.assertFalse(self.log.exists(), "mutator must not run")

    def test_embed_inside_a_var_block_is_skipped(self):
        project, coverpkg = self.project("backend")
        emb = project / "internal/emb"
        emb.mkdir(parents=True)
        (emb / "data.txt").write_text("x\n")
        (emb / "emb.go").write_text(
            'package emb\n\nimport _ "embed"\n\nvar (\n\t//go:embed data.txt\n\tData string\n)\n'
        )
        result = self.run_atom(project, coverpkg, expect=None, usage_files="internal/emb/emb.go")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("internal/emb/emb.go: SKIPPED", result.stdout)
        self.assertFalse(self.log.exists(), "mutator must not run")

    def test_shard_cuts_the_normalized_names(self):
        project, coverpkg = self.project("backend")
        other = project / "internal/zed"
        other.mkdir(parents=True)
        (other / "zed.go").write_text("package zed\n\n// Z returns 1.\nfunc Z() int { return 1 }\n")
        # Spelled as given, "./internal//zed/zed.go" sorts first; normalized,
        # internal/calc/calc.go does, so shard 0/2 takes calc in every spelling.
        names = "./internal//zed/zed.go internal/calc/calc.go"
        _, args = self.run_atom(project, coverpkg, usage_files=names, usage_shard="0/2")
        self.assertEqual(args[args.index("--root") + 1], str(self.repo))
        self.assertEqual(args[-1], "backend/internal/calc/calc.go")
        _, args = self.run_atom(project, coverpkg, usage_files=names, usage_shard="1/2")
        self.assertEqual(args[-1], "backend/internal/zed/zed.go")

    def test_file_in_a_missing_directory_stops_the_atom(self):
        project, coverpkg = self.project("backend")
        result = self.run_atom(project, coverpkg, expect=2, usage_files="nodir/x.go")
        self.assertIn("nodir/x.go: no such directory", result.stderr)

    def test_file_outside_the_project_stops_the_atom(self):
        project, coverpkg = self.project("backend")
        self.project("cli")
        result = self.run_atom(project, coverpkg, expect=2,
                               usage_files="../cli/internal/calc/calc.go")
        self.assertIn("outside the project directory", result.stderr)


if __name__ == "__main__":
    unittest.main()
