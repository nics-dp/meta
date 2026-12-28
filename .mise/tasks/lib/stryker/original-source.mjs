// A vitest setup file: fs reads of a file Stryker instrumented return the
// project's own text. The working directory is Stryker's copy of the project,
// target/stryker/tmp/sandbox-* (stryker.config.json); import.meta.url is not a
// file URL in the jsdom environment.
import fs from 'node:fs'
import { syncBuiltinESMExports } from 'node:module'
import { relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { isMainThread } from 'node:worker_threads'

export const INSTRUMENTED = 'stryMutAct_9fa48'
const PROJECT = resolve('../../../..')

/** The project's file behind a path in the working directory, if any. */
export function original(path) {
  const inside = relative(process.cwd(), resolve(path))
  return inside.startsWith('..') ? undefined : resolve(PROJECT, inside)
}

const PATCHED = Symbol.for('stryker-original-source')
if (!isMainThread && !fs[PATCHED]) {
  fs[PATCHED] = true
  const { readFileSync, readFile } = fs
  const redirect = (path, data) => {
    if (typeof path === 'number' || !String(data).includes(INSTRUMENTED)) return undefined
    return original(path.href ? fileURLToPath(path.href) : String(path))
  }
  fs.readFileSync = (path, ...rest) => {
    const data = readFileSync(path, ...rest)
    const source = redirect(path, data)
    return source ? readFileSync(source, ...rest) : data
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
  syncBuiltinESMExports()
}
