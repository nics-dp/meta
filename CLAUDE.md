# Project: meta (nics-dp shared CI/CD configuration)

The meta-configuration repository of the `nics-dp` organization. There is no
buildable code here, only what many nics-dp repositories consume: shared
mise task atoms (`.mise/tasks/`), reusable GitHub Actions workflows
(`.github/workflows/`, called via `workflow_call`), facade templates
(`templates/facades/`), shared tool configs fetched at atom runtime (`configs/`)
and the org Renovate preset (`renovate-preset.json`). Stack: bash atoms under
mise · GitHub Actions YAML · Renovate JSON.

This file is an index, not a description. The code is the source of truth; each
entry below says where to look and which invariants are intentional. GitHub
Copilot code review reads this file too. Long-form rationale lives in
`docs/design-notes/`; `README.md` (zh-TW) carries the per-atom and per-workflow
tables and the consumer setup steps. Because this repository is upstream of its
consumers, an entry here is a contract, and how a change reaches them depends on
the contract: an atom on the consumer's next `mise run` after `meta:bump` or a
cache expiry, a `configs/` file on the next atom run unless the consumer keeps a
repo-local copy, a reusable workflow on its own callers' next run, the Renovate
preset on Renovate's next evaluation, a facade template never (see the Gotchas
and the polyrepo map before judging blast radius).

## Where things are

- `.mise/tasks/<category>/<name>` — one executable bash file per atom under
  `ci/`, `iac/`, `go/`, `node/`, `py/`, `sbom/`, `gs/`, `dc/`, `doctor/`, `imp/`,
  `meta/`, `mise/`.
  Each is hidden (`#MISE hide=true`); an atom that needs a tool beyond bash
  and the consumer's own toolchain declares it inline in `#MISE tools=`.
  `lib/` holds sourced helpers, not tasks (`ci-isolate`,
  `fetch-config`, `go-env`, `go-mod`, `go-version`, `go-workspace`, `logs`,
  `py-env`, `quality-tools`), plus `imp-check.py`, the Contract checker
  `imp:check` runs, `mutate-waive.py`, the waiver pass of the mutation
  atoms, `gremlins-sites.py` and `mutmut-sites.py`, which turn a tool's report
  into the site log that pass reads, `mutmut-settings.py`, which writes
  mutmut's settings into `py:mutate`'s copy of a `pyproject.toml`,
  `mutmut-absent/`, which stands in for mutmut where a test starts Python
  without it, and `stryker/`, the packages and configuration `node:mutate`
  runs StrykerJS with.
- `.github/workflows/` — the reusable workflows: `mise-task.yml` (the runner
  every consumer CI matrix calls), `auto-release.yml`, `go-release.yml`,
  `image-release.yml`, `sbom-source.yml`, `sbom-image.yml`,
  `codeql-reusable.yml`, `security-sarif.yml`, `dependency-review.yml`,
  `scorecard.yml`, `go-dependency-submission.yml`,
  `node-dependency-submission.yml`, `artifacts-comment.yml`,
  `pr-issue-check.yml`, `mise-audit.yml`, `quality-report.yml`. Meta's own: `ci.yml`, `codeql.yml`,
  the `self-*.yml` callers that dogfood the reusables, and `mise-tools-image.yml` (manual build of
  the private `ghcr.io/nics-dp/mise-tools` image from the atoms' tool pins, whose
  `[tools]` `.github/scripts/mise-tools-toml.py` generates), and
  `license-inventory.yml` (weekly org-wide license check of every repository's
  dependency-graph SBOM with `.github/scripts/license-inventory.py`; policy in
  the `deny_licenses` comment of `dependency-review.yml`), and
  `lib-dead-code.yml` (weekly report of library functions no consumer reaches,
  with `.github/scripts/lib-dead-code.py`).
  `.github/scripts/github-actions-scanner.sh` is the wrapper `ci.yml`'s scanner
  job execs. Inputs, secrets, outputs and defaults are the `workflow_call`
  declarations at the top of each file.
- `templates/facades/mise.<archetype>.toml` — `go-service`, `go-lib`,
  `frontend`, `python`, `image`. Facade vocabulary (`init`, `test`, `ci`,
  `release-check`, `all`, …) lives only here; a consumer copies one as its
  `mise.toml` and extends it.
- `configs/` — `eslint.config.js`, `.prettierrc.json`, `.prettierignore`,
  `.oxfmtrc.json`, `lighthouserc.json` / `.yml`, `playwright.config.ts`
  (env-driven via `PW_*`), and `renovate.json` (the consumer-side stub that
  extends the preset).
- `renovate-preset.json` — the org preset consumers extend. `renovate.json` —
  meta's own config: extends the preset and adds the custom managers for pins
  that exist only in this repository's workflows and atoms.
- `zizmor.yml` — Zizmor dispositions keyed by `file:line`.
- `mise.toml` — meta's own facade (`ci`, `all`, `sbom`) over the local
  `.mise/tasks`; `[tools]` holds only project-level tools (`act`, and the
  `betterleaks` binary `hk.pkl` invokes) because atoms declare theirs inline.
