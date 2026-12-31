"""Check what go:mutate asks gremlins to test and how it reads the answer.

Run with: python3 .github/tests/test_go_mutate.py
Needs a go toolchain on PATH, for `go env`; no Go test runs. A stub gremlins
records its directory, GOFLAGS, GOWORK and arguments, and writes the report a
case gives it for the module it was called in; a stub uvx runs the atom's
Python helpers with this interpreter.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / ".mise/tasks/go/mutate"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"
# uvx --quiet --python 3.13 [--with <package>] python <script> <argument>...
UVX = """#!/usr/bin/env bash
while [ "$#" -gt 0 ] && [ "$1" != python ]; do shift; done
shift
exec "$STUB_PYTHON" "$STUB_RUN" "$@"
"""
# mutate-waive.py reads comments from a tree-sitter grammar, which needs a
# download; here a line's comment is what follows its last //.
RUN = """import re, runpy, sys, types
def parser(_):
    class Node:
        def __init__(self, kind, line=0, text=b"", children=()):
            self.type, self.start_point, self.text, self.children = kind, (line, 0), text, children
    class Tree:
        def __init__(self, source):
            found = [(i, m[0]) for i, l in enumerate(source.split(b"\\n")) if (m := re.search(rb"//mutate.*", l))]
            self.root_node = Node("file", children=[Node("comment", i, text) for i, text in found])
    return types.SimpleNamespace(parse=Tree)
sys.modules["tree_sitter_language_pack"] = types.SimpleNamespace(get_parser=parser)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
GREMLINS = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["STUB_CALLS"], "a") as f:
    f.write(json.dumps({"cwd": os.getcwd(), "args": args, "goflags": os.environ["GOFLAGS"], "cgo": os.environ["CGO_ENABLED"], "gowork": os.environ.get("GOWORK")}) + "\\n")
answer = json.loads(os.environ["STUB_ANSWERS"]).get(os.path.basename(os.getcwd()), {})
report = answer.get("all" if "--dry-run" in args else "report")
if report is not None:
    Path(args[args.index("-o") + 1]).write_text(json.dumps(report))
print(answer.get("log", ""))
sys.exit(answer.get("exit", 0))
"""
CALC = """package calc

func Max(a, b int) int {
\tif a > b { //mutate:equivalent "> -> >=" equal values return the same number
\t\treturn a
\t}
\treturn b
}

