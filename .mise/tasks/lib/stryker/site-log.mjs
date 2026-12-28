// Print Stryker's result for one file as the site log lib/mutate-waive.py and
// quality-report.yml read: node site-log.mjs <mutation.json> <file>
//
//   <STATUS> <file>:<line> <original> -> <mutant>
//   Total <killed> <survived> <uncovered>
//   Errored <count>, when there is one
//
// A timed-out mutant is KILLED. ERRORED is a mutant whose test run ended in an
// error instead of a verdict. Quotes and backticks are printed as ' because a
// waiver quotes the mutation and the issue shows it as code.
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

function originalText({ start, end }) {
  if (start.line === end.line) return lines[start.line - 1].slice(start.column - 1, end.column - 1)
  return `${lines[start.line - 1].slice(start.column - 1)} … ${lines[end.line - 1].slice(0, end.column - 1)}`
}

function plain(text, limit) {
  const line = text.replace(/["`]/g, "'").replace(/\s+/g, ' ').trim()
  return line.length > limit ? `${line.slice(0, limit)}…` : line
}

function describe({ location, replacement }, limit = LIMIT) {
  const original = originalText(location)
  const before = original.split(' ')
  const after = replacement.split(' ')
  const changed = before.flatMap((word, i) => (word === after[i] ? [] : [i]))
  const [i] = changed
  // One operator changed inside a longer expression: name the operator alone.
  if (before.length === after.length && changed.length === 1 && /^\W+$/.test(before[i] + after[i])) {
    return `${plain(before[i], limit)} -> ${plain(after[i], limit)}`
  }
  return `${plain(original, limit)} -> ${plain(replacement, limit)}`
}

// A waiver names a mutation by its text: two on one line that differ only after
// the limit are printed in full.
const seen = {}
for (const mutant of mutants) {
  const site = `${mutant.location.start.line} ${describe(mutant)}`
  seen[site] = (seen[site] ?? 0) + 1
}
const text = (mutant) =>
  describe(mutant, seen[`${mutant.location.start.line} ${describe(mutant)}`] > 1 ? Infinity : LIMIT)

const count = { KILLED: 0, SURVIVED: 0, UNCOVERED: 0 }
let errored = 0
for (const mutant of mutants
  .filter(({ status }) => status !== 'Ignored')
  .sort((a, b) => a.location.start.line - b.location.start.line || a.location.start.column - b.location.start.column)) {
  const status = STATUS[mutant.status] ?? 'ERRORED'
  if (status in count) count[status] += 1
  else errored += 1
  console.log(`${status.padEnd(9)} ${file}:${mutant.location.start.line} ${text(mutant)}`)
}
console.log(`Total ${Object.values(count).join(' ')}`)
if (errored) console.log(`Errored ${errored}`)
