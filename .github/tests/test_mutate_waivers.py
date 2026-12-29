"""Check how the mutation atoms apply in-source `mutate:equivalent` waivers.

Run with: python3 .github/tests/test_mutate_waivers.py

VerdictTest imports lib/mutate-waive.py and checks its rules on a list of
comments, with no parser and no network. AtomWaiverTest runs the whole path,
as the go:, py: and node: mutate atoms do: it sources lib/quality-tools, runs
quality_mutate_file on one source file and ends with quality_mutate_exit. A
stub uvx prints a canned site log in place of mutator and hands every other
call to the real uvx, so the waiver pass parses the source with the real
tree-sitter grammars; those cases need a uvx that runs from a directory
outside any project (and, the first time, the network to install the grammar
package) and are skipped without one.

A SURVIVED site is waived only by a marker on its own line, in a line comment,
that names its exact mutation and gives a reason; any other survivor still
fails the atom. Each quoted mutation waives one site, so a line with two sites
of one mutation needs it named twice. What is a comment is the grammar's call: marker text inside a
string, a multi-line string or template literal, or JSX text is not a waiver
and is not reported as one, while a comment after a closed string, a floor
division, a private field, a block comment or another directive is. A waiver
whose mutation no site on the line has, or whose site is uncovered, is stale
and fails the atom; one whose site was killed is a notice and does not. A
marker with no mutation or no reason is malformed: it waives nothing and fails
the atom, whatever the file's line endings. A run mutator did not judge (a
failing baseline) reads no waiver, a survivor mutator reports in a form the
gate cannot read fails the file with no waiver applied, and so does a source
the waiver pass cannot parse, or a waiver pass whose exit status and verdict
disagree. The job-summary report carries the verdict
lines, with a line of its own when the pass failed or could not read a
survivor, and a file with no marker
gets no waiver line at all. A killed mutant's waiver is also a warning
annotation under GitHub Actions. One atom run over several files fails when
any of them does, whatever their order.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / ".mise/tasks/lib/quality-tools"
SCRIPT = ROOT / ".mise/tasks/lib/mutate-waive.py"


def find_uvx():
    """A uvx that runs from a directory outside any project, or None. The
    first uvx on PATH can be a version manager's shim that only works where
    the tool is activated; from a temporary repository it falls back to the
    next uvx on PATH, which would be the stub these cases put in front."""
    found = shutil.which("uvx")
    if found is None:
        return None
    with tempfile.TemporaryDirectory() as elsewhere:
        try:
            probe = subprocess.run(
                [found, "--version"], cwd=elsewhere, capture_output=True, timeout=120
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
    return found if probe.returncode == 0 else None


REAL_UVX = find_uvx()
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"
STUB = """#!/usr/bin/env bash
for arg in "$@"; do
  if [ "$arg" = mutator ]; then
    # One canned log per mutated file when the case wrote one, else the
    # shared one. The file is mutator's last argument.
    own="$STUB_SITE_LOG.d/$(basename "${@: -1}")"
    if [ -f "$own" ]; then
      cat "$own"
      exit "$(cat "$own.exit")"
    fi
    cat "$STUB_SITE_LOG"
    exit "$STUB_EXIT"
  fi
done
if [ -n "${STUB_WAIVE_EXIT:-}" ]; then
  printf '%s' "${STUB_WAIVE_OUT:-}"
  exit "$STUB_WAIVE_EXIT"
fi
# The real uvx runs with the PATH the test started with, so a shim that looks
# for the next uvx on PATH does not find this stub again.
PATH="$STUB_ORIG_PATH" exec "$REAL_UVX" "$@"
"""
DRIVER = """
set -euo pipefail
source "$LIB"
IFS=: read -ra sources <<< "$SRC"
for source in "${sources[@]}"; do
  quality_mutate_file "$source" "true" "$REPORT" ${MUTATE_ROOT:+"$MUTATE_ROOT" "$MUTATE_PATH"}