func Add(a, b int) int { return a + b }
"""


def mutant(line, column, width, kind, status, file="internal/calc/calc.go", n=1, **extra):
    return {"id": f"{file}:F:{kind}#{n}", "line": line, "column": column, "end_line": line,
            "end_column": column + width, "type": kind, "status": status, "package": "ex.com/m/internal/calc", **extra}


def report(*mutants, baseline="passed", reason=""):
    return {"baseline": {"status": baseline, "reason": reason},
            "files": [{"file_name": "x", "mutations": list(mutants)}] if mutants else []}


BOUNDARY = dict(line=4, column=7, width=1, kind="CONDITIONALS_BOUNDARY")
NEGATION = dict(line=4, column=7, width=1, kind="CONDITIONALS_NEGATION")
PLUS = dict(line=10, column=35, width=1, kind="ARITHMETIC_BASE")


@unittest.skipIf(shutil.which("go") is None, "go toolchain not on PATH")
class GoMutateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in [("uvx", UVX), ("gremlins", GREMLINS)]:
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        (self.tmp / "run.py").write_text(RUN)
        self.calls_log = self.tmp / "calls"
        self.out = self.tmp / "report.txt"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.write("go.mod", "module ex.com/m\n\ngo 1.21\n")

    def write(self, rel, text="package x\n"):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run_atom(self, cwd="", expect=0, answers=None, **extra):
        self.calls_log.unlink(missing_ok=True)
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("GO_TEST_", "GO_COVERPKG", "GITHUB_", "usage_", "QUALITY_"))}
        env.update(PATH=f"{self.bin}{os.pathsep}{env['PATH']}", GOWORK="off", GOFLAGS="",
                   STUB_CALLS=str(self.calls_log), STUB_PYTHON=sys.executable, STUB_RUN=str(self.tmp / "run.py"),
                   STUB_ANSWERS=json.dumps(answers or {"repo": {"report": report()}}),
                   QUALITY_REPORT=str(self.out), usage_all="true")
        env.update(extra)
        result = subprocess.run([BASH, str(ATOM)], cwd=self.repo / cwd, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def calls(self):
        return [json.loads(line) for line in self.calls_log.read_text().splitlines()] if self.calls_log.exists() else []

    def mutated(self, call, files):
        """The files a call leaves in, as gremlins reads its -E arguments."""
        args = call["args"]
        excluded = [re.compile(args[i + 1]) for i, a in enumerate(args) if a == "-E"]
        return [f for f in files if not any(e.search(f) for e in excluded)]

    def test_project_below_the_module_root(self):
        for f in ("backend/internal/a.go", "backend/internal/a(1)+b.go", "backend/test/helper/h.go", "cli/c.go"):
            self.write(f)
        self.write("backend/internal/a_test.go")
        # Neither a narrower GO_COVERPKG nor cgo turned off for the project may
        # leave a package out: its mutants would read as reached by no test, or
        # the module could not be listed.
        self.run_atom("backend", GO_COVERPKG="ex.com/m/backend/internal/...", GO_TEST_TAGS="test,slow", CGO_ENABLED="0")
        [call] = self.calls()
        self.assertEqual(call["cwd"], str(self.repo))
        self.assertEqual(call["args"][-1], "./backend/")
        self.assertIn("--coverpkg=./backend/...", call["args"])
        self.assertEqual(call["cgo"], "1")
        self.assertIn("--tags=test,slow", call["args"])
        self.assertEqual(call["goflags"].split(), ["-mod=mod"])
        self.assertEqual(self.mutated(call, ["backend/internal/a.go", "backend/internal/a(1)+b.go", "backend/test/helper/h.go"]),
                         ["backend/internal/a.go", "backend/internal/a(1)+b.go"])

    def test_a_project_directory_with_characters_sed_reads(self):
        files = ["a&b|c/kept.go", "a&b|c/other.go"]
        for f in files:
            self.write(f)
        self.run_atom("a&b|c", usage_all="", usage_files="kept.go")
        self.assertEqual(self.mutated(self.calls()[0], files), files[:1])

    def test_named_files_in_any_spelling_leave_the_others_out(self):
        files = ["backend/internal/a.go", "backend/internal/b.go"]
        for f in files:
            self.write(f)
        for name in ("internal/a.go", "./internal//a.go", "../backend/internal/a.go", str(self.repo / files[0])):
            with self.subTest(name=name):
                self.run_atom("backend", usage_all="", usage_files=name, CDPATH=f".:{self.tmp}")
                self.assertEqual(self.mutated(self.calls()[0], files), files[:1])
        self.assertIn("outside the project directory",
                      self.run_atom("backend", expect=2, usage_all="", usage_files="../go.mod"))
        self.assertIn("no such file",
                      self.run_atom("backend", expect=2, usage_all="", usage_files="internal/a.go internal/typo.go"))
        self.assertEqual(self.calls(), [])

    def test_nested_modules_run_from_their_own_directory(self):
        for f in ("a.go", "tools/gen/g.go", "tools/gen/deep/er/d.go"):
            self.write(f)
        for m in ("tools/gen", "tools/gen/deep/er"):
            self.write(f"{m}/go.mod", "module ex.com/n\n\ngo 1.21\n")
        answers = {k: {"report": report()} for k in ("repo", "gen", "er")}
        self.run_atom(answers=answers, GOWORK="", CGO_ENABLED="0")
        self.assertEqual([Path(c["cwd"]).name for c in self.calls()], ["er", "gen", "repo"])
        self.assertEqual([c["gowork"] for c in self.calls()], ["off", "off", ""])
        self.assertEqual({(c["cgo"], a) for c in self.calls() for a in c["args"] if a.startswith("--coverpkg")},
                         {("0", "--coverpkg=./...")})
        self.assertEqual(self.mutated(self.calls()[1], ["g.go", "deep/er/d.go"]), ["g.go"])
        self.write("tools/gen/g.go", 'package x\n\nvar X = 1 + 2 //mutate:equivalent "+ -> -" not judged here\n')
        out = self.run_atom(answers=answers, GO_TEST_NESTED="off")
        self.assertEqual([Path(c["cwd"]).name for c in self.calls()], ["repo"])
        self.assertIn("== tools/gen/g.go SKIPPED: ", out)

    def test_settings_reach_gremlins(self):
        self.write("a.go")
        self.run_atom(QUALITY_MUTATE_MAX_WORKERS="2", QUALITY_MUTATE_MEMORY_MAX="512K")
        args = self.calls()[0]["args"]
        self.assertEqual(args[args.index("--workers") + 1], "2")
        self.assertEqual(args[args.index("--test-memory-limit") + 1], str(512 * 1024))
        self.run_atom(QUALITY_MUTATE_MEMORY_MAX="off")
        self.assertNotIn("--test-memory-limit", self.calls()[0]["args"])
        for bad in ({"QUALITY_MUTATE_MAX_WORKERS": "0"}, {"QUALITY_MUTATE_MEMORY_MAX": "lots"}, {"usage_shard": "2/2"}):
            with self.subTest(bad=bad):
                self.run_atom(expect=2, **bad)
                self.assertEqual(self.calls(), [])

    def test_report_lines(self):
        self.write("backend/internal/calc/calc.go", CALC)
        file = "backend/internal/calc/calc.go"
        out = self.run_atom("backend", expect=1, answers={"repo": {"report": report(
            mutant(**BOUNDARY, status="LIVED", file=file),
            mutant(**NEGATION, status="RUN TIMED OUT", file=file),
            mutant(**PLUS, status="LIVED", file=file),
            mutant(10, 8, 3, "ARITHMETIC_BASE", "SKIPPED", file=file, n=2))}})
        text = self.out.read_text()
        self.assertTrue(text.startswith("### Mutation testing\n== internal/calc/calc.go (exit 3)\n"), text)
        self.assertIn(f"WAIVED    {file}:4 > -> >=  # equal values", text)
        self.assertIn(f"SURVIVED  {file}:10 + -> -\n", text)
        self.assertRegex(text, r"\nTotal +1 +2 +0 +3 +33\.3%\n")
        self.assertIn("go:mutate: surviving mutants", out)

    def test_a_nomutant_directive_does_not_pass(self):
        self.write("internal/calc/calc.go", CALC)
        left_out = mutant(**PLUS, status="SKIPPED", reason="suppressed", reason_detail="because")
        self.run_atom(expect=1, answers={"repo": {"report": report(mutant(**BOUNDARY, status="LIVED"), left_out)}})
        self.assertIn("UNREADABLE internal/calc/calc.go:10 + -> -: left out by a //nomutant directive; "
                      "use mutate:equivalent instead", self.out.read_text())

    def test_only_waived_survivors_pass_and_a_dead_waiver_fails(self):
        self.write("internal/calc/calc.go", CALC)
        self.run_atom(answers={"repo": {"report": report(mutant(**BOUNDARY, status="LIVED"))}})
        for status in ("NOT COVERED", None):
            with self.subTest(status=status):
                found = [mutant(**BOUNDARY, status=status)] if status else []
                self.run_atom(expect=1, answers={"repo": {"report": report(*found)}})
                self.assertIn('STALE     internal/calc/calc.go:4 "> -> >="', self.out.read_text())

    def test_shard_leaves_waivers_of_other_shards_alone(self):
        self.write("internal/calc/calc.go", CALC)
        every = [mutant(**BOUNDARY, status="RUNNABLE"), mutant(**PLUS, status="RUNNABLE")]
        self.run_atom(usage_shard="1/4", answers={"repo": {
            "report": report(mutant(**PLUS, status="KILLED")), "all": report(*every)}})
        shard, listing = self.calls()
        self.assertEqual(shard["args"][shard["args"].index("--shard") + 1], "2/4")
        self.assertNotIn("--shard", listing["args"])
        self.assertIn("### Mutation testing (shard 1/4)", self.out.read_text())
        # No shard has the site the waiver names.
        self.run_atom(expect=1, usage_shard="1/4", answers={"repo": {
            "report": report(mutant(**PLUS, status="KILLED")), "all": report(every[1])}})
        self.assertIn("STALE ", self.out.read_text())

    def test_one_waiver_covers_one_of_two_sites_across_shards(self):
        self.write("a.go", 'package a\n\nvar x = a + b + c //mutate:equivalent "+ -> -" b is zero\n')
        first, second = (dict(line=3, column=c, width=1, kind="ARITHMETIC_BASE", file="a.go", n=n) for c, n in ((11, 1), (15, 2)))
        every = report(mutant(**first, status="RUNNABLE"), mutant(**second, status="RUNNABLE"))
        for own, expect in ((first, 0), (second, 1)):
            with self.subTest(own=own):
                self.run_atom(expect=expect, usage_shard="0/2",
                              answers={"repo": {"report": report(mutant(**own, status="LIVED")), "all": every}})
        # Named once per site, the second one passes whatever the other shard finds,
        # and so does the unsharded run with the first one killed.
        self.write("a.go", 'package a\n\nvar x = a + b + c //mutate:equivalent "+ -> -" "+ -> -" b is zero\n')
        self.run_atom(usage_shard="0/2", answers={"repo": {"report": report(mutant(**second, status="LIVED")), "all": every}})
        self.run_atom(answers={"repo": {"report": report(mutant(**first, status="KILLED"), mutant(**second, status="LIVED"))}})

    def test_uncovered_sites_leave_a_waiver_stale_in_every_shard(self):
        self.write("a.go", 'package a\n\nvar x = a + b + c //mutate:equivalent "+ -> -" b is zero\n')
        sites = [mutant(3, c, 1, "ARITHMETIC_BASE", "NOT COVERED", file="a.go", n=n) for c, n in ((11, 1), (15, 2))]
        for own in sites:
            with self.subTest(own=own["id"]):
                self.run_atom(expect=1, usage_shard="0/2",
                              answers={"repo": {"report": report(own), "all": report(*sites)}})
                self.assertIn("STALE ", self.out.read_text())
                self.assertRegex(self.out.read_text(), r"\nTotal +0 +0 +1 +1 +n/a\n")

    def test_failing_tests_are_a_baseline_failure_not_kills(self):
        self.write("internal/calc/calc.go", CALC)
        out = self.run_atom(expect=1, answers={"repo": {
            "exit": 1, "report": report(baseline="failed", reason="ex.com/m/internal/calc.TestMax")}})
        self.assertIn("== ex.com/m (exit 2)\n", self.out.read_text())
        self.assertNotIn("STALE", self.out.read_text())
        self.assertIn("ex.com/m/internal/calc.TestMax", out)

    def test_no_verdict_never_passes(self):
        self.write("internal/calc/calc.go", CALC)
        self.run_atom(expect=1, answers={"repo": {"exit": 1}})
        self.assertIn("UNREADABLE ex.com/m: gremlins exited 1", self.out.read_text())
        self.run_atom(expect=1, answers={"repo": {"report": report(
            mutant(**BOUNDARY, status="ERRORED", reason="not_reached", reason_detail="TestMax failed"),
            mutant(**PLUS, status="KILLED"))}})
        text = self.out.read_text()
        self.assertIn("UNREADABLE internal/calc/calc.go:4 > -> >=: ERRORED not_reached TestMax failed\n", text)
        self.assertNotIn("STALE", text)
        self.assertRegex(text, r"\nTotal +1 +0 +0 +1 +100\.0%\n")

    def test_memory_limit_is_a_kill_only_where_the_tests_fit_without_the_mutant(self):
        self.write("internal/calc/calc.go", CALC.split("//mutate")[0] + "\n\t\treturn a\n\t}\n\treturn b\n}\n\nfunc Add(a, b int) int { return a + b }\n")
        over = mutant(**PLUS, status="ERRORED", reason="memory_limit", reason_detail="it used 3140 MiB of 3072 MiB")
        answer = {"report": report(over, mutant(**NEGATION, status="KILLED"))}
        built = "schemata: id 1 = x:4:7 CONDITIONALS_NEGATION\n"
        self.run_atom(answers={"repo": answer | {"log": built + "schemata: id 2 = x:10:35 ARITHMETIC_BASE\n"}})
        self.assertRegex(self.out.read_text(), r"\nTotal +2 +0 +0 +2 +100\.0%\n")
        self.run_atom(expect=1, answers={"repo": answer | {
            "log": built + "schemata: ARITHMETIC_BASE at x:10:35 goes through the per-mutant path: no null run\n"}})
        self.assertIn("UNREADABLE internal/calc/calc.go:10 + -> -: ERRORED memory_limit", self.out.read_text())


class OperatorTest(unittest.TestCase):
    def test_mutants_are_named_by_their_operators(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("gremlins_sites", ROOT / ".mise/tasks/lib/gremlins-sites.py")
        sites = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sites)
        # A column counts bytes, so the operator after a wide character is found.
        line = 'x := "中" + y'.encode()
        self.assertEqual(sites.describe(mutant(1, 12, 1, "ARITHMETIC_BASE", "LIVED"), [line]), "+ -> -")
        self.assertEqual(sites.describe(mutant(1, 3, 2, "REMOVE_SELF_ASSIGNMENTS", "LIVED"), [b"x += y"]), "+= -> =")
        self.assertEqual(sites.describe(mutant(1, 3, 2, "SOMETHING_NEW", "LIVED"), [b"x += y"]), "+= -> SOMETHING_NEW")


if __name__ == "__main__":
    unittest.main()
