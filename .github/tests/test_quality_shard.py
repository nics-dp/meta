"""Check how the CRAP and mutation atoms split their files under --shard k/n.

Run with: python3 .github/tests/test_quality_shard.py
The go: cases need a go toolchain on PATH (the atoms write real coverage with
`go test`) and are skipped without one. A stub uvx stands in for crapper and
mutator and records each call, so the cases check which files reach the tool
without downloading either. For py: a stub PY_RUNNER runs `python` through this
interpreter, skips the coverage run and stands in for mutmut; for node: a stub
bunx writes the LCOV report vitest would.

lib/quality-tools: a shard spec is k/n with 0 <= k < n, anything else is an
error; the shards of one n are disjoint, cover every file once (a repeated
name too) and do not depend on the order the files came in. Each atom: a
shard hands the tool only its share of the sorted list, named files and
listed files alike, and titles its job summary with the shard; a shard left
with no file passes without running tests or the tool; a bad spec stops the
atom before any work; a surviving mutant fails only the shard that holds its
file; a shard that mutates still writes the whole project's coverage first.
Every atom declares the flag in its usage header, and with mise on PATH a
`mise run` of each atom with an out-of-range spec reaches the atom's own
check.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / ".mise/tasks"
LIB = TASKS / "lib/quality-tools"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"
HAVE_GO = shutil.which("go") is not None
HAVE_MISE = shutil.which("mise") is not None
ATOMS = ["go/mutate", "go/crap", "py/mutate", "py/crap", "node/mutate", "node/crap"]
FLAG = '#USAGE flag "--shard <shard>"'

# One line per call: the tool, then its arguments, separated by \x1f.
UVX = """#!/usr/bin/env bash
while [ "$#" -gt 0 ] && [ "$1" != mutator ] && [ "$1" != crapper ]; do shift; done
{ printf '%s' "$1"; shift; printf '\\x1f%s' "$@"; printf '\\n'; } >> "$STUB_UVX_LOG"
last=${!#}
if [ -n "${STUB_SURVIVE:-}" ] && [ "$last" = "$STUB_SURVIVE" ]; then
  echo "SURVIVED $last:1"
  echo "Total: 1"
  exit 3
fi
echo "Total: 0"
"""
PY_RUNNER = """#!/usr/bin/env bash
[ "$*" = "python -c import coverage" ] && exit 0
case "$1" in
  python) shift; exec "$STUB_PYTHON" "$@" ;;
  coverage) [ "$2" != lcov ] || : > "${!#}" ;;
  --with) shift 6; exec "$STUB_PYTHON" -c "$STUB_MUTMUT" "$@" ;;
esac
"""
# In place of mutmut: makes one mutant of each file, stops when none of them is
# asked for by name, and records the files whose mutant it tests, killed unless
# the case wants it to survive.
MUTMUT = """import json, os, sys, tomllib
from pathlib import Path
project = Path(sys.argv[1])
settings = tomllib.loads((project / "pyproject.toml").read_text())["tool"]["mutmut"]
mutant = lambda name: name.removesuffix(".py").replace("/", ".") + ".x_f__mutmut_1"
asked = sys.argv[2:]
tested = [n for n in settings["only_mutate"] if not asked or mutant(n) in asked]
for name in settings["only_mutate"]:
    if name in tested:
        with open(os.environ["STUB_UVX_LOG"], "a") as f:
            f.write(f"mutmut\\x1f{name}\\n")
    at = project / settings["mutants_dir"] / name
    at.parent.mkdir(parents=True, exist_ok=True)
    at.write_text("def x_f__mutmut_orig():\\n    return 1\\ndef x_f__mutmut_1():\\n    return 2\\n")
    Path(f"{at}.spans").write_text(json.dumps({"spans": {"x_f__mutmut_orig": [1, 2], "x_f__mutmut_1": [3, 4]}}))
    status = None if name not in tested else 0 if name == os.environ.get("STUB_SURVIVE") else 1
    Path(f"{at}.meta").write_text(json.dumps(
        {"exit_code_by_key": {mutant(name): status}, "source_span_by_key": {mutant(name): [2, 11, 2, 12]}}))
if not tested:
    sys.exit("Filtered for specific mutants, but nothing matches")
