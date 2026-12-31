"""Run quality-report.yml's inline report builder on canned reports.

Run with: python3 .github/tests/test_quality_report.py
A stub gh answers the job list. Whether the issue is opened, kept or closed
depends on the `findings` output, so each case checks that count and what the
issue body names.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"


def run_block(workflow, step):
    text = (WORKFLOWS / workflow).read_text()
    body = text.split(f"      - name: {step}\n", 1)[1].split("        run: |\n", 1)[1]
    lines = []
    for line in body.splitlines(keepends=True):
        if line.strip() and not line.startswith("          "):
            break
        lines.append(line)
    return textwrap.dedent("".join(lines))


CRAP = """### CRAP (threshold 30)
CRAP Report
===========
Function    Namespace    CC    Cov%     CRAP
--------------------------------------------
{table}
{{:entries [
{entries}
]}}
"""


def crap(*rows):
    return CRAP.format(
        table="\n".join(f"{n}  {ns}  {cc}  {cov:.1f}%  {s:.1f}" for n, ns, cc, cov, s in rows),
        entries="\n".join(
            f'  {{:name "{n}", :namespace "{ns}", :complexity {cc}, :coverage {cov}, :crap {s}}}'
            for n, ns, cc, cov, s in rows
        ),
    )


def mutation(*lines):
    return "### Mutation testing\n" + "\n".join(lines) + "\n"


class QualityReportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def upload(self, name, report):
        """Name the report file as mise-task.yml does; None is a task that left no report."""
        source = self.tmp / "quality-report.txt"
        if report is not None:
            source.write_text(report)
        subprocess.run(
            ["bash", "-euc", run_block("mise-task.yml", "Name quality report")],
            env=dict(os.environ, NAME=name, RUNNER_TEMP=str(self.tmp), GITHUB_OUTPUT=str(self.tmp / "o")),
            check=True,
        )
        (self.tmp / "quality-reports").mkdir(exist_ok=True)
        for f in self.tmp.glob("quality-report-*.txt"):
            f.rename(self.tmp / "quality-reports" / f.name)

    def build(self, *jobs, unfinished=()):
        """jobs: (name, conclusion); a name starting with "caller" is the full one the API lists.
        Returns the findings count and the issue body, or the error with a job unfinished."""
        listed = [
            {"name": n if n.startswith("caller") else f"{n} / {n}", "status": "completed", "conclusion": c,
             "html_url": "https://x.invalid/job"}
            for n, c in jobs
        ]
        for name in (*unfinished, "report"):
            listed.append({"name": f"{name} / {name}", "status": "in_progress", "conclusion": None, "html_url": ""})
        (self.tmp / "jobs.json").write_text(json.dumps([{"jobs": listed}]))
        (self.tmp / "gh").write_text(f'#!/bin/sh\ncat "{self.tmp}/jobs.json"\n')
        (self.tmp / "gh").chmod(0o755)
        env = dict(
            os.environ,
            PATH=f"{self.tmp}{os.pathsep}{os.environ['PATH']}",
            RUNNER_TEMP=str(self.tmp),
            GITHUB_SERVER_URL="https://github.com",
            GITHUB_REPOSITORY="nics-dp/x",
            GITHUB_RUN_ID="1",
            GITHUB_SHA="abc",
            GITHUB_WORKFLOW="quality-scan",
            GITHUB_STEP_SUMMARY=str(self.tmp / "summary.md"),
            GITHUB_OUTPUT=str(self.tmp / "output"),
        )
        script = run_block("quality-report.yml", "Build report")
        r = subprocess.run([sys.executable, "-I", "-c", script], env=env, capture_output=True, text=True, check=False)
        if unfinished:
            self.assertEqual(r.returncode, 1, r.stderr)
            return r.stderr
        self.assertEqual(r.returncode, 0, r.stderr)
        findings = re.findall(r"^findings=(\d+)$", (self.tmp / "output").read_text(), re.MULTILINE)[-1]
        return int(findings), (self.tmp / "quality-issue.md").read_text()

    def test_score_that_rounds_to_the_threshold(self):
        self.upload("Go CRAP", crap(("Over", "m/a", 10, 41.5, 30.0359), ("Equal", "m/a", 5, 0.0, 30.0)))
        findings, body = self.build(("Go CRAP", "failure"))
        self.assertEqual(findings, 1)
        self.assertIn("| 30.0359 | `Over` | `m/a` | 10 | 41.5% | Go CRAP |", body)
        self.assertNotIn("`Equal`", body)

    def test_survivor_paths_and_a_function_called_total(self):
        self.upload("Go Mutation 0/2", mutation(
            "== my dir/a b.go (exit 3)", "SURVIVED my dir/a b.go:2 != -> ==",
            "Total  m/a  3  1  0", "Total  7  1  2  10"))
        findings, body = self.build(("Go Mutation 0/2", "failure"))
        self.assertEqual(findings, 1)
        self.assertIn("- `my dir/a b.go`（1）：`:2` `!= -> ==`", body)
        self.assertIn("存活 1、killed 7、沒有測試走到 2", body)

    def test_survivors_over_the_issue_limit_keep_every_file(self):
        lines = [f"SURVIVED {name}.py:{n} 'some longer text' -> 'XXsome longer textXX'"
                 for name, count in (("big", 1200), ("mid", 300), ("small", 2)) for n in range(count)]
        self.upload("Py Mutation", mutation(*lines))
        findings, body = self.build(("Py Mutation", "failure"))
        self.assertEqual(findings, 1502)
        self.assertLessEqual(len(body), 60001)
        self.assertIn("- `big.py`（1200）\n", body)
        self.assertIn("- `mid.py`（300）：`:0` ", body)
        self.assertIn("- `small.py`（2）：`:0` ", body)
        self.assertIn("只有數量的檔案放不進 issue", body)
        self.assertNotIn("內容超過 issue 長度上限", body)

    def test_names_with_a_slash_or_non_ascii_keep_their_own_report(self):
        self.upload("後端 / Mutation 0/2", mutation("SURVIVED a.go:1 0 -> 1"))
        self.upload("前端 / Mutation 0/2", mutation("SURVIVED b.ts:1 0 -> 1"))
        findings, body = self.build(("後端 / Mutation 0/2", "failure"), ("前端 / Mutation 0/2", "failure"))
        self.assertEqual(findings, 2)
        self.assertIn("`a.go`", body)
        self.assertIn("`b.ts`", body)

    def test_job_without_results_is_never_clean(self):
        self.upload("Crashed", None)
        self.upload("Cut short", "== a.go (exit 0)\n")
        self.upload("Empty shard", None)
        findings, body = self.build(
            ("Crashed", "failure"), ("Cut short", "cancelled"), ("Never uploaded", "success"), ("Empty shard", "success"))
        self.assertEqual(findings, 3)
        self.assertIn("[Crashed](https://x.invalid/job)：failure，沒有結果", body)
        self.assertIn("[Cut short](https://x.invalid/job)：cancelled，只有部分結果", body)
        self.assertIn("[Never uploaded](https://x.invalid/job)：success，沒有結果", body)
        self.assertNotIn("[Empty shard]", body)

    def test_a_scan_the_report_did_not_wait_for_stops_it(self):
        self.upload("Go CRAP", crap(("Fine", "m/a", 1, 100.0, 1.0)))
        error = self.build(("Go CRAP", "success"), unfinished=["Go Mutation 0/2"])
        self.assertIn("not completed: Go Mutation 0/2 / Go Mutation 0/2", error)
        self.assertFalse((self.tmp / "quality-issue.md").exists())

    def test_projects_with_the_same_path_keep_their_own_survivors(self):
        jobs = ["Backend Mutation 0/2", "Backend Mutation 1/2", "CLI Mutation"]
        for line, name in enumerate(jobs, 1):
            self.upload(name, mutation(f"SURVIVED a.go:{line} 0 -> 1"))
        _, body = self.build(*((name, "failure") for name in jobs))
        self.assertIn("### Backend Mutation\n\n- `a.go`（2）：`:1` `0 -> 1`、`:2` `0 -> 1`\n\n"
                      "### CLI Mutation\n\n- `a.go`（1）：`:3` `0 -> 1`\n", body)

    def test_skipped_job_is_not_clean(self):
        findings, body = self.build(("caller", "skipped"))
        self.assertEqual(findings, 1)
        self.assertIn("[caller](https://x.invalid/job)：skipped，沒有結果", body)

    def test_job_without_a_report_does_not_take_another_jobs(self):
        self.upload("Mutation 0/2", mutation("SURVIVED b.ts:1 0 -> 1"))
        findings, body = self.build(
            ("caller a / 後端 / Mutation 0/2", "success"), ("caller b / Mutation 0/2", "failure"))
        self.assertEqual(findings, 2)
        self.assertIn("- `b.ts`（1）：`:1` `0 -> 1`\n", body)
        self.assertIn("[caller a / 後端 / Mutation 0/2](https://x.invalid/job)：success，沒有結果", body)
        findings, body = self.build(("caller a / Mutation 0/2", "success"), ("caller b / Mutation 0/2", "success"))
        self.assertEqual(findings, 2)
        self.assertNotIn("`b.ts`", body)

    def test_failed_crapper_does_not_report_the_previous_scores(self):
        (self.tmp / ".metrics").mkdir()
        (self.tmp / ".metrics/crap.edn").write_text(crap(("Old", "m/a", 9, 0.0, 90.0)))
        report = self.tmp / "quality-report.txt"
        script = (
            f'set -euo pipefail; source "{ROOT}/.mise/tasks/lib/quality-tools"; '
            "quality_crapper() { echo partial; return 1; }; quality_crap_score go:crap 30 '' a.go"
        )
        r = subprocess.run(["bash", "-c", script], cwd=self.tmp, capture_output=True, text=True, check=False,
                           env=dict(os.environ, QUALITY_REPORT=str(report), GITHUB_STEP_SUMMARY=str(self.tmp / "s")))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(report.read_text(), "### CRAP (threshold 30)\npartial\n")

    def test_rerun_without_a_report_replaces_the_previous_one(self):
        self.upload("Go CRAP", crap(("Old", "m/a", 9, 0.0, 90.0)))
        self.upload("Go CRAP", None)
        _, body = self.build(("Go CRAP", "failure"))
        self.assertNotIn("`Old`", body)
        self.assertIn("沒有結果", body)

    def test_shards_share_a_stale_waiver_but_projects_do_not(self):
        jobs = [f"{project} Mutation {k}/2" for project in ("Backend", "CLI") for k in range(2)]
        for name in jobs:
            self.upload(name, mutation('STALE     a.go:4 "> -> >=": no site', "Total 1 0 0 1"))
        findings, body = self.build(*((name, "failure") for name in jobs))
        self.assertEqual(findings, 2)
        self.assertEqual(body.count("STALE "), 2)
        self.assertNotIn("只有部分結果", body)

    def chat(self):
        return (self.tmp / "quality-chat.txt").read_text()

    def test_chat_names_the_checks_that_did_not_finish(self):
        self.upload("Go Mutation 0/2", mutation("== m/a (exit 2)"))
        self.upload("Go Mutation 1/2", mutation("== m/a (exit 2)"))
        self.upload("Node Mutation", mutation("== a.ts (exit 3)", "SURVIVED a.ts:1 + -> -", "Total 5 1 0"))
        self.upload("Py CRAP", None)
        _, body = self.build(*((n, "failure") for n in ("Go Mutation 0/2", "Go Mutation 1/2", "Node Mutation", "Py CRAP")))
        self.assertEqual(self.chat(), "\n⚠️ 沒跑完，結果不完整：Go Mutation、Py CRAP\n• 故意改壞程式，測試卻沒發現：1 處")
        self.assertIn("| Go Mutation | ⚠️ 有檔案沒有結果、存活 0、", body)

    def test_chat_names_a_go_check_whose_tool_broke(self):
        self.upload("Go Mutation", mutation("UNREADABLE m/a: gremlins exited 2 without a verdict; see the job log"))
        self.build(("Go Mutation", "failure"))
        self.assertEqual(self.chat(), "\n⚠️ 沒跑完，結果不完整：Go Mutation")

    def test_chat_counts_what_to_look_at(self):
        self.upload("Go CRAP", crap(("Over", "m/a", 10, 0.0, 110.0)))
        self.upload("Go Mutation", mutation("== a.go (exit 3)", "STALE a.go:3 no such mutant", "Total 5 0 0"))
        self.build(("Go CRAP", "failure"), ("Go Mutation", "failure"))
        self.assertEqual(self.chat(), "\n• 太複雜或測試太少的函式：1 個\n• 其他需要看的：1 項")

    def test_chat_of_a_clean_run(self):
        self.upload("Go Mutation", mutation("== a.go (exit 0)", "Total 5 0 0"))
        self.build(("Go Mutation", "success"))
        self.assertEqual(self.chat(), "：全部通過")

    def test_skipped_files_are_listed_but_are_not_findings(self):
        self.upload("Go Mutation", mutation("== web/embed.go SKIPPED: package uses //go:embed", "Total 0 0 0 0"))
        findings, body = self.build(("Go Mutation", "success"))
        self.assertEqual(findings, 0)
        self.assertIn("- `web/embed.go`：package uses //go:embed", body)


if __name__ == "__main__":
    unittest.main()
