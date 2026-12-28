#!/usr/bin/env python3
"""Write one site log per source file from the results mutmut left in its
mutants directory, in the form quality_mutate_judge and mutate-waive.py read.

    mutmut-sites.py <project> <mutants> <lcov> <logs> <exit> <file>...

Run from anywhere; every <file> is named from <project>, and its log is
<logs>/<file>.log. <exit> is mutmut's own exit status, or `untested` when it
stopped because no test calls any function of these files. Each line is

    <STATUS> <file>:<line> <original> -> <mutant>

or `delete <original>`, the smallest run of tokens the mutant changes, on the
line where that run starts. A `mutate:equivalent` waiver names it the same way,
so a double quote is written as a single one. The log ends with a Total line.

    KILLED     a test failed, or ran past its timeout
    SURVIVED   the tests that call the function passed, and <lcov> does not say
               the line is never run
    UNCOVERED  no test runs the line
    ERRORED    no verdict: the test run crashed or never ran, or mutmut knows no
               test for a line <lcov> says the tests run. It matches a call by
               module name, so a file loaded under another name ends up here

<logs>/unjudged gets one line per file and cause of its ERRORED mutants.
"""
import ast
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

# mutmut's stats.py: the status of each exit code it records. 3 is pytest's
# internal error, which a mutant caused: the clean run had none. 5 and 33 are
# "no tests"; the rest of the first line is a failing run and its timeouts.
KILLED = {1, 3, 24, -24, 36, 152, 255}
TIMEOUT = {24, -24, 36, 152, 255}
NO_TESTS = 33
UNCOVERED = {5, NO_TESTS}
SURVIVED = 0
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)

LONGEST = 80
TOKEN = re.compile(r"\"\"|''|\d[\w.]*|\w+|\*\*=|//=|<<=|>>=|->|\*\*|//|<<|>>|[-+*/%&|^@<>=!:]=|\s+|.", re.S)


def clip(text):
    text = " ".join(text.split()).replace('"', "'")
    return text if len(text) <= LONGEST else text[: LONGEST - 3] + "..."


def difference(original, mutant):
    """(offset in original, description) of what turns one text into the other."""
    a, b = TOKEN.findall(original), TOKEN.findall(mutant)
    shortest = min(len(a), len(b))
    start = 0
    while start < shortest and a[start] == b[start]:
        start += 1
    end = 0
    while end < shortest - start and a[-1 - end] == b[-1 - end]:
        end += 1
    if start + end == len(b):
        # Only a deletion: of `f(x.y, x)` -> `f(x)` name `x.y,`, not `.y, x`.
        while start and a[start - 1] == a[-1 - end] and not re.match(r"[\w'\"(\[{]", a[start]):
            start, end = start - 1, end + 1
    elif not "".join(a[start : len(a) - end]).strip():
        # Only an insertion: name what it follows as well.
        while start and not a[start - 1].strip():
            start -= 1
        start -= 1 if start else 0
    gone, new = "".join(a[start : len(a) - end]), "".join(b[start : len(b) - end])
    offset = len("".join(a[:start])) + len(gone) - len(gone.lstrip())
    return offset, f"{clip(gone)} -> {clip(new)}" if new.strip() else f"delete {clip(gone)}"


def read_hits(lcov):
    """{file: {line: times run}}"""
    hits = defaultdict(dict)
    file = ""
    for row in lcov.read_text().splitlines():
        if row.startswith("SF:"):
            file = row[3:]
        elif row.startswith("DA:"):
            line, count = row[3:].split(",")[:2]
            hits[file][int(line)] = int(count)
    return hits


def statement_starts(source):
    """{line: first line of the innermost statement on it}: coverage.py counts a
    statement at its first line only. A def counts as run once it is imported,
    so its parameters go by the first statement of the body, and one with its
    body on the same line has no line that tells: 0."""
    starts = {}
    statements = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.stmt)]
    for node in sorted(statements, key=lambda node: (node.lineno, -node.end_lineno)):
        counted = node.lineno
        if isinstance(node, FUNCTION):
            counted = node.body[1 if ast.get_docstring(node) is not None and len(node.body) > 1 else 0].lineno
        for line in range(node.lineno, node.end_lineno + 1):
            starts[line] = counted
    for node in statements:
        if isinstance(node, FUNCTION) and starts[node.lineno] == node.lineno:
            starts[node.lineno] = 0
    return starts


