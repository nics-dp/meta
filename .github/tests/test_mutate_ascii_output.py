#!/usr/bin/env python3
"""Regression tests for lib/quality-tools quality_ascii_output.

Run with: python3 .github/tests/test_mutate_ascii_output.py

mutator decodes a test run's output as strict UTF-8 and crashes on any other
byte. The wrapped command runs as mutator runs it (a string through /bin/sh
-c); its stdout and stderr come out as printable ASCII, every other byte a
`?`, and its exit status is the command's own, quotes and `$` included.
"""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / ".mise/tasks/lib/quality-tools"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"


def run_wrapped(command):
    wrapped = subprocess.run(
        [BASH, "-c", 'source "$1"; quality_ascii_output "$2"', "bash", str(LIB), command],
        capture_output=True, text=True, check=True,
    ).stdout.rstrip("\n")
    return subprocess.run(["/bin/sh", "-c", wrapped], capture_output=True)


class AsciiOutputTest(unittest.TestCase):
    def test_non_ascii_bytes_become_question_marks(self):
        result = run_wrapped(r"printf 'a\232b\n'; printf 'c\344\270\255\n' >&2")
        self.assertEqual(result.stdout, b"a?b\nc???\n")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.returncode, 0)

    def test_exit_status_is_the_command_s_own(self):
        self.assertEqual(run_wrapped("echo x; exit 3").returncode, 3)
        self.assertEqual(run_wrapped("false").returncode, 1)

    def test_quotes_and_dollar_survive(self):
        result = run_wrapped("""v='a b'; echo "$v" 'it''s' "\\$HOME" """)
        self.assertEqual(result.stdout, b"a b its $HOME\n")


if __name__ == "__main__":
    unittest.main()
