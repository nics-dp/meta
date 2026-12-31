"""Check how node:mutate runs StrykerJS and reports what it found.

Run with: python3 .github/tests/test_node_mutate.py

SiteLogTest feeds lib/stryker/site-log.mjs a report and reads the site log.
FailedRunTest puts a stub Stryker behind the atom: a run that judged nothing
must never read as clean. RealRunTest installs a small Vue project and the real
Stryker, so it needs bun and the network, and checks what a stub cannot: a
mutant outside any function is judged, compiler-macro arguments are left alone,
a test that reads a source file as text gets the original, and a waiver in a
.vue script matches the file's own line numbers.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / ".mise/tasks/node/mutate"
SITE_LOG = ROOT / ".mise/tasks/lib/stryker/site-log.mjs"

BUN = """#!/usr/bin/env bash
while [ "$1" != --cwd ]; do shift; done
mkdir -p "$2/node_modules/@stryker-mutator/core/bin"
cp "$STUB_STRYKER" "$2/node_modules/@stryker-mutator/core/bin/stryker.js"
"""

PACKAGE = {
    "private": True,
    "type": "module",
    "devDependencies": {"@vitejs/plugin-vue": "^6.0.0", "vite": "^8.0.0", "vitest": "^5.0.0", "vue": "^3.5.0"},
}
CONFIG = """import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'
export default defineConfig({ plugins: [vue()] })
"""
VUE = """<script setup lang="ts">
import { defineEmits } from 'vue'
const props = withDefaults(defineProps<{ kind?: string }>(), { kind: 'plain' })
const emit = defineEmits(['pick'])
const open = defineModel<boolean>('open', { default: false })
const slots = defineSlots<{ default(): unknown }>()
defineOptions({ inheritAttrs: false })
defineExpose({ pick: (n: number) => emit('pick', n + 1), close: () => (open.value = !slots.default) })
const LIMIT = 1 + 2
const big = LIMIT > 2 // mutate:equivalent "> -> >=" "LIMIT > 2 -> true" LIMIT is 3
</script>

<template><p>{{ props.kind }} {{ LIMIT }} {{ big }}</p></template>
"""
TEST = """import { copyFileSync, createReadStream, open as openFile, openSync, readFileSync } from 'node:fs'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { open, readFile } from 'node:fs/promises'
import { expect, test } from 'vitest'
import Box from './Box.vue'
import raw from './Box.vue?raw'

