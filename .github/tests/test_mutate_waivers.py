"""Check how the mutation atoms apply in-source `mutate:equivalent` waivers.

Run with: python3 .github/tests/test_mutate_waivers.py
A stub uvx stands in for mutator: it prints a canned site log and exits with a
chosen status, so the cases need no toolchain and no network. Each case
sources lib/quality-tools, runs quality_mutate_file on one source file and
ends with quality_mutate_exit, as the go:, py: and node: mutate atoms do.

A SURVIVED site is waived only by a marker on its own line, in a comment, that
names its exact mutation and gives a reason; any other survivor still fails
the atom. The comment opener is the file's language's: # in a .py file, // in
any other. The same text inside a string literal is not a marker, while a
comment that follows a closed string, a floor division or an earlier comment
still is. A CRLF line ending is not part of the reason. A waiver whose mutation no site on the line has, or whose site is
uncovered, is stale and fails the atom; one whose site was killed is a notice
and does not. A marker with no mutation or no reason is malformed: it waives
nothing and fails the atom. A run mutator did not judge (a failing baseline)
reads no waiver, and a survivor mutator reports in a form the gate cannot
read fails the file with no waiver applied. The job-summary report carries the verdict lines, and a file
with no marker gets no waiver line at all.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / ".mise/tasks/lib/quality-tools"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"
STUB = """#!/usr/bin/env bash
cat "$STUB_SITE_LOG"
exit "$STUB_EXIT"
"""
DRIVER = """
set -euo pipefail
source "$LIB"
quality_mutate_file "$SRC" "true" "$REPORT" ${MUTATE_ROOT:+"$MUTATE_ROOT" "$MUTATE_PATH"}
quality_mutate_exit go:mutate
"""
TOTAL = "Total   1   1   0   2   50.0%\n"


class MutateWaiversTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "uvx").write_text(STUB)
        (self.bin / "uvx").chmod(0o755)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.report = self.tmp / "report.txt"

    def tearDown(self):
        self._tmp.cleanup()

    def run_file(self, source, sites, name="a.go", mutator_exit=None, **extra):
        """Run one file through the gate; return (exit status, output, report)."""
        (self.repo / name).write_text(source)
        log = self.tmp / "sites.log"
        log.write_text(sites + TOTAL)
        if mutator_exit is None:
            mutator_exit = 3 if "SURVIVED" in sites else 0
        env = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
        env.update(
            PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            LIB=str(LIB),
            SRC=name,
            REPORT=str(self.report),
            STUB_SITE_LOG=str(log),
            STUB_EXIT=str(mutator_exit),
            # Preset revisions skip quality_resolve_heads' network lookup.
            QUALITY_CRAPPER_REV="0" * 40,
            QUALITY_MUTATOR_REV="0" * 40,
        )
        env.update(extra)
        result = subprocess.run(
            [BASH, "-c", DRIVER], cwd=self.repo, env=env, capture_output=True, text=True
        )
        return result.returncode, result.stdout + result.stderr, self.report.read_text()

    def test_survivor_without_a_waiver_fails(self):
        code, out, report = self.run_file(
            "package a\nvar x = make([]int, 0, n+1)\n",
            "SURVIVED  a.go:2 + -> -\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("go:mutate: surviving mutants", out)
        self.assertIn("SURVIVED  a.go:2 + -> -", report)
        self.assertIn("== a.go (exit 3)", report)
        self.assertNotIn("Waivers:", report)

    def test_waived_survivors_pass(self):
        code, out, report = self.run_file(
            'package a\nvar x = make([]int, 0, n+1) //mutate:equivalent "+ -> -" "1 -> 0" capacity only\n',
            "SURVIVED  a.go:2 + -> -\nSURVIVED  a.go:2 1 -> 0\nKILLED    a.go:2 0 -> 1\n",
        )
        self.assertEqual(code, 0, out)
        self.assertIn("WAIVED    a.go:2 + -> -  # capacity only", out)
        self.assertIn("WAIVED    a.go:2 1 -> 0  # capacity only", report)
        self.assertIn("== a.go (exit 0)", report)
        self.assertIn("Waivers: 2 waived, 0 stale, 0 malformed", report)
        self.assertNotIn("SURVIVED", report)

    def test_a_space_after_the_comment_opener_is_accepted(self):
        code, out, _ = self.run_file(
            'package a\nvar x = n + 1 // mutate:equivalent "+ -> -" reason\n',
            "SURVIVED  a.go:2 + -> -\n",
        )
        self.assertEqual(code, 0, out)

    def test_waiver_covers_only_the_mutations_it_names(self):
        code, out, report = self.run_file(
            'package a\nvar x = make([]int, 0, n+1) //mutate:equivalent "+ -> -" capacity only\n',
            "SURVIVED  a.go:2 + -> -\nSURVIVED  a.go:2 1 -> 0\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("WAIVED    a.go:2 + -> -", report)
        self.assertIn("SURVIVED  a.go:2 1 -> 0", report)

    def test_waiver_covers_only_its_own_line(self):
        code, out, report = self.run_file(
            'package a\nvar x = n + 1 //mutate:equivalent "+ -> -" reason\nvar y = n + 2\n',
            "SURVIVED  a.go:2 + -> -\nSURVIVED  a.go:3 + -> -\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("SURVIVED  a.go:3 + -> -", report)

    def test_waiver_with_no_matching_site_is_stale(self):
        code, out, report = self.run_file(
            'package a\nvar x = n + 1 //mutate:equivalent "+ -> *" typo in the mutation\n',
            "SURVIVED  a.go:2 + -> -\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn('STALE     a.go:2 "+ -> *": no site on this line has this mutation', report)
        self.assertIn("stale or malformed mutate:equivalent waiver", out)
        self.assertIn("SURVIVED  a.go:2 + -> -", report)

    def test_stale_waiver_fails_a_run_with_no_survivor(self):
        code, out, report = self.run_file(
            'package a\nvar x = 1 //mutate:equivalent "+ -> -" the operator is gone\n',
            "KILLED    a.go:2 1 -> 0\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("STALE     a.go:2", report)
        self.assertIn("== a.go (exit 0)", report)
        self.assertNotIn("surviving mutants", out)

    def test_waiver_on_an_uncovered_site_is_stale(self):
        code, out, report = self.run_file(
            'package a\nvar x = n + 1 //mutate:equivalent "+ -> -" reason\n',
            "UNCOVERED a.go:2 + -> -\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn('STALE     a.go:2 "+ -> -": the site with this mutation is UNCOVERED', report)

    def test_waiver_on_a_killed_site_is_a_notice(self):
        code, out, report = self.run_file(
            'package a\nvar x = n + 1 //mutate:equivalent "+ -> -" reason\n',
            "KILLED    a.go:2 + -> -\n",
        )
        self.assertEqual(code, 0, out)
        self.assertIn('NOTICE    a.go:2 "+ -> -" is waived, and a site with this mutation was killed', report)
        self.assertIn("Waivers: 0 waived, 0 stale, 0 malformed", report)

    def test_marker_without_a_reason_waives_nothing(self):
        code, out, report = self.run_file(
            'package a\nvar x = n + 1 //mutate:equivalent "+ -> -"\n',
            "SURVIVED  a.go:2 + -> -\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("MALFORMED a.go:2 gives no reason", report)
        self.assertIn("SURVIVED  a.go:2 + -> -", report)
        self.assertNotIn("WAIVED", report)

    def test_marker_without_a_mutation_is_malformed(self):
        code, out, report = self.run_file(
            "package a\nvar x = n + 1 //mutate:equivalent capacity only\n",
            "KILLED    a.go:2 + -> -\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("MALFORMED a.go:2 names no mutation", report)

    def test_marker_outside_a_comment_is_not_a_waiver(self):
        code, out, report = self.run_file(
            'package a\nvar x = "mutate:equivalent \\"+ -> -\\" reason" + s\n',
            "SURVIVED  a.go:2 + -> -\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("SURVIVED  a.go:2 + -> -", report)
        self.assertNotIn("Waivers:", report)

    def test_marker_inside_a_string_literal_is_not_a_waiver(self):
        cases = {
            "a.py": "x = n + 1; note = '#mutate:equivalent \"+ -> -\" capacity only'\n",
            "b.py": 'x = n + 1; note = "# mutate:equivalent \\"+ -> -\\" capacity only"\n',
            "a.go": "var x = n + 1; var s = `//mutate:equivalent \"+ -> -\" capacity only`\n",
            "a.ts": "const x = n + 1, s = 'it\\'s //mutate:equivalent \"+ -> -\" capacity only'\n",
            # A floor division is not a Python comment, nor a private field a
            # TypeScript one: neither ends the string scan.
            "c.py": "x = n // 2 + 1; note = '#mutate:equivalent \"+ -> -\" capacity only'\n",
            "b.ts": "const x = this.#n + 1, s = '//mutate:equivalent \"+ -> -\" capacity only'\n",
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                code, out, report = self.run_file(
                    source, f"SURVIVED  {name}:1 + -> -\n", name=name
                )
                self.assertEqual(code, 1, out)
                self.assertIn(f"SURVIVED  {name}:1 + -> -", report)
                self.assertNotIn("WAIVED", report)
                self.assertNotIn("Waivers:", report)

    def test_other_language_comment_opener_is_not_a_marker(self):
        cases = {
            "a.py": 'x = n + 1 //mutate:equivalent "+ -> -" reason\n',
            "a.go": 'var x = n + 1 #mutate:equivalent "+ -> -" reason\n',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                code, out, report = self.run_file(
                    source, f"SURVIVED  {name}:1 + -> -\n", name=name
                )
                self.assertEqual(code, 1, out)
                self.assertNotIn("WAIVED", report)

    def test_crlf_line_ending_is_not_a_reason(self):
        code, out, report = self.run_file(
            'def f(n): return n + 1 #mutate:equivalent "+ -> -"\r\n',
            "SURVIVED  a.py:1 + -> -\n",
            name="a.py",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("MALFORMED a.py:1 gives no reason", report)
        self.assertNotIn("WAIVED", report)

    def test_crlf_file_with_a_reason_is_waived(self):
        code, out, report = self.run_file(
            'package a\r\nvar x = n + 1 //mutate:equivalent "+ -> -" reason\r\n',
            "SURVIVED  a.go:2 + -> -\n",
        )
        self.assertEqual(code, 0, out)
        self.assertIn("WAIVED    a.go:2 + -> -  # reason\n", report)

    def test_comment_after_a_closed_string_is_still_a_waiver(self):
        cases = {
            "a.py": 'x = "it\'s" + n + 1  # mutate:equivalent "+ -> -" reason\n',
            "b.py": "x = n // 2 + 1  # mutate:equivalent \"+ -> -\" reason\n",
            "c.py": "x = n + 1  # don't drop this  # mutate:equivalent \"+ -> -\" reason\n",
            "a.go": "var x = '\"' + n + 1 //mutate:equivalent \"+ -> -\" reason\n",
            "a.ts": 'const x = "a//b".length + n + 1 //mutate:equivalent "+ -> -" reason\n',
            "b.ts": "const x = this.#n + 1 //mutate:equivalent \"+ -> -\" reason\n",
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                code, out, report = self.run_file(
                    source, f"SURVIVED  {name}:1 + -> -\n", name=name
                )
                self.assertEqual(code, 0, out)
                self.assertIn(f"WAIVED    {name}:1 + -> -  # reason", report)

    def test_hash_comment_and_a_deletion_are_waived(self):
        code, out, report = self.run_file(
            'x = not y  # mutate:equivalent "delete not" y is always falsy here\n',
            "SURVIVED  a.py:1 delete not\n",
            name="a.py",
        )
        self.assertEqual(code, 0, out)
        self.assertIn("WAIVED    a.py:1 delete not  # y is always falsy here", report)

    def test_sites_named_from_the_module_root_match_by_line(self):
        code, out, report = self.run_file(
            'package a\nvar x = n + 1 //mutate:equivalent "+ -> -" reason\n',
            "SURVIVED  backend/a.go:2 + -> -\n",
            MUTATE_ROOT=str(self.tmp),
            MUTATE_PATH="backend/a.go",
        )
        self.assertEqual(code, 0, out)
        self.assertIn("WAIVED    backend/a.go:2 + -> -", report)

    def test_failing_baseline_reads_no_waiver(self):
        code, out, report = self.run_file(
            'package a\nvar x = n + 1 //mutate:equivalent "+ -> *" would be stale\n',
            "",
            mutator_exit=2,
        )
        self.assertEqual(code, 1, out)
        self.assertIn("baseline tests failed", out)
        self.assertIn("== a.go (exit 2)", report)
        self.assertNotIn("STALE", report)
        self.assertNotIn("stale or malformed", out)

    def test_survivor_line_without_a_mutation_still_fails(self):
        code, out, report = self.run_file(
            "package a\nvar x = n + 1\n",
            "SURVIVED a.go:2\n",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("SURVIVED a.go:2", report)

    def test_unreadable_survivor_fails_and_applies_no_waiver(self):
        for sites in ("SURVIVED: a.go line 2 (+ -> -)\n", "1 mutant survived\n"):
            with self.subTest(sites=sites):
                code, out, report = self.run_file(
                    'package a\nvar x = n + 1 //mutate:equivalent "+ -> -" reason\n',
                    sites,
                    mutator_exit=3,
                )
                self.assertEqual(code, 1, out)
                self.assertIn("could not read", out)
                self.assertIn("== a.go (exit 3)", report)
                self.assertNotIn("WAIVED", report)

    def test_file_without_a_marker_reports_as_before(self):
        code, out, report = self.run_file(
            "package a\nvar x = n + 1\n",
            "KILLED    a.go:2 + -> -\n",
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(report, "== a.go (exit 0)\n" + TOTAL)


if __name__ == "__main__":
    unittest.main()
