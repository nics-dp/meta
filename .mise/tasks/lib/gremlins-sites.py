#!/usr/bin/env python3
"""Write one site log per source file from a gremlins JSON report, in the form
quality_mutate_judge and mutate-waive.py read.

    gremlins-sites.py <report.json> <module dir> <logs> <label> [<all.json>]

A mutant's file is named from the module root by its ID; <label> goes in front
of that name, both in the log lines and under <logs>, where the log of
<label>a/b.go is <logs>/<label>a/b.go.log. Each line is

    <STATUS> <file>:<line> <original> -> <mutant>

with the mutant spelled as its operators, which is how a `mutate:equivalent`
waiver names it, and the log ends with a Total line.

    KILLED     the tests failed, ran past their timeout, or went over the
               memory limit that other mutants of the package stayed under
    SURVIVED   the tests that reach it passed
    UNCOVERED  no test reaches it
    ERRORED    gremlins has no verdict: the tests failed before they reached
               the mutant, never got to run in the time their build is given,
               or go over the memory limit whatever the mutant. Also a mutant
               a //nomutant directive left out: that names no mutation, needs
               no reason and never goes stale, so it is no waiver
    ELSEWHERE  the mutant is another shard's. Only for a file that holds a
               waiver, from <all.json>, a dry run of the whole module: without
               it a waiver would read as stale in every shard but one. One no
               test reaches is UNCOVERED here too, as its waiver is stale
               whichever shard has it, but only its own shard's Total counts it

A mutant that was not run by design (one that does not compile) is left out. <logs>/unjudged gets one line per ERRORED
mutant with gremlins' reason. Exits 2 when the unmutated tests failed, after
printing which.
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

STATUS = {
    "KILLED": "KILLED",
    "RUN TIMED OUT": "KILLED",
    "LIVED": "SURVIVED",
    "NOT COVERED": "UNCOVERED",
    "TIMED OUT": "ERRORED",
    "ERRORED": "ERRORED",
    "FLAKY": "ERRORED",
}
UNTESTED = {"SKIPPED", "NOT VIABLE", "EQUIVALENT"}

# The report names a mutant's type and place, not its operator: gremlins'
# internal/engine/mappings.go. REMOVE_SELF_ASSIGNMENTS always leaves a plain =.
SWAPS = {
    "ARITHMETIC_BASE": {"+": "-", "-": "+", "*": "/", "/": "*", "%": "*"},
    "CONDITIONALS_BOUNDARY": {">": ">=", ">=": ">", "<": "<=", "<=": "<"},
    "CONDITIONALS_NEGATION": {"==": "!=", "!=": "==", ">": "<=", "<=": ">", "<": ">=", ">=": "<"},
    "INCREMENT_DECREMENT": {"++": "--", "--": "++"},
    "INVERT_ASSIGNMENTS": {"+=": "-=", "-=": "+=", "*=": "/=", "/=": "*=", "%=": "*="},
    "INVERT_BITWISE": {"&": "|", "|": "&", "^": "&", "&^": "&", "<<": ">>", ">>": "<<"},
    "INVERT_BITWISE_ASSIGNMENTS": {"&=": "|=", "|=": "&=", "^=": "&=", "&^=": "&=", "<<=": ">>=", ">>=": "<<="},
    "INVERT_LOGICAL": {"&&": "||", "||": "&&"},
    "INVERT_LOOP_CONTROL": {"break": "continue", "continue": "break"},
    "INVERT_NEGATIVES": {"-": "+"},
}


def mutations(report):
    for file in report["files"]:
        for mutant in file["mutations"]:
            yield mutant["id"].split(":", 1)[0], mutant


def left_out(mutant):
    return mutant["status"] in UNTESTED and mutant.get("reason") != "suppressed"


def describe(mutant, lines):
    text = lines[mutant["line"] - 1]
    original = text[mutant["column"] - 1 : mutant["end_column"] - 1].decode("utf-8", "replace")
    if mutant["type"] == "REMOVE_SELF_ASSIGNMENTS":
        return f"{original} -> ="
    # A type this table does not know still has a name to report it by.
    return f"{original} -> {SWAPS.get(mutant['type'], {}).get(original, mutant['type'])}"


def main(argv):
    if len(argv) not in (5, 6):
        print("usage: gremlins-sites.py <report.json> <module dir> <logs> <label> [<all.json>]", file=sys.stderr)
        return 1
    module, logs, label = Path(argv[2]), Path(argv[3]), argv[4]
    report = json.loads(Path(argv[1]).read_text())
    if report["baseline"]["status"] == "failed":
        print(f"gremlins: the unmutated tests failed: {report['baseline'].get('reason', '')}")
        return 2

    # Tests that a verdict shows to fit the memory limit go over it only because
    # of the mutant, such as a loop that appends forever.
    fits = {m["package"] for _, m in mutations(report) if m["status"] in ("KILLED", "RUN TIMED OUT", "LIVED")}
    sites = defaultdict(list)  # file -> [(line, column, status, mutant)]
    mine = set()
    for file, mutant in mutations(report):
        mine.add(mutant["id"])
        if not left_out(mutant):
            status = STATUS.get(mutant["status"], "ERRORED")
            if mutant.get("reason") == "memory_limit" and mutant["package"] in fits:
                status = "KILLED"
            sites[file].append((mutant["line"], mutant["column"], status, mutant))
    sources = {}

    def source(file):
        if file not in sources:
            sources[file] = (module / file).read_bytes()
        return sources[file]

    if len(argv) == 6:
        for file, mutant in mutations(json.loads(Path(argv[5]).read_text())):
            if mutant["id"] not in mine and not left_out(mutant) and b"mutate:equivalent" in source(file):
                status = "UNCOVERED" if mutant["status"] == "NOT COVERED" else "ELSEWHERE"
                sites[file].append((mutant["line"], mutant["column"], status, mutant))

    unjudged = []
    for file, found in sites.items():
        lines = source(file).split(b"\n")
        count = Counter(status for _, _, status, mutant in found if mutant["id"] in mine)
        out = []
        # The ID last, so every shard lists two mutants of one place alike.
        for line, _, status, mutant in sorted(found, key=lambda site: (*site[:2], site[3]["id"])):
            site = f"{label}{file}:{line} {describe(mutant, lines)}"
            out.append(f"{status:<9} {site}")
            if status == "ERRORED":
                why = " ".join(filter(None, (mutant["status"], mutant.get("reason"), mutant.get("reason_detail"))))
                if mutant.get("reason") == "suppressed":
                    why = "left out by a //nomutant directive; use mutate:equivalent instead"
                unjudged.append(f"{site}: {' '.join(why.split())}")
        killed, survived, uncovered = count["KILLED"], count["SURVIVED"], count["UNCOVERED"]
        judged = killed + survived
        score = f"{100 * killed / judged:.1f}%" if judged else "n/a"
        out.append(f"Total {killed:9} {survived:9} {uncovered:9} {judged + uncovered:9} {score:>7}")
        log = logs / f"{label}{file}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("\n".join(out) + "\n")
    with (logs / "unjudged").open("a") as handle:
        handle.writelines(f"{line}\n" for line in unjudged)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