def sites(source, mutated, spans, meta):
    """(line, description, exit code) of each mutant of one file."""
    # Not splitlines: it also breaks at a U+2028 inside a string literal.
    lines = mutated.split("\n")

    def text(function):
        first, last = spans[function]
        return "\n".join(lines[first - 1 : last]).split(function, 1)[1]

    line_offsets = [0]
    for row in source.split("\n"):
        line_offsets.append(line_offsets[-1] + len(row) + 1)
    for key, code in meta["exit_code_by_key"].items():
        mutant = key.rpartition(".")[2]
        function = mutant.rpartition("__mutmut_")[0]
        original = text(f"{function}__mutmut_orig")
        offset, description = difference(original, text(mutant))
        # The function's place in the source, among others of the same text.
        name = function.rpartition("ǁ")[2] if "ǁ" in function else function[2:]
        row, column = meta["source_span_by_key"][key][:2]
        at = line_offsets[row - 1] + column
        body = source.rfind(name + original, 0, at + len(name + original))
        line = source.count("\n", 0, body + len(name) + offset) + 1 if body >= 0 else row
        yield line, description, code


def why(code, status):
    if code in UNCOVERED:
        return "tests run the line, but mutmut saw none of them call the function"
    if code is None:
        return f"not run, mutmut exited {status}"
    if code < 0:
        return f"the test run died of signal {-code}"
    return f"the test run ended with status {code}"


def main(argv):
    project, mutants, lcov, logs, status = *map(Path, argv[1:5]), argv[5]
    hits = read_hits(lcov)
    unjudged = []
    totals = Counter()
    for file in argv[6:]:
        meta_path = mutants / f"{file}.meta"
        source = (project / file).read_text(encoding="utf-8")
        mutated, spans, meta = source, {}, {"exit_code_by_key": {}}
        if any(isinstance(node, FUNCTION) for node in ast.walk(ast.parse(source))):
            if not meta_path.is_file():
                unjudged.append(f"{file}: mutmut made no mutants, it exited {status}")
                continue
            mutated = (mutants / file).read_text(encoding="utf-8")
            if mutated == source:
                # It writes its imports into every file it can parse.
                unjudged.append(f"{file}: mutmut could not parse it")
                continue
            meta = json.loads(meta_path.read_text())
            spans = json.loads((mutants / f"{file}.spans").read_text())["spans"]
        starts = statement_starts(source)
        count, errors, out = Counter(), defaultdict(list), []
        for line, description, code in sorted(sites(source, mutated, spans, meta), key=lambda site: site[0]):
            if code in KILLED:
                verdict = "KILLED"
                totals["timeout"] += code in TIMEOUT
            else:
                runs = hits[file].get(starts.get(line, line))
                code = NO_TESTS if status == "untested" else code
                if (code in UNCOVERED and not runs) or (code == SURVIVED and runs == 0):
                    verdict = "UNCOVERED"
                elif code == SURVIVED:
                    verdict = "SURVIVED"
                else:
                    verdict = "ERRORED"
                    errors[why(code, status)].append(line)
            count[verdict] += 1
            out.append(f"{verdict:<9} {file}:{line} {description}")
        for cause, at in errors.items():
            where = ", ".join(map(str, sorted(set(at))[:10]))
            unjudged.append(f"{file}: {len(at)} mutant(s) without a verdict, {cause} (line {where})")
        killed, survived, uncovered = count["KILLED"], count["SURVIVED"], count["UNCOVERED"]
        judged = killed + survived
        score = f"{100 * killed / judged:.1f}%" if judged else "n/a"
        out.append(f"Total {killed:9} {survived:9} {uncovered:9} {judged + uncovered:9} {score:>7}")
        log = logs / f"{file}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("\n".join(out) + "\n", encoding="utf-8")
        totals += count
    (logs / "unjudged").write_text("".join(f"{line}\n" for line in unjudged), encoding="utf-8")
    print(
        f"mutmut: {totals['KILLED']} killed ({totals['timeout']} by timeout), {totals['SURVIVED']} survived, "
        f"{totals['UNCOVERED']} not reached by a test, {totals['ERRORED']} without a verdict"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
