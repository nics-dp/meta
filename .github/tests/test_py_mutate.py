"""Check what py:mutate asks mutmut to test and how it reads the answer.

Run with: python3 .github/tests/test_py_mutate.py
No mutant runs. A stub test runner takes mutmut's place: it records the
settings the atom wrote for it and leaves the files mutmut 3.10 leaves in its
mutants directory, with the exit codes a case gives. A stub uvx runs the waiver
pass with this interpreter.
"""

import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / ".mise/tasks/py/mutate"
SETTINGS = ROOT / ".mise/tasks/lib/mutmut-settings.py"
ABSENT = ROOT / ".mise/tasks/lib/mutmut-absent"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"

# The atom's three uses of PY_RUNNER: python, coverage, and
# --with mutmut==<version> sh -c <script> sh <project> [<mutmut argument>...]
RUNNER = """#!/usr/bin/env bash
case "$1" in
  python) shift; [ "$1" = -c ] || exec "$STUB_PYTHON" "$@" ;;
  coverage) [ "$2" != lcov ] || printf '%s' "$STUB_LCOV" > "${!#}" ;;
  --with) echo "$2" > "$STUB_CALLS"; shift 6; exec "$STUB_PYTHON" "$STUB_MUTMUT" "$@" ;;
esac
"""
MUTMUT = """import json, os, sys, tomllib
from pathlib import Path
project = Path(sys.argv[1])
settings = tomllib.loads((project / "pyproject.toml").read_text())["tool"]["mutmut"]
files = sorted(str(p.relative_to(project)) for p in project.rglob("*") if p.is_file())
with open(os.environ["STUB_CALLS"], "a") as f:
    f.write(json.dumps({"settings": settings, "args": sys.argv[2:], "files": files, "omp": os.environ.get("OMP_NUM_THREADS"), "path": os.environ["PYTHONPATH"]}))
answer = json.loads(os.environ["STUB_ANSWER"])
print("spinner\\r\\n" + answer.get("says", ""))
asked = [a for a in sys.argv[2:] if not a.startswith("--") and not a.isdigit()]
found = 0
for name, left in answer.get("mutants", {}).items():
    at = project / settings["mutants_dir"] / name
    at.parent.mkdir(parents=True, exist_ok=True)
    at.write_text(left["code"])
    Path(f"{at}.spans").write_text(json.dumps({"version": 1, "spans": left["spans"]}))
    codes = left["meta"]["exit_code_by_key"]
    tested = {k: v if not asked or k in asked else None for k, v in codes.items()}
    found += len([k for k in codes if k in asked])
    Path(f"{at}.meta").write_text(json.dumps(left["meta"] | {"exit_code_by_key": tested}))
if asked and not found and not answer.get("exit"):
    sys.exit("AssertionError: Filtered for specific mutants, but nothing matches")
sys.exit(answer.get("exit", 0))
"""
UVX = """#!/usr/bin/env bash
while [ "$#" -gt 0 ] && [ "$1" != python ]; do shift; done
shift
exec "$STUB_PYTHON" "$STUB_WAIVE" "$@"
"""
# mutate-waive.py reads comments from a tree-sitter grammar, which needs a
# download; here the comments are Python's own tokens.
WAIVE = """import io, runpy, sys, tokenize, types
def parser(_):
    def parse(source):
        tokens = tokenize.tokenize(io.BytesIO(source).readline)
        node = lambda kind, line, text, children: types.SimpleNamespace(
            type=kind, start_point=(line, 0), text=text, children=children)
        found = [node("comment", t.start[0] - 1, t.string.encode(), []) for t in tokens if t.type == tokenize.COMMENT]
        return types.SimpleNamespace(root_node=node("module", 0, b"", found))
    return types.SimpleNamespace(parse=parse)
sys.modules["tree_sitter_language_pack"] = types.SimpleNamespace(get_parser=parser)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def mutmut_files(source, module, functions):
    """What mutmut leaves for <source>: functions is [(name, text, [(changed
    text, replacement, exit code), ...]), ...], with a method named Class.name."""
    code, spans, codes, places = "", {}, {}, {}

    def add(name, text):
        nonlocal code
        first = code.count("\n") + 1
        code += text
        spans[name] = [first, first + text.count("\n") - 1]

    for name, text, mutants in functions:
        owner, _, short = name.rpartition(".")
        mangled = f"xǁ{owner}ǁ{short}" if owner else f"x_{short}"
        add(f"{mangled}__mutmut_orig", text.replace(short, f"{mangled}__mutmut_orig", 1))
        for i, (old, new, status) in enumerate(mutants, 1):
            mutant = f"{mangled}__mutmut_{i}"
            assert text.count(old) == 1, old
            add(mutant, text.replace(old, new).replace(short, mutant, 1))
            start = source.index(text) + text.index(old)
            codes[f"{module}.{mutant}"] = status
            places[f"{module}.{mutant}"] = [
                part for at in (start, start + len(old)) for part in (source.count("\n", 0, at) + 1, at - source.rfind("\n", 0, at) - 1)
            ]
    return {"code": code, "spans": spans, "meta": {"exit_code_by_key": codes, "source_span_by_key": places}}


class PyMutateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in [("runner", RUNNER), ("uvx", UVX)]:
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        (self.tmp / "mutmut.py").write_text(MUTMUT)
        (self.tmp / "waive.py").write_text(WAIVE)
        self.repo = self.tmp / "repo"
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "pyproject.toml").write_text('[project]\nname = "x"\n')
        (self.repo / ".gitignore").write_text("target\nignored.txt\n")
        (self.repo / "ignored.txt").write_text("x")
        (self.repo / "tests/test_calc.py").write_text("")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def mutate(self, source, functions=(), expect=1, lcov="", file="pkg/calc.py", env=None, **answer):
        path = self.repo / file
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(source if isinstance(source, bytes) else source.encode())
        if functions:
            answer["mutants"] = {file: mutmut_files(source, "pkg.calc", functions)}
        report = self.tmp / "report.txt"
        report.unlink(missing_ok=True)
        result = subprocess.run(
            [BASH, str(ATOM)],
            cwd=self.repo,
            env={k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "PY_", "usage_", "QUALITY_", "OMP_"))}
            | {
                "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                "PY_RUNNER": str(self.bin / "runner"),
                "STUB_PYTHON": sys.executable,
                "STUB_MUTMUT": str(self.tmp / "mutmut.py"),
                "STUB_WAIVE": str(self.tmp / "waive.py"),
                "STUB_CALLS": str(self.tmp / "calls"),
                "STUB_LCOV": lcov,
                "STUB_ANSWER": json.dumps(answer),
                "QUALITY_REPORT": str(report),
                "usage_files": file,
            }
            | (env or {}),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        self.out = result.stdout + result.stderr
        return report.read_text().splitlines() if report.exists() else []

    ADD = "def add(a, b):\n    c = a + b\n    if c > 9:\n        c = 9\n    return c\n"

    def test_each_exit_code_becomes_a_truthful_status(self):
        lcov = "SF:pkg/calc.py\nDA:1,1\nDA:2,4\nDA:3,4\nDA:4,0\nDA:5,0\nend_of_record\n"
        report = self.mutate(
            self.ADD,
            [("add", self.ADD, [
                ("a + b", "a - b", 1),
                ("a + b", "None", -24),
                ("> 9", ">= 9", 0),
                ("c = 9", "c = 10", 0),
                ("return c", "return None", 33),
            ])],
            lcov=lcov,
        )
        self.assertEqual(report[0], "### Mutation testing")
        self.assertEqual(report[1], "== pkg/calc.py (exit 3)")
        self.assertEqual([r for r in report if r.startswith("SURVIVED")], ["SURVIVED  pkg/calc.py:3 > -> >="])
        # The two on lines 4 and 5 are not the tests' failure to notice.
        self.assertRegex(report[-1], r"^Total +2 +1 +2 +5 +66\.7%$")
        self.assertIn("2 killed (1 by timeout)", self.out)

    def test_a_crash_or_a_mutant_never_run_is_not_a_kill(self):
        report = self.mutate(
            self.ADD,
            [("add", self.ADD, [("a + b", "a - b", 1), ("> 9", ">= 9", -11), ("c = 9", "c = 10", -11), ("return c", "return None", None)])],
            exit=1,
        )
        self.assertIn("UNREADABLE pkg/calc.py: 2 mutant(s) without a verdict, the test run died of signal 11 (line 3, 4)", report)
        self.assertIn("UNREADABLE pkg/calc.py: 1 mutant(s) without a verdict, not run, mutmut exited 1 (line 5)", report)
        self.assertTrue(any(r.startswith("Total ") and r.split()[1:5] == ["1", "0", "0", "1"] for r in report), report)

    def test_a_file_mutmut_did_not_mutate_is_reported(self):
        report = self.mutate(self.ADD, says="Traceback", exit=1)
        self.assertIn("UNREADABLE pkg/calc.py: mutmut made no mutants, it exited 1", report)

    def test_a_file_mutmut_could_not_parse_is_reported(self):
        # mutmut copies it as it is and says nothing.
        files = {"code": self.ADD, "spans": {}, "meta": {"exit_code_by_key": {}, "source_span_by_key": {}}}
        report = self.mutate(self.ADD, mutants={"pkg/calc.py": files})
        self.assertIn("UNREADABLE pkg/calc.py: mutmut could not parse it", report)

    def test_a_file_that_is_not_python_is_reported(self):
        for shard in ("", "0/2"):
            with self.subTest(shard=shard):
                report = self.mutate("def broken(:\n", says="Traceback", exit=1, env={"usage_shard": shard})
                self.assertTrue(any(r.startswith("UNREADABLE pkg/calc.py: not valid Python: ") for r in report), report)

    def test_a_file_that_starts_with_a_byte_order_mark(self):
        report = self.mutate("\ufeff" + self.ADD, [("add", self.ADD, [("a + b", "a - b", 0)])])
        self.assertIn("SURVIVED  pkg/calc.py:2 + -> -", report)

    def test_a_file_mutmut_cannot_read_leaves_the_others_judged(self):
        (self.repo / "pkg").mkdir()
        (self.repo / "pkg/old.py").write_bytes(b"# coding: latin-1\nNAME = '\xe9'\n\n\ndef old():\n    return 1\n")
        for shard in ("", "0/1"):
            with self.subTest(shard=shard):
                report = self.mutate(self.ADD, [("add", self.ADD, [("a + b", "a - b", 1)])],
                                     env={"usage_files": "pkg/calc.py pkg/old.py", "usage_shard": shard})
                self.assertIn("UNREADABLE pkg/old.py: not UTF-8, the only encoding mutmut reads", report)
                self.assertIn("== pkg/calc.py (exit 0)", report)
                self.assertIn('"only_mutate": ["pkg/calc.py"]', (self.tmp / "calls").read_text())

    def test_a_pragma_does_not_pass(self):
        source = (
            'TEXT = "# pragma: no mutate"\n\n\ndef add(a, b):  # pragma: no mutate block\n    return a + b\n\n\n'
            "def cut(a, b):\n    # pragma: no mutate start\n    c = a - b\n    # pragma: no mutate end\n    return c\n"
        )
        _, cut = source.split("\n\n\n", 1)[1].split("\n\n\n")
        want = (
            "UNREADABLE pkg/calc.py: mutants left out by a pragma: no mutate comment; "
            "use mutate:equivalent instead (line 4, 9, 11)"
        )
        functions = [("cut", cut, [("return c", "return None", 1)])]
        self.assertIn(want, self.mutate(source, functions))
        for _, report in self.shards(2, source, functions, expect=[1, 1]):
            self.assertIn(want, report)
        # mutmut gives up on a start without its end, and on all files with it.
        report = self.mutate(source.replace("# pragma: no mutate end", "#"), says="PragmaParseError", exit=1)
        self.assertIn("UNREADABLE pkg/calc.py: mutmut made no mutants, it exited 1", report)
        self.assertIn(want.replace(", 11)", ")"), report)
        for text in ('"# pragma: no mutate"', "1  # pragma: no cover", "1  # no mutate"):
            with self.subTest(text=text):
                kept = f"def one():\n    return {text}\n"
                self.mutate(kept, [("one", kept, [("return", "yield", 1)])], expect=0)

    def test_a_mutant_with_the_text_of_the_original(self):
        # What mutmut makes of 1e+20 + 1.
        source = "def big(x):\n    return x + 1e+20\n"
        report = self.mutate(source, [("big", source, [("1e+20", "1e+20", 0)])])
        self.assertIn("SURVIVED  pkg/calc.py:2 1e+20 -> 1e+20", report)

    def test_an_except_or_case_no_test_reaches_is_uncovered(self):
        source = (
            "def pick(x):\n    try:\n        x()\n    except (ValueError, KeyError):\n        return 1\n"
            "    match x:\n        case 2:\n            return 3\n        case 4 if x > 5:\n            return 6\n"
        )
        hits = {1: 1, 2: 1, 3: 1, 4: 0, 5: 0, 6: 1, 7: 1, 8: 0, 9: 0, 10: 0}
        lcov = "SF:pkg/calc.py\n" + "".join(f"DA:{line},{n}\n" for line, n in hits.items()) + "end_of_record\n"
        mutants = [("KeyError", "None", 0), ("case 2", "case 3", 0), ("case 4", "case 5", 0), ("> 5", ">= 5", 0)]
        report = self.mutate(source, [("pick", source, mutants)], lcov=lcov)
        self.assertEqual([r for r in report if r.startswith("SURVIVED")], ["SURVIVED  pkg/calc.py:7 2 -> 3"])
        self.assertRegex(report[-1], r"^Total +0 +1 +3 +4 +0\.0%$")

    def test_a_file_has_one_name_and_is_in_the_project(self):
        spellings = f"pkg/calc.py ./pkg/calc.py {self.repo}/pkg/calc.py"
        functions = [("add", self.ADD, [("a + b", "a - b", 1)])]
        report = self.mutate(self.ADD, functions, expect=0, env={"usage_files": spellings})
        self.assertEqual(report[1:], ["== pkg/calc.py (exit 0)", report[-1]])
        for env in ({"usage_files": "../calc.py"}, {"usage_files": "/calc.py"}, {"PY_TEST_PATHS": f"{self.repo}/tests"}):
            with self.subTest(env=env):
                self.mutate(self.ADD, functions, expect=2, env=env)
                self.assertRegex(self.out, "is not a (file of this|path inside the) project")

    def test_a_file_without_a_function_is_not_handed_to_mutmut(self):
        for source, expect, word in [("LIMIT = 9\n", 0, "Total "), ('LIMIT = 9  #mutate:equivalent "9 -> 10" x\n', 1, "STALE ")]:
            with self.subTest(source=source):
                report = self.mutate(source, expect=expect)
                self.assertTrue(any(r.startswith(word) for r in report), report)
                self.assertFalse((self.tmp / "calls").exists())

    def test_a_failing_baseline_judges_nothing(self):
        for says in ("Failed to run clean test", "failed to collect stats. runner returned 1"):
            with self.subTest(says=says):
                report = self.mutate(self.ADD, [("add", self.ADD, [("a + b", "a - b", None)])], says=says, exit=1)
                self.assertEqual(report, ["### Mutation testing", "== tests (exit 2)"])
                self.assertIn("baseline tests failed", self.out)

    def test_functions_no_test_calls_are_uncovered(self):
        report = self.mutate(
            self.ADD,
            [("add", self.ADD, [("a + b", "a - b", None)])],
            expect=0,
            says="Stopping early, because we could not find any test case for any mutant.",
            exit=1,
        )
        self.assertRegex(report[-1], r"^Total +0 +0 +1 +1 +n/a$")

    def test_a_call_mutmut_did_not_see_is_not_uncovered(self):
        source = "def add(a, b=1):\n    return a + b\n"
        mutants = [("b=1", "b=2", 33), ("a + b", "a - b", 33)]
        # The def line runs at import, so it says nothing about a call.
        lcov = "SF:pkg/calc.py\nDA:1,1\nDA:2,%d\nend_of_record\n"
        report = self.mutate(source, [("add", source, mutants)], expect=0, lcov=lcov % 0)
        self.assertRegex(report[-1], r"^Total +0 +0 +2 +2 +n/a$")
        one_line = "def add(a): return a + 1\n"
        one = [("add", one_line, [("a + 1", "a - 1", 33)])]
        report = self.mutate(one_line, one, expect=0, lcov="SF:pkg/calc.py\nDA:1,1\nend_of_record\n")
        self.assertRegex(report[-1], r"^Total +0 +0 +1 +1 +n/a$")
        report = self.mutate(source, [("add", source, mutants)], lcov=lcov % 1)
        self.assertIn(
            "UNREADABLE pkg/calc.py: 2 mutant(s) without a verdict, tests run the line, "
            "but mutmut saw none of them call the function (line 1, 2)",
            report,
        )

    def test_mutant_is_named_by_its_smallest_change_on_its_own_line(self):
        method = (
            "    def label(self, x):\n"
            '        return join("a b",\n'
            "                    x.name,\n"
            "                    x is self)\n"
        )
        # U+2028 ends a line for str.splitlines, not for Python or mutmut.
        source = f"SEPARATOR = '\u2028'\nclass Box:\n{method}\n\nclass Bag:\n{method}"
        mutants = [
            ('"a b"', '"XXa bXX"', "4 a b -> XXa bXX"),
            ('"a b"', "None", "4 'a b' -> None"),
            ("x.name,\n                    ", "", "5 delete x.name,"),
            ("is", "is not", "6 is -> is not"),
        ]
        report = self.mutate(source, [("Box.label", method, [(old, new, 0) for old, new, _ in mutants])])
        self.assertEqual(
            [r.removeprefix("SURVIVED  pkg/calc.py:") for r in report if r.startswith("SURVIVED")],
            [want for _, _, want in mutants],
        )
        # The same text in a second class is found at the second place.
        files = mutmut_files(source, "pkg.calc", [("Bag.label", method, [("is", "is not", 0)])])
        files["meta"]["source_span_by_key"]["pkg.calc.xǁBagǁlabel__mutmut_1"] = [13, 22, 13, 24]
        report = self.mutate(source, mutants={"pkg/calc.py": files})
        self.assertIn("SURVIVED  pkg/calc.py:13 is -> is not", report)

    def test_a_name_that_is_cut_tells_the_code_from_other_code(self):
        def names(text):
            source = f"def f():\n    return {text}\n"
            report = self.mutate(source, [("f", source, [(text, "None", 0)])])
            return [r.removeprefix("SURVIVED  pkg/calc.py:") for r in report if r.startswith("SURVIVED")]

        [one], [other] = names("x" * 90 + "1"), names("x" * 90 + "2")
        self.assertNotEqual(one, other)
        self.assertRegex(other, rf"^2 {'x' * 77}\.\.\. -> None #[0-9a-f]{{6}}$")
        self.assertEqual(names("x" * 80), [f"2 {'x' * 80} -> None"])

    def test_a_waiver_names_the_mutant_as_the_report_does(self):
        body = 'def f(x):\n    return x or ""  #mutate:equivalent "%s" the caller drops it\n'
        for named, expect, word in [("\'\' -> \'XXXX\'", 0, "WAIVED "), ("or -> and", 1, "STALE ")]:
            with self.subTest(named=named):
                source = body % named
                report = self.mutate(source, [("f", source, [('x or ""', 'x or "XXXX"', 0)])], expect=expect)
                self.assertTrue(any(r.startswith(word) for r in report), report)

    def test_a_waiver_inside_the_changed_code_does_not_rename_the_mutant(self):
        both = "def f(a, b):\n    return (a > 1 and@\n            b > 1)\n"
        make = "def f(a):\n    return dict(\n        kind='x',@\n        value=a,\n    )\n"
        for source, old, new, name in [
            (both, "and@\n            ", "or ", "and -> or"),
            (both.replace("@", "  # noqa@"), "and  # noqa@\n            ", "or ", "and # noqa -> or"),
            (make, "kind='x',@\n        ", "", "delete kind='x',"),
            # In a string it is no comment, and the string is what changes.
            (make.replace("x", "# mutate:equivalent"), "kind='# mutate:equivalent',@\n        ", "", "delete kind='# mutate:equivalent',"),
        ]:
            for waiver, word in [("", "SURVIVED "), (f'  # mutate:equivalent "{name}" why', "WAIVED   ")]:
                with self.subTest(name=name, waiver=waiver):
                    text, change = source.replace("@", waiver), (old.replace("@", waiver), new, 0)
                    line = text.count("\n", 0, text.index(change[0])) + 1
                    report = self.mutate(text, [("f", text, [change])], expect=not waiver)
                    self.assertEqual(report[2], f"{word} pkg/calc.py:{line} {name}" + ("  # why" if waiver else ""))
                    self.assertEqual([r for r in report if r.startswith("STALE")], [])

    def shards(self, n, source, functions, expect):
        """Per shard: the names it handed to mutmut and its report."""
        out = []
        for k in range(n):
            report = self.mutate(source, functions, expect=expect[k], env={"usage_shard": f"{k}/{n}"})
            out.append((json.loads((self.tmp / "calls").read_text().split("\n", 1)[1])["args"], report))
        return out

    TWO = "def add(a, b):\n    return a + b + 1\n\n\ndef cut(a, b):\n    return a - b - 2\n"

    def test_shards_split_the_mutants_of_one_file(self):
        add, cut = self.TWO.split("\n\n\n")
        functions = [
            ("add", add + "\n", [("a + b", "a * b", 1), ("b + 1", "b - 1", 0), ("+ 1", "+ 2", 1), ("return", "yield", 0)]),
            ("cut", cut, [("a - b", "a * b", 33), ("b - 2", "b + 2", 33), ("- 2", "- 3", 33)]),
        ]
        numbers = lambda report: [[int(x) for x in r.split()[1:5]] for r in report if r.startswith("Total ")]
        survivors = lambda report: [r for r in report if r.startswith("SURVIVED")]
        whole = self.mutate(self.TWO, functions)
        shards = self.shards(3, self.TWO, functions, expect=[1, 1, 0])
        names = [set(args) for args, _ in shards]
        self.assertEqual([len(n) for n in names], [3, 2, 2])
        self.assertEqual(sorted(name for n in names for name in n), sorted(set().union(*names)))
        self.assertEqual(len(set().union(*names)), 7)
        # The mutants no test calls are the last three, one in each shard.
        self.assertEqual([sum(n[2] for n in numbers(report)) for _, report in shards], [1, 1, 1])
        self.assertEqual([sum(column) for column in zip(*(numbers(r)[0] for _, r in shards))], numbers(whole)[0])
        self.assertEqual(sorted(s for _, r in shards for s in survivors(r)), sorted(survivors(whole)))

    def test_a_waiver_holds_in_every_shard(self):
        for waiver, codes, expect in [
            # Named once for two sites: it waives the one that survived, so one
            # shard has to have both.
            ('"+ -> -"', (1, 0, 1), [0, 0]),
            ('"+ -> -"', (0, 0, 1), [1, 0]),
            ('"1 -> 2"', (1, 1, 0), [0, 0]),
            # Its mutant has no test; only the shard that has it can tell.
            ('"1 -> 2"', (1, 1, 33), [0, 1]),
            ('"+ -> *"', (1, 1, 1), [1, 1]),
        ]:
            with self.subTest(waiver=waiver, codes=codes):
                source = f"def add(a, b):\n    return a + b + 1  #mutate:equivalent {waiver} the caller drops it\n"
                plus, second, one = codes
                functions = [("add", source, [("a + b", "a - b", plus), ("b + 1", "b - 1", second), ("+ 1", "+ 2", one)])]
                shards = self.shards(2, source, functions, expect=expect)
                self.assertEqual([len(args) for args, _ in shards], [2, 1])

    def test_a_shard_without_a_mutant_tests_none(self):
        functions = [("add", self.ADD, [("a + b", "a - b", 1)])]
        _, (args, report) = self.shards(2, self.ADD, functions, expect=[0, 0])
        self.assertEqual(args, ["no such mutant"])
        self.assertIn("shard 1/2 keeps 0 of 1 mutant(s)", self.out)
        self.assertEqual(report, ["### Mutation testing (shard 1/2)"])
        # It must not pass when mutmut never got as far as testing any.
        report = self.mutate(self.ADD, functions, says="Traceback", exit=9, env={"usage_shard": "1/2"})
        self.assertIn("UNREADABLE mutmut exited 9 before it tested a mutant", report)

    def test_a_failing_baseline_fails_every_shard(self):
        functions = [("add", self.ADD, [("a + b", "a - b", 1)])]
        for shard in ("0/2", "1/2"):
            with self.subTest(shard=shard):
                report = self.mutate(
                    self.ADD, functions, says="failed to collect stats. runner returned 1", exit=1, env={"usage_shard": shard}
                )
                self.assertEqual(report[1:], ["== tests (exit 2)"])

    def test_mutmut_gets_a_copy_of_the_project_and_its_settings(self):
        before = (
            '[tool.mutmut]\nsource_paths = [\n  "src",\n]\ndisable_mutation_types = ["string"]\n\n[project]\nname = "x"\n'
        )
        (self.repo / "pyproject.toml").write_text(before)
        plugins = self.tmp / "plugins"
        plugins.mkdir()
        (plugins / "pytest_benchmark.py").write_text("")
        self.mutate(
            self.ADD,
            [("add", self.ADD, [("a + b", "a - b", 1)])],
            expect=0,
            env={"QUALITY_MUTATE_MAX_WORKERS": "3", "usage_files": "./pkg/calc.py", "PYTHONPATH": str(plugins)},
        )
        version, call = (self.tmp / "calls").read_text().split("\n", 1)
        self.assertRegex(version, r"^mutmut==\d+\.\d+\.\d+$")
        call = json.loads(call)
        self.assertEqual(call["settings"]["only_mutate"], ["pkg/calc.py"])
        self.assertEqual(call["settings"]["disable_mutation_types"], ["string"])
        self.assertEqual(call["settings"]["source_paths"], ["."])
        self.assertEqual(call["settings"]["pytest_add_cli_args"], ["--benchmark-disable"])
        self.assertEqual(call["settings"]["pytest_add_cli_args_test_selection"], ["tests"])
        self.assertEqual(call["args"], ["--max-children", "3"])
        # mutmut refuses a mutants_dir that is the current directory, also in a
        # process a test starts inside the mutants directory.
        mutants = Path("/work/project", call["settings"]["mutants_dir"])
        inside = Path(os.path.normpath(mutants))
        self.assertFalse(inside.is_relative_to(os.path.normpath(inside / call["settings"]["mutants_dir"])))
        self.assertEqual(call["files"], [".gitignore", "pkg/calc.py", "pyproject.toml", "tests/test_calc.py"])
        self.assertEqual((self.repo / "pyproject.toml").read_text(), before)
        self.assertFalse((self.repo / "mutants").exists())
        self.mutated_code_runs_without_mutmut(call["path"])
        self.mutate(self.ADD, expect=2, env={"QUALITY_MUTATE_MAX_WORKERS": "0"})

    def test_a_linked_pyproject_is_not_written_to(self):
        before = '[project]\nname = "linked"\n'
        shared = self.tmp / "shared.toml"
        shared.write_text(before)
        for target in (shared, Path("../shared.toml")):
            with self.subTest(target=target):
                (self.repo / "pyproject.toml").unlink()
                (self.repo / "pyproject.toml").symlink_to(target)
                self.mutate(self.ADD, [("add", self.ADD, [("a + b", "a - b", 1)])], expect=0)
                self.assertEqual(shared.read_text(), before)

    def test_mutated_code_without_mutmut_keeps_its_kind(self):
        """In a module with a mutant under test every function is wrapped."""
        code = """
