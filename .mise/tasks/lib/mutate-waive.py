#!/usr/bin/env python3
"""Apply the in-source `mutate:equivalent` waivers of one source file to
mutator's site log for that file.

    mutate-waive.py <source> <log>

A waiver is a line comment on the mutated line that names the equivalent
mutants there and says why no test can tell them from the original:

    rels := make([]string, 0, 1+len(xs)) //mutate:equivalent "1 -> 0" "+ -> -" capacity only

The comments come from the file's tree-sitter grammar, the one crapper and
mutator parse it with, so text that only looks like a comment (inside a string,
a template literal, JSX text) is never a waiver, and a comment after anything
the language allows before it still is. The marker follows a comment opener
(`//`, or `#` in Python), at the start of the comment or after another
directive in it (`//nolint:x //mutate:equivalent ...`). Each quoted string is
a mutation as the site log spells it (`<original> -> <mutant>`, or `delete
<original>`), and the rest of the comment is the reason. A mutation that itself
holds a double quote cannot be named; mutator's operator, boolean and 0/1
mutations hold none.

Printed, one line each:

    SURVIVED   a survivor no waiver covers, as mutator printed it
    WAIVED     a survivor a waiver covers, with the reason
    STALE      a named mutation that no site on the line has, or that a site
               there has with a status other than SURVIVED or KILLED (not
               covered), so nothing shows it still survives
    NOTICE     a named mutation whose site was killed. It does not fail:
               mutator counts a timed-out test run as a kill, so a mutant no
               test can kill is still reported killed now and then

Two sites on one line can share a mutation. STALE then wins over NOTICE,
whatever order the log lists them in.
    MALFORMED  a marker that names no mutation or gives no reason; it waives
               nothing
    Waivers:   the counts, when the file has a marker

Sites are matched by line number alone: the log names the file from mutator's
root, <source> from the working directory, and one call covers one file. Exits
0 when nothing is SURVIVED, STALE or MALFORMED, 1 when something is, and 2
when the file cannot be parsed, which the caller must not read as a verdict.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

# The grammar for each extension the mutation atoms hand to mutator.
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
SITE = re.compile(r"^([A-Z]+) +(\S+):(\d+)(?: (.*))?$")
QUOTED = re.compile(r'\s*"([^"]*)"')


class Waiver(NamedTuple):
    mutations: list[str]
    reason: str


def line_comments(path: Path) -> list[tuple[int, str]]:
    """(1-based line, text) of every line comment in path, per its grammar."""
    from tree_sitter_language_pack import get_parser

    grammar = GRAMMARS.get(path.suffix)
    if grammar is None:
        raise ValueError(f"no grammar for a {path.suffix or 'suffixless'} file")
    opener = "#" if grammar == "python" else "//"
    tree = get_parser(grammar).parse(path.read_bytes())
    found = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if "comment" in node.type:
            text = node.text.decode("utf-8", "replace")
            if text.startswith(opener):
                found.append((node.start_point[0] + 1, text))
            continue
        stack.extend(node.children)
    return sorted(found)


def parse_markers(comments: list[tuple[int, str]]):
    """Split comments into waivers {line: Waiver} and malformed [(line, why)].
    A comment with no marker is neither."""
    waivers: dict[int, Waiver] = {}
    malformed: list[tuple[int, str]] = []
    for line, text in comments:
        opener = "#" if text.startswith("#") else "//"
        match = re.search(re.escape(opener) + r"[ \t]*" + re.escape(MARKER), text)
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
        elif not reason:
            malformed.append((line, "gives no reason"))
        else:
            waivers[line] = Waiver(mutations, reason)
    return waivers, malformed


def verdict(source: str, comments: list[tuple[int, str]], log: str) -> tuple[list[str], bool]:
    """The verdict lines for one file and whether the gate passes."""
    waivers, malformed = parse_markers(comments)
    # (line, mutation) pairs: the ones a waiver names, the named ones that
    # waived a survivor, and the statuses of the named ones that did not
    # survive.
    named = {(line, m) for line, waiver in waivers.items() for m in waiver.mutations}
    waived_pairs: set[tuple[int, str]] = set()
    not_survived: dict[tuple[int, str], set[str]] = {}
    out: list[str] = []
    survived = waived = 0
    for raw in log.splitlines():
        site = SITE.match(raw)
        if site is None:
            continue
        status, where, line, description = site.group(1), site.group(2), int(site.group(3)), site.group(4) or ""
        pair = (line, description)
        if status != "SURVIVED":
            if pair in named:
                not_survived.setdefault(pair, set()).add(status)
        elif pair in named:
            waived_pairs.add(pair)
            waived += 1
            out.append(f"WAIVED    {where}:{line} {description}  # {waivers[line].reason}")
        else:
            survived += 1
            out.append(raw)
    stale = 0
    for line in sorted(waivers):
        for mutation in waivers[line].mutations:
            pair = (line, mutation)
            unproven = sorted(not_survived.get(pair, set()) - {"KILLED"})
            if unproven:
                stale += 1
                out.append(f'STALE     {source}:{line} "{mutation}": the site with this mutation is {unproven[0]}')
            elif pair in not_survived:
                out.append(
                    f'NOTICE    {source}:{line} "{mutation}" is waived, and a site with this mutation was killed'
                )
            elif pair not in waived_pairs:
                stale += 1
                out.append(f'STALE     {source}:{line} "{mutation}": no site on this line has this mutation')
    for line, why in malformed:
        out.append(f"MALFORMED {source}:{line} {why}")
    if waivers or malformed:
        out.append(f"Waivers: {waived} waived, {stale} stale, {len(malformed)} malformed")
    return out, not (survived or stale or malformed)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: mutate-waive.py <source> <log>", file=sys.stderr)
        return 2
    source, log = Path(argv[1]), Path(argv[2])
    try:
        comments = line_comments(source)
    except Exception as error:  # noqa: BLE001 - any parse failure is exit 2, never a verdict
        print(f"mutate-waive: cannot read the comments of {source}: {error}", file=sys.stderr)
        return 2
    lines, passed = verdict(str(source), comments, log.read_text(encoding="utf-8", errors="replace"))
    if lines:
        print("\n".join(lines))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