- `hk.pkl` — local git hooks (pre-commit secret scan on staged files,
  Conventional Commits on commit-msg, `mise run all` on pre-push). The hooks
  themselves are machine-level git config installed once per developer with
  `hk install --global --mise`; nothing here runs in CI. → the README's
  "本機 git hooks" section for setup.
- `docs/design-notes/` — rationale moved out of this file.

## Commands

`mise tasks` lists the facades; `mise tasks ls --hidden` lists the atoms.

- `mise run all` is the whole validation gate and the entry point
  `auto-release.yml` runs: `mise:validate`, `iac:arbitre`, `iac:shellcheck`,
  `iac:zizmor` and `ci` (`iac:trivy` + `ci:meta-semgrep`), all read-only and in
  parallel. There is no build or test task. The release driver fails when
  `mise run all` leaves the working tree modified, so every step of `all` must
  stay read-only. → the `[tasks.all]` comment in `mise.toml`, the "Run mise
  run all" step in `auto-release.yml`.
- `mise run ci` is `iac:trivy` + `ci:meta-semgrep` alone. The meta-local scanner
  keeps `p/ci` except its Renovate age rule, replaced by `.opengrep/renovate.yml`;
  the shared `ci:semgrep` atom keeps its consumer defaults. `iac:trivy` fails the gate
  on HIGH or CRITICAL misconfigurations (`--severity HIGH,CRITICAL`) and on a
  Trivy operational error (bad config, scan or DB failure); lower severities
  are not reported.
- Single workflow file: `mise run iac:arbitre <file>`; then `mise run all`
  before committing a workflow change.
- Secret scans are not in `all`: `ci.yml` runs `ci:betterleaks` on every PR and
  `ci:trufflehog` only on PRs whose base is `main` or `release/**`;
  `auto-release.yml` runs `ci:betterleaks` and `ci:trufflehog` as separate
  steps after `all`.
- Consumers refresh `?ref=main` atoms with `mise run meta:bump`
  (`mise cache clear` + `mise install`); each facade template chains it into
  `init` and `update`, except `mise.image.toml`, whose `init` is a no-op and
  which chains it into `update` alone.

## Intentional conventions — do not "fix"

Rule, why it is intentional, where it is pinned. Read the named file or comment
before changing any of these; the mechanism is in the code, the history in
`docs/design-notes/`.

**Atoms**

- Every atom is hidden (`#MISE hide=true`) and declares inline any tool it
  needs beyond bash (`#MISE tools={…}`), so a consumer's `mise tasks ls`
  shows only its own facade and tool pins travel with the atom. Facade
  vocabulary never goes into an atom. → any file under `.mise/tasks/`,
  `templates/facades/`.
- Atoms and helpers are tracked as stage-0 regular files with mode `100644` or
  `100755`; `iac:shellcheck` enumerates them from the git index and fails
  closed on anything else (symlink, empty file, unexpected path). Python helpers
  get the same index checks and are only left out of the ShellCheck input.
  → `.mise/tasks/iac/shellcheck`.
- The definition checks `mise:validate`, `iac:shellcheck` and `iac:zizmor`
  source `lib/ci-isolate` first: it points `GIT_CONFIG_GLOBAL` at an empty
  mode-0600 file and unsets the `GH_TOKEN` / `GITHUB_TOKEN` and `GOPRIVATE`
  families so an external tool cannot read the runner's credentials.
  → `.mise/tasks/lib/ci-isolate`.
- `go:lint-check` runs `golangci-lint fmt --diff` and `golangci-lint run`, both
  before the exit code is decided (not fail-fast): `run` reaches formatting only
  where a repo declares `formatters:`, with test scope controlled by `run.tests`.
  → the header comment in `.mise/tasks/go/lint-check`.
- `go:sast` and `security-sarif.yml` each run the gosec release binary that
  mise installs from a `github:securego/gosec` pin: the atom's `#MISE tools=`
  header, and in the workflow a one-tool `mise.toml` in a job-private mise root
  that never reads the caller's mise configuration. The "synchronized gosec
  pins" custom manager in `renovate.json` moves both pins together; do not bump
  one alone. The release binary type-checks with the `go/types` of the Go its
  release was built with, so on a module that declares a newer Go language
  version every package errors until a gosec release built with that Go ships.
  `go:sast` runs `-terse`, not `-quiet` (which exits 0 on zero findings before
  load errors count), and blocking `security-sarif.yml` runs without
  `-no-fail`, so that case fails instead of passing green. → the comments above
  the install in both files.
- Go atoms take their `-mod` value from `lib/go-workspace`: `readonly` under an
  active `go.work` (the go command rejects `vendor` and `mod` there and never
  reads a module's `vendor/`), else `vendor` when the module root (next to
  `go.mod`, possibly a parent directory) has `vendor/`, else `mod`.
  In workspace mode `go:install` skips `go mod tidy` / `go mod vendor` so its
  dependents still run, and `doctor:go-vendor` checks with `GOWORK=off`.
  → `.mise/tasks/lib/go-workspace`; regression suite
  `python3 .github/tests/test_go_workspace.py`.
- `lib/go-version` stamps `VERSION` from release tags only (`v<digit>…`): a
  monorepo keeps the project-prefixed tags (`cli/v*`, `frontend/v*`) of the
  repositories it absorbed, and `git describe` would pick one whenever it is
  nearer. → the header of `.mise/tasks/lib/go-version`; regression suite
  `python3 .github/tests/test_go_version.py`.
