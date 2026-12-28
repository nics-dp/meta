// The project's own vitest config, for a run in Stryker's copy of the project.
// A test that reads a source file as text (`?raw`, or fs through
// original-source.mjs) gets the project's file, not the instrumented one.
import { existsSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, mergeConfig } from 'vitest/config'
import { loadConfigFromFile } from 'vite'
import { INSTRUMENTED, original } from './original-source.mjs'

const NAMES = ['vitest.config', 'vite.config'].flatMap((name) =>
  ['ts', 'mts', 'cts', 'js', 'mjs', 'cjs'].map((extension) => `${name}.${extension}`),
)

const originalRaw = {
  name: 'original-raw',
  enforce: 'pre',
  async load(id) {
    const [file, query] = id.split('?', 2)
    const source = /(^|&)raw(&|$)/.test(query ?? '') && original(file)
    if (!source || !(await readFile(file, 'utf8')).includes(INSTRUMENTED)) return undefined
    return `export default ${JSON.stringify(await readFile(source, 'utf8'))}`
  },
}

export default defineConfig(async (env) => {
  const file = NAMES.find((name) => existsSync(name))
  if (!file) throw new Error('no vitest.config.* or vite.config.* in the project')
  const project = await loadConfigFromFile(env, resolve(file))
  return mergeConfig(project.config, {
    plugins: [originalRaw],
    test: {
      setupFiles: [fileURLToPath(new URL('./original-source.mjs', import.meta.url))],
      // Instrumented code runs several times slower. Stryker times a mutant's
      // run itself, against what the same tests took without a mutant.
      testTimeout: Math.max(60_000, project.config.test?.testTimeout ?? 0),
      hookTimeout: Math.max(60_000, project.config.test?.hookTimeout ?? 0),
    },
  })
})
