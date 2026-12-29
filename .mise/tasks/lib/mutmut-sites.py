#!/usr/bin/env python3
"""Write one site log per source file from the results mutmut left in its
mutants directory, in the form quality_mutate_judge and mutate-waive.py read.

    mutmut-sites.py <project> <mutants> <lcov> <logs> <exit> <file>...
    mutmut-sites.py --shard <k/n> <project> <mutants> <file>...
    mutmut-sites.py --mine <names> <project> <mutants> <lcov> <logs> <exit> <file>...

Run from anywhere; every <file> is named from <project>, and its log is
<logs>/<file>.log. <exit> is mutmut's own exit status, or `untested` when it
stopped because no test calls any function of these files. Each line is

    <STATUS> <file>:<line> <original> -> <mutant>

or `delete <original>`, the smallest run of tokens the mutant changes, on the
line where that run starts. A `mutate:equivalent` waiver names it the same way,
so a double quote is written as a single one. A long text is cut, and the name
then ends in a mark made from all of it, so that a waiver goes stale when the part
that is not shown changes. The log ends with a Total line.

    KILLED     a test failed, or ran past its timeout
    SURVIVED   the tests that call the function passed, and <lcov> does not say
               the line is never run
    UNCOVERED  no test runs the line
    ELSEWHERE  the mutant is another shard's. Only for a file that holds a
               waiver, which would read as stale in every shard but one without
               it; no Total counts it
    ERRORED    no verdict: the test run crashed or never ran, or mutmut knows no
               test for a line <lcov> says the tests run. It matches a call by
               module name, so a file loaded under another name ends up here

<logs>/unjudged gets one line per file and cause of its ERRORED mutants, and one
for its `pragma: no mutate` comments: mutmut makes no mutant where one says so,
which would get past every check a waiver has to meet.

--shard writes no log. It prints the names mutmut has for the mutants of shard
k of n, for `mutmut run` and, as the lines of <names>, for --mine. The mutants
of all files, sorted, are dealt out in turn, so every shard gets its part of
each function and with it of the time its tests take, and the shards add up to
the whole. Mutants a waiver cannot tell apart, because they make the same change
on the same line, are dealt out as one: which of them it waives depends on which
survived.
"""
import ast
import hashlib
import io
import json
import re
import sys
import tokenize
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

# As mutate-waive.py finds one in a comment.
WAIVER = re.compile(r"#[ \t]*mutate:equivalent")
LONGEST = 80
TOKEN = re.compile(r"\"\"|''|\d[\w.]*|\w+|\*\*=|//=|<<=|>>=|->|\*\*|//|<<|>>|[-+*/%&|^@<>=!:]=|\s+|.", re.S)