import asyncio, inspect
from mutmut.mutation.trampoline import wrap_in_trampoline, get_class_attribute

class Strict(type):
    def __getattribute__(cls, name):
        if "__mutmut_" in name:
            raise AttributeError(name)
        return super().__getattribute__(name)

mutants = {}

class Box(metaclass=Strict):
    @classmethod
    @wrap_in_trampoline(mutants, is_classmethod=True)
    def two(cls): return 2
    @classmethod
    def two__mutmut_1(cls): return 3

mutants["two__mutmut_1"] = get_class_attribute(Box, "two__mutmut_1")

@wrap_in_trampoline({})
def plain(): return 1

@wrap_in_trampoline({})
def generator():
    got = yield 1
    return got

@wrap_in_trampoline({})
async def coroutine(): return 5

closed = []

@wrap_in_trampoline({})
async def stream():
    try:
        got = yield 1
        try:
            yield got
        except KeyError:
            yield "caught"
    finally:
        closed.append(True)

def delegate(): print((yield from generator()))

async def use():
    s = stream()
    seen = [await s.asend(None), await s.asend(7), await s.athrow(KeyError())]
    await s.aclose()
    return [await coroutine(), *seen, closed[:], [x async for x in stream()]]

print(Box.two(), plain())
print([[kind(f) for kind in (inspect.isgeneratorfunction, inspect.iscoroutinefunction, inspect.isasyncgenfunction)].index(True)
       for f in (generator, coroutine, stream)])