- `go:workspace` writes a `go.work` outside every module's parent chain
  (default `<root>/.go-workspace/go.work`) and refuses an `--out` the go
  command would find by walking up from a joined module; it takes effect only
  through `GOWORK`. It joins modules that require another module under the root
  and runs under macOS's bash 3.2 (no associative arrays or `mapfile`).
  → `.mise/tasks/go/workspace`; regression suite
  `python3 .github/tests/test_go_workspace_atom.py`.
- `lib-dead-code.yml` is a report, never a gate: a library function counts as
  used when any consumer's production or `-test` build reaches it, so a
  consumer change alone can move it. It clones repositories rather than reading
  GitHub source archives, because `.gitattributes` `export-ignore` strips tests
  and assets the build needs; the deadcode version is read from the
  `go:dead-code` atom header. → the module docstring of
  `.github/scripts/lib-dead-code.py`; regression suite
  `python3 .github/tests/test_lib_dead_code.py`.
- `go:crap`, `py:crap` and `node:crap` run crapper through `uvx` from its
  default branch (`lib/quality-tools`; it publishes no releases, so nothing is
  pinned); each mutation atom pins its own tool. Each reads coverage
  its own atom writes from the language's test run: Go from go:test's run with
  the -coverpkg rows folded per block (crapper's default `go test ./...` builds
  without the test tags, and an unfolded -coverpkg profile undercounts), plus
  each nested Go module's own `go test ./...` (a tracked go.mod one or two
  levels down, outside vendor/, test/, testdata/), because its files are scored
  but the root's run cannot reach them; `GO_TEST_NESTED=off` opts out.
  Python from coverage.py over py:test's suite, TypeScript from vitest. Stale reports
  crapper would also read are set aside for the run. A missing coverage package
  fails the atom rather than scoring everything as uncovered. On a pull request
  they take only the files added or modified since the base ref, which needs a
  `fetch-depth: 0` checkout. `--shard k/n` (0-based) keeps the files at
  positions k, k+n... of the sorted list, a repeated name counted once, so a
  matrix of n jobs splits one run;
  every shard still runs the whole project's coverage, because any test may
  cover any file, which is why sharding CRAP saves only the scoring time.
  A mutation atom fails on a surviving mutant unless the mutated line carries
  a `mutate:equivalent "<mutation>" <reason>` comment naming that mutation; a
  waiver no surviving or killed site matches, or one with no mutation or no
  reason, fails the atom, so the waivers cannot outlive the code they excuse.
  A waived mutant reported killed is only a notice, because every tool counts a
  timed-out test run as a kill. Each quoted mutation waives one site: a line
  with two sites of the same mutation needs it named twice, so a site added
  later is not covered by an older marker. `lib/mutate-waive.py` takes the
  comments from the file's tree-sitter grammar, through uvx with the Python
  and tree-sitter package pins crapper gets; do not match the
  source text line by line: that reads marker text inside a string or a
  template literal as a waiver.
  → `.mise/tasks/lib/quality-tools`, the atom headers; regression suites
  `python3 .github/tests/test_quality_shard.py`,
  `python3 .github/tests/test_mutate_waivers.py`.
- `go:mutate` runs gremlins, pinned in its `#MISE tools=` header to a commit of
  gremlins' main branch because no release has `--shard` yet; `allowedVersions`
  in `renovate.json` holds the releases without it back. Its shards split
  mutants, not files, so a file with a `mutate:equivalent` waiver is judged in
  several shards: each shard lists every mutant once more and leaves the waivers
  of the others alone.
  `lib/gremlins-sites.py` names a mutant by its operators (`> -> >=`), which is
  what a waiver quotes; gremlins has no constant, boolean or `!` mutants, so a
  waiver that names one is stale. A mutant that runs out of time or over
  `QUALITY_MUTATE_MEMORY_MAX` is killed, the latter only when gremlins' own run
  of the same tests without a mutant stayed under; one without a verdict (tests
  that failed before they reached it) fails the atom as an UNREADABLE line.
  The coverage run is the baseline and covers the whole project directory, not
  `GO_TEST_PATHS` and `GO_COVERPKG`: a package left out would have its mutants
  reported as reached by no test.
  → the header comment in `.mise/tasks/go/mutate`; regression suite
  `python3 .github/tests/test_go_mutate.py`.
- `py:mutate` runs mutmut on a temporary copy of the project: its
  settings can only come from a `pyproject.toml`. It forks one test run per
  mutant and counts one that hangs as killed, so do not trade
  `process_isolation = "forkserver"`, `forkserver_warmup = "none"` or
  `OMP_NUM_THREADS=1` for speed: forked from a process that has imported JAX, or
  with OpenMP at its default, synth-core's tests hang or crawl into their
  timeout and many of its mutants read as killed without a test having failed.
  mutmut mutates functions and methods only, never module level code or a
  function under a decorator other than staticmethod and classmethod. Its
  shards split mutants, not files: one file can hold more work than a job has
  time for. Every shard makes the same list and takes every nth of it; the
  mutants of one line that make the same change stay together, because a
  waiver cannot tell them apart, and a file with a waiver lists the other
  shards' mutants as ELSEWHERE, so none reads as stale there. mutmut's own
  `# pragma: no mutate` is no way around a waiver: it names no mutation, needs
  no reason and never goes stale, so a file that has one fails.
  → the header comment in `.mise/tasks/py/mutate`, `lib/mutmut-sites.py`;
  regression suite `python3 .github/tests/test_py_mutate.py`.
