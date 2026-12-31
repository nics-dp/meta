#!/usr/bin/env python3
"""Apply the in-source `mutate:equivalent` waivers of one source file to
the site log a mutation atom wrote for that file.

    mutate-waive.py <source> <log>
    mutate-waive.py --waivers <source>

The second form only prints where the waivers are, one `<line> <start> <end>`
each (columns from 0, in UTF-16 units as JavaScript counts them).

A waiver is a line comment on the mutated line that names the equivalent
mutants there and says why no test can tell them from the original:

    rels := make([]string, 0, 1+len(xs)) //mutate:equivalent "1 -> 0" "+ -> -" capacity only

The comments come from the file's tree-sitter grammar, so text that only looks
like a comment (inside a string, a template literal, JSX text) is never a
waiver, and a comment after anything the language allows before it still is.
The marker follows a comment opener (`//`, or `#` in Python), at the start of
the comment or after another directive in it (`//nolint:x //mutate:equivalent
...`). Each quoted string is a mutation as the site log spells it (`<original>
-> <mutant>`, or `delete <original>`), and the rest of the comment is the
reason. A mutation that itself holds a double quote cannot be named.

Each quoted string waives one site. A line can hold several sites with the
same mutation (`a + b + c` has two `+ -> -`): naming the mutation once waives
one of them and leaves the other SURVIVED, naming it twice waives both. A site
added to the line later is therefore never waived by a marker written before
it.

Printed, one line each:

    SURVIVED   a survivor no waiver covers, as the log has it
    WAIVED     a survivor a waiver covers, with the reason
    STALE      a named mutation with no survivor left to waive: no site on the
               line has it, or the sites that have it are not covered, so
               nothing shows it still survives
    NOTICE     a named mutation with no survivor left to waive whose remaining
               sites were killed. It does not fail: every tool counts a timed-out
               test run as a kill, so a mutant no test can kill is still
               reported killed now and then
    MALFORMED  a marker that names no mutation, names an empty one, or gives
               no reason; it waives nothing
    Waivers:   the counts, when the file has a marker

When a mutation's unwaived sites are some killed and some not covered, it is
STALE, whatever order the log lists them in.

A site the log has as ELSEWHERE (another shard tests it) or ERRORED (the tool
has no verdict for it) uses up one of its waivers without a line here: nothing
shows that waiver is stale. The log then lists a line's sites in column order,
so every shard gives the same sites the waivers of a mutation named fewer
times than the line has it. A shard cannot know that an ELSEWHERE site was
killed and left its waiver free, so it reports a survivor an unsharded run
would waive; naming the mutation once per site passes in both.

Sites are matched by line number alone: the log names the file from the tool's
root, <source> from the working directory, and one call covers one file. The
log is split at newlines only, as the caller's own count of its SURVIVED lines
is. Exits 0 when nothing is SURVIVED, STALE or MALFORMED, 1 when something is,
and 2 when the file cannot be parsed, which the caller must not read as a
verdict.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

# The grammar for each extension the mutation atoms mutate.
GRAMMARS = {
    ".go": "go",
    ".py": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
}
MARKER = "mutate:equivalent"
# <STATUS> <file>:<line> <description>. The file may hold spaces. The lazy
# match ends the file at its first ":<digits>" before a space or the line's
# end, so a ":<digits>" in the description does not move it; a file name that
# itself holds ":<digits> " is read at the wrong line.
SITE = re.compile(r"^([A-Z]+) +(.+?):(\d+)(?: (.*))?$")
QUOTED = re.compile(r'\s*"([^"]*)"')


class Waiver(NamedTuple):
    mutations: list[str]
    reason: str


def vue_scripts(tree, source: bytes) -> list[tuple[str, bytes]]:
    """(suffix its lang= stands for, text) of every <script> block of a .vue
    file, the rest of the file blanked so the line numbers stay the file's."""
    found = []
    for element in tree.root_node.children:
        if element.type != "script_element":
            continue
        kept = bytearray(byte if byte in b"\r\n" else 0x20 for byte in source)
        lang = "js"
        for node in element.children:
            if node.type == "raw_text":
                kept[node.start_byte : node.end_byte] = source[node.start_byte : node.end_byte]
            for attribute in node.children if node.type == "start_tag" else []:
                name, _, value = attribute.text.decode("utf-8", "replace").partition("=")
                if attribute.type == "attribute" and name.strip() == "lang":
                    lang = value.strip().strip("\"'")
        found.append((f".{lang}", bytes(kept)))
    return found


def comment_nodes(path: Path, source: bytes) -> list[tuple[object, str]]:
    """(syntax node, text) of every line comment in path, per its grammar."""
    from tree_sitter_language_pack import get_parser

    parts = [(path.suffix, source)]
    if path.suffix == ".vue":
        parts = vue_scripts(get_parser("vue").parse(source), source)
    opener = "#" if path.suffix == ".py" else "//"
    found = []
    stack = []
    for suffix, text in parts:
        grammar = GRAMMARS.get(suffix)
        if grammar is None:
            raise ValueError(f"no grammar for a {suffix or 'suffixless'} file")
        stack.append(get_parser(grammar).parse(text).root_node)
    while stack:
        node = stack.pop()
        if "comment" in node.type:
            text = node.text.decode("utf-8", "replace")
            if text.startswith(opener):
                found.append((node, text))
            continue
        stack.extend(node.children)
    return sorted(found, key=lambda item: tuple(item[0].start_point))


