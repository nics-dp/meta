export default {
  // Every entry is a glob pattern: a [ in a file name must match itself, and a
  // leading ! would leave the file out.
  mutate: process.env.STRYKER_FILES.split('\n').map((file) => `./${file.replace(/[[*?(]/g, '[$&]')}`),
  testRunner: 'vitest',
  coverageAnalysis: 'perTest',
  allowEmpty: true,
  disableTypeChecks: false,
  dryRunTimeoutMinutes: 60,
  ignorePatterns: ['target', 'dist'],
  ignorers: ['vue-macros', 'waiver-comments'],
  jsonReporter: { fileName: 'target/stryker/mutation.json' },
  plugins: ['@stryker-mutator/vitest-runner', './target/stryker/vue-macros.mjs', './target/stryker/waiver-comments.mjs'],
  reporters: ['json', 'progress-append-only'],
  tempDirName: 'target/stryker/tmp',
  vitest: {
    configFile: '../../vitest.config.mjs',
    // vitest's own default. In Stryker's, a worker thread, a test that sets process.env.TZ
    // keeps the old time zone.
    pool: 'forks',
    related: process.env.STRYKER_RELATED !== 'false',
  },
}