d = delegate()
next(d)
try: d.send(6)
except StopIteration: pass
print(asyncio.run(use()))
"""
        run = subprocess.run(
            [sys.executable, "-B", "-c", code],
            env={**os.environ, "PYTHONPATH": str(ABSENT), "MUTANT_UNDER_TEST": "__main__.two__mutmut_1"},
            capture_output=True,
            text=True,
        )
        self.assertEqual(run.stderr, "")
        self.assertEqual(run.stdout.splitlines(), ["3 1", "[0, 1, 2]", "6", "[5, 1, 7, 'caught', [True], [1, None]]"])

    def test_settings_of_the_project_in_any_spelling(self):
        rest = '[project]\nname = "x \\u007f \\"é\\""\nn = [1.5, -2, inf, true, 1979-05-27T07:32:00Z]\n[[tool.a.b]]\n"c d" = {e = "\\t"}\n'
        table = 'do_not_mutate = ["pkg/*"]\ntype_check_command = ["ty"]\ndisable_mutation_types = ["string"]\n'
        inline = "{" + ", ".join(table.splitlines()) + "}"
        dotted = "".join(f"mutmut.{row}\n" for row in table.splitlines())
        for own in (
            f"[tool.mutmut]\n{table}{rest}",
            f'  [ tool . "mutmut" ]\n{table}{rest}',
            f"[tool]\nmutmut = {inline}\n{rest}",
            f"[tool]\n{dotted}{rest}",
            rest,
        ):
            with self.subTest(own=own):
                path = self.tmp / "pyproject.toml"
                path.write_text(own, encoding="utf-8")
                run = subprocess.run(
                    [sys.executable, str(SETTINGS), str(path), "tests", "a.py"], capture_output=True, text=True, check=True
                )
                before, after = tomllib.loads(own), tomllib.loads(path.read_text(encoding="utf-8"))
                had, got = before["tool"].pop("mutmut", {}), after["tool"].pop("mutmut")
                self.assertEqual(after, before)
                self.assertEqual(got["only_mutate"], ["a.py"])
                self.assertEqual(got.get("disable_mutation_types"), had.get("disable_mutation_types"))
                # Either would leave mutants the atom cannot tell from a crash.
                self.assertNotIn("do_not_mutate", got)
                self.assertNotIn("type_check_command", got)
                self.assertEqual("setting do_not_mutate" in run.stderr, bool(had))

    def mutated_code_runs_without_mutmut(self, path):
        """What a test that runs the project in its own environment needs."""
        code = (
            "from mutmut.mutation.trampoline import wrap_in_trampoline as _mutmut_mutated, MutantDict\n"
            "from mutmut.mutation.trampoline import get_class_attribute as _mutmut_get_class_attribute\n"
            "mutants: MutantDict = {}\n"
            "class Box:\n"
            "    @classmethod\n"
            "    @_mutmut_mutated(mutants, is_classmethod=True)\n"
            "    def two(cls): return 2\n"
            "    @classmethod\n"
            "    def two_1(cls): return 3\n"
            "    @_mutmut_mutated(mutants)\n"
            "    def one(self): return 1\n"
            "    def one_1(self): return 4\n"
            "for name in ('two_1', 'one_1'):\n"
            "    mutants[name] = _mutmut_get_class_attribute(Box, name)\n"
            "print(Box.two(), Box().one())\n"
        )
        installed = self.tmp / "site/mutmut/mutation"
        installed.mkdir(parents=True)
        for made in ("site/mutmut/__init__.py", "site/mutmut/mutation/__init__.py"):
            (self.tmp / made).write_text("")
        (installed / "trampoline.py").write_text("raise SystemExit('the installed mutmut')\n")
        for search, mutant, want in [
            (path, "", "2 1"),
            (path, "other.one_1", "2 1"),
            (f"{path}{os.pathsep}{self.tmp / 'site'}", "", "the installed mutmut"),
        ]:
            run = subprocess.run(
                [sys.executable, "-B", "-c", code],
                env={**os.environ, "PYTHONPATH": search, "MUTANT_UNDER_TEST": mutant},
                capture_output=True,
                text=True,
            )
            self.assertEqual((run.stdout + run.stderr).strip(), want)
        # A mutant the test run is for is run here as well.
        for method, mutant, value in [("two", "two_1", 3), ("one", "one_1", 4)]:
            only = code.replace("print(Box.two(), Box().one())", f"print(Box().{method}())")
            only = only.replace("('two_1', 'one_1')", f"('{mutant}',)")
            run = subprocess.run(
                [sys.executable, "-B", "-c", only],
                env={**os.environ, "PYTHONPATH": path, "MUTANT_UNDER_TEST": f"__main__.{mutant}"},
                capture_output=True,
                text=True,
            )
            self.assertEqual((run.stdout + run.stderr).strip(), str(value))


if __name__ == "__main__":
    unittest.main()