def line_comments(path: Path) -> list[tuple[int, str]]:
    """(1-based line, text) of every line comment in path."""
    return [(node.start_point[0] + 1, text) for node, text in comment_nodes(path, path.read_bytes())]


def marker_in(comment: str) -> re.Match[str] | None:
    opener = "#" if comment.startswith("#") else "//"
    return re.search(re.escape(opener) + r"[ \t]*" + re.escape(MARKER), comment)


def waiver_spans(path: Path) -> list[str]:
    """`<line> <start> <end>` of every waiver in path: the marker and what follows it."""
    source = path.read_bytes()
    spans = []
    for node, text in comment_nodes(path, source):
        if (match := marker_in(text)) is None:
            continue
        row, column = node.start_point[0], node.start_point[1]
        before = source[node.start_byte - column : node.start_byte].decode("utf-8", "replace") + text[: match.start()]
        # What follows a .vue file's script is blank here, so it is not part of the waiver.
        start, length = (len(part.encode("utf-16-le")) // 2 for part in (before, text[match.start() :].rstrip()))
        spans.append(f"{row + 1} {start} {start + length}")
    return spans


def parse_markers(comments: list[tuple[int, str]]):
    """Split comments into waivers {line: Waiver} and malformed [(line, why)].
    A comment with no marker is neither."""
    waivers: dict[int, Waiver] = {}
    malformed: list[tuple[int, str]] = []
    for line, text in comments:
        match = marker_in(text)
        if match is None:
            continue
        rest = text[match.end() :].rstrip("\r\n")
        mutations = []
        while (quoted := QUOTED.match(rest)) is not None:
            mutations.append(quoted.group(1))
            rest = rest[quoted.end() :]
        reason = rest.strip()
        if not mutations:
            malformed.append((line, "names no mutation"))
        elif "" in mutations:
            malformed.append((line, "names an empty mutation"))
        elif not reason:
            malformed.append((line, "gives no reason"))
        else:
            waivers[line] = Waiver(mutations, reason)
    return waivers, malformed


def verdict(source: str, comments: list[tuple[int, str]], log: str) -> tuple[list[str], bool]:
    """The verdict lines for one file and whether the gate passes."""
    waivers, malformed = parse_markers(comments)
    # How many sites each (line, mutation) pair may still waive, and the
    # statuses of the sites with a named pair that did not survive.
    unused = Counter((line, m) for line, waiver in waivers.items() for m in waiver.mutations)
    not_survived: dict[tuple[int, str], Counter[str]] = {}
    out: list[str] = []
    survived = waived = 0
    for raw in log.split("\n"):
        site = SITE.match(raw)
        if site is None:
            continue
        status, where, line, description = site.group(1), site.group(2), int(site.group(3)), site.group(4) or ""
        pair = (line, description)
        if status in ("ELSEWHERE", "ERRORED"):
            if unused.get(pair, 0) > 0:
                unused[pair] -= 1
        elif status != "SURVIVED":
            if pair in unused:
                not_survived.setdefault(pair, Counter())[status] += 1
        elif unused.get(pair, 0) > 0:
            unused[pair] -= 1
            waived += 1
            out.append(f"WAIVED    {where}:{line} {description}  # {waivers[line].reason}")
        else:
            survived += 1
            out.append(raw)
    stale = 0
    for line in sorted(waivers):
        for mutation in dict.fromkeys(waivers[line].mutations):
            pair = (line, mutation)
            left = unused[pair]
            if left == 0:
                continue
            statuses = not_survived.get(pair, Counter())
            killed = statuses["KILLED"]
            unproven = sorted(status for status in statuses if status != "KILLED")
            if unproven:
                stale += 1
                out.append(f'STALE     {source}:{line} "{mutation}": the site with this mutation is {unproven[0]}')
            elif left > killed:
                stale += 1
                out.append(f'STALE     {source}:{line} "{mutation}": no site on this line is left for it to waive')
            else:
                out.append(
                    f'NOTICE    {source}:{line} "{mutation}" is waived, and a site with this mutation was killed'
                )
    for line, why in malformed:
        out.append(f"MALFORMED {source}:{line} {why}")
    if waivers or malformed:
        out.append(f"Waivers: {waived} waived, {stale} stale, {len(malformed)} malformed")
    return out, not (survived or stale or malformed)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: mutate-waive.py <source> <log> | --waivers <source>", file=sys.stderr)
        return 2
    listing = argv[1] == "--waivers"
    source, log = Path(argv[2 if listing else 1]), Path(argv[2])
    try:
        if listing:
            print("\n".join(waiver_spans(source)))
            return 0
        comments = line_comments(source)
    except Exception as error:  # noqa: BLE001 - any parse failure is exit 2, never a verdict
        print(f"mutate-waive: cannot read the comments of {source}: {error}", file=sys.stderr)
        return 2
    # newline="" keeps a lone \r inside its line, where split("\n") leaves it.
    with log.open(encoding="utf-8", errors="replace", newline="") as handle:
        lines, passed = verdict(str(source), comments, handle.read())
    if lines:
        print("\n".join(lines))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
