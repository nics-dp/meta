// Print Stryker's result for one file as the site log lib/mutate-waive.py and
// quality-report.yml read: node site-log.mjs <mutation.json> <file>
//
//   <STATUS> <file>:<line> <original> -> <mutant>
//   Total <killed> <survived> <uncovered>
//   UNREADABLE <file>: <count> mutant(s) without a verdict, <reason> (line <lines>)
//
// A timed-out mutant is KILLED. ERRORED is a mutant whose test run ended in an
// error instead of a verdict. Quotes and backticks are printed as ' because a
// waiver quotes the mutation and the issue shows it as code.
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { relative } from 'node:path'

const [report, file] = process.argv.slice(2)
const STATUS = { Killed: 'KILLED', Timeout: 'KILLED', Survived: 'SURVIVED', NoCoverage: 'UNCOVERED' }
const LIMIT = 60

// The report names a file by its path from the working directory, and leaves
// out a file without mutants.
const { files } = JSON.parse(readFileSync(report, 'utf8'))
const { source, mutants } = files[relative('', file)] ?? { source: '', mutants: [] }
const lines = source.split(/\r\n|\n|\r/)

function rangeText({ start, end }) {
  if (start.line === end.line) return lines[start.line - 1].slice(start.column - 1, end.column - 1)
  return [
    lines[start.line - 1].slice(start.column - 1),
    ...lines.slice(start.line, end.line - 1),
    lines[end.line - 1].slice(0, end.column - 1),
  ].join('\n')
}

/** The code without its comments: a `mutate:equivalent` waiver on the line must not be part of the name it quotes. */
function withoutComments(text) {
  let out = ''
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i]
    if (char === '"' || char === "'" || char === '`') {
      let end = i + 1
      while (end < text.length && text[end] !== char) end += text[end] === '\\' ? 2 : 1
      out += text.slice(i, end + 1)
      i = end
    } else if (char === '/' && text[i + 1] === '/') {
      while (i < text.length && text[i] !== '\n') i += 1
      i -= 1
    } else if (char === '/' && text[i + 1] === '*') {
      const end = text.indexOf('*/', i + 2)
      i = end < 0 ? text.length : end + 1
    } else out += char
  }
  return out.replace(/[ \t]+$/gm, '')
}

const code = (location) => withoutComments(rangeText(location))

function originalText(location) {
  const rows = code(location).split('\n')
  return rows.length === 1 ? rows[0] : `${rows[0].trim()} … ${rows.at(-1).trim()}`
}

function plain(text) {
  const line = text.replace(/["`]/g, "'").replace(/\s+/g, ' ').trim()
  return line.length > LIMIT ? `${line.slice(0, LIMIT)}…` : line
}

/** The code before and after the mutation. */
function change({ location, replacement }) {
  const original = originalText(location)
  const before = original.split(' ')
  const after = replacement.split(' ')
  const changed = before.flatMap((word, i) => (word === after[i] ? [] : [i]))
  const [i] = changed
  // One operator changed inside a longer expression: name the operator alone.
  if (before.length === after.length && changed.length === 1 && /^\W+$/.test(before[i] + after[i])) {
    return [before[i], after[i]]
  }
  return [original, replacement]
}

// A waiver names a mutation by its text. Where that text leaves out something
// of the code (it spans lines, is cut, has its whitespace squeezed or its
// quotes changed), or another mutation on the line prints alike, the name
// carries a mark made from the code without its comments, so a waiver follows
// its own mutation when the code or the line changes.
const squeeze = (text) => text.replace(/\s+/g, ' ').trim()
const cut = (text) => squeeze(text).length > LIMIT || squeeze(text) !== text
const sites = mutants.map((mutant) => {
  const [before, after] = change(mutant)
  const { start, end } = mutant.location
  const spans = start.line !== end.line
  const text = `${plain(before)} -> ${plain(after)}`
  const mark = createHash('sha256').update(JSON.stringify([spans ? code(mutant.location) : before, after])).digest('hex').slice(0, 6)
  return { ...mutant, line: start.line, text, mark, lossy: spans || cut(before) || cut(after) || /["`]/.test(before) }
})
const describe = ({ line, text, mark, lossy }) =>
  lossy || sites.some((other) => other.line === line && other.text === text && other.mark !== mark)
    ? `${text} #${mark}`
    : text

const count = { KILLED: 0, SURVIVED: 0, UNCOVERED: 0 }
/** Why a mutant has no verdict, from the reason Stryker gives. */
function unjudged({ statusReason = 'no reason given' }) {
  // Stryker words every run it had to give up this way, not only a dead process.
  const gaveUp = /^Test runner crashed\..*?the error message was: (?:Error: )?(.*)/.exec(statusReason)
  if (gaveUp && /exited unexpectedly|out of memory|has crashed/.test(gaveUp[1])) return 'the test process died'
  if (gaveUp) return `the test run failed: ${plain(gaveUp[1])}`
  const outside = /^An error occurred outside of a test run: (?:\S+\.[cm]?[jt]sx?: )?(.*)/.exec(statusReason)
  return outside ? `a test file failed outside its tests: ${plain(outside[1])}` : plain(statusReason)
}
const without = new Map()
for (const mutant of sites
  .filter(({ status }) => status !== 'Ignored')
  .sort((a, b) => a.location.start.line - b.location.start.line || a.location.start.column - b.location.start.column)) {
  const status = STATUS[mutant.status] ?? 'ERRORED'
  if (status in count) count[status] += 1
  else {
    const reason = unjudged(mutant)
    without.set(reason, [...(without.get(reason) ?? []), mutant.location.start.line])
  }
  console.log(`${status.padEnd(9)} ${file}:${mutant.location.start.line} ${describe(mutant)}`)
}
console.log(`Total ${Object.values(count).join(' ')}`)
for (const [reason, at] of without) {
  console.log(`UNREADABLE ${file}: ${at.length} mutant(s) without a verdict, ${reason} (line ${at.join(', ')})`)
}