- CRAP and mutation testing run in the consumers' weekly `quality-scan.yml`
  over the whole codebase (`--all`), not on pull requests. Each job hands its
  report over through `QUALITY_REPORT` and the `quality_report` input of
  `mise-task.yml`; `quality-report.yml` turns them into one issue in the
  caller's repository, updated by every run and closed by a clean one, and then
  posts the issue to Google Chat. A job without a report counts as a finding,
  so a shard that crashed or timed out never reads as clean. The consumers own
  the scan because their logs show source: this repository is public.
  → the header comment of `quality-report.yml`; regression suite
  `python3 .github/tests/test_quality_report.py`.
- `node:mutate` runs StrykerJS and is the one quality atom that
  reads `.vue` files (their `<script>` blocks). Stryker is installed per run in
  the consumer's `target/stryker`, never as its dependency, so the vitest
  runner's `vitest` import resolves to the consumer's own copy: do not add a
  vitest there. The helpers in `lib/stryker` keep a run from failing or lying:
  `vue-macros.mjs` leaves Vue's compiler macros alone, `waiver-comments.mjs`
  keeps a waiver out of the mutant's name it quotes, `original-source.mjs`
  gives a test that reads a source file as text the uninstrumented one, and
  `site-log.mjs` counts a mutant whose test run errored as neither killed nor
  survived but lists it as UNREADABLE, which fails the atom. The atom does not
  declare Node under `#MISE tools=`: mise would run the tests on that version
  instead of the one the project pins. → the header comment of `.mise/tasks/node/mutate`; regression suite
  `python3 .github/tests/test_node_mutate.py`.
- `imp:check` runs `lib/imp-check.py`, the one copy of the Contract checker:
  consumer repositories keep `.imp.toml` and `docs/contract/` but no checker of
  their own, so a pull request cannot edit the code that judges it. The file
  matches the imp skill's `scripts/imp_check.py` in `dcf-claude-plugins`;
  change both together. On a pull request it takes the base ref from
  `quality_base_ref`. → `.mise/tasks/imp/check`.
- `meta:bump` is `mise cache clear` + `mise install` and nothing else; it is
  unconditional — pinning a tag instead of `?ref=main` bounds which revision
  the include resolves to, it does not make the task a no-op.
  → `.mise/tasks/meta/bump`.
- `node:audit` gates only advisories with a published fix, at every severity:
  the `--ignore` tokens bun prints under `no published version fixes:` (GHSA or
  numeric advisory ids) are warned and passed to `--ignore`, a fix blocked by a
  dependent's range still gates, and an unreadable dry run ignores nothing.
  → the header comment in `.mise/tasks/node/audit`; regression suite
  `python3 .github/tests/test_node_audit.py`.
- `py:audit` follows the same rule: an advisory pip-audit lists without a fix
  version is warned and passed to `--ignore-vuln`, an id that has a fix in any
  package still gates, and an unreadable report ignores nothing. → the header
  comment in `.mise/tasks/py/audit`; regression suite
  `python3 .github/tests/test_py_audit.py`.
- File-mutating lint / format atoms are named `*-fix` and paired with a
  `*-check`; the facade templates define `release-check` as `ci` minus the
  `*-fix` atoms on that basis. → `templates/facades/*.toml`.
- `doctor:*` atoms are the probes behind `mise doctor project`. mise rejects
  `[doctor]` in a config include, so each facade (and each consumer's
  `mise.toml`) declares its `[doctor.checks.<name>]` and the check's `run` is
  `mise run --quiet --skip-tools doctor:<atom> …`; the logic stays in the atom.
  `--skip-tools` keeps a doctor run from installing anything, so a missing tool
  is reported once by the `tools` check (`doctor:tools`, which runs
  `mise ls --local --missing`) and the checks whose atom runs a project tool
  depend on it; without it the nested run's install failure shows under
  another check's hint. It also never installs a missing task-level tool, so doctor atoms
  declare no `#MISE tools` (`lib/go-mod` reads `go mod edit -json` with awk
  instead of jq). Atoms only inspect state: they stat secret-bearing paths
  without opening them, fetch nothing over the network, open no credential
  store, and never log in or diagnose auth. Each check sets `timeout`: mise's
  10s default leaves no room for a cold atom cache, when every check's nested
  `mise run` clones the meta include at once. mise renders `run`,
  `description` and `hint` through Tera, so a literal Go-template `{{ }}` in
  `run` breaks the check, and it discards check output, so the reason an atom
  prints shows only on a direct `mise run doctor:<atom>`. An agent sandbox
  that denies `.env` or the Docker socket fails those probes; developers run
  `mise doctor project` themselves. → `.mise/tasks/doctor/`, the doctor
  section at the end of `templates/facades/*.toml`.

**Shared configs** → `docs/design-notes/shared-config-resolution.md`