def describe(gone, new):
    """The name of a mutant that turns the code <gone> into <new>."""
    texts = [" ".join(text.split()) for text in (gone, new)]
    gone, new = (text if len(text) <= LONGEST else text[: LONGEST - 3] + "..." for text in texts)
    name = (f"{gone} -> {new}" if new else f"delete {gone}").replace('"', "'")
    if [gone, new] == texts:
        return name
    return f"{name} #{hashlib.sha256(repr(texts).encode()).hexdigest()[:6]}"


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
    return offset, describe(gone, new)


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
    statement, an except and a case at its first line only. A def counts as run once it is imported,
    so its parameters go by the first statement of the body, and one with its
    body on the same line has no line that tells: 0."""
    starts, statements = {}, []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.stmt, ast.ExceptHandler)):
            statements.append((node.lineno, node.end_lineno, node))
        elif isinstance(node, ast.match_case):
            statements.append((node.pattern.lineno, node.body[-1].end_lineno, node))
    for first, last, node in sorted(statements, key=lambda statement: (statement[0], -statement[1])):
        counted = first
        if isinstance(node, FUNCTION):
            counted = node.body[1 if ast.get_docstring(node) is not None and len(node.body) > 1 else 0].lineno
        for line in range(first, last + 1):
            starts[line] = counted
    for first, _, node in statements:
        if isinstance(node, FUNCTION) and starts[first] == first:
            starts[first] = 0
    return starts


def comments(source):
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    return [token for token in tokens if token.type == tokenize.COMMENT]


def without_waivers(source):
    """source without its waivers. mutmut drops the comments in the code it
    changes, so a waiver there would be part of the very name it quotes."""
    lines = source.split("\n")
    for comment in comments(source):
        if waiver := WAIVER.search(comment.string):
            row, column = comment.start
            lines[row - 1] = lines[row - 1][: column + waiver.start()].rstrip()
    return "\n".join(lines)


def sites(source, mutated, spans, meta):
    """(line, description, exit code, name) of each mutant of one file."""
    source, mutated = without_waivers(source), without_waivers(mutated)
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
        original, changed = text(f"{function}__mutmut_orig"), text(mutant)
        # The function's place in the source, among others of the same text.
        name = function.rpartition("ǁ")[2] if "ǁ" in function else function[2:]
        row, column, end_row, end_column = meta["source_span_by_key"][key]
        at = line_offsets[row - 1] + column
        if original == changed:
            # 1e+20 plus one is written 1e+20 again.
            same = source[at : line_offsets[end_row - 1] + end_column]
            yield row, describe(same, same), code, key
            continue
        offset, description = difference(original, changed)
        body = source.rfind(name + original, 0, at + len(name + original))
        line = source.count("\n", 0, body + len(name) + offset) + 1 if body >= 0 else row
        yield line, description, code, key


def why(code, status):
    if code in UNCOVERED:
        return "tests run the line, but mutmut saw none of them call the function"
    if code is None:
        return f"not run, mutmut exited {status}"
    if code < 0:
        return f"the test run died of signal {-code}"
    return f"the test run ended with status {code}"


def at_lines(lines):
    return f"(line {', '.join(map(str, sorted(set(lines))[:10]))})"


def pragmas(source):
    """The lines of the comments that keep mutmut from making mutants, by the
    test its pragma_handling.py has for them; what follows (block, start, class)
    only says for how much."""
    return [c.start[0] for c in comments(source) if "# pragma:" in c.string and "no mutate" in c.string]


def read_sites(project, mutants, file, status=None):
    """(source, its sites, what keeps mutants of it from being judged); the
    sites are None when mutmut made none."""
    try:
        # utf-8-sig: Python takes a file with a byte order mark, but no text with one.
        source = (project / file).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return "", None, ["not UTF-8, the only encoding mutmut reads"]
    try:
        nodes = list(ast.walk(ast.parse(source)))
    except SyntaxError as error:
        return source, None, [f"not valid Python: {error.msg} (line {error.lineno})"]
    if not any(isinstance(node, FUNCTION) for node in nodes):
        return source, [], []
    left_out = pragmas(source)
    problems = [
        f"mutants left out by a pragma: no mutate comment; use mutate:equivalent instead {at_lines(left_out)}"
    ] if left_out else []
    meta = mutants / f"{file}.meta"
    if not meta.is_file():
        return source, None, [*problems, f"mutmut made no mutants, it exited {status}"]
    mutated = (mutants / file).read_text(encoding="utf-8-sig")
    if mutated == source:
        # It writes its imports into every file it can parse.
        return source, None, [*problems, "mutmut could not parse it"]
    spans = json.loads((mutants / f"{file}.spans").read_text())["spans"]
    return source, list(sites(source, mutated, spans, json.loads(meta.read_text()))), problems


def shard(argv):
    (k, n), project, mutants = map(int, argv[0].split("/")), Path(argv[1]), Path(argv[2])
    turns, mine, total = {}, [], 0
    for file in sorted(set(argv[3:])):
        for line, description, _, name in read_sites(project, mutants, file)[1] or []:
            total += 1
            if turns.setdefault((file, line, description), len(turns)) % n == k:
                mine.append(name)
    print(f"py:mutate: shard {argv[0]} keeps {len(mine)} of {total} mutant(s)", file=sys.stderr)
    print("".join(f"{name}\n" for name in mine), end="")
    return 0


def main(argv):
    if argv[1] == "--shard":
        return shard(argv[2:])
    mine = None
    if argv[1] == "--mine":
        mine = set(Path(argv[2]).read_text(encoding="utf-8").splitlines())
        argv = argv[2:]
    project, mutants, lcov, logs, status = *map(Path, argv[1:5]), argv[5]
    hits = read_hits(lcov)
    unjudged = []
    totals = Counter()
    for file in argv[6:]:
        # The same in every shard, so that the weekly report lists each once.
        source, found, problems = read_sites(project, mutants, file, status)
        unjudged += [f"{file}: {problem}" for problem in problems]
        if found is None:
            continue
        waived = "mutate:equivalent" in source
        if mine is not None and not waived and not any(name in mine for *_, name in found):
            continue
        starts = statement_starts(source)
        count, errors, out = Counter(), defaultdict(list), []
        for line, description, code, name in sorted(found, key=lambda site: site[0]):
            if mine is not None and name not in mine:
                if waived:
                    out.append(f"ELSEWHERE {file}:{line} {description}")
                continue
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
            unjudged.append(f"{file}: {len(at)} mutant(s) without a verdict, {cause} {at_lines(at)}")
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
