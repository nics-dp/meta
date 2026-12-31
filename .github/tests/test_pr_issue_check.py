"""Exercise the guard step of pr-issue-check with the author of the pull request."""

import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/pr-issue-check.yml"
STEPS = re.split(r"\n      - ", WORKFLOW.read_text().split("    steps:\n", 1)[1])


def guard_index():
    found = [i for i, step in enumerate(STEPS) if "        id: guard\n" in step]
    assert len(found) == 1
    return found[0]


class GuardTests(unittest.TestCase):
    def guard(self, login, kind):
        step = STEPS[guard_index()]
        self.assertIn(
            "AUTHOR_LOGIN: ${{ github.event.pull_request.user.login }}\n", step
        )
        self.assertIn("AUTHOR_TYPE: ${{ github.event.pull_request.user.type }}\n", step)
        with tempfile.TemporaryDirectory(prefix="pr-issue-check.") as root:
            output, summary = Path(root, "output"), Path(root, "summary")
            output.touch()
            summary.touch()
            subprocess.run(
                [
                    "bash",
                    "-e",
                    "-c",
                    textwrap.dedent(step.split("        run: |\n", 1)[1]),
                ],
                env={
                    "PATH": os.environ["PATH"],
                    "EVENT_NAME": "pull_request",
                    "BASE_REF": "dev",
                    "ENFORCE_BASE": "dev",
                    "HEAD_REPO": "example/repo",
                    "THIS_REPO": "example/repo",
                    "AUTHOR_LOGIN": login,
                    "AUTHOR_TYPE": kind,
                    "GITHUB_OUTPUT": str(output),
                    "GITHUB_STEP_SUMMARY": str(summary),
                },
                check=True,
            )
            return output.read_text(), summary.read_text()

    def assert_skipped(self, login, kind):
        output, summary = self.guard(login, kind)
        self.assertEqual(output, "run=false\n")
        title, _, body = summary.partition("\n")
        self.assertIn("skipped", title)
        self.assertIn("PR 由自動化帳號開立,所以沒有檢查", body)

    def test_bot_author_is_skipped(self):
        self.assert_skipped("renovate[bot]", "Bot")

    def test_machine_account_is_skipped(self):
        self.assert_skipped("nics-dp-bot", "User")

    def test_other_authors_are_checked(self):
        for login in ("octocat", "nics-dp-bot2", "my-nics-dp-bot"):
            with self.subTest(login=login):
                self.assertEqual(self.guard(login, "User"), ("run=true\n", ""))

    def test_every_later_step_obeys_the_guard(self):
        later = STEPS[guard_index() + 1 :]
        self.assertTrue(later)
        for step in later:
            with self.subTest(step=step.splitlines()[0]):
                self.assertRegex(
                    step, r"(?m)^        if: .*steps\.guard\.outputs\.run == 'true'"
                )


if __name__ == "__main__":
    unittest.main()