- `lib/fetch-config` resolves each file as repo-local first (used verbatim,
  never fetched, never deleted), else fetched from `META_CONFIG_BASE` with
  retries and removed on EXIT, else fail loud. It never falls back to the tool's
  built-in defaults and never logs the expanded base URL (it may carry a
  credential). Detection is by file presence, not git status. → the header
  comment of `.mise/tasks/lib/fetch-config`; callers are the `node:lint-*`,
  `node:format-*`, `node:oxfmt-*` and `node:e2e` atoms.
- `node:lighthouse` applies the same repo-local-wins rule on its own, then
  fetches `lighthouserc.json` (or `.yml` via `META_LIGHTHOUSE_DEFAULT`).
  → `.mise/tasks/node/lighthouse`.
- Deliberately not shared: `.golangci.yml` (gofumpt needs a per-module
  `module-path`; `go:lint-check` / `go:lint-fix` read the consumer's file) and
  the vitest / knip configs (`node:test`, `node:bench-compare`, `node:knip` fail
  when the repo-local file is missing instead of running on tool defaults).
  → the guard blocks in those atoms.

**`mise-task.yml`** → `docs/design-notes/mise-task-invariants.md`

- `MISE_MINIMUM_RELEASE_AGE: "0"` stays; `jdx/mise-action` pins an exact mise
  version, not `latest`; `MISE_USE_VERSIONS_HOST` is left at the mise default.
  The version pin is carried in `mise-task.yml`, `auto-release.yml`'s
  `mise_version` default, `self-release.yml`, `mise-tools-image.yml`,
  `security-sarif.yml`'s gosec install and `mise-audit.yml`, and the
  "synchronized mise pins" custom manager in `renovate.json` bumps them
  together. `mise-audit.yml` needs a mise with `mise audit --format sarif`, so
  its pin may lead the others until that manager's next bump.
  → the `env:` comment on the `run` job.
- `inputs.task` reaches the shell through an env variable and `read -ra`, never
  an inline `${{ }}` (semgrep run-shell-injection). → the "Run" step comment.
- The private-module App token is minted only when `private-modules` is set and
  the trigger is not `pull_request_target` / `workflow_run`
  (`UNTRUSTED_TRIGGER`); the job-local gitconfig lives in `RUNNER_TEMP` and is
  revoked under `always()`; the remote Go cache is disabled whenever private
  modules are in scope. → `HAS_CI_APP`, "Revoke private-module credential",
  "Resolve Go cache".
- The step summary reads only the job-local output file the "Run" step created
  (`output_ready`), never runner leftovers. → "Job summary".

**Reusable workflows** → `docs/design-notes/security-and-supply-chain-workflows.md`,
`docs/design-notes/pr-issue-check.md`

- `security-sarif.yml` is informational by default; fail-closed enforcement
  exists only under `run_go && run_gosec && gosec_blocking`
  (`EFFECTIVE_BLOCKING`); `gosec_on_pull_request: false` drops gosec and that
  mode on `pull_request` events. Caller-configuration checks such as
  `scan_path` validation fail independently of either. The Go scanners run on the toolchain of
  the repository root `go.mod` unless `go_version` is set. → the input
  descriptions and the "Set up Go" step.
- `GO-2026-5932` (`golang.org/x/crypto/openpgp`, unmaintained, no fix) is
  filtered per scanner with the narrowest scope each SARIF can express:
  govulncheck drops it at `note` level only, the Trivy SARIF in
  `sbom-source.yml` / `sbom-image.yml` drops it by rule id, `scorecard.yml`
  drops a `VulnerabilitiesID` finding whose sole vuln is that id; Grype needs no
  filter because `only-fixed: true` already excludes it. Each filter keeps the
  original SARIF on error. → the filter steps naming that id.
- `mise-audit.yml` is informational: findings go to code scanning
  (`category: mise-audit`) and the run fails only when the audit cannot run or
  `directories` is invalid. The per-directory logs are merged into one SARIF
  run because an audit in a subdirectory also reports its parent configs. Only
  `[tools]` pins are audited, not task-level tools. The caller's config loads
  as trusted, so its `exec()` templates run in the audit job: never call it
  from `pull_request_target`. Only the upload job holds
  `security-events: write`. → the header comment and the "Audit mise config"
  step.
- `scorecard.yml` never publishes to the public OpenSSF API:
  `publish_results: false` is hardcoded and the `publish` input is kept only for
  caller compatibility. The posture-noise filter writes `results.filtered.sarif`
  and uploads under `category: scorecard`. → the header comment and the filter
  step.
- `pr-issue-check.yml` enforces only PRs whose base equals `enforce_base`
  (default `dev`); other bases, fork PRs and Bot-authored PRs
  (`pull_request.user.type == "Bot"`, or the machine account `nics-dp-bot`,
  which GitHub reports as a `User`) pass with a skip summary — closing
  keywords register only on the default branch, forks cannot mint the App
  token, and automation PRs have no human issue behind them. The
  closing-reference lookup uses `GITHUB_TOKEN`; the Project field lookup uses
  the ci-read App token. → the header comment, the "Guard" step.
- `dependency-review.yml` must be called from a `pull_request`- or
  `pull_request_target`-triggered workflow (the action needs the PR base/head
  refs); `node-dependency-submission.yml` exists apart from the Go one
  because GitHub's dependency graph does not parse `bun.lock`, and admits only
  `push` / `schedule` / `workflow_dispatch` callers: any other trigger fails
  before checkout, so its `contents: write` job never checks out pull-request
  code. → the header comments, `SNAPSHOT_EVENTS`.
- `auto-release.yml` snapshots `source_branch` (default `dev`) and back-merges
  main into it after tagging. meta has no `dev` branch and works on `main`
  directly: `self-release.yml` passes `source_branch: main`, which makes the
  merge a no-op and skips the back-merge, and `self-pr-issue-check.yml` gates
  PRs to `main`. → the `source_branch` input and the "Back-merge main into
  source branch" step.
- `auto-release.yml` runs `mise run all` and fails if the tree changed; the
  secret scans run as separate steps after it. → "Run mise run all".
- meta has its own version number; it does not follow the DCF project's. Release
  whenever `main` holds something worth a version, such as a finished batch of
  work or a breaking change to an atom, a workflow input or the preset, without
  waiting for a DCF release. → `self-release.yml`, run on `main`.

**GitHub Apps and secrets** → `docs/design-notes/github-apps-and-secrets.md`

- Client ids come from org variables (`CI_READ_APP_CLIENT_ID`,
  `SCORECARD_APP_CLIENT_ID`, `PRE_RELEASE_APP_CLIENT_ID`), auto-available to
  reusables via `vars`; private keys are passed by the caller as
  `workflow_call` secrets (`ci_read_app_private_key`,
  `scorecard_app_private_key`, `pre_release_app_private_key`). No PAT anywhere.
  The legacy `ci_read_app_id` input no longer exists. → each workflow's
  `secrets:` declaration.
- The scorecard App is used by `scorecard.yml` only; the release App only by
  `auto-release.yml` for non-dry-run releases; DockerHub credentials only by
  `image-release.yml` (`dockerhub_username` / `dockerhub_token`).

**Renovate**

- The org preset leaves `github-actions` unpinned by digest on purpose so the
  mutable `nics-dp/meta/...@main` reusables keep working; Dockerfile and
  compose images do get `pinDigests`. Internal `github.com/nics-dp/**` Go
  modules are disabled (a consumer moves its pin with `GOWORK=off go get
  <module>@<commit>`). → the `description` fields of those `packageRules` in
  `renovate-preset.json`.
- Consumers pin meta's reusable workflows by commit (`@<sha> # main`). These
  bumps are the one ordinary update that does not wait on the Dependency
  Dashboard: the PR opens as soon as `main` moves. → the `meta reusable
  workflows` rule in `renovate-preset.json`.
- Renovate coverage of this repository's pins is split: the org preset's mise
  task-header managers see `aqua:`/`github:`/bun pins in the atoms and its
  `hk.pkl` manager the hk `package://` pins (the `Config.pkl` amends and the
  `Builtins.pkl` import, one dependency that must stay on one version —
  consumers copy that file, which is why it is not meta-only); meta's own
  `renovate.json` carries custom managers for everything else (core tools such
  as shellcheck, zizmor, trivy and grype, `go:` module tools, `go install`
  lines and marked workflow inputs, the mise version). The preset keeps every
  other update on the Dependency Dashboard until someone approves it there
  (`dependencyDashboardApproval`); only then does Renovate open a PR. Security
  fixes are exempt on purpose: Renovate's `vulnerabilityAlerts` defaults turn
  the approval off, so they open a PR at once. Renovate merges a PR once its
  checks pass and GitHub allows the merge: every update in the repositories of
  the preset's automerge rule, which are those whose default branch requires
  approvals, and security fixes everywhere (`vulnerabilityAlerts.automerge`,
  applied after every package rule, so it overrides a repository's
  `automerge: false`). The approvals hold only while Renovate is not a bypass
  actor of the org ruleset. `platformAutomerge` stays off because GitHub's own
  auto-merge ignores checks that are not required. `rebaseWhen` is `auto`, so
  such a PR is updated and tested again whenever its base moves. Regression suite:
  `python3 .github/tests/test_renovate_automerge.py`. meta's package rules only
  group dependencies, set release age and schedule, and hold back the releases an
  atom cannot use. → `renovate.json`,
  `renovate-preset.json`.

**Meta's own CI** → `docs/design-notes/meta-self-ci.md`

- The check names in `ci.yml` (`Arbitre`, `Mise Tasks`, `ShellCheck`,
  `Zizmor Action`, `Grype Path (high, fixed)`,
  `GitHub Actions Scanner (experimental)`, `Secret Scan`, `Deep Secret Scan`)
  are what an org-ruleset required-check policy references; `Zizmor Action`
  replaced the old matrix `Zizmor` name, so rename together with the ruleset,
  not before.
- `Zizmor Action` passes `token: "offline-placeholder"`: the action requires a
  value even with online audits disabled, and it is deliberately not
  `github.token` or a secret. → the comment above that input in `ci.yml`.
- `GitHub Actions Scanner (experimental)` is informational: findings and
  failures are reported as `findings` / `incomplete`, never as a false `clean`,
  and the repo token reaches the scanner only on trusted triggers.
  → the `GITHUB_TOKEN` expression and "Classify scanner result" in `ci.yml`.
- `Grype Path (high, fixed)` blocks fixed High/Critical findings only
  (`only-fixed: true`, `severity-cutoff: high`) and fails on any cleanup
  failure; Medium and unfixed findings are outside its policy. → the
  `grype-path` job in `ci.yml`.

## Gotchas the code does not show

- `?ref=main` is mutable: an atom change is live for every consumer on its next
  `mise run` after `meta:bump` or a cache expiry, and a `configs/` change is
  live immediately (raw URL fetched at runtime) except where a consumer commits
  a repo-local copy. There is no sync workflow.
- An atom signature change is a breaking API change for every consumer in the
  polyrepo map. The intended escape is a tag (`git tag -a v1 …`) and moving
  consumers from `?ref=main` to `?ref=v1`.
- Inserting or removing workflow lines shifts `zizmor.yml`'s `file:line`
  dispositions. The symptom is a `dangerous use of GitHub App tokens` finding
  (`iac:zizmor` exit 14) that looks like a new security problem but is only an
  offset; re-point the entries.
- `lib/fetch-config` and `node:lighthouse` detect a repo-local config by file
  presence, so a fetched file left behind by a hard-killed run is treated as
  repo-local until removed.
- `ci_read_app_id` is not a declared input any more; GitHub rejects a call that
  still passes it.
- `mise-task.yml` and the definition-check atoms assume a bash-capable runner
  and a `RUNNER_TEMP` that is absolute and single-line; the steps refuse to run
  otherwise rather than fall back.
- `security-sarif.yml`'s `scan_path` scopes only trivy config and semgrep; the
  Go scanners always build the root module.

## Testing and style

- There is no general test task. Validation is `mise run all`; run it (and
  `mise run iac:arbitre <file>` for a single workflow) before committing.
  Regression suites live under `.github/tests/`; a change to the semgrep
  suppression filter in `security-sarif.yml` must run
  `test_semgrep_suppression.py`. → the command in
  `.github/tests/fixtures/semgrep/README.md`.
- New atom: `.mise/tasks/<category>/<name>`, first lines `#!/usr/bin/env bash`,
  `#MISE description=…`, `#MISE hide=true`, tools in `#MISE tools={…}` when
  the atom needs any, mode `100755`. Bash only; ShellCheck runs at
  `--shell=bash --severity=warning`. Atoms run under whatever `bash` the
  `#!/usr/bin/env bash` shebang resolves to, which on macOS is the system
  bash 3.2, and ShellCheck does not flag what breaks there: under `set -u`
  expand a possibly-empty array as `${a[@]+"${a[@]}"}`, and use no bash 4+
  builtins or expansions (`declare -A`, `mapfile`, `${v,,}`).
- Workflows: every `uses:` of an external action is SHA-pinned with a version
  comment. Reusable workflows are the deliberate exception: `ci.yml` calls
  `mise-task.yml` and `self-mise-audit.yml` calls `mise-audit.yml` by local
  path, so a pull request that changes the reusable runs its own copy; the
  other `self-*.yml` callers use `@main`. Workflow inputs cross into `run:`
  through `env:`, not inline expressions. Private job state — the gitconfigs
  that carry App tokens, `security-sarif.yml`'s `GOBIN` and gosec mise root,
  `mise-task.yml`'s job-local Go cache roots — lives under `RUNNER_TEMP` and is
  removed under `always()`; scanner outputs meant for upload
  (`results.filtered.sarif`, `semgrep.sarif`) stay in the workspace. → each
  workflow's cleanup steps.
- No hard-coded counts, line numbers or duplicated version literals in
  `CLAUDE.md` / `docs/design-notes/`; point at the file that holds the pin.

## Polyrepo map

Everything in this repository is a contract consumed elsewhere; there is no
vendored copy of a consumer here. The consumers below were read from each
repository's `origin/dev` on 2026-09-08; re-verify there before asserting how a
consumer uses a contract.

| Contract (owned here)                                                                                               | Consumers                                                                                                                                                                                                                                                                                                                                    |
| ------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `.mise/tasks` atoms via `task_config.includes = ["git::https://github.com/nics-dp/meta.git//.mise/tasks?ref=main"]` | libdcf, ZenQuery, dcf-platform (root, `backend/`, `cli/` and `frontend/`), dcf-proxy, dcf-access (root, `backend/`, `cli/` and `frontend/`), dcf-catalog (root, `backend/`, `backend/vecsea/` and `frontend/`), dcf-service, dcf-synth (root and `synth-core/`), dcf-mcp, otel-bundle, dcf-local-env, dcf-smoke, dcf-autoCICD, dcf-cloud-env |
| `templates/facades/*` (copied, then extended per repo: `release-check`, …)                                         | every consumer above owns its own `mise.toml`; a template change does not propagate                                                                                                                                                                                                                                                          |
| `mise-task.yml`                                                                                                     | every consumer above except dcf-autoCICD and dcf-cloud-env                                                                                                                                                                                                                                                                                   |
| `pr-issue-check.yml`                                                                                                | every consumer above except dcf-cloud-env, plus dcf-db-cfg and dcf-cfg-templates                                                                                                                                                                                                                                                             |
| `auto-release.yml`                                                                                                  | libdcf, ZenQuery, dcf-platform, dcf-proxy, dcf-access, dcf-catalog, dcf-service, dcf-synth, dcf-mcp, otel-bundle                                                                                                                                                                                                                             |
| `sbom-source.yml` / `codeql-reusable.yml`                                                                           | the `auto-release.yml` set for `sbom-source.yml`; the `auto-release.yml` set plus dcf-local-env for `codeql-reusable.yml`                                                                                                                                                                                                                    |
| `go-release.yml`                                                                                                    | dcf-platform (`backend/` and `cli/` with `artifact_prefix`), dcf-proxy, dcf-access (`backend/` and `cli/` with `artifact_prefix`), dcf-catalog, dcf-service, dcf-synth, dcf-mcp, otel-bundle                                                                                                                                                 |
| `artifacts-comment.yml`                                                                                             | none: no caller wires a PR snapshot build                                                                                                                                                                                                                                                                                                    |
| `image-release.yml` + `sbom-image.yml`                                                                              | dcf-platform, dcf-proxy, dcf-access, dcf-catalog, dcf-service, dcf-synth, dcf-mcp, otel-bundle                                                                                                                                                                                                                                               |
| `security-sarif.yml` / `scorecard.yml`                                                                              | libdcf, ZenQuery, dcf-platform, dcf-proxy, dcf-access, dcf-catalog, dcf-service, dcf-synth, otel-bundle, dcf-local-env, dcf-smoke (not dcf-mcp)                                                                                                                                                                                              |
| `dependency-review.yml`                                                                                             | libdcf, ZenQuery, dcf-platform, dcf-proxy, dcf-access, dcf-catalog, dcf-service, dcf-synth, dcf-mcp, otel-bundle, dcf-local-env                                                                                                                                                                                                              |
| `mise-audit.yml`                                                                                                    | none: no consumer calls it yet                                                                                                                                                                                                                                                                                                               |
| `quality-report.yml` | none yet: the weekly `quality-scan.yml` of each repository with CRAP and mutation atoms is to call it |
| `go-dependency-submission.yml` / `node-dependency-submission.yml`                                                   | Go: libdcf, ZenQuery, dcf-platform, dcf-proxy, dcf-access, dcf-service, dcf-synth, otel-bundle. Node: dcf-platform `frontend/`, dcf-access `frontend/`, dcf-catalog `frontend/`                                                                                                                                                              |
| `configs/*` fetched at atom runtime (`META_CONFIG_BASE`)                                                            | dcf-platform `frontend/` and dcf-catalog `frontend/` set `META_CONFIG_BASE` explicitly to the default; dcf-access `frontend/` relies on the default; dcf-platform `frontend/`, dcf-access `frontend/` and dcf-catalog `frontend/` commit the vitest / vite config and knip config that `node:test` / `node:knip` require                     |
| `renovate-preset.json` via `github>nics-dp/meta:renovate-preset`                                                    | every consumer above except dcf-mcp, dcf-autoCICD and dcf-cfg-templates, which had no `renovate.json` on `origin/dev`; plus dcf-claude-plugins, which consumes the preset only (no `mise.toml`, no workflow calls)                                                                                                                           |
| Org variable / secret names (`CI_READ_APP_CLIENT_ID`, `ci_read_app_private_key`, …) and the `README.md` setup steps | callers of the reusable workflows whose `workflow_call` block declares them (read the file; `dependency-review.yml`, `artifacts-comment.yml`, `node-dependency-submission.yml` and `sbom-image.yml` declare none)                                                                                                                            |

## Design notes

`docs/design-notes/` holds the long-form rationale moved out of this file. Code
and workflow files win over them; prune rather than extend.

## Comments are present tense

Code is the source of truth. Every comment, docstring or doc line you add or rewrite states
what the code does now and why it must stay that way. Documents that exist to hold history
(design notes' history sections, runbook incident records, the changelog) are exempt;
everything else points at them instead of repeating them.

- No issue, PR or review references (`#123`, `libdcf#533`, `fix #2`, `round 3`, `Task 4`)
  in the comments, docstrings or docs you add or rewrite. Exceptions: a CLAUDE.md rule may
  cite the issue that is its rationale, and spec, ADR and design-note pointers, RFCs and
  third-party bug links stay.
- No dates, dated rulings or phase anchors (`since P2`, `v0.2 之前`, `第一階段`).
- No before/after narrative: `previously`, `used to`, `no longer`, `is now`, `the old X`,
  `before the fix`, `this change`, `一度`, `修正之前`. Keep a guard's rationale, drop its
  origin story; a regression test names the failure it rejects, not the commit that caused it.
- No counts of things the code enumerates (how many handlers, channels or packages exist);
  name the class.
- No repeated toolchain pins: a version lives where the tool reads it (`mise.toml`, `go.mod`,
  lockfiles, the Dockerfile base image) and prose points there. Contract versions such as
  `/api/v1` are not pins.
- A rewrite must be true of the code as it is. Dropping the number and keeping the sentence
  leaves stale claims (a renamed test, an exemption absent from the code, a guarantee that
  holds only while a file is being written). Check the pointer before shipping.
- Docstrings are comments. Identifiers and string literals are not, and a test that reads
  source files must not locate code by a comment's wording. A guard whose subject is a doc's
  own text reads that text, and fails loudly when the anchor is reworded.
