// A vitest setup file: fs reads of a file Stryker instrumented return the
// project's own text. The working directory is Stryker's copy of the project,
// target/stryker/tmp/sandbox-* (stryker.config.mjs); import.meta.url is not a
// file URL in the jsdom environment.
import fs from 'node:fs'
import { syncBuiltinESMExports } from 'node:module'
import { relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const INSTRUMENTED = 'stryMutAct_9fa48'
const PROJECT = resolve('../../../..')

/** The project's file behind a path in the working directory, if any. */
export function original(path) {
  const inside = relative(process.cwd(), resolve(path))
  const source = resolve(PROJECT, inside)
  // A copy a test made is only in the working directory.
  return inside.startsWith('..') || !fs.existsSync(source) ? undefined : source
}

/** Whether Node's own loader called the function, to run the file: require(). */
function forLoader(read) {
  const at = {}
  Error.captureStackTrace(at, read)
  return at.stack.split('\n')[1]?.includes('node:internal/modules/')
}

const PATCHED = Symbol.for('stryker-original-source')
// Only in a test worker: vitest.config.mjs imports this file too, in the process that runs vitest.
if (process.env.VITEST_WORKER_ID && !fs[PATCHED]) {
  fs[PATCHED] = true
  // Without this, a first run that reaches no mutant hands Stryker no coverage
  // at all, and it tries every mutant with every test instead of reporting it
  // as uncovered.
  const stryker = (globalThis.__stryker__ ??= {})
  stryker.mutantCoverage ??= { static: {}, perTest: {} }
  const { readFileSync: readSync, readFile, openSync, open } = fs
  // readFileSync itself opens the file with fs.openSync.
  let reading = false
  const readFileSync = (...args) => {
    reading = true
    try {
      return readSync(...args)
    } finally {
      reading = false
    }
  }
  const redirect = (path, data) => {
    // An open file, a descriptor or a FileHandle, was redirected when it was opened.
    if (typeof path === 'number' || typeof path.fd === 'number' || !String(data).includes(INSTRUMENTED)) return undefined
    return original(path.href ? fileURLToPath(path.href) : String(path))
  }
  fs.readFileSync = function read(path, ...rest) {
    const data = readFileSync(path, ...rest)
    const source = redirect(path, data)
    return source && !forLoader(read) ? readFileSync(source, ...rest) : data
  }
  const promised = fs.promises.readFile
  fs.promises.readFile = async (path, ...rest) => {
    const data = await promised(path, ...rest)
    const source = redirect(path, data)
    return source ? promised(source, ...rest) : data
  }
  fs.readFile = (path, ...rest) => {
    const done = rest.pop()
    readFile(path, ...rest, (error, data) => {
      const source = error ? undefined : redirect(path, data)
      return source ? readFile(source, ...rest, done) : done(error, data)
    })
  }
  /** The file to open for a path: the project's own if it is one Stryker instrumented. */
  const opened = (path, flags) => {
    if (reading || !['r', fs.constants.O_RDONLY, undefined, null].includes(flags)) return path
    const file = path?.href ? fileURLToPath(path.href) : String(path)
    if (!/\.(?:[cm]?[jt]sx?|vue)$/.test(file) || !fs.existsSync(file)) return path
    return redirect(path, readFileSync(file)) ?? path
  }
  fs.openSync = (path, ...rest) => openSync(opened(path, rest[0]), ...rest)
  fs.open = (path, ...rest) => open(opened(path, typeof rest[0] === 'function' ? undefined : rest[0]), ...rest)
  const promisedOpen = fs.promises.open
  fs.promises.open = async (path, ...rest) => promisedOpen(opened(path, rest[0]), ...rest)
  syncBuiltinESMExports()
}
