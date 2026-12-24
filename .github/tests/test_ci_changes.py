"""Run ci-changes' "Detect changed paths" step against the events and file lists it reads.

Run with: python3 .github/tests/test_ci_changes.py
The test pulls the step's `run:` script out of ci-changes.yml and runs it under bash with
the step's env and a stub `gh` first on PATH, so the cases exercise the script the runner
executes: GitHub path-pattern semantics (`*`, `**`, `?`, `+`, `[]`, `\\`, `!` and pattern
order); a pull request's file list, renames included; a push compare; and every case where
the changed paths are unknown and every filter is true (other events, a branch-creating
push, a diverged compare, a list at the API limit, a failed read). Invalid filters stop
the step.
"""

import json
import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
SHA_A = "a" * 40
SHA_B = "b" * 40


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


SCRIPT = step_script("ci-changes.yml", "Detect changed paths")

# The stub answers `gh api` from files the test writes: pr-files (one @json row per line,
# as --jq ... | @json prints them) or compare (the --jq object). STUB_FAIL makes it exit 1.
GH = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$STUB_DIR/calls"
[ -n "${STUB_FAIL:-}" ] && { echo "HTTP 502" >&2; exit 1; }
case "$*" in
  *"/pulls/"*) cat "$STUB_DIR/pr-files" ;;
  *"/compare/"*) cat "$STUB_DIR/compare" ;;
  *) echo "unexpected: $*" >&2; exit 2 ;;