test('renders', async () => {
  expect(await renderToString(createSSRApp(Box))).toBe('<p>plain 3 true</p>')
})
test('source text', () => {
  expect(raw).toContain('const LIMIT = 1 + 2')
  expect(readFileSync('src/Box.vue', 'utf8')).toBe(raw)
})
test('source text through an open file', async () => {
  for (const read of [(handle) => handle.readFile('utf8'), (handle) => readFile(handle, 'utf8')]) {
    const handle = await open('src/Box.vue')
    expect(await read(handle)).toBe(raw)
    await handle.close()
  }
  expect(readFileSync(openSync('src/Box.vue'), 'utf8')).toBe(raw)
  const fd = await new Promise((done) => openFile('src/Box.vue', (_, fd) => done(fd)))
  expect(readFileSync(fd, 'utf8')).toBe(raw)
  const chunks = []
  for await (const chunk of createReadStream('src/Box.vue', 'utf8')) chunks.push(chunk)
  expect(chunks.join('')).toBe(raw)
  await expect(open('src/none.ts')).rejects.toThrow('ENOENT')
})
test('source text of a copy', () => {
  copyFileSync('src/Box.vue', 'copy.vue')
  expect(readFileSync('copy.vue', 'utf8')).toContain('<script setup')
})
"""


def mutant(line, start, end, replacement, status, end_line=None):
    location = {"start": {"line": line, "column": start}, "end": {"line": end_line or line, "column": end}}
    return {"id": "0", "mutatorName": "x", "replacement": replacement, "status": status, "location": location}


@unittest.skipIf(shutil.which("node") is None, "no node on PATH")
class SiteLogTest(unittest.TestCase):
    def log(self, source, *mutants, file="a.ts", waivers=""):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "mutation.json"
            report.write_text(json.dumps({"files": {"a.ts": {"source": source, "mutants": mutants}}}))
            run = subprocess.run(["node", str(SITE_LOG), str(report), file, waivers], capture_output=True, text=True, check=True)
        return run.stdout.splitlines()

    def test_every_status(self):
        # An errored mutant is neither killed nor survived.
        statuses = ["Killed", "Timeout", "Survived", "NoCoverage", "RuntimeError", "CompileError"]
        lines = self.log("x", *(mutant(1, 1, 2, "y", s) for s in statuses))
        self.assertEqual([line.split()[0] for line in lines[:-2]],
                         ["KILLED", "KILLED", "SURVIVED", "UNCOVERED", "ERRORED", "ERRORED"])
        self.assertEqual(lines[-2:], [
            "Total 2 1 1", "UNREADABLE a.ts: 2 mutant(s) without a verdict, no reason given (line 1, 1)"])

    def test_only_a_compiler_macro_is_no_site(self):
        def lines(reason, macro):
            with mock.patch.dict(os.environ, STRYKER_MACRO_REASON=macro):
                return self.log("x", {**mutant(1, 1, 2, "y", "Ignored"), "statusReason": reason})

        self.assertEqual(lines("Vue compiler macro 1f", "Vue compiler macro 1f"), ["Total 0 0 0"])
        for reason, macro in (("Vue compiler macro", "Vue compiler macro 1f"), ("", "")):
            self.assertEqual(lines(reason, macro)[1:], [
                "Total 0 0 0", "UNREADABLE a.ts: 1 mutant(s) without a verdict, "
                "left out by a Stryker disable comment; use mutate:equivalent instead (line 1)"])

    def test_reasons_for_no_verdict(self):
        outside = "An error occurred outside of a test run: /sandbox/a.test.ts: x is undefined\n/sandbox/b.test.ts: y"
        gave_up = "Test runner crashed. Tried twice to restart it without any luck. Last time the error message was: "
        crash = gave_up + "ChildProcessCrashedError: Child process [pid 7] exited unexpectedly with exit code 1"
        failed = gave_up + "Error: TypeError: Cannot convert object to primitive value\n    at String"
        lines = self.log("x\nx\nx\nx", *({**mutant(line, 1, 2, "y", "RuntimeError"), "statusReason": reason}
                                      for line, reason in ((1, outside), (2, crash), (3, outside), (4, failed))))
        self.assertEqual(lines[-4:], [
            "Total 0 0 0",
            "UNREADABLE a.ts: 2 mutant(s) without a verdict, a test file failed outside its tests: x is undefined (line 1, 3)",
            "UNREADABLE a.ts: 1 mutant(s) without a verdict, the test process died (line 2)",
            "UNREADABLE a.ts: 1 mutant(s) without a verdict, "
            "the test run failed: TypeError: Cannot convert object to primitive value (line 4)",
        ])

    def test_descriptions(self):
        source = "a.b === 'x' && c\nf(() => {\n  g()\n})\nconst t = `q ${\"r\"}`\n"
        lines = self.log(
            source,
            mutant(1, 1, 12, "a.b !== 'x'", "Survived"),       # one operator changed
            mutant(1, 1, 17, "true", "Survived"),              # the whole condition
            mutant(2, 9, 2, "{}", "Survived", end_line=4),     # a block over several lines
            mutant(5, 11, 21, "``", "Survived"),               # quotes a waiver could not hold
        )
        # A multi-line block and a string with quotes in it carry a mark.
        names = [re.sub(r" #[0-9a-f]{6}$", "", line.split(" ", 2)[2]) for line in lines[:-1]]
        self.assertEqual(names, [
            "a.ts:1 === -> !==",
            "a.ts:1 a.b === 'x' && c -> true",
            "a.ts:2 { … } -> {}",
            "a.ts:5 'q ${'r'}' -> ''",
        ])
        self.assertEqual([bool(re.search(r" #[0-9a-f]{6}$", line)) for line in lines[:-1]], [False, False, True, True])

    def test_a_waiver_is_not_part_of_the_name_it_quotes(self):
        def name(source, waivers=""):
            return self.log(source, mutant(1, 8, 2, "{}", "Survived", end_line=3), waivers=waivers)[0].split(":1 ")[1]

        bare = name("if (x) {\n  g()\n}\n")
        waiver = '// mutate:equivalent "{ … } -> {}" the block only logs'
        waived = name(f"if (x) {{ {waiver}\n  g()\n}}\n", waivers=f"1 9 {9 + len(waiver)}")
        self.assertEqual(waived, bare)
        self.assertRegex(bare, r"^\{ … \} -> \{\} #[0-9a-f]{6}$")
        self.assertNotEqual(name("if (x) {\n  h()\n}\n"), bare)
        # What looks like a comment in a regular expression hides no code from the mark.
        for regex in ("/[/*]/", "/[//]x/"):
            self.assertNotEqual(name(f"if (x) {{\n  {regex}.test(g())\n}}\n"), name(f"if (x) {{\n  {regex}.test(h())\n}}\n"))

    def test_quotes_are_part_of_the_mark(self):
        def name(source, end):
            return self.log(source, mutant(1, 3, end, "\"\"", "Survived"))[0].split(":1 ")[1]

        self.assertEqual(name("f('ab')", 7), "'ab' -> ''")
        self.assertNotEqual(name("f('a\"b')", 8), name("f(\"a'b\")", 8))
        self.assertRegex(name("f(`${v}`)", 9), r"#[0-9a-f]{6}$")

    def test_mutations_a_waiver_must_tell_apart(self):
        lines = self.log("f('a b', 'a  b', 'a b')", mutant(1, 3, 8, "''", "Killed"),
                         mutant(1, 10, 16, "''", "Survived"), mutant(1, 18, 23, "''", "Killed"))
        one, two, again = [line.split(":1 ")[1] for line in lines[:-1]]
        self.assertRegex(one, r"^'a b' -> '' #[0-9a-f]{6}$")
        self.assertRegex(two, r"^'a b' -> '' #[0-9a-f]{6}$")
        self.assertNotEqual(one, two)
        self.assertEqual(one, again)
        # Another such mutation earlier on the line does not move a waiver.
        lines = self.log("f('a   b', 'a b', 'a  b')", mutant(1, 3, 10, "''", "Killed"),
                         mutant(1, 12, 17, "''", "Killed"), mutant(1, 19, 25, "''", "Survived"))
        self.assertEqual([line.split(":1 ")[1] for line in lines[1:3]], [one, two])
        long = "x" * 70
        lines = self.log(f"f('{long}1', '{long}2')", mutant(1, 3, 76, "''", "Survived"),
                         mutant(1, 78, 151, "''", "Survived"))
        self.assertEqual(len({line.split(":1 ")[1] for line in lines[:-1]}), 2)

    def test_one_operator_in_two_expressions_of_a_line(self):
        lines = self.log("a > 1 && b > 2", mutant(1, 1, 6, "a >= 1", "Killed"), mutant(1, 10, 15, "b >= 2", "Survived"))
        first, second = [line.split(":1 ")[1] for line in lines[:-1]]
        self.assertRegex(first, r"^> -> >= #[0-9a-f]{6}$")
        self.assertNotEqual(first, second)

    def test_a_mark_where_the_text_leaves_something_out(self):
        def name(source, start, end):
            return self.log(source, mutant(1, start, end, "''", "Survived"))[0].split(":1 ")[1]

        plain = name("f('a b')", 3, 8)
        squeezed = name("f('a  b')", 3, 9)
        long = name(f"f('{'x' * 70}')", 3, 75)
        self.assertEqual(plain, "'a b' -> ''")
        for marked in (squeezed, long):
            self.assertRegex(marked, r" #[0-9a-f]{6}$")
        self.assertTrue(squeezed.startswith(plain + " #"), squeezed)
        self.assertNotEqual(squeezed, name("f('a   b')", 3, 10))

    def test_file_without_mutants(self):
        self.assertEqual(self.log("x", file="types.ts"), ["Total 0 0 0"])

    def test_other_spellings_of_the_file(self):
        for file in ("./a.ts", "src/../a.ts", str(Path.cwd().resolve() / "a.ts")):
            self.assertEqual(self.log("x", mutant(1, 1, 2, "y", "Survived"), file=file)[-1], "Total 0 1 0", file)


class StartTest(unittest.TestCase):
    def test_cdpath(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "usage_"))}
        run = subprocess.run(["bash", str(ATOM.relative_to(ROOT))], cwd=ROOT, env={**env, "CDPATH": "."},
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("nothing to mutate", run.stdout)


class ProjectTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.repo = self.tmp / "repo"
        (self.repo / "src").mkdir(parents=True)
        self.report = self.tmp / "report.txt"

    def run_atom(self, files, keep=False, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "usage_"))}
        env.update(usage_files=files, QUALITY_REPORT=str(self.report), **extra)
        run = subprocess.run(["bash", str(ATOM)], cwd=self.repo, env=env, capture_output=True, text=True)
        if not keep:
            self.assertFalse((self.repo / "target/stryker").exists(), "the atom removes what it installed")
        return run.returncode, run.stdout + run.stderr, self.report.read_text() if self.report.exists() else ""


@unittest.skipIf(shutil.which("node") is None, "no node on PATH")
class FailedRunTest(ProjectTest):
    path = os.environ["PATH"]

    def stub(self, stryker, files="src/a.ts src/b.ts"):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "bun").write_text(BUN)
        (bin_dir / "bun").chmod(0o755)
        # mise exec node@<version> -- node <arguments>
        (bin_dir / "mise").write_text(f'#!/bin/bash\nexport STUB_MISE=$2\nexec {shutil.which("node")} "${{@:5}}"\n')
        (bin_dir / "mise").chmod(0o755)
        (self.tmp / "stryker.js").write_text(stryker)
        return self.run_atom(files, PATH=f"{bin_dir}{os.pathsep}{self.path}",
                             STUB_STRYKER=str(self.tmp / "stryker.js"))

    def test_failing_first_run(self):
        code, out, report = self.stub("console.log('There were failed tests in the initial test run.'); process.exit(1)")
        self.assertEqual(code, 1, out)
        self.assertIn("== src/a.ts (exit 2)\n== src/b.ts (exit 2)", report)
        self.assertNotIn("Total", report)

    def test_crash(self):
        code, out, report = self.stub("console.log('SyntaxError: src/a.ts'); process.exit(1)")
        self.assertEqual(code, 1, out)
        self.assertIn("== src/a.ts (exit 1)\n== src/b.ts (exit 1)", report)
        self.assertNotIn("Total", report)

    def test_a_file_stryker_did_not_take(self):
        code, out, report = self.stub(
            "require('fs').writeFileSync('target/stryker/mutation.json', '{\"files\":{}}');"
            "console.log('Found 1 of 9 file(s) to be mutated.')")
        self.assertEqual(code, 1, out)
        self.assertIn("did not take exactly the 2 file(s)", out)
        self.assertIn("== src/b.ts (exit 1)", report)


    @unittest.skipIf(shutil.which("uvx") is None, "no uvx on PATH")
    def test_a_waiver_ends_with_the_code_it_judged(self):
        def run(waiver, call):
            source = f"if (x) {{{waiver}\n  log('//mutate:equivalent'); {call}()\n}}\n"
            (self.repo / "src/a.ts").write_text(source)
            (self.repo / "src/b.ts").write_text("")
            result = {"files": {"src/a.ts": {"source": source, "mutants": [mutant(1, 8, 2, "{}", "Survived", end_line=3)]}}}
            return self.stub(
                f"require('fs').writeFileSync('target/stryker/mutation.json', {json.dumps(json.dumps(result))});"
                "console.log('Found 2 of 9 file(s) to be mutated.')")

        code, out, _ = run("", "allow")
        name = re.search(r"SURVIVED  src/a\.ts:1 (.*)", out)[1]
        waiver = f' // mutate:equivalent "{name}" the block only logs'
        code, out, report = run(waiver, "allow")
        self.assertEqual(code, 0, out)
        self.assertIn(f"WAIVED    src/a.ts:1 {name}", report)
        code, out, report = run(waiver, "deny")
        self.assertEqual(code, 1, out)
        self.assertIn("STALE     src/a.ts:1", report)

    def test_a_file_named_twice(self):
        code, out, report = self.stub(
            "require('fs').writeFileSync('target/stryker/mutation.json', '{\"files\":{}}');"
            "console.log('Found 1 of 9 file(s) to be mutated.')", files="src/a.ts ./src/a.ts src/a.ts")
        self.assertEqual(code, 0, out)
        self.assertEqual(report.count("== src/a.ts (exit 0)"), 1, report)

    def test_mutant_without_a_verdict(self):
        report = {"files": {"src/a.ts": {"source": "x", "mutants": [mutant(1, 1, 2, "y", "RuntimeError")]}}}
        code, out, report = self.stub(
            f"require('fs').writeFileSync('target/stryker/mutation.json', {json.dumps(json.dumps(report))});"
            "console.log('Found 2 of 9 file(s) to be mutated.')")
        self.assertEqual(code, 1, out)
        self.assertIn("== src/a.ts (exit 0)\nTotal 0 0 0\nUNREADABLE src/a.ts: 1 mutant(s) without a verdict", report)

    def test_no_node_in_the_project(self):
        self.path = "/usr/bin:/bin"
        if shutil.which("node", path=self.path):
            self.skipTest("the system has a node")
        code, out, _ = self.stub("console.log('ran by', process.env.STUB_MISE); process.exit(1)")
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"ran by node@24\.")

    def test_a_node_too_old_for_stryker(self):
        old = self.tmp / "old"
        old.mkdir()
        (old / "node").write_text(
            f"#!/bin/bash\nexec {shutil.which('node')} -r {self.tmp}/version.js \"$@\"\n")
        (old / "node").chmod(0o755)
        (self.tmp / "version.js").write_text(
            "Object.defineProperty(process, 'versions', { value: { ...process.versions, node: '20.19.0' } })")
        self.path = f"{old}{os.pathsep}{self.path}"
        code, out, _ = self.stub("console.log('ran by', process.env.STUB_MISE); process.exit(1)")
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"ran by node@24\.")
        self.assertIn("StrykerJS needs Node 22 or later, found 20.19.0", out)

    def test_leftover_of_a_killed_run(self):
        left = self.repo / "target/stryker"
        left.mkdir(parents=True)
        (left / ".node-mutate").touch()
        (left / "old.txt").write_text("a killed run's")
        code, out, report = self.stub("console.log('There were failed tests in the initial test run.'); process.exit(1)")
        self.assertIn("== src/a.ts (exit 2)", report)

    def test_a_folder_of_the_project_is_not_removed(self):
        mine = self.repo / "target/stryker"
        mine.mkdir(parents=True)
        (mine / "stryker.config.json").write_text("{}")
        code, out, _ = self.run_atom("src/a.ts", keep=True)
        self.assertEqual(code, 2, out)
        self.assertIn("is not left over from this atom", out)
        self.assertEqual((mine / "stryker.config.json").read_text(), "{}")

    def test_names_stryker_cannot_take(self):
        for name in ("src/{a,b}.ts", "src/a\\b.ts"):
            code, out, _ = self.run_atom(name)
            self.assertEqual(code, 2, out)
            self.assertIn("cannot be given to it literally", out)
        for name in ("src/a.ts:1-1", "src/a.ts:1:2-3:4"):
            code, out, _ = self.stub("console.log('Found 1 of 9 file(s) to be mutated.');"
                                     "require('fs').writeFileSync('target/stryker/mutation.json', '{\"files\":{}}')", files=name)
            self.assertEqual(code, 2, out)
            self.assertIn("a range of lines", out)

    def test_project_without_tests(self):
        code, out, report = self.stub("console.log('Found 2 of 9 file(s) to be mutated.')")
        self.assertEqual(code, 1, out)
        self.assertIn("vitest found no test in the project", out)
        self.assertIn("== src/a.ts (exit 1)\n== src/b.ts (exit 1)", report)


@unittest.skipIf(None in (shutil.which("bun"), shutil.which("node")), "no bun and node on PATH")
class RealRunTest(ProjectTest):
    def project(self, **files):
        (self.repo / "package.json").write_text(json.dumps(PACKAGE))
        (self.repo / "vitest.config.ts").write_text(CONFIG)
        for name, text in files.items():
            (self.repo / "src" / name).write_text(text)
        subprocess.run(["bun", "install", "--silent"], cwd=self.repo, check=True)

    def test_files_stryker_misreads(self):
        self.project(**{
            "a.ts": "export const a = 1\n",
            "[ab].ts": "export const over = (n: number) => n > 1\n",
            "old.cjs": "module.exports = { over: (n) => n > 1 }\n",
            "named.ts": "const defineModel = (n: number) => n\nexport const four = defineModel(2 + 2)\n",
            "c,b.ts": "export const comma = (n: number) => n > 1\n",
            "lone.ts": "export const lone = (n: number) => n > 1\n",
            "../!not.ts": "export const not = (n: number) => n > 1\n",
            "all.test.ts": "import { expect, test } from 'vitest'\nimport { over } from './[ab]'\n"
                           "import old from './old.cjs'\nimport { four } from './named'\n"
                           "import { comma } from './c,b'\ntest('comma', () => expect(comma(2)).toBe(true))\n"
                           "test('named', () => expect(four).toBe(4))\n"
                           "test('over', () => expect([over(2), old.over(2)]).toEqual([true, true]))\n",
        })
        # A name that is also a pattern, and a file Node's own loader reads.
        # The shell reads the first name as a pattern for itself.
        code, out, report = self.run_atom("src/[[]ab].ts src/old.cjs src/named.ts src/c,b.ts", QUALITY_MUTATE_MAX_WORKERS="2")
        self.assertIn("== src/c,b.ts (exit 3)", report)
        self.assertEqual(code, 1, out)
        self.assertIn("KILLED    src/named.ts:2 + -> -", out)
        self.assertRegex(report, r"(?s)src/\[ab\]\.ts \(exit 3\).*Total 3 2 0.*src/old\.cjs \(exit 3\).*Total 4 2 0")
        code, out, report = self.run_atom("!not.ts", QUALITY_MUTATE_MAX_WORKERS="2")
        self.assertIn("== !not.ts (exit 0)\nTotal 0 0 5", report, out)
        # A file no test imports: its mutants are uncovered.
        code, out, report = self.run_atom("src/lone.ts", QUALITY_MUTATE_MAX_WORKERS="2")
        self.assertEqual(code, 0, out)
        self.assertIn("== src/lone.ts (exit 0)\nTotal 0 0 5", report)

    def test_vue_component(self):
        self.project(**{
            "Box.vue": VUE, "Box.test.ts": TEST,
            "alias.ts": "import { ref as defineModel } from 'vue'\nexport const two = defineModel(1 + 1)\n",
            "alias.test.ts": "import { expect, test } from 'vitest'\nimport { two } from './alias'\n"
                             "test('two', () => expect(two.value).toBe(2))\n",
        })
        code, out, report = self.run_atom("src/Box.vue src/alias.ts", QUALITY_MUTATE_MAX_WORKERS="2")
        self.assertIn("== src/Box.vue (exit 0)", report, out)
        self.assertEqual(code, 0, out)
        self.assertIn("KILLED    src/Box.vue:9 + -> -", out)
        self.assertIn("WAIVED    src/Box.vue:10 > -> >=  # LIMIT is 3", report)
        # Lines 3 to 8 are compiler macros.
        self.assertNotRegex(out, r"src/Box\.vue:[3-8] ")
        # Another Vue function under a macro's name is not one.
        self.assertIn("KILLED    src/alias.ts:2 + -> -", out)

    def test_a_test_that_sets_the_time_zone(self):
        self.project(**{
            "hour.ts": "export const hour = () => new Date(0).getHours() + 1\n",
            "hour.test.ts": "import { expect, test } from 'vitest'\nimport { hour } from './hour'\n"
                            "test('hour', () => {\n  process.env.TZ = 'America/New_York'\n"
                            "  expect(hour()).toBe(20)\n})\n",
        })
        code, out, report = self.run_atom("src/hour.ts", QUALITY_MUTATE_MAX_WORKERS="2")
        self.assertEqual(code, 0, out)
        self.assertIn("KILLED    src/hour.ts:1 + -> -", out)

    def test_a_waiver_does_not_change_the_name_it_quotes(self):
        sources = {
            "a.ts": "export const both = (a: number, b: number) =>\n  a > 1 &&@\n  b > 1\n"
                    "export const all = (a: number, b: number) =>\n  [ //nolint:x@\n    a > 1,\n    b > 1,\n  ].every(Boolean)\n",
            "Either.vue": '<script lang="ts">\nexport const either = (a: number, b: number) =>\n  (a > 1@\n    || b > 1)\n'
                          "export default {}\n</script>\n",
        }
        self.project(**{
            **{name: source.replace("@", "") for name, source in sources.items()},
            "a.test.ts": "import { test } from 'vitest'\nimport { all, both } from './a'\nimport { either } from './Either.vue'\n"
                         "test('called', () => { both(2, 2); all(2, 2); either(1, 1) })\n",
        })
        _, out, report = self.run_atom("src/a.ts src/Either.vue", QUALITY_MUTATE_MAX_WORKERS="2")
        quoted = []
        for name, source in sources.items():
            lines = source.split("\n")
            for number, line in enumerate(lines, 1):
                if "@" in line:
                    found = re.findall(rf"^SURVIVED  src/{re.escape(name)}:{number} (.*)$", report, re.MULTILINE)
                    self.assertTrue(any("#" in mutation for mutation in found), out)
                    quoted += [f"src/{name}:{number} {mutation}" for mutation in found]
                    lines[number - 1] = line.replace("@", " //mutate:equivalent " + " ".join(f'"{m}"' for m in found) + " why")
            (self.repo / "src" / name).write_text("\n".join(lines))
        self.report.unlink()
        _, out, report = self.run_atom("src/a.ts src/Either.vue", QUALITY_MUTATE_MAX_WORKERS="2")
        self.assertNotIn("STALE", report)
        for mutation in quoted:
            self.assertIn(f"WAIVED    {mutation}  # why", report)

    def test_a_disable_comment_does_not_pass(self):
        self.project(**{
            "a.ts": "// Stryker disable next-line all: Vue compiler macro\nexport const over = (n: number) => n > 1\n",
            "a.test.ts": "import { expect, test } from 'vitest'\nimport { over } from './a'\n"
                         "test('over', () => expect(over(2)).toBe(true))\n",
        })
        code, out, report = self.run_atom("src/a.ts", QUALITY_MUTATE_MAX_WORKERS="2")
        self.assertEqual(code, 1, out)
        self.assertIn("left out by a Stryker disable comment", report)


if __name__ == "__main__":
    unittest.main()
