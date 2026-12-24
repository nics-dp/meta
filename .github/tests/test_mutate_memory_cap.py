"""Check the memory cap go:mutate puts on each test run mutator starts.

Run with: python3 .github/tests/test_mutate_memory_cap.py

The cases source lib/quality-tools and drive quality_memory_cap_setup,
quality_memory_cap_wrap and quality_memory_cap_teardown against a fake cgroup
v2 tree (a directory whose cgroup.subtree_control names the memory
controller, given as QUALITY_MUTATE_CGROUP_ROOT) and a stub sudo that runs its
command as the caller, so they run on macOS and on Linux without root. They
check what lib/memory-cap writes and that the wrapped command runs as mutator
would run the plain one; the kernel's enforcement is not something a fake
tree can show.

With the memory controller and working root writes, setup creates a parent
cgroup, and each wrapped run creates a child of its own holding memory.max,
memory.oom.group and the run's pid, then runs the command through /bin/sh in
the caller's directory and environment, with its exit status. Without the
controller, with a failing sudo, or with QUALITY_MUTATE_MEMORY_MAX=off, setup
prints one line and the command is left unchanged; a malformed size stops the
atom. A run that cannot join its cgroup still runs, uncapped, and teardown
reports it.
"""

import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / ".mise/tasks/lib/quality-tools"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"
SUDO = """#!/bin/sh
[ "$1" = -n ] && shift
[ -e "$STUB_SUDO_FAIL" ] && { echo "sudo: a password is required" >&2; exit 1; }
exec "$@"
"""
# Prints what setup said, then runs one wrapped command as mutator does: a
# string through /bin/sh -c, in a working directory of its own.
DRIVER = """
source "$LIB"
quality_memory_cap_setup go:mutate || exit $?
cmd=$(quality_memory_cap_wrap "$COMMAND")
printf '%s\\n' "$cmd" > "$WRAPPED"
[ -z "${FAIL_AFTER_SETUP:-}" ] || : > "$STUB_SUDO_FAIL"
(cd "$RUN_DIR" && /bin/sh -c "$cmd") > "$RUN_OUT"
echo "run-exit $?"
quality_memory_cap_teardown go:mutate
"""
# The environment the command sees, less what any shell sets for itself.
SHOW_ENV = "pwd; env | grep -Ev '^(_|SHLVL|PWD|OLDPWD)=' | LC_ALL=C sort"


class MemoryCapTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "sudo").write_text(SUDO)
        (self.bin / "sudo").chmod(0o755)
        self.cgroot = self.tmp / "cgroup"
        self.cgroot.mkdir()
        (self.cgroot / "cgroup.subtree_control").write_text("cpu io memory pids\n")
        self.run_dir = self.tmp / "work dir"
        self.run_dir.mkdir()
        self.fail = self.tmp / "sudo-fails"

    def tearDown(self):
        self._tmp.cleanup()

    def env(self, **extra):
        env = {
            k: v for k, v in os.environ.items() if not k.startswith("QUALITY_MUTATE_")
        }
        env.update(
            PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            LIB=str(LIB),
            QUALITY_MUTATE_CGROUP_ROOT=str(self.cgroot),
            STUB_SUDO_FAIL=str(self.fail),
            RUN_DIR=str(self.run_dir),
            RUN_OUT=str(self.tmp / "run.out"),
            WRAPPED=str(self.tmp / "wrapped"),
            COMMAND=SHOW_ENV,
            GOFLAGS="-mod=mod -tags=a b",
            GOEXPERIMENT="jsonv2",
        )
        env.update(extra)
        return env

    def drive(self, **extra):
        return subprocess.run(
            [BASH, "-c", DRIVER], cwd=self.tmp, env=self.env(**extra),
            capture_output=True, text=True,
        )

    def runs(self):
        parents = list(self.cgroot.glob("quality-mutate-*"))
        return parents, [d for p in parents for d in p.glob("run-*")]

    def test_each_run_joins_a_capped_cgroup_of_its_own(self):
        result = self.drive()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("go:mutate: each test run is capped at 3G of memory", result.stdout)
        self.assertIn("run-exit 0", result.stdout)
        parents, runs = self.runs()
        self.assertEqual(len(parents), 1)
        self.assertEqual((parents[0] / "cgroup.subtree_control").read_text(), "+memory\n")
        # The setup probe and the command each ran in a cgroup of their own.
        self.assertEqual(len(runs), 2, runs)
        for run in runs:
            self.assertEqual((run / "memory.max").read_text(), "3G\n")
            self.assertEqual((run / "memory.oom.group").read_text(), "1\n")
            self.assertRegex((run / "cgroup.procs").read_text(), r"^[1-9][0-9]*\n$")
        wrapped = shlex.split((self.tmp / "wrapped").read_text())
        self.assertEqual(wrapped[:2], ["bash", str(LIB.parent / "memory-cap")])
        self.assertEqual(wrapped[2], str(parents[0]))
        self.assertEqual(wrapped[3], "3G")
        self.assertEqual(wrapped[-1], SHOW_ENV)

    def test_wrapped_run_keeps_directory_and_environment(self):
        self.drive()
        capped = (self.tmp / "run.out").read_text()
        plain = subprocess.run(
            ["/bin/sh", "-c", SHOW_ENV], cwd=self.run_dir, env=self.env(),
            capture_output=True, text=True, check=True,
        ).stdout
        self.assertEqual(capped, plain)
        self.assertTrue(capped.startswith(f"{self.run_dir}\n"), capped)
        self.assertIn("GOFLAGS=-mod=mod -tags=a b\n", capped)

    def test_wrapped_run_keeps_the_exit_status(self):
        result = self.drive(COMMAND="echo ran; exit 7")
        self.assertIn("run-exit 7", result.stdout)
        self.assertEqual((self.tmp / "run.out").read_text(), "ran\n")

    def test_size_is_configurable(self):
        self.drive(QUALITY_MUTATE_MEMORY_MAX="512M")
        _, runs = self.runs()
        self.assertTrue(runs)
        for run in runs:
            self.assertEqual((run / "memory.max").read_text(), "512M\n")

    def assert_uncapped(self, result, line):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(line, result.stdout)
        self.assertEqual((self.tmp / "wrapped").read_text(), SHOW_ENV + "\n")
        self.assertIn("run-exit 0", result.stdout)
        _, runs = self.runs()
        self.assertEqual(runs, [])

    def test_off_leaves_the_command_unchanged(self):
        result = self.drive(QUALITY_MUTATE_MEMORY_MAX="off")
        self.assert_uncapped(result, "QUALITY_MUTATE_MEMORY_MAX=off; test runs have no memory cap")

    def test_no_memory_controller_runs_uncapped_after_a_notice(self):
        (self.cgroot / "cgroup.subtree_control").write_text("cpu io pids\n")
        result = self.drive()
        self.assert_uncapped(result, "go:mutate: notice: no cgroup v2 memory controller at")

    def test_no_cgroup_v2_runs_uncapped_after_a_notice(self):
        result = self.drive(QUALITY_MUTATE_CGROUP_ROOT=str(self.tmp / "absent"))
        self.assert_uncapped(result, "go:mutate: notice: no cgroup v2 memory controller at")

    def test_failing_sudo_runs_uncapped_after_a_notice(self):
        self.fail.touch()
        result = self.drive()
        self.assert_uncapped(result, "(sudo: a password is required); test runs have no memory cap")
        self.assertEqual(list(self.cgroot.glob("quality-mutate-*")), [])
        self.assertNotIn("some test runs had no memory cap", result.stderr)

    def test_malformed_size_stops_the_atom(self):
        for size in ["4GB", "0", "-1", "lots", "4 G"]:
            with self.subTest(size=size):
                result = self.drive(QUALITY_MUTATE_MEMORY_MAX=size)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("is neither a size such as 4G nor off", result.stderr)

    def test_run_that_cannot_join_its_cgroup_runs_uncapped_and_is_reported(self):
        result = self.drive(FAIL_AFTER_SETUP="1", COMMAND="echo ran")
        self.assertIn("run-exit 0", result.stdout)
        self.assertEqual((self.tmp / "run.out").read_text(), "ran\n")
        self.assertIn("go:mutate: notice: some test runs had no memory cap:", result.stderr)
        self.assertIn("ran without a memory cap", result.stderr)


if __name__ == "__main__":
    unittest.main()
