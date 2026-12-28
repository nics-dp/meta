"""Run the py:audit atom against a stub pip-audit that replays a canned report.

Run with: python3 .github/tests/test_py_audit.py
The stub writes the canned JSON report when asked for one and records the
arguments of every other call, so each case asserts what gets ignored. The plain
audit and the one with ignores exit with the codes the case sets.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / ".mise/tasks/py/audit"
STUB = """#!/usr/bin/env bash
if [ "$1" = python ]; then
  shift
  exec "$STUB_PYTHON" "$@"
fi
if [ "$2" = --format ]; then
  cat "$STUB_REPORT" > "$5"
  exit 1
fi
echo "$*" >> "$STUB_ARGS"
[ "$#" -gt 1 ] && exit "$STUB_IGNORED_RC"
exit "$STUB_RC"
"""


def vuln(id, fix_versions, aliases=()):
    return {
        "id": id,
        "fix_versions": fix_versions,
        "aliases": list(aliases),
        "description": "",
    }


def run_atom(report, rc=1, ignored_rc=0):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "runner").write_text(STUB)
        (tmp / "runner").chmod(0o755)
        (tmp / "report").write_text(report)
        env = dict(
            os.environ,
            PY_RUNNER=str(tmp / "runner"),
            STUB_PYTHON=sys.executable,
            STUB_REPORT=str(tmp / "report"),
            STUB_RC=str(rc),
            STUB_IGNORED_RC=str(ignored_rc),
            STUB_ARGS=str(tmp / "args"),
        )
        result = subprocess.run(
            ["bash", str(ATOM)], check=False, env=env, capture_output=True, text=True
        )
        calls = (tmp / "args").read_text().splitlines()
    return result, calls


def report(*packages):
    return json.dumps(
        {
            "dependencies": [
                {"name": n, "version": "1", "vulns": v} for n, v in packages
            ],
            "fixes": [],
        }
    )


class PyAuditTests(unittest.TestCase):
    def test_passes_when_no_advisory_has_a_fix(self):
        result, calls = run_atom(
            report(("pillow", [vuln("CVE-2026-137940", [], ["GHSA-rr9w-vmjp-9cg9"])]))
        )
        self.assertEqual(
            calls, ["pip-audit", "pip-audit --ignore-vuln CVE-2026-137940"]
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("::warning::no published fix for CVE-2026-137940", result.stdout)

    def test_fails_on_an_advisory_with_a_fix_beside_one_without(self):
        result, calls = run_atom(
            report(
                ("pillow", [vuln("CVE-2026-137940", [])]),
                ("filelock", [vuln("CVE-2026-144352", ["4.3.0"])]),
            ),
            ignored_rc=1,
        )
        self.assertEqual(
            calls, ["pip-audit", "pip-audit --ignore-vuln CVE-2026-137940"]
        )
        self.assertEqual(result.returncode, 1)

    def test_id_with_a_fix_in_another_package_still_gates(self):
        result, calls = run_atom(
            report(
                ("a", [vuln("CVE-2026-1", [], ["GHSA-aaaa-bbbb-cccc"])]),
                ("b", [vuln("PYSEC-2026-1", ["2.0"], ["GHSA-aaaa-bbbb-cccc"])]),
            )
        )
        self.assertEqual(calls, ["pip-audit"])
        self.assertEqual(result.returncode, 1)

    def test_unreadable_report_ignores_nothing(self):
        for text in (
            "",
            "not json",
            '{"dependencies": [{"vulns": [{"id": "CVE-2026-1"}]}]}',
        ):
            with self.subTest(text=text):
                result, calls = run_atom(text)
                self.assertEqual(calls, ["pip-audit"])
                self.assertEqual(result.returncode, 1)

    def test_clean_audit_runs_once(self):
        result, calls = run_atom("", rc=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ["pip-audit"])


if __name__ == "__main__":
    unittest.main()
