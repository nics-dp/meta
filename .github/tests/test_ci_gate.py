"""Run ci-gate's "Evaluate job results" step against the results a caller can hand it.

Run with: python3 .github/tests/test_ci_gate.py
The test pulls the step's `run:` script out of ci-gate.yml and runs it under bash
with the step's env, so the cases exercise the script the runner executes: every
needed job succeeded; a failure or cancellation; a skip the caller planned and one
it did not; a `planned` entry for a job the gate does not need; a non-boolean
`planned` value; malformed JSON; and an empty `needs` with and without allow-empty.
"""

import json
import os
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


SCRIPT = step_script("ci-gate.yml", "Evaluate job results")


def results(**jobs):
    return json.dumps({job: {"result": r, "outputs": {}} for job, r in jobs.items()})


class GateTest(unittest.TestCase):
    def run_gate(self, needs, planned="{}", allow_empty="false"):
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            env = {
                "PATH": os.environ["PATH"],
                "GATE_NEEDS": needs,
                "GATE_PLANNED": planned,
                "GATE_ALLOW_EMPTY": allow_empty,
                "GITHUB_STEP_SUMMARY": str(summary),
            }
            proc = subprocess.run(
                ["bash", "-c", SCRIPT], env=env, capture_output=True, text=True
            )
            text = summary.read_text() if summary.exists() else ""
        return proc.returncode, proc.stdout + proc.stderr, text

    def assertPasses(self, *args, **kwargs):
        code, out, _ = self.run_gate(*args, **kwargs)
        self.assertEqual(code, 0, out)

    def assertFailsWith(self, fragment, *args, **kwargs):
        code, out, _ = self.run_gate(*args, **kwargs)
        self.assertNotEqual(code, 0, out)
        self.assertIn(fragment, out)

    def test_all_succeeded(self):
        self.assertPasses(results(changes="success", backend="success"))

    def test_failure_fails(self):
        self.assertFailsWith("backend: failure", results(changes="success", backend="failure"))

    def test_cancelled_fails(self):
        self.assertFailsWith("backend: cancelled", results(changes="success", backend="cancelled"))

    def test_planned_skip_passes(self):
        self.assertPasses(
            results(changes="success", backend="skipped"), planned='{"backend": false}'
        )

    def test_unplanned_skip_fails(self):
        # backend skipped because a job it needs failed, not because of a path decision.
        self.assertFailsWith(
            "backend: skipped but planned to run",
            results(changes="success", backend="skipped"),
        )

    def test_skip_planned_to_run_fails(self):
        self.assertFailsWith(
            "backend: skipped but planned to run",
            results(changes="success", backend="skipped"),
            planned='{"backend": true}',
        )

    def test_planned_false_but_ran_passes(self):
        self.assertPasses(results(backend="success"), planned='{"backend": false}')

    def test_planned_false_still_fails_on_failure(self):
        self.assertFailsWith(
            "backend: failure", results(backend="failure"), planned='{"backend": false}'
        )

    def test_stale_planned_entry_fails(self):
        self.assertFailsWith(
            "planned names frontend",
            results(backend="success"),
            planned='{"frontend": false}',
        )

    def test_string_planned_value_fails(self):
        self.assertFailsWith(
            "planned[backend] must be true or false",
            results(backend="skipped"),
            planned='{"backend": "false"}',
        )

    def test_malformed_needs_fails(self):
        self.assertFailsWith("GATE_NEEDS is not valid JSON", "{not json")

    def test_needs_not_object_fails(self):
        self.assertFailsWith("GATE_NEEDS must be a JSON object", "[]")

    def test_missing_result_fails(self):
        self.assertFailsWith("backend: None", json.dumps({"backend": {}}))

    def test_empty_planned_reads_as_no_plan(self):
        # ci-changes failed: its output is empty, the blocks it controls skip.
        code, out, _ = self.run_gate(
            results(changes="failure", backend="skipped"), planned=""
        )
        self.assertNotEqual(code, 0, out)
        self.assertIn("changes: failure", out)
        self.assertIn("backend: skipped but planned to run", out)

    def test_empty_needs_fails_by_default(self):
        self.assertFailsWith("needs no jobs", "{}")

    def test_empty_needs_with_allow_empty_passes(self):
        self.assertPasses("{}", allow_empty="true")

    def test_summary_lists_every_job(self):
        code, out, text = self.run_gate(
            results(changes="success", backend="skipped"), planned='{"backend": false}'
        )
        self.assertEqual(code, 0, out)
        self.assertIn("| `changes` | success | True | ok |", text)
        self.assertIn("| `backend` | skipped | False | ok (not planned) |", text)


if __name__ == "__main__":
    unittest.main()