esac
"""


def rows(*names, renamed=None):
    out = [{"filename": n, "previous_filename": None} for n in names]
    for new, old in (renamed or {}).items():
        out.append({"filename": new, "previous_filename": old})
    return out


class ChangesTest(unittest.TestCase):
    def run_step(self, filters, event="pull_request", pr_files=None, compare=None,
                 before=SHA_A, after=SHA_B, fail=False):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            gh = tmp / "gh"
            gh.write_text(GH)
            gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
            (tmp / "pr-files").write_text(
                "".join(json.dumps(r) + "\n" for r in (pr_files or []))
            )
            (tmp / "compare").write_text(json.dumps(compare or {}))
            output = tmp / "output"
            env = {
                "PATH": f"{tmp}:{os.environ['PATH']}",
                "STUB_DIR": str(tmp),
                "CHANGES_FILTERS": filters if isinstance(filters, str) else json.dumps(filters),
                "CHANGES_EVENT": event,
                "CHANGES_REPO": "nics-dp/example",
                "CHANGES_PR": "7",
                "CHANGES_BEFORE": before,
                "CHANGES_AFTER": after,
                "GITHUB_OUTPUT": str(output),
            }
            if fail:
                env["STUB_FAIL"] = "1"
            proc = subprocess.run(["bash", "-c", SCRIPT], env=env, capture_output=True, text=True)
            calls = (tmp / "calls").read_text() if (tmp / "calls").exists() else ""
            changes = None
            if output.exists():
                line = output.read_text().strip()
                self.assertTrue(line.startswith("changes="), line)
                changes = json.loads(line.split("=", 1)[1])
        return proc, changes, calls

    def detect(self, filters, *paths, **kwargs):
        proc, changes, _ = self.run_step(filters, pr_files=rows(*paths), **kwargs)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return changes

    # --- pattern semantics -------------------------------------------------------------

    def test_single_star_stays_in_one_segment(self):
        self.assertEqual(self.detect({"x": ["src/*.go"]}, "src/a.go"), {"x": True})
        self.assertEqual(self.detect({"x": ["src/*.go"]}, "src/sub/a.go"), {"x": False})

    def test_double_star_crosses_segments(self):
        self.assertEqual(self.detect({"x": ["src/**"]}, "src/a/b/c.go"), {"x": True})
        self.assertEqual(self.detect({"x": ["**.md"]}, "docs/a/README.md"), {"x": True})
        self.assertEqual(self.detect({"x": ["docs/**/*.md"]}, "docs/a/b.md"), {"x": True})

    def test_double_star_segment_matches_zero_directories(self):
        # github/docs path examples: `docs/**/*.md` matches docs/README.md and
        # `**/README.md` matches README.md at the root.
        self.assertEqual(self.detect({"x": ["**/*.md"]}, "README.md"), {"x": True})
        self.assertEqual(self.detect({"x": ["**/README.md"]}, "README.md"), {"x": True})
        self.assertEqual(self.detect({"x": ["backend/**/*.go"]}, "backend/main.go"), {"x": True})
        self.assertEqual(self.detect({"x": ["**/docs/**"]}, "docs/hello.md"), {"x": True})
        # Only a whole segment: `a**/b` still needs the slash.
        self.assertEqual(self.detect({"x": ["a**/b"]}, "ab"), {"x": False})
        self.assertEqual(self.detect({"x": ["backend/**/*.go"]}, "backendx/main.go"), {"x": False})

    def test_quantifier_after_double_star_segment_applies_to_the_slash(self):
        # `?` and `+` quantify the preceding character, here the `/` of `**/`.
        self.assertEqual(self.detect({"x": ["src/**/?x"]}, "src/ax"), {"x": True})
        self.assertEqual(self.detect({"x": ["**/+x"]}, "x"), {"x": False})
        self.assertEqual(self.detect({"x": ["**/+x"]}, "a//x"), {"x": True})

    def test_double_star_matches_a_newline_in_a_path(self):
        self.assertEqual(self.detect({"x": ["backend/**"]}, "backend/a\nb.go"), {"x": True})

    def test_question_and_plus_quantify_the_preceding_character(self):
        self.assertEqual(self.detect({"x": ["colou?r.txt"]}, "color.txt"), {"x": True})
        self.assertEqual(self.detect({"x": ["colou?r.txt"]}, "colour.txt"), {"x": True})
        self.assertEqual(self.detect({"x": ["colou?r.txt"]}, "colouur.txt"), {"x": False})
        self.assertEqual(self.detect({"x": ["a+.txt"]}, "aaa.txt"), {"x": True})
        self.assertEqual(self.detect({"x": ["a+.txt"]}, ".txt"), {"x": False})

    def test_bracket_class(self):
        self.assertEqual(self.detect({"x": ["v[0-9].txt"]}, "v7.txt"), {"x": True})
        self.assertEqual(self.detect({"x": ["v[0-9].txt"]}, "vx.txt"), {"x": False})

    def test_backslash_escapes_a_special_character(self):
        self.assertEqual(self.detect({"x": ["a\\*b"]}, "a*b"), {"x": True})
        self.assertEqual(self.detect({"x": ["a\\*b"]}, "axb"), {"x": False})

    def test_dot_is_literal(self):
        self.assertEqual(self.detect({"x": ["go.mod"]}, "goxmod"), {"x": False})

    def test_negation_excludes_and_later_positive_reincludes(self):
        f = {"x": ["web/**", "!web/**/*.md", "web/keep/*.md"]}
        self.assertEqual(self.detect(f, "web/docs/a.md"), {"x": False})
        self.assertEqual(self.detect(f, "web/keep/a.md"), {"x": True})
        self.assertEqual(self.detect(f, "web/docs/a.md", "web/app.ts"), {"x": True})

    def test_every_filter_reported(self):
        f = {"backend": ["backend/**"], "frontend": ["frontend/**"]}
        self.assertEqual(self.detect(f, "backend/a.go"), {"backend": True, "frontend": False})

    def test_empty_file_list_is_all_false(self):
        self.assertEqual(self.detect({"x": ["**"]}), {"x": False})

    # --- where the paths come from -----------------------------------------------------

    def test_pull_request_reads_the_pr_file_list(self):
        proc, changes, calls = self.run_step({"x": ["a/**"]}, pr_files=rows("a/b"))
        self.assertEqual(changes, {"x": True})
        self.assertIn("repos/nics-dp/example/pulls/7/files", calls)
        self.assertIn("--paginate", calls)

    def test_rename_counts_old_and_new_path(self):
        f = {"old": ["old/**"], "new": ["new/**"]}
        _, changes, _ = self.run_step(f, pr_files=rows(renamed={"new/a.go": "old/a.go"}))
        self.assertEqual(changes, {"old": True, "new": True})

    def test_push_reads_the_compare(self):
        cmp = {"status": "ahead", "files": rows("a/b")}
        proc, changes, calls = self.run_step({"x": ["a/**"], "y": ["c/**"]}, event="push", compare=cmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(changes, {"x": True, "y": False})
        self.assertIn(f"repos/nics-dp/example/compare/{SHA_A}...{SHA_B}", calls)

    # --- unknown paths: every filter true ---------------------------------------------

    def assertAllTrue(self, filters, **kwargs):
        proc, changes, _ = self.run_step(filters, **kwargs)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(changes, {k: True for k in filters})
        return proc

    def test_other_event_runs_everything(self):
        self.assertAllTrue({"x": ["a/**"]}, event="workflow_dispatch")

    def test_branch_creating_push_runs_everything(self):
        self.assertAllTrue({"x": ["a/**"]}, event="push", before="0" * 40)

    def test_diverged_compare_runs_everything(self):
        self.assertAllTrue({"x": ["a/**"]}, event="push", compare={"status": "diverged", "files": []})

    def test_compare_at_limit_runs_everything(self):
        files = rows(*(f"z/{i}" for i in range(300)))
        self.assertAllTrue({"x": ["a/**"]}, event="push", compare={"status": "ahead", "files": files})

    def test_pr_list_at_limit_runs_everything(self):
        self.assertAllTrue({"x": ["a/**"]}, pr_files=rows(*(f"z/{i}" for i in range(3000))))

    def test_failed_read_runs_everything_with_warning(self):
        proc = self.assertAllTrue({"x": ["a/**"]}, fail=True)
        self.assertIn("::warning::changed paths unknown", proc.stdout)

    # --- invalid filters stop the step -------------------------------------------------

    def assertRejects(self, filters, fragment):
        proc, changes, _ = self.run_step(filters, pr_files=rows("a"))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(fragment, proc.stdout + proc.stderr)
        self.assertIsNone(changes)

    def test_rejects_malformed_json(self):
        self.assertRejects("{nope", "filters is not valid JSON")

    def test_rejects_empty_object(self):
        self.assertRejects("{}", "non-empty JSON object")

    def test_rejects_bad_name(self):
        self.assertRejects({"a b": ["x"]}, "filter name")

    def test_rejects_empty_pattern_list(self):
        self.assertRejects({"x": []}, "non-empty list")

    def test_rejects_bare_bang(self):
        self.assertRejects({"x": ["!"]}, "non-empty list")

    def test_rejects_negation_only_list(self):
        # GitHub: a path with `!` needs at least one path without it.
        self.assertRejects({"x": ["!docs/**"]}, "at least one pattern without '!'")
        self.assertRejects({"x": ["!a/**", "!b/**"]}, "at least one pattern without '!'")

    def test_rejects_unclosed_bracket(self):
        self.assertRejects({"x": ["a[0-9"]}, "[] takes")

    def test_rejects_leading_quantifier(self):
        self.assertRejects({"x": ["?a"]}, "no preceding character")


if __name__ == "__main__":
    unittest.main()
