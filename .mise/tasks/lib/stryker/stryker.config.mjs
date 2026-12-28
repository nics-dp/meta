export default {
  testRunner: 'vitest',
  coverageAnalysis: 'perTest',
  allowEmpty: true,
  disableTypeChecks: false,
  dryRunTimeoutMinutes: 60,
  ignorePatterns: ['target', 'dist'],
  ignorers: ['vue-macros'],
  jsonReporter: { fileName: 'target/stryker/mutation.json' },
  plugins: ['@stryker-mutator/vitest-runner', './target/stryker/vue-macros.mjs'],
  reporters: ['json', 'progress-append-only'],
  tempDirName: 'target/stryker/tmp',
  vitest: { configFile: '../../vitest.config.mjs', related: process.env.STRYKER_RELATED !== 'false' },
}