done
quality_mutate_exit go:mutate
"""
TOTAL = "Total   1   1   0   2   50.0%\n"


def load_script():
    # No __pycache__ beside the script in .mise/tasks/lib.
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("mutate_waive", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VerdictTest(unittest.TestCase):
    """The rules of lib/mutate-waive.py on comments handed to it directly."""

    @classmethod
    def setUpClass(cls):
        cls.waive = load_script()

    def verdict(self, comments, log):
        return self.waive.verdict("a.go", comments, log)

    def test_waived_and_unwaived_survivors(self):
        lines, passed = self.verdict(
            [(2, '//mutate:equivalent "+ -> -" capacity only')],
            "SURVIVED  a.go:2 + -> -\nSURVIVED  a.go:2 1 -> 0\nKILLED    a.go:3 0 -> 1\n",
        )
        self.assertFalse(passed)
        self.assertEqual(
            lines,
            [
                "WAIVED    a.go:2 + -> -  # capacity only",
                "SURVIVED  a.go:2 1 -> 0",
                "Waivers: 1 waived, 0 stale, 0 malformed",
            ],
        )

    def test_all_waived_passes(self):
        lines, passed = self.verdict(
            [(2, '// mutate:equivalent "+ -> -" "1 -> 0" capacity only')],
            "SURVIVED  a.go:2 + -> -\nSURVIVED  a.go:2 1 -> 0\n",
        )
        self.assertTrue(passed)
        self.assertEqual(lines[-1], "Waivers: 2 waived, 0 stale, 0 malformed")

    def test_marker_after_another_directive_in_the_comment(self):
        for text in (
            '//nolint:mnd //mutate:equivalent "+ -> -" reason',
            "# don't drop this  # mutate:equivalent \"+ -> -\" reason",
        ):
            with self.subTest(text=text):
                lines, passed = self.verdict([(2, text)], "SURVIVED  a.go:2 + -> -\n")
                self.assertTrue(passed, lines)
                self.assertEqual(lines[0], "WAIVED    a.go:2 + -> -  # reason")

    def test_marker_word_without_its_own_opener_is_not_a_marker(self):
        lines, passed = self.verdict(
            [(2, '// see mutate:equivalent "+ -> -" in the docs')],
            "SURVIVED  a.go:2 + -> -\n",
        )
        self.assertFalse(passed)
        self.assertEqual(lines, ["SURVIVED  a.go:2 + -> -"])

    def test_stale_notice_and_malformed(self):
        lines, passed = self.verdict(
            [
                (2, '//mutate:equivalent "+ -> *" typo'),
                (3, '//mutate:equivalent "+ -> -" uncovered'),
                (4, '//mutate:equivalent "+ -> -" killed'),
                (5, '//mutate:equivalent "+ -> -"'),
                (6, "//mutate:equivalent capacity only"),
                (7, '//mutate:equivalent "" "+ -> -" reason'),
            ],
            "UNCOVERED a.go:3 + -> -\nKILLED    a.go:4 + -> -\nKILLED    a.go:5 + -> -\n",
        )
        self.assertFalse(passed)
        self.assertEqual(
            lines,
            [
                'STALE     a.go:2 "+ -> *": no site on this line is left for it to waive',
                'STALE     a.go:3 "+ -> -": the site with this mutation is UNCOVERED',
                'NOTICE    a.go:4 "+ -> -" is waived, and a site with this mutation was killed',
                "MALFORMED a.go:5 gives no reason",
                "MALFORMED a.go:6 names no mutation",
                "MALFORMED a.go:7 names an empty mutation",
                "Waivers: 0 waived, 2 stale, 3 malformed",
            ],
        )

    def test_stale_wins_over_notice_in_either_log_order(self):
        comments = [(2, '//mutate:equivalent "+ -> -" reason')]
        for log in (
            "KILLED    a.go:2 + -> -\nUNCOVERED a.go:2 + -> -\n",
            "UNCOVERED a.go:2 + -> -\nKILLED    a.go:2 + -> -\n",
        ):
            with self.subTest(log=log):
                lines, passed = self.verdict(comments, log)
                self.assertFalse(passed)
                self.assertEqual(
                    lines[0], 'STALE     a.go:2 "+ -> -": the site with this mutation is UNCOVERED'
                )

    def test_each_quoted_mutation_waives_one_site(self):
        two = "SURVIVED  a.go:2 + -> -\nSURVIVED  a.go:2 + -> -\n"
        lines, passed = self.verdict([(2, '//mutate:equivalent "+ -> -" first plus only')], two)
        self.assertFalse(passed)
        self.assertEqual(
            lines,
            [
                "WAIVED    a.go:2 + -> -  # first plus only",
                "SURVIVED  a.go:2 + -> -",
                "Waivers: 1 waived, 0 stale, 0 malformed",
            ],
        )
        lines, passed = self.verdict([(2, '//mutate:equivalent "+ -> -" "+ -> -" both')], two)
        self.assertTrue(passed, lines)
        self.assertEqual(lines[-1], "Waivers: 2 waived, 0 stale, 0 malformed")

    def test_entry_with_no_survivor_left_is_stale_or_a_notice(self):
        twice = [(2, '//mutate:equivalent "+ -> -" "+ -> -" both')]
        lines, passed = self.verdict(twice, "SURVIVED  a.go:2 + -> -\n")
        self.assertFalse(passed)
        self.assertIn('STALE     a.go:2 "+ -> -": no site on this line is left for it to waive', lines)
        lines, passed = self.verdict(twice, "SURVIVED  a.go:2 + -> -\nKILLED    a.go:2 + -> -\n")
        self.assertTrue(passed, lines)
        self.assertIn('NOTICE    a.go:2 "+ -> -" is waived, and a site with this mutation was killed', lines)

    def test_uncovered_site_beside_a_waived_one_is_not_stale(self):
        lines, passed = self.verdict(
            [(2, '//mutate:equivalent "+ -> -" reason')],
            "SURVIVED  a.go:2 + -> -\nUNCOVERED a.go:2 + -> -\n",
        )
        self.assertTrue(passed, lines)

    def test_file_name_with_a_space(self):
        lines, passed = self.verdict(
            [(2, '//mutate:equivalent "+ -> -" reason')], "SURVIVED  my dir/a b.go:2 + -> -\n"
        )
        self.assertTrue(passed, lines)
        self.assertEqual(lines[0], "WAIVED    my dir/a b.go:2 + -> -  # reason")

    def test_description_holding_colon_digits(self):
        # The site's own file:line comes first; the description's ":12" does
        # not end the file name there.
        lines, passed = self.verdict(
            [(2, '//mutate:equivalent "x:12 -> y" reason')], "SURVIVED  a.go:2 x:12 -> y\n"
        )
        self.assertTrue(passed, lines)
        self.assertEqual(lines[0], "WAIVED    a.go:2 x:12 -> y  # reason")

    def test_log_is_split_at_newlines_only(self):
        # A file name holding U+2028 must not turn one log line into several:
        # the caller counts SURVIVED lines with grep, which splits at \n only.
        ghost = "SURVIVED  q.go:9 + -> -"
        log = (
            f"SURVIVED  p\u2028{ghost}\u2028x.go:7 + -> -\n"
            f"SURVIVED  p\u2028{ghost}\u2028x.go:10 + -> -\n"
        )
        lines, passed = self.verdict([(9, '//mutate:equivalent "+ -> -" reason')], log)
        self.assertFalse(passed)
        self.assertEqual(sum(line.startswith("SURVIVED") for line in lines), 2)
        self.assertFalse([line for line in lines if line.startswith("WAIVED")], lines)

    def test_notice_alone_passes(self):
        lines, passed = self.verdict(
            [(2, '//mutate:equivalent "+ -> -" reason')], "KILLED    a.go:2 + -> -\n"
        )
        self.assertTrue(passed)

    def test_carriage_return_is_not_a_reason(self):
        lines, passed = self.verdict(
            [(2, '//mutate:equivalent "+ -> -"\r')], "SURVIVED  a.go:2 + -> -\n"
        )
        self.assertFalse(passed)
        self.assertIn("MALFORMED a.go:2 gives no reason", lines)

    def test_no_comment_no_waiver_line(self):
        lines, passed = self.verdict([], "KILLED    a.go:2 + -> -\n")
        self.assertTrue(passed)
        self.assertEqual(lines, [])


@unittest.skipIf(REAL_UVX is None, "no uvx on PATH that runs outside a project")
class AtomWaiverTest(unittest.TestCase):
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
        # The report is appended to; each run reads only what it wrote.
        self.report.unlink(missing_ok=True)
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
            REAL_UVX=REAL_UVX,
            STUB_ORIG_PATH=os.environ["PATH"],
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
        self.assertIn('STALE     a.go:2 "+ -> *": no site on this line is left for it to waive', report)
        self.assertIn("mutate:equivalent waiver", out)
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
            # An escaped backquote does not end a template literal.
            "c.ts": 'const x = n + 1, s = `a\\`b //mutate:equivalent "+ -> -" capacity only`\n',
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

    def test_marker_in_a_multi_line_string_is_neither_waiver_nor_stale(self):
        cases = {
            # A site shares the line with marker text inside the literal.
            "a.ts": ('const s = `\n${n + 1} //mutate:equivalent "+ -> -" why\n`\n', 2),
            "a.py": ('s = f"""\n{n + 1} # mutate:equivalent "+ -> -" why\n"""\n', 2),
            "a.tsx": ('const e = (\n  <p>{n + 1} //mutate:equivalent "+ -> -" why</p>\n)\n', 2),
            "a.vue": ('<script lang="ts">\nconst t = <number>n\n</script>\n<script setup lang="tsx">\nconst e = (\n'
                      '  <p>{n + 1} //mutate:equivalent "+ -> -" why</p>\n)\n</script>\n', 6),
            # No site at all: a string that documents the marker.
            "a.go": ('package a\n\nvar doc = `\n//mutate:equivalent "+ -> -" why\n`\n', 0),
            "b.py": ('def f():\n    """Doc.\n\n    # mutate:equivalent "+ -> -" why\n    """\n', 0),
        }
        for name, (source, line) in cases.items():
            with self.subTest(name=name):
                sites = f"SURVIVED  {name}:{line} + -> -\n" if line else "KILLED    x:1 0 -> 1\n"
                code, out, report = self.run_file(source, sites, name=name)
                self.assertEqual(code, 1 if line else 0, out)
                self.assertNotIn("WAIVED", report)
                self.assertNotIn("STALE", report)
                self.assertNotIn("Waivers:", report)

    def test_comment_after_a_block_comment_or_a_directive_is_a_waiver(self):
        cases = {
            "a.go": "package a\n\nvar x = /* don't */ n + 1 //mutate:equivalent \"+ -> -\" reason\n",
            "b.go": 'package a\n\nvar x = n + 1 //nolint:mnd //mutate:equivalent "+ -> -" reason\n',
            "a.ts": "const x = /[\"']/.test(s) ? n + 1 : 0 //mutate:equivalent \"+ -> -\" reason\n",
            # Only a .vue file's script holds comments, at the file's own line numbers.
            "a.vue": '<template><p>//mutate:equivalent "x"</p></template>\n\n<script setup lang="ts">\n'
                     'const x = n + 1 //mutate:equivalent "+ -> -" reason\n</script>',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                line = source.count("\n")
                code, out, report = self.run_file(
                    source, f"SURVIVED  {name}:{line} + -> -\n", name=name
                )
                self.assertEqual(code, 0, out)
                self.assertIn(f"WAIVED    {name}:{line} + -> -  # reason", report)

    def test_the_place_of_a_waiver(self):
        cases = {
            "a.ts": "f('//mutate:equivalent') // 註\nconst 甲 = '😀' + n //nolint //mutate:equivalent \"+ -> -\" 原因\r\n",
            "a.vue": '<template>//mutate:equivalent</template>\n<script lang="ts">\nf(1) //mutate:equivalent "1 -> 0" why</script>\n',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                (self.repo / name).write_text(source, newline="")
                run = subprocess.run(
                    [BASH, "-c", 'source "$1"; quality_waiver_spans "$2"', "sh", str(LIB), name],
                    cwd=self.repo, capture_output=True, text=True, check=True,
                )
                (line, start, end), = [map(int, span.split()) for span in run.stdout.splitlines()]
                units = source.split("\n")[line - 1].encode("utf-16-le")
                waiver = units[2 * start : 2 * end].decode("utf-16-le")
                self.assertRegex(waiver, r'^//mutate:equivalent ".*" (原因|why)$')

    def test_unparseable_source_fails_the_atom_with_no_waiver(self):
        code, out, report = self.run_file(
            'x = n + 1 # mutate:equivalent "+ -> -" reason\n',
            "SURVIVED  a.rb:1 + -> -\n",
            name="a.rb",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("the waiver pass failed", out)
        self.assertIn("SURVIVED  a.rb:1 + -> -", report)
        self.assertNotIn("WAIVED", report)

    def test_unparseable_source_fails_a_run_with_no_survivor(self):
        code, out, report = self.run_file(
            'x = n + 1 # mutate:equivalent "+ -> -" reason\n',
            "KILLED    a.rb:1 + -> -\n",
            name="a.rb",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("unreadable mutate:equivalent waiver", out)

    def test_other_language_comment_opener_is_not_a_marker(self):
        cases = {
            "a.py": 'x = n + 1 //mutate:equivalent "+ -> -" reason\n',
            "a.go": 'package a\n\nvar x = n + 1 #mutate:equivalent "+ -> -" reason\n',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                line = source.count("\n")
                code, out, report = self.run_file(
                    source, f"SURVIVED  {name}:{line} + -> -\n", name=name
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
        self.assertNotIn("mutate:equivalent waiver", out)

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
                self.assertIn(
                    "UNREADABLE a.go: mutator reported a surviving mutant the waiver pass could not read",
                    report,
                )

    def test_waiver_pass_status_must_agree_with_its_verdict(self):
        # The environment can fail before the script runs (uvx exits 1 with no
        # verdict), and a status that says "pass" cannot carry a failing line.
        source = 'package a\n\nvar x = n + 1 //mutate:equivalent "+ -> *" typo\n'
        cases = {
            "exit 1, no verdict": ("1", ""),
            "exit 0, failing verdict": ("0", 'STALE     a.go:3 "+ -> *": x\n'),
            "exit 1, verdict without a failing line": ("1", "Waivers: 0 waived, 0 stale, 0 malformed\n"),
        }
        for name, (status, printed) in cases.items():
            with self.subTest(name=name):
                code, out, report = self.run_file(
                    source,
                    "KILLED    a.go:3 + -> -\n",
                    STUB_WAIVE_EXIT=status,
                    STUB_WAIVE_OUT=printed,
                )
                self.assertEqual(code, 1, out)
                self.assertIn("the waiver pass failed", out)
                self.assertIn("unreadable mutate:equivalent waiver", out)
                self.assertIn("UNREADABLE a.go: the waiver pass failed", report)

    def run_files(self, files, **extra):
        """Run several files through one atom run. files is a list of
        (name, source, sites); each gets its own canned mutator log."""
        logs = self.tmp / "sites.log.d"
        logs.mkdir(exist_ok=True)
        for name, source, sites in files:
            (self.repo / name).write_text(source)
            (logs / name).write_text(sites + TOTAL)
            (logs / f"{name}.exit").write_text("3" if "SURVIVED" in sites else "0")
        first_name, first_source, first_sites = files[0]
        try:
            return self.run_file(
                first_source, first_sites, name=first_name, SRC=":".join(f[0] for f in files), **extra
            )
        finally:
            shutil.rmtree(logs)

    def test_one_file_does_not_clear_another_files_failure(self):
        clean = ("clean.go", "package a\n\nvar y = n + 2\n", "KILLED    clean.go:3 + -> -\n")
        waived = (
            "waived.go",
            'package a\n\nvar w = n + 1 //mutate:equivalent "+ -> -" reason\n',
            "SURVIVED  waived.go:3 + -> -\n",
        )
        stale = (
            "stale.go",
            'package a\n\nvar s = n + 1 //mutate:equivalent "+ -> *" typo\n',
            "KILLED    stale.go:3 + -> -\n",
        )
        survivor = ("left.go", "package a\n\nvar l = n + 1\n", "SURVIVED  left.go:3 + -> -\n")
        cases = {
            "stale then clean": ([stale, clean], "mutate:equivalent waiver"),
            "clean then stale": ([clean, stale], "mutate:equivalent waiver"),
            "survivor then all waived": ([survivor, waived], "surviving mutants"),
            "all waived then survivor": ([waived, survivor], "surviving mutants"),
        }
        for name, (files, message) in cases.items():
            with self.subTest(name=name):
                code, out, report = self.run_files(files)
                self.assertEqual(code, 1, out)
                self.assertIn(message, out)
                for file_name, _, _ in files:
                    self.assertIn(f"== {file_name} (exit ", report)
        code, out, _ = self.run_files([clean, waived])
        self.assertEqual(code, 0, out)

    def test_notice_is_a_warning_annotation_under_github_actions(self):
        source = 'package a\n\nvar x = n + 1 //mutate:equivalent "+ -> -" reason\n'
        sites = "KILLED    a.go:3 + -> -\n"
        code, out, _ = self.run_file(source, sites, GITHUB_ACTIONS="true")
        self.assertEqual(code, 0, out)
        self.assertIn(
            '::warning title=mutate:equivalent waiver on a killed mutant::a.go:3 "+ -> -" is waived',
            out,
        )
        code, out, _ = self.run_file(source, sites)
        self.assertNotIn("::warning", out)

    def test_one_marker_entry_waives_one_of_two_same_sites(self):
        source = "package a\n\nfunc f(a, b, c int) int {\n\treturn a + b + c //mutate:equivalent \"+ -> -\" first plus only\n}\n"
        code, out, report = self.run_file(
            source, "SURVIVED  a.go:4 + -> -\nSURVIVED  a.go:4 + -> -\n"
        )
        self.assertEqual(code, 1, out)
        self.assertIn("WAIVED    a.go:4 + -> -", report)
        self.assertIn("SURVIVED  a.go:4 + -> -", report)
        self.assertIn("Waivers: 1 waived, 0 stale, 0 malformed", report)

    def test_many_survivors_still_fail(self):
        # More verdict text than a pipe buffer holds: the checks must read all
        # of it, with or without a marker in the file.
        sites = "".join(f"SURVIVED  a.go:{n} + -> -\n" for n in range(3, 10003))
        for marker in ("", ' //mutate:equivalent "1 -> 0" reason'):
            with self.subTest(marker=marker):
                code, out, report = self.run_file(
                    f"package a\n\nvar x = n + 1{marker}\n",
                    sites + ("SURVIVED  a.go:3 1 -> 0\n" if marker else ""),
                )
                self.assertEqual(code, 1, out[-400:])
                self.assertIn("surviving mutants", out)
                self.assertIn("== a.go (exit 3)", report)
                # The verdict itself was read, not replaced by the fallback
                # that follows a failed waiver pass.
                self.assertNotIn("the waiver pass failed", out)
                self.assertNotIn("could not read", out)
                if marker:
                    self.assertIn("WAIVED    a.go:3 1 -> 0", report)

    def test_stale_waiver_after_many_lines_still_fails(self):
        sites = "".join(f"KILLED    a.go:{n} + -> -\n" for n in range(4, 10004))
        code, out, report = self.run_file(
            'package a\n\nvar x = n + 1 //mutate:equivalent "+ -> *" typo\n', sites
        )
        self.assertEqual(code, 1, out[-400:])
        self.assertIn("STALE     a.go:3", report)
        self.assertNotIn("the waiver pass failed", out)

    def test_file_without_a_marker_reports_as_before(self):
        code, out, report = self.run_file(
            "package a\nvar x = n + 1\n",
            "KILLED    a.go:2 + -> -\n",
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(report, "== a.go (exit 0)\n" + TOTAL)


if __name__ == "__main__":
    unittest.main()