"""
BUNX = """#!/usr/bin/env bash
for a in "$@"; do
  case "$a" in
    --coverage.reportsDirectory=*) d=${a#*=}; mkdir -p "$d"; echo "TN:" > "$d/lcov.info" ;;
  esac
done
"""


def bash(script, *args):
    return subprocess.run(
        [BASH, "-c", script, "shard-test", *args],
        capture_output=True,
        text=True,
        env={"PATH": os.environ["PATH"]},
    )


class ShardHelperTest(unittest.TestCase):
    PARSE = 'set -eu; source "$1"; quality_shard_parse t "$2"; echo "$QUALITY_SHARD|$QUALITY_SHARD_K|$QUALITY_SHARD_N"'
    SELECT = (
        'set -euo pipefail; source "$1"; quality_shard_parse t "$2"; shift 2; files=("$@"); '
        'quality_shard_files t >/dev/null; printf "%s\\n" ${files[@]+"${files[@]}"}'
    )

    def test_valid_specs(self):
        for spec, want in [
            ("0/1", "0/1|0|1"),
            ("3/4", "3/4|3|4"),
            ("07/08", "07/08|7|8"),
            ("", "|0|1"),
        ]:
            with self.subTest(spec=spec):
                r = bash(self.PARSE, str(LIB), spec)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.strip(), want)

    def test_invalid_specs_are_errors(self):
        for spec in ["4/4", "1/0", "0/0", "1", "a/b", "-1/2", "1/2/3", " 1/2", "1/2 ",
                     "12345/99999", "1/", "/2"]:
            with self.subTest(spec=spec):
                r = bash(self.PARSE, str(LIB), spec)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn("--shard must be k/n", r.stderr)

    def select(self, spec, files):
        r = bash(self.SELECT, str(LIB), spec, *files)
        self.assertEqual(r.returncode, 0, r.stderr)
        return [f for f in r.stdout.split("\n") if f]

    def test_shards_partition_the_sorted_list(self):
        files = ["b/x.go", "a/y.go", "c.go", "a/x.go", "d e.go", "B.go", "a/z.go"]
        for n in range(1, 9):
            with self.subTest(n=n):
                shards = [self.select(f"{k}/{n}", files) for k in range(n)]
                flat = [f for s in shards for f in s]
                self.assertEqual(sorted(flat), sorted(files), "every file exactly once")
                self.assertEqual(len(flat), len(set(flat)))
                # Same answer whatever order the files were given in.
                again = [self.select(f"{k}/{n}", list(reversed(files))) for k in range(n)]
                self.assertEqual(shards, again)

    def test_repeated_name_lands_in_one_shard(self):
        files = ["a.py", "a.py", "b.py", "./c.py", "c.py", "a.py"]
        names = {"a.py", "b.py", "./c.py", "c.py"}
        for n in range(1, 5):
            with self.subTest(n=n):
                shards = [self.select(f"{k}/{n}", files) for k in range(n)]
                flat = [f for s in shards for f in s]
                self.assertEqual(set(flat), names)
                self.assertEqual(len(flat), len(set(flat)), "no name in two shards")
        r = bash(self.SELECT.replace(">/dev/null", ""), str(LIB), "0/2", *files)
        self.assertIn("shard 0/2 keeps 2 of 4 file(s)", r.stdout)

    def test_round_robin_over_bytewise_order(self):
        files = ["b.go", "a.go", "c.go", "B.go", "d.go"]
        # bytewise: B.go a.go b.go c.go d.go
        self.assertEqual(self.select("0/2", files), ["B.go", "b.go", "d.go"])
        self.assertEqual(self.select("1/2", files), ["a.go", "c.go"])
        self.assertEqual(self.select("2/3", files), ["b.go"])

    def test_unsharded_keeps_the_given_order(self):
        files = ["b.go", "a.go"]
        self.assertEqual(self.select("", files), files)


class AtomShardTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in [("uvx", UVX), ("bunx", BUNX), ("py-runner", PY_RUNNER)]:
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.log = self.tmp / "uvx.log"
        self.summary = self.tmp / "summary.md"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel, text="x\n"):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def track(self):
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)

    def run_atom(self, atom, expect=0, **extra):
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GO_TEST_", "GO_COVERPKG", "GITHUB_", "PY_", "usage_"))
        }
        env.update(
            PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            STUB_UVX_LOG=str(self.log),
            STUB_PYTHON=sys.executable,
            STUB_MUTMUT=MUTMUT,
            PY_RUNNER=str(self.bin / "py-runner"),
            GITHUB_STEP_SUMMARY=str(self.summary),
            GOWORK="off",
            GOFLAGS="",
            # Preset revisions skip quality_resolve_heads' network lookup.
            QUALITY_CRAPPER_REV="0" * 40,
            QUALITY_MUTATOR_REV="0" * 40,
        )
        env.update(extra)
        result = subprocess.run(
            [BASH, str(TASKS / atom)], cwd=self.repo, env=env, capture_output=True, text=True
        )
        if expect is not None:
            self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        return result

    def calls(self):
        if not self.log.exists():
            return []
        return [line.split("\x1f") for line in self.log.read_text().splitlines()]

    def mutated(self):
        return [c[-1] for c in self.calls() if c[0] in ("mutator", "mutmut")]

    def scored(self):
        out = []
        for c in self.calls():
            if c[0] == "crapper":
                out += c[c.index("--threshold") + 2:]
        return out

    # --- Go -----------------------------------------------------------------

    def go_module(self, pkgs):
        self.write("go.mod", "module ex.com/m\n\ngo 1.21\n")
        files = []
        for pkg in pkgs:
            name = pkg.rsplit("/", 1)[-1]
            self.write(f"{pkg}/{name}.go", f"package {name}\n\n// F returns 1.\nfunc F() int {{ return 1 }}\n")
            self.write(
                f"{pkg}/{name}_test.go",
                f'package {name}\n\nimport "testing"\n\nfunc TestF(t *testing.T) {{\n\tif F() != 1 {{\n\t\tt.Fatal()\n\t}}\n}}\n',
            )
            files.append(f"{pkg}/{name}.go")
        self.track()
        return files

    @unittest.skipUnless(HAVE_GO, "go toolchain not on PATH")
    def test_go_mutate_hands_mutator_its_share(self):
        files = self.go_module(["internal/c", "internal/a", "internal/b"])
        self.run_atom("go/mutate", usage_files=" ".join(files), usage_shard="1/2")
        self.assertEqual(self.mutated(), ["internal/b/b.go"])
        self.assertIn("Mutation testing (shard 1/2)", self.summary.read_text())
        self.assertTrue((self.repo / "target/coverage/go/coverage.out").is_file(),
                        "a shard still writes the whole module's coverage")

    @unittest.skipUnless(HAVE_GO, "go toolchain not on PATH")
    def test_go_mutate_empty_shard_passes_without_tests(self):
        files = self.go_module(["internal/a"])
        r = self.run_atom("go/mutate", usage_files=" ".join(files), usage_shard="1/2")
        self.assertIn("shard 1/2 has no Go source file to mutate", r.stdout)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.repo / "target/coverage/go").exists(), "no coverage run")

    @unittest.skipUnless(HAVE_GO, "go toolchain not on PATH")
    def test_go_crap_scores_its_share_of_every_file(self):
        self.go_module(["internal/c", "internal/a", "internal/b"])
        self.run_atom("go/crap", usage_all="true", usage_shard="0/2")
        self.assertEqual(self.scored(), ["internal/a/a.go", "internal/c/c.go"])
        self.assertIn("### CRAP (threshold 30) (shard 0/2)", self.summary.read_text())
        self.assertTrue((self.repo / "target/coverage/go/coverage.out").is_file())

    @unittest.skipUnless(HAVE_GO, "go toolchain not on PATH")
    def test_go_crap_empty_shard_passes_without_tests(self):
        self.go_module(["internal/a"])
        r = self.run_atom("go/crap", usage_all="true", usage_shard="3/4")
        self.assertIn("shard 3/4 has no Go source file to score", r.stdout)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.repo / "target/coverage/go").exists(), "no coverage run")

    # --- Python -------------------------------------------------------------

    def py_project(self):
        files = ["pkg/c.py", "pkg/a.py", "pkg/b.py", "pkg/d.py"]
        for f in files:
            self.write(f, "def f():\n    return 1\n")
        self.write("pyproject.toml", "[project]\nname = 'x'\n")
        self.write("tests/test_a.py", "from pkg import a\n\n\ndef test_a():\n    assert a.f() == 1\n")
        self.track()
        return files

    def test_py_mutate_hands_mutmut_its_share(self):
        files = self.py_project()
        self.run_atom("py/mutate", usage_files=" ".join(files), usage_shard="2/3")
        self.assertEqual(self.mutated(), ["pkg/c.py"])
        self.assertIn("Mutation testing (shard 2/3)", self.summary.read_text())
        self.assertTrue((self.repo / "target/coverage/python").is_dir(),
                        "a shard still runs the coverage step")

    def test_py_mutate_survivor_fails_only_its_shard(self):
        files = self.py_project()
        # One mutant each, in the order a b c d: 0/2 takes a and c, 1/2 b and d.
        r0 = self.run_atom("py/mutate", expect=1, usage_files=" ".join(files),
                           usage_shard="0/2", STUB_SURVIVE="pkg/c.py")
        self.assertIn("surviving mutants", r0.stderr)
        self.log.unlink()
        self.run_atom("py/mutate", usage_files=" ".join(files), usage_shard="1/2",
                      STUB_SURVIVE="pkg/c.py")
        self.assertEqual(self.mutated(), ["pkg/b.py", "pkg/d.py"])

    def test_py_crap_scores_its_share(self):
        self.py_project()
        self.run_atom("py/crap", usage_all="true", usage_shard="1/2")
        self.assertEqual(self.scored(), ["pkg/b.py", "pkg/d.py"])

    def test_py_crap_empty_shard_passes_without_tests(self):
        self.write("pkg/a.py", "def f():\n    return 1\n")
        self.track()
        r = self.run_atom("py/crap", usage_all="true", usage_shard="1/2")
        self.assertIn("shard 1/2 has no Python source file to score", r.stdout)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.repo / "target/coverage/python").exists())

    # --- TypeScript ---------------------------------------------------------

    def node_project(self):
        (self.repo / "node_modules/@vitest/coverage-v8").mkdir(parents=True)
        files = ["src/b.ts", "src/a.ts", "src/c.ts"]
        for f in files:
            self.write(f, "export const f = () => 1;\n")
        self.track()
        return files

    def test_node_mutate_hands_mutator_its_share(self):
        files = self.node_project()
        self.run_atom("node/mutate", usage_files=" ".join(files), usage_shard="0/2")
        self.assertEqual(self.mutated(), ["src/a.ts", "src/c.ts"])
        self.assertIn("Mutation testing (shard 0/2)", self.summary.read_text())
        self.assertTrue((self.repo / "target/coverage/typescript/lcov.info").is_file(),
                        "a shard still writes the whole package's coverage")

    def test_node_crap_scores_its_share(self):
        self.node_project()
        self.run_atom("node/crap", usage_all="true", usage_shard="1/3")
        self.assertEqual(self.scored(), ["src/b.ts"])

    def test_node_empty_shards_pass_without_tests(self):
        self.node_project()
        for atom, extra, word in [("node/mutate", {"usage_files": "src/a.ts"}, "mutate"),
                                  ("node/crap", {"usage_all": "true"}, "score")]:
            with self.subTest(atom=atom):
                r = self.run_atom(atom, usage_shard="4/5", **extra)
                self.assertIn(f"shard 4/5 has no TypeScript/JavaScript source file to {word}", r.stdout)
                self.assertEqual(self.calls(), [])
                self.assertFalse((self.repo / "target/coverage/typescript").exists())

    # --- Every atom ---------------------------------------------------------

    def test_all_lists_every_source_file_on_a_pull_request_too(self):
        # The missing base ref makes any use of quality_base_ref fail the atom.
        pr = {"usage_all": "true", "usage_shard": "0/2", "GITHUB_EVENT_NAME": "pull_request", "GITHUB_BASE_REF": "gone"}
        self.py_project()
        self.run_atom("py/mutate", **pr)
        self.assertEqual(self.mutated(), ["pkg/a.py", "pkg/c.py"])
        self.log.unlink()
        self.node_project()
        self.run_atom("node/mutate", **pr)
        self.assertEqual(self.mutated(), ["src/a.ts", "src/c.ts"])
        if HAVE_GO:
            self.log.unlink()
            self.go_module(["internal/c", "internal/a", "internal/b"])
            self.run_atom("go/mutate", **pr)
            self.assertEqual(self.mutated(), ["internal/a/a.go", "internal/c/c.go"])

    def test_every_atom_declares_the_flag(self):
        # The cases above set usage_shard directly; mise sets it only for a
        # flag the usage header declares, so a misspelt header would leave
        # every CI shard failing on an unknown flag while the cases pass.
        for atom in ATOMS:
            with self.subTest(atom=atom):
                header = (TASKS / atom).read_text().split("\n\n", 1)[0]
                self.assertTrue(any(line.startswith(FLAG + " ") for line in header.splitlines()), header)

    @unittest.skipUnless(HAVE_MISE, "mise not on PATH")
    def test_mise_hands_the_flag_to_every_atom(self):
        for atom in ATOMS:
            task = atom.replace("/", ":")
            with self.subTest(atom=atom):
                r = subprocess.run(
                    ["mise", "run", "--skip-deps", task, "--shard", "9/4"],
                    cwd=ROOT, capture_output=True, text=True,
                )
                if r.returncode != 2 and "not trusted" in r.stdout + r.stderr:
                    self.skipTest("mise does not trust this clone's config")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(f"{task}: --shard must be k/n", r.stdout + r.stderr)

    def test_bad_spec_stops_every_atom_before_any_work(self):
        self.write("go.mod", "module ex.com/m\n\ngo 1.21\n")
        self.write("a.go", "package m\n")
        self.write("a.py", "x = 1\n")
        self.write("a.ts", "export const x = 1;\n")
        self.track()
        for atom in ATOMS:
            if atom.startswith("go/") and not HAVE_GO:
                continue
            with self.subTest(atom=atom):
                r = self.run_atom(atom, expect=2, usage_shard="2/2", usage_all="true",
                                  usage_files="a.go")
                self.assertIn(f"{atom.replace('/', ':')}: --shard must be k/n", r.stderr)
                self.assertEqual(self.calls(), [])
                self.assertFalse((self.repo / "target").exists())


if __name__ == "__main__":
    unittest.main()
