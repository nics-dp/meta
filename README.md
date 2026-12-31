# meta

nics-dp 組織共用 mise tasks + reusable GitHub Actions workflows + 共用設定檔之 meta repo。本 repo 無可建置程式碼，純配置與 CI/CD 基礎設施。

## 內容總覽

| 目錄/檔案              | 說明                                                                                                                                                                                       |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `.github/workflows/`   | Reusable GitHub Actions workflows (`mise-task.yml` 為核心；release / sbom-image / codeql / utility 等)                                                                                       |
| `.mise/tasks/`         | 共用 mise atomic tasks (`ci/`, `iac/`, `go/`, `node/`, `py/`, `sbom/`, `gs/`, `dc/`, `doctor/`, `meta/`, `mise/`, `lib/`)，consumer 透過 `git::` remote includes 引用                                             |
| `templates/facades/`   | mise.toml facade templates (`mise.go-service.toml`, `mise.go-lib.toml`, `mise.frontend.toml`, `mise.python.toml`, `mise.image.toml`) — copy 後依需求加 repo-specific 即可使用 |
| `configs/`             | 共用設定檔 (`eslint.config.js`, `.prettierrc.json`, `.prettierignore`, `.oxfmtrc.json`, `lighthouserc.json`, `playwright.config.ts`)。`vitest.config.ts` / `knip.json` 改為 repo-local（各 consumer commit 自家 root 檔，工具自動發現）；`.golangci.yml` 亦非共享（見下方例外） |
| `renovate-preset.json` | Org-level Renovate preset (`extends` from consumer `renovate.json`)                                                                                                                        |

## Mise Tasks — Facade Pattern

Consumer repo 採 facade pattern：自家 `mise.toml` 暴露標準頂層 vocabulary，底層 `depends` 到本 repo atoms。`mise tasks ls` 只看到 facade，atoms 全 hidden。

```toml
[task_config]
includes = ["git::https://github.com/nics-dp/meta.git//.mise/tasks?ref=main"]
```

Facade templates 於 `templates/facades/`，包含 `[settings]` / `[tools]` / `[env]` / `[task_config]` / facade `[tasks.*]` 全套。Consumer 複製進自家 `mise.toml` 後依需求改 `[env]` 或加 repo-specific tasks 即可。

### Atomic API

所有 atoms 標 `#MISE hide=true`，consumer 透過 `depends` 呼叫。Atom 簽名一旦穩定（Phase E tag `v1`）視為 versioned API，breaking change 須協調升 ref。

| 類別      | Atoms                                                                                                                                                                                          | 用途                                                                                                                                                                                                                                                                                                                                                                                                |
| --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ci:*`    | semgrep, trivy-license, betterleaks, trufflehog, toolchain-pins                                                                                                                                | 通用 CI 檢查（語言中立）。`ci:semgrep` 引擎已改為 OpenGrep（原生 single-binary semgrep fork，無 Python；CLI/registry packs drop-in 相容，task 名與簽名不變）。`ci:betterleaks`＝快速 secret 掃描 PR gate（Gitleaks fork，PR 上優先掃 base..HEAD，base ref fetch 失敗則 fallback 全歷史）；`ci:trufflehog`＝deep/release scan，只報經驗證的 live secrets；`ci:toolchain-pins`＝檢查 go/python/node/bun 版本在 mise.toml、go.mod、Dockerfile、workflows `*_version`/`*-version`、.python-version、.nvmrc 間一致（與 Renovate preset 的 `<lang> toolchain` 群組共用這些主要來源），另檢查 repo-local `.mise/tasks` 內的映像參照（preset 無對應 manager，由 consumer 自備 manager 或人工更新，gate 只負責比對）；每個 pin 都必須是同一個完整 `X.Y.Z`，只到 `X.Y` 或 `X` 的短 pin 直接判失敗（SHORT）；README 一律不寫版本，只寫「版本見 `mise.toml`」（Go 見 `go.mod` 的 `toolchain` 行；有已追蹤的 `go.work` 時它也是版本來源，一樣比對；其目錄樹下的 `go.mod` 只比對 `toolchain` 行） |
| `iac:*`   | trivy, img:hadolint, arbitre, shellcheck, zizmor                                                                                                                                                | IaC misconfig + Dockerfile lint + workflow/task definition lint；`shellcheck` 動態枚舉 Git index 中全部 tracked task/helper，僅接受 stage 0、mode 100644/100755、regular non-symlink，並以 Bash dialect + warning threshold 掃描；`zizmor` 以 offline、strict collection、regular persona、high threshold 掃本機 workflow/composite action，僅套用 `zizmor.yml` 精確行號 baseline                                                                                                                                                                                                                                                                                                                                                |
| `go:*`    | api-fix, audit, build, bench-compare, clean, crap, dead-code, deptree, dev, generate, install, lint-check, lint-fix, mutate, report, run, sast, test, update, workspace                    | Go 建置/測試/Lint/安全/模組。`go:crap` 以 crapper 計算 CRAP 分數（coverage 取自與 `go:test` 相同參數的測試執行），PR 上只評變更檔，`--threshold`（預設 30）超過即失敗，`--all` 評整個 module，`--report-only` 只出報表；`go:mutate` 以 gremlins（`py:mutate` 以 mutmut、`node:mutate` 以 StrykerJS）對 PR 變更檔做 mutation testing，任何 mutant 存活即失敗；等價 mutant（沒有測試分得出來）可在被改的那一行加註解 `//mutate:equivalent "<mutation>" <原因>` 豁免，`<mutation>` 照 atom 輸出的寫法（如 `"+ -> -"`），每列一次豁免一個 site（同一行有兩個相同的 mutation 要列兩次），豁免列的 mutation 在該行找不到、對到的 site 沒被 coverage 涵蓋、或缺 mutation／原因時同樣失敗；對到的 mutant 被判成 killed 時只印 `NOTICE`、不算失敗，因為逾時的測試也算成 kill（`py:mutate`、`node:mutate` 相同；`.py` 檔用 `#`，其餘用 `//`）。工具自己的停用註解（gremlins 的 `//nomutant:`、StrykerJS 的 `// Stryker disable`）不接受，有這種註解就失敗。兩者都需 caller 以 `fetch-depth: 0` checkout 才能比對 base branch，crapper 取預設分支的最新版（`lib/quality-tools`），mutation 工具的版本釘在各 atom；兩者都接受 `--shard k/n`（0-based），把排序後的檔案清單依位置取 `i % n == k` 那份，讓 CI matrix 的 n 個 job 分攤（`go:mutate`、`py:mutate` 以 mutant 為單位分，不看檔案），每個 shard 仍跑整個專案的 coverage（任一測試都可能涵蓋任一檔），空 shard 直接通過；`go:workspace` 產生跨 repo 開發用的 `go.work`（見下方「Go workspace」）；`go:api-fix` 跑兩輪 `go fix`：先 production build（含 `//go:build !test` 檔），再 `-tags=$GO_TEST_TAGS`（涵蓋帶該 tag 的測試檔與 seam）；`go:test` 預設只跑 unit；flags：`--race`、`--coverage`、`--bench [--pattern X]`、`--full`；`go:report` 從 coverage.out 產 HTML+MD（自動讀 `go.mod` module path 解析 component）；`go:bench-compare` 跑 benchstat；`go:dead-code` 用 `cmd/deadcode`，預設只分析 production（root 為所有 main package，常見於 `cmd/*`），`--whole-program` 才把測試一併納入並 root（`-tags "$GO_TEST_TAGS" -test`，預設 `test`）；`go:deptree` 用 `go mod graph`；路徑/tags/coverpkg 由 `lib/go-env` auto-detect            |
| `node:*`  | install, build, bench-compare, bundle-size, clean, crap, deptree, mutate, run, test, e2e, e2e-install, lint-check, lint-fix, oxlint, format-check, format-fix, oxfmt-check, oxfmt-fix, typecheck, typecheck-tsgo, sast, audit, update, knip, lighthouse      | JS/TS via bun。`lint`/`format`/`lighthouse` 拉 `configs/` shared；`test`/`knip` 用 repo-local config（各 repo 自家 root 檔，工具自動發現，缺檔即報錯）；e2e 用 Playwright；`node:clean [--deep]` 清 transient；`node:bench-compare` 跑 vitest bench × `--count` 後 merge JSON，無 flag 列對比 (mean ± rme + Welch t-test 完整 p-value)；`node:bundle-size` 偵 `.size-limit` config 用 size-limit，否則 fallback du+gzip。原生 binary 平行替代（opt-in，與既有 atom 並存）：`oxfmt-check`/`oxfmt-fix` ↔ prettier、`oxlint` ↔ eslint（script-only，不解析 .vue template）、`typecheck-tsgo` ↔ vue-tsc（.ts only，需 repo 自備 `*.vue` shim）；三者皆 bunx 無版本、版本由 consumer package.json devDep 控制；`node:crap` 同 `go:crap`，coverage 取自 vitest（repo 須有 `@vitest/coverage-v8` devDep，測試失敗只警告）；crapper 不解析 `.vue`，SFC 不評分。`node:mutate` 用 StrykerJS，介面與豁免註解同 `go:mutate`，也 mutate `.vue` 的 `<script>`（不含 template 與 `defineProps` 這類編譯巨集），只算 Vite 看得出有 import 該檔的測試（執行時才組出路徑的動態 import 不算），不列入 `*.generated.*`；StrykerJS 由 atom 裝在 `target/stryker`，repo 不需加 devDep，測試執行出錯的 mutant 不算 killed 也不算存活，列為 `UNREADABLE` 並讓 atom 失敗；測試用專案自己的 Node 跑，專案沒有或比 StrykerJS 要求的 22 舊時才用 atom 釘的版本 |
| `py:*`    | install, build, audit, bench-compare, clean, complexity, crap, dead-code, deptree, format-check, format-fix, license-custom, lint-check, lint-fix, mutate, profile, report, run, safety-db, sast, sbom-custom, test, typecheck, update | Python via uv + ruff + pytest + bandit + pip-audit + ty。`py:sast` (bandit)；`py:typecheck` (ty Beta / `--pyrefly`)；`py:dead-code` (vulture)；`py:complexity` (radon/xenon)；`py:deptree` (uv tree)；`py:safety-db` (safety<3)；`py:license-custom` (pip-licenses)；`py:sbom-custom` (cyclonedx-py)；`py:profile` 預設 cProfile，flags：`--instrument`/`--spy`/`--mem`/`--scalene`；env override 由 `lib/py-env`；`py:crap`／`py:mutate` 同 `go:crap`／`go:mutate`，coverage 取自 `PY_RUNNER coverage run -m pytest`（`coverage` 須在 test group）；`py:mutate` 以 mutmut 執行，每個 mutant 只跑會呼叫到該函式的測試，`--shard k/n` 分的是 mutant 而不是檔案，單一大檔也會分散到各個 shard；mutmut 自己的 `# pragma: no mutate` 不接受，有這種註解就失敗，請改用 `mutate:equivalent` |
| `sbom:*`  | source, enrich, trivy, grype                                                                                                                                                                   | Source SBOM 產生與漏洞掃描                                                                                                                                                                                                                                                                                                                                                                          |
| `gs:*`    | clone, update                                                                                                                                                                                  | Git submodules                                                                                                                                                                                                                                                                                                                                                                                      |
| `dc:*`    | up, down, pull, rec, clean                                                                                                                                                                      | Docker Compose 生命週期（本機 dev stack 起／停／拉取／重建／清除）                                                                                                                                                                                                                                                                                                                                  |
| `doctor:*` | tools, go-vendor, go-replace, go-private, go-cgo, dotenv, docker, docker-network, path, submodules, node-deps, py-venv                                                                       | `mise doctor project` 的唯讀探針，由 facade 的 `[doctor.checks]` 以 `mise run --quiet --skip-tools doctor:<atom>` 呼叫；通過 exit 0，失敗 exit 非 0 並在 stderr 印出原因。doctor atoms 不宣告 `#MISE tools`（`--skip-tools` 不會安裝缺的 task tool），只用 bash、git、docker 與專案自己的工具。`tools` 以 `mise ls --local --missing` 確認專案設定（含上層目錄與 `go.mod` 這類 idiomatic 版本檔，不含全域設定）要求的工具都已安裝；`go-vendor` 在 `go.mod` 有 `require` 卻缺 `vendor/modules.txt` 時失敗，其餘由 `go list -mod=vendor -m` 決定；`go-replace` 確認 `go.mod` 中的目錄 replace（右側不帶版本）目標有 `go.mod`；`go-private` 離線確認 `go.mod` 要求的 `github.com/nics-dp/*` 模組已在 `GOMODCACHE`（解壓目錄或 zip，套用大小寫編碼，目錄 replace 略過）；`go-cgo` 確認 `go env CC` 可執行（macOS 先確認 Command Line Tools）；`dotenv [file] [example]`、`path <path...>` 只確認存在、不讀內容；`docker` 確認 `docker info` 成功；`docker-network <name...>` 確認網路存在；`submodules` 確認沒有未初始化的 submodule；`node-deps` 確認 `node_modules/` 存在；`py-venv [dir]` 確認 `.venv/bin/python` 可執行，目錄有 `uv.lock` 時再以 `uv sync --check --frozen --offline --no-python-downloads --inexact` 確認 lockfile 預設群組的套件都已安裝（不建立、不修改環境，不連網；`--inexact` 容許 `py:install` 另裝的 test 群組），所以 `python.uv_venv_auto` 在 doctor 載入環境時建出的空 `.venv` 會判為失敗。Go atoms 設 `GOTOOLCHAIN=local`，不會下載 toolchain；讀取 `go.mod` 的 Go atoms 經 `lib/go-mod` 以 awk 讀 `go mod edit -json`，不需 jq |
| `meta:*`  | bump                                                                                                                                                                                           | 清 mise tasks cache 強制重抓 atom includes                                                                                                                                                                                                                                                                                                                                                          |
| `mise:*`  | validate                                                                                                                                                                                       | 驗證 mise 目前載入的完整 task graph（循環、缺少 dependency、usage 等）                                                                                                                                                                                                                                                                                                                              |
| `imp:*`   | check                                                                                                                                                                                          | 以 `lib/imp-check.py` 檢查 `docs/contract/` 的 Contract 與 `.imp.toml`，印出 behavior 覆蓋率；PR 上（或 `--base <ref>`）以 base branch 的 `.imp.toml` 判定，PR 改到程式碼而它改的 Contract 沒列 `tests` 即失敗，需 caller 以 `fetch-depth: 0` checkout；`--json` 輸出 JSON。consumer repo 不另存一份 checker |
| `lib/*`   | logs, go-env, go-mod, go-version, go-workspace, py-env, ci-isolate, quality-tools, imp-check.py, mutate-waive.py, gremlins-sites.py, mutmut-sites.py, mutmut-settings.py, mutmut-absent/, stryker/                                                                                                                           | 內部 sourced helper library；`go-workspace` 偵測 Go workspace 模式（`go env GOWORK`）並決定 `-mod=`：workspace 模式下為 `readonly`（go 指令在此拒絕 `vendor` 與 `mod`），`go:install` 此時略過 `go mod tidy`／`go mod vendor`；`ci-isolate` 在 definition checks 啟動外部命令前隔離 Git config 並移除 GitHub/private-module token env；`go-mod` 把 `go.mod` 的 require／replace 轉成以 `\037` 分隔的列，供 doctor atoms 使用                                                                                                                                                                                                                                                                                                                                                                         |

`mise tasks ls --hidden` 列出全部 atoms。

### Facade Vocabulary

| Facade   | 語意                                                                |
| -------- | ------------------------------------------------------------------- |
| `init`   | bootstrap deps, hooks, submodules                                   |
| `clean`  | wipe build artifacts / caches / transient state                     |
| `build`  | 產 binary / artifact                                                |
| `run`    | 本機跑 service                                                      |
| `test`   | unit / integration tests                                            |
| `bench`  | benchmarks                                                          |
| `ci`     | 全部 CI 檢查（lint + sast + audit + dead-code + deptree + semgrep + ...）|
| `sbom`   | 產 enriched SBOM + 掃描                                             |
| `update` | bump deps + refresh atom includes (`meta:bump`) + update submodules |
| `all`    | 便利組合：`init` → `build` → `test` → `ci`                          |

Repo-specific concepts (`stg:*`, `pgroll:*`, `benchmark:*`, `spec`, `example:*` 等) 留 repo 本地，不進 facade 層。

### Override 規則

Consumer 在自家 `mise.toml` 定義同名 task 即覆寫（mise 偏好近檔）。`update` facade 用 `meta:bump` 清 mise cache 強制下次 run 重抓 `main`；一旦 ref 改成 tag (`v1`)，`meta:bump` 變 no-op，須手動改 ref。

### 本機前置檢查（`mise doctor project`）

`mise doctor project` 執行 `mise.toml` 宣告的 `[doctor.checks.<name>]`，一次列出本機開發還缺什麼。每份 facade 範本結尾都依 archetype 宣告了適用於該類所有 repo 的檢查；`.env`、compose 的外部網路（`reverse-proxy`、`dcf-vpc`）與 `~/.config/dcf/certs` 這類依 repo 而定的檢查附為註解範例，依 repo 需要取消註解。

| Facade       | 啟用的檢查                                                                                                              | 註解範例                                        |
| ------------ | ----------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------- |
| `go-service` | tools、go-replace／go-private／go-cgo（depends tools）、go-vendor（depends go-replace、go-private）、submodules、docker | dotenv、docker-network（depends docker）、certs |
| `go-lib`     | tools、go-replace／go-private／go-cgo（depends tools）、go-vendor（depends go-replace、go-private）                     | —                                               |
| `frontend`   | tools、node-deps                                                                                                        | dotenv                                          |
| `python`     | tools、py-venv（depends tools）                                                                                         | dotenv                                          |
| `image`      | tools、docker、submodules                                                                                               | —                                               |

- `[doctor]` 不能放進設定層級的 `include`（mise 回 `` `doctor` is not supported in a config include ``），所以檢查宣告在各 repo 自己的 `mise.toml`，`run` 呼叫 `mise run --quiet --skip-tools doctor:<atom> …`，判斷邏輯集中在 atom。
- `--skip-tools` 讓 doctor 不安裝任何東西：已安裝的工具照常放上 PATH，缺的工具不會在別的檢查裡以安裝失敗出現，而是由 `tools` 檢查以自己的名字回報一次（hint：`mise install`）。atom 會執行專案工具的檢查（Go 類，以及會執行 uv 的 py-venv）depends `tools`，缺工具時顯示 BLOCKED；只用 bash、git、docker 的檢查不 depends，照常回報自己的狀態。
- 每個檢查都設 `timeout = "60s"`（mise 預設 10s，`[doctor]` 層沒有共用的 timeout 鍵）。atom 快取是冷的時候（例如 `meta:bump` 之後），每個檢查內層的 `mise run` 會同時 clone 一份 meta include，慢速網路上 10s 不夠；60s 仍會擋下卡住的探針，例如沒有回應的 Docker daemon。
- `description`、`run`、`hint` 經 Tera 渲染，可用 `{{ vars.x }}`；`run` 內不能直接寫 Go template 的 `{{ }}`。
- mise 會丟棄檢查的輸出，報告只顯示 PASS／FAIL／BLOCKED、exit status 與 `hint`。要看失敗原因，直接執行 atom，例如 `mise run doctor:go-vendor`。
- `depends` 指向的檢查沒通過時，該檢查顯示 BLOCKED，不執行，也不顯示 `hint`。
- 檢查只看狀態：不讀 `.env`、token 或憑證檔的內容，不連網，不做登入或認證診斷。
- Agent 的 sandbox 若拒絕存取 `.env` 或 Docker socket（Claude Code 的 sandbox 會擋 `.env`），對應檢查會判為失敗，所以 `mise doctor project` 由開發者自己在終端機執行。

### Go atoms 之 env 覆寫

`go:test` / `go:report` 透過 `lib/go-env` 自動偵測：

| Env var          | Default                                                     | 用途                               |
| ---------------- | ----------------------------------------------------------- | ---------------------------------- |
| `GO_TEST_TAGS`   | `test`                                                      | `go:test`/`go:bench-compare` 的 `-tags=` build tags；`go:api-fix` 第二輪 `go fix` 帶入；`go:dead-code` 僅 `--whole-program` 時帶入 |
| `GO_TEST_PATHS`  | `./test/...`（如 `test/` 存在）/ `./...`                    | 測試目標 paths                     |
| `GO_TEST_MOD`    | `readonly`（Go workspace 模式）/ `vendor`（如 module root，即 `go.mod` 所在目錄，有 `vendor/`）/ `mod` | `-mod=` 模式，由 `lib/go-workspace` 決定 |
| `GO_COVERPKG`    | `<go.mod module>/internal/...`（如 `internal/` 存在）/ empty | `-coverpkg=` 範圍                  |
| `CGO_ENABLED`    | `1`                                                         | race detector 須 cgo               |
| `GO_TEST_CGO_ENABLED` | empty                                                  | 有設定時覆寫 `CGO_ENABLED`，只作用於 source `lib/go-env` 的 atom（`go:test`、`go:crap`、`go:mutate` 等）；給建置關 cgo、但測試 package 連結 cgo-only 依賴的 repo |
| `QUALITY_MUTATE_MEMORY_MAX` | `3G` | `go:mutate` 每個 mutant 的測試執行的記憶體上限（位元組或 `K`／`M`／`G` 後綴），`off` 關閉；傳給 gremlins 的 `--test-memory-limit`，每 0.3 秒量一次整個 process group 的 RSS。超量的 mutant 會停掉。gremlins 事先在同樣的上限內、不啟用任何 mutant 跑過同一批測試（schemata build）的才算 killed；沒有這項基準時，可能是測試本身就要這麼多記憶體，改列 UNREADABLE（沒有判定），atom 失敗。`3G` 讓 2 核的 private repo 標準 runner 上兩個並行 worker 合計 6 GB |
| `QUALITY_MUTATE_MAX_WORKERS` | empty（每核一個） | `go:mutate`／`py:mutate`／`node:mutate` 同時跑的 mutant 上限（gremlins 的 `--workers`、mutmut 的 `--max-children`、StrykerJS 的 `--concurrency`）；須為正整數，否則 atom 失敗。本機核心多時調低可省 CPU、記憶體與暫存空間；private repo 的 GitHub-hosted runner 只有 2 核，設了也不變 |

`go:report` 額外自動讀 `go.mod` module path 解析 component（支援短 module 名與 hostname-style `github.com/<org>/<repo>` path；在 module 根目錄下的專案目錄執行時，以 module path 加該目錄為前綴，專案外的 package 標為 `(module) <component>`）。

### Go workspace（`go.work`）跨 repo 開發

同時修改 library（libdcf / ZenQuery）與其下游服務時，用 Go workspace 讓下游直接編譯本機的 library，不改任何 `go.mod`（不寫 `replace`），也不 commit `go.work`。CI 不使用 `go.work`。

**1. 建立並啟用（每個 shell 一次）**

```bash
export GO_WORKSPACE_ROOT="$HOME/Work/dcf"                  # 放各 repo clone 的根目錄（子目錄結構不限）
cd "$GO_WORKSPACE_ROOT/<任一 DCF repo>"
mise run go:workspace                                       # 寫出 $GO_WORKSPACE_ROOT/.go-workspace/go.work
export GOWORK="$GO_WORKSPACE_ROOT/.go-workspace/go.work"   # 必須是絕對路徑
```

- `go:workspace` 掃描 root 底下的 `go.mod`（略過 `vendor`、`.git`、`.worktree` 等），只納入「require 另一個本機 module」的 module 及被它 require 的 module；與其他本機 module 無相依的 module 不納入。同一 module path 出現多次時取排序第一個，`--use <dir>`（可重複）改用指定目錄（例如 library 的 worktree）；`--out <file>` 換輸出位置。
- 找不到 `go:workspace` 時先 `mise run meta:bump`。clone 新 repo 或換 worktree 後重跑一次。

**2. 開發（`GOWORK` 已設定）**

- 直接改 library checkout，下游的 build／test 立即用到，不需 `go get` 或 vendor。
- 下游照常 `mise run build`／`mise run test`／`mise run dev`／`go generate ./...`。採用 `lib/go-workspace` 預設值的 Go atoms 會用 `-mod=readonly`，`go:install` 略過 tidy／vendor。repo 自己的覆寫不會被改寫：`EXTRA_BUILD_FLAGS`、`.air.toml`、明確設定的 `GO_TEST_MOD` 或 task 內的 `go` 指令若寫死 `-mod=mod`／`-mod=vendor`，在 workspace 模式會失敗，請改為不指定 `-mod`（或依 `GOWORK` 選值）。依賴改從 module cache 讀（不讀 `vendor/`），首次需能連到 proxy.golang.org。

**3. 收尾：開 PR 前關掉 workspace**

1. library 先開 PR 並合進 `dev`，記下合併後的 commit SHA。
2. 每個下游 repo：

   ```bash
   export GOWORK=off                                      # 或 unset GOWORK
   go get github.com/nics-dp/libdcf@<libdcf commit SHA>  # ZenQuery 同理
   mise run init                                          # tidy + vendor
   mise run all                                           # 與 CI 相同的完整檢查
   git add go.mod go.sum                                  # vendor/ 已 gitignore
   ```

3. 合併順序：library → 下游。

**規則與常見錯誤**

- 不 commit `replace` 或 `go.work`。`go.work` 一律放在各 module 的上層目錄之外，只透過 `GOWORK` 生效：go 指令會從工作目錄往上找 `go.work`，放在 root 會讓底下所有 module 進入 workspace 模式，未列入的 module 因此編不過；`--out` 指到這種位置會被拒絕。
- workspace 讓所有成員共用一份依賴版本清單，結果可能與各 repo 單獨建置不同；以 `GOWORK=off` 的結果為準。
- `-mod may only be set to readonly or vendor when in workspace mode`：某處寫死了 `-mod=mod`／`-mod=vendor`，改為不指定 `-mod`，或該指令前加 `GOWORK=off`。
- `'go mod vendor' cannot be run in workspace mode`：該步驟改以 `GOWORK=off` 執行。
- `no scan root`：設定 `GO_WORKSPACE_ROOT` 或傳 `--root <dir>`。

### Python / Node atoms env 覆寫

`py:*` 透過 `lib/py-env`：`PY_RUNNER` (default `uv run --group test`)、`PY_TEST_PATHS`、`PY_LINT_PATHS`、`PY_BANDIT_PATHS`、`PY_BANDIT_EXCLUDE`、`PY_COVERAGE_FILE`。

`node:bundle-size` 用 `BUNDLE_SIZE_DIR` 指定掃描目錄（default `dist`）。

### Transient 檔 — gitignore 建議

Atoms 跑完會在 repo 根產 transient 檔。`mise run go:clean` / `node:clean` / `py:clean` 可清，但建議直接列 `.gitignore`：

```gitignore
# Go
coverage.out
coverage.html
coverage.md
bench-*.txt
bin/

# Node
dist/
build/
.next/
.turbo/
.vite/
coverage/
playwright-report/
test-results/
.lighthouseci/
.eslintcache
bench-*.json

# Python
.pytest_cache/
.ruff_cache/
.mypy_cache/
.coverage
coverage.xml
htmlcov/
sbom.json
sbom-py.json
__pycache__/
.benchmarks/
dist/
build/
.venv/

# SBOM artifacts (all langs，sbom facade 產出)
enriched-source.cdx.json
sbom-source.cdx.json
```

Atoms 之 trap cleanup 結束時清 curl 下來的 shared config (`eslint.config.js`、`.prettierrc.json`、`playwright.config.ts`、`lighthouserc.json`)，但 atom 中斷時可能殘留 — 若 repo 不另放可一併 ignore。（`vitest.config.ts` / `knip.json` 已改 repo-local，不再 curl，故不在此清單。）

> **`.golangci.yml` 例外**：由 consumer repo **自家 commit**（非 curl），須含 `gofumpt.module-path: <repo-module>` 設定（golangci-lint 自動推導對無 `.` 模組名會誤判 stdlib，致 gci↔gofumpt import 互相 false positive）。範本直接 ref 既有 Go repo 之 `.golangci.yml`。

---

## CI Workflows

### mise-task.yml — Reusable Mise Task Runner (核心)

封裝 `actions/checkout` + `jdx/mise-action` + 私模 git config + run + summary + enforce。Action 版本中央 pin 於此檔，下游無需各自 pin。

Consumer ci.yml 用 matrix 呼叫：

```yaml
jobs:
  checks:
    name: ${{ matrix.name }}
    strategy:
      fail-fast: false
      matrix:
        include:
          - { name: "Go Lint",       task: "go:lint-check" }
          - { name: "Go SAST",       task: "go:sast" }
          - { name: "Go Audit",      task: "go:audit" }
          - { name: "Go Test",       task: "go:test --race --coverage" }
          - { name: "Semgrep",       task: "ci:semgrep golang" }
          - { name: "Trivy IaC",     task: "iac:trivy" }
          - { name: "Hadolint",      task: "iac:img:hadolint" }
    uses: nics-dp/meta/.github/workflows/mise-task.yml@main
    with:
      name: ${{ matrix.name }}
      task: ${{ matrix.task }}
      runs_on: '{"group":"releasers"}'
      private-modules: true
    secrets:
      ci_read_app_private_key: ${{ secrets.CI_READ_APP_PRIVATE_KEY }}
    # client-id is read from the CI_READ_APP_CLIENT_ID org variable (auto-available
    # in reusable workflows); no need to pass it as a secret.
```

| Input             | Type    | Default          | 用途                                                          |
| ----------------- | ------- | ---------------- | ------------------------------------------------------------- |
| `task`            | string  | required         | mise atom 名稱 (e.g., `go:lint-check`、`ci:semgrep golang`)   |
| `name`            | string  | task             | display name for GH job summary                               |
| `runs_on`         | string  | `'"ubuntu-latest"'` | runner（JSON 經 `fromJSON()` 解析；可傳 `'{"group":"X"}'`） |
| `fetch-depth`     | number  | `1`              | git fetch depth                                               |
| `private-modules` | boolean | `false`          | 啟用 ci-read App token git config for private modules         |
| `pull_request_only` | boolean | `false`        | 只在 `pull_request` 事件執行，其他事件整個 job skip（PR gate 專用，push 時的結果由其他 workflow 提供） |
| `timeout_minutes` | number  | `360`            | job 的 `timeout-minutes`（預設同 GitHub 的 job 上限）；分 shard 的 matrix 設得遠低於上限，卡住的 shard 提早停 |
| `free_disk` | boolean | `false` | 只在 GitHub-hosted Linux runner 上，task 開始前刪掉用不到的預裝 SDK（.NET、Android、GHC、CodeQL bundle），給會把硬碟塞滿的 task 用，例如 `go:mutate` |
| `quality_report` | boolean | `false` | 把 `*:crap`／`*:mutate` 的報表上傳成 artifact `quality-report-<name>`，給 `quality-report.yml` 彙整 |

App 認證（nics-dp-ci-read，用於 `private-modules=true`）：client-id 由 org **變數** `CI_READ_APP_CLIENT_ID` 提供（reusable workflow 經 `vars` context 自動取得，毋須傳遞）；caller 僅需以 secret 傳 `ci_read_app_private_key`（org secret `CI_READ_APP_PRIVATE_KEY`）。legacy `ci_read_app_id` 輸入已移除（不再宣告,請勿再傳）。

每 job 結尾自動 emit `## <name>` block 至 GitHub Actions step summary，含 ✅/❌ 狀態；只有 task 實際執行時才附上 job-local output 的最後 300 行，skipped/cancelled 則明示未擷取輸出，不讀取runner殘留檔。

---

### Release & Build

| Workflow             | 用途                                                                                                                       |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `go-release.yml`     | Go binary 跨平台建置 + cosign 簽章 + 多平台 SBOM；jobs：`prepare` → `build` (matrix) → `release`                          |
| `image-release.yml`  | Docker image dual registry (DockerHub + GHCR) + BuildKit SBOM + SLSA provenance + Sigstore attestation + cosign 簽章；layer 壓縮 auto：snapshot→zstd、release→gzip（`compression` input 可覆寫） |
| `sbom-source.yml`    | Source 端 CycloneDX SBOM (anchore/sbom-action) + parlay 增強 + Trivy/Grype 漏洞掃描 → release-mode 上傳至 GitHub Release / snapshot-mode 留 workflow artifact |
| `sbom-image.yml`     | Container image CycloneDX SBOM + parlay 增強 + Trivy/Grype 漏洞掃描 → GitHub Release + Security tab                        |

詳見各 workflow 內 `workflow_call` 之 `inputs` / `secrets` 宣告。

---

### CodeQL

| Workflow                | 用途                                                                                                       |
| ----------------------- | ---------------------------------------------------------------------------------------------------------- |
| `codeql-reusable.yml`   | CodeQL Advanced 分析 reusable workflow。Inputs：`matrix-include` (JSON array of `{language, build-mode}` entries — 例 `[{"language":"actions","build-mode":"none"},{"language":"go","build-mode":"manual"}]`)、`go-cgo-enabled`、`use-private-go-modules`、`submodules` |
| `codeql.yml` (meta 自身) | meta repo 自家 CodeQL workflow，僅掃描 `actions` 語言（workflow YAML）                                     |

---

### Security & Supply Chain

Go 與 Node 的 dependency-submission 拆成兩支：`go.mod` GitHub 原生解析，`bun.lock` 則否。

| Workflow                          | 用途                                                                                                                                                  |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `security-sarif.yml`              | Gate-only scanners（gosec、govulncheck、semgrep、trivy config、hadolint），各自上傳獨立 code-scanning SARIF category；預設為 informational/non-blocking，可選擇讓 gosec fail closed |
| `dependency-review.yml`           | PR-time `dependency-review-action` 掃 GitHub dependency graph；引入帶已知漏洞（≥ `fail_on_severity`，default `high`）或禁用授權（`deny_licenses` 預設為 org 授權政策）的相依時 **擋 PR**；須由 `pull_request` 觸發的 workflow 呼叫 |
| `scorecard.yml`                   | OpenSSF Scorecard（唯一變體，不 publish）；filter 掉 posture 噪音後將 SARIF 上傳至 code scanning（`category: scorecard`，non-blocking）；用 nics-dp-scorecard App 對私有 repo 評分；`publish_results: false` |
| `quality-report.yml`              | 彙整同一個 run 裡以 `quality_report: true` 執行的 CRAP／mutation job，在 caller repo 開或更新一張 issue（全部通過就關閉），再把 issue 連結傳到 Google Chat；給每週全 codebase 掃描用。secret `chat_webhook` 為聊天室的 incoming webhook URL，沒給就只開 issue |
| `mise-audit.yml`                  | 以 `mise audit --no-global` 對 OSV.dev 檢查 mise 設定釘的工具版本；`directories`（每行一個目錄，預設 `.`）列出要掃的設定根目錄，各目錄結果合併去重後上傳 code scanning（`category: mise-audit`，non-blocking）；只有 audit 無法執行或 `directories` 不合法時才失敗 |
| `go-dependency-submission.yml`    | 送 Go 相依圖至 Dependency Submission API；用 ci-read App token 做 org-scoped 私模 git rewrite                                                          |
| `node-dependency-submission.yml`  | 預設送 Bun production npm 圖（含 optional、peer 與 transitive；排除 dev-only）；完整 frozen、ignore-scripts 安裝後，以原生 inventory 驗證版本／位置相依圖，保留非 npm 與第一方 workflow findings；封存校正後 SPDX；套件安裝不使用 token；僅接受 `push`／`schedule`／`workflow_dispatch` 觸發，其他事件（含 PR）在 checkout 前即失敗 |

`security-sarif.yml` 的 `run_gosec` / `run_govulncheck` 會在 `run_go` 開啟時分別選擇 Go scanner，三者預設皆為 `true`；`run_go: false` 仍是總開關。`gosec_on_pull_request` 預設 `true`；設為 `false` 時 gosec（含 blocking 模式）只在非 `pull_request` 事件執行，搭配 `ci.yml` 中 `pull_request_only: true` 的 `go:sast`，讓每個事件只跑一次 gosec：PR 由 `go:sast` 擋，push 上傳 SARIF。`gosec_blocking` 預設為 `false`，只有 `run_go && run_gosec && gosec_blocking` 才會讓 gosec fail closed，涵蓋 vendor 準備、gosec 安裝、gosec finding 或執行失敗、本機 SARIF 結構預檢、私有 Go 狀態清理、SARIF upload action（包含 `wait-for-processing: true` 回報 terminal `failed`）及 artifact 清理。upload polling API error 或 timeout 只會 warning，處理狀態視為 unknown；govulncheck、semgrep、trivy config、hadolint 仍是 informational。caller 設定錯誤或安全檢查（例如不合法的 `scan_path`）仍可獨立讓 workflow 失敗，因此不可將整支 workflow 視為永不失敗。

本機 `go:sast` atom 維持 blocking。`go:sast` 與 `security-sarif.yml` 都執行 mise 依 `github:securego/gosec` pin 安裝的 gosec release binary：atom 以 `#MISE tools=` header 釘版；workflow 在 `RUNNER_TEMP` 下的 job 私有 mise root 寫入只含 gosec 的 `mise.toml` 再安裝，不讀 caller 的 mise 設定，並於 `always()` 清除（code is truth，文件不重複版本）。meta repo 自家的 Renovate custom manager 會同步更新這兩處 gosec pin。release binary 以建置該 release 的 Go 版本之 `go/types` 做型別檢查，因此 consumer 的 `go.mod` 宣告更新的 Go 語言版本後，在 gosec 發布以該版 Go 建置的 release 之前，每個 package 都會報錯。`go:sast` 用 `-terse` 而非 `-quiet`（`-quiet` 在沒有 finding 時會在計入載入錯誤前以 exit 0 結束），blocking 模式的 `security-sarif.yml` 不帶 `-no-fail`，所以這種情況會失敗而不是假綠燈；informational 模式只會在 log 留下錯誤。

詳見各 workflow 內 `workflow_call` 之 `inputs` / `secrets` 宣告。

---

### Utility

| Workflow                    | 用途                                                          |
| --------------------------- | ------------------------------------------------------------- |
| `artifacts-comment.yml`     | PR 留言列當前 run artifacts，含 [nightly.link](https://nightly.link) 下載連結 |
| `pr-issue-check.yml`        | PR-time 流程 gate：驗證 PR 有 linked issue（closing reference）且每個 linked issue 在 org Projects v2（default Project 6）已設 `version` 欄位；**擋 PR**（設計上搭配 org ruleset required status check）。只 enforce base=`dev` 的 PR（closing keyword 只在 default branch 生效），fork PR 與其他 base 一律綠燈帶 skip 說明。需 org 變數 `CI_READ_APP_CLIENT_ID` + caller 傳 `ci_read_app_private_key`（查 Projects 欄位；App 需 Organization Projects: Read + Issues: Read）。只驗證 GITHUB_TOKEN 可讀的 closing reference（實務上＝同 repo issue；跨 repo private issue 會顯式報錯/警告，不會靜默放行）。caller 的 `pull_request` types 建議含 `edited`（事後補 `Closes #N` 會自動重跑；補 Project 欄位不觸發 event，需手動 re-run） |

---

### Meta CI（meta 自我消費自家 reusables）

- `ci.yml` — meta repo 自家 CI。穩定 matrix check 為 `Arbitre`、`Mise Tasks`、`ShellCheck`；`mise run all` 仍會執行 `iac:zizmor`。ShellCheck 由 Git index 動態枚舉所有 tracked task/helper 與 scanner wrapper，只接受 stage 0、mode 100644/100755 的 regular non-symlink blobs，並以 Bash/warning threshold 檢查。Local Zizmor（版本以 `.mise/tasks/iac/zizmor` 的 `#MISE tools` pin 為準）使用 `--offline --strict-collection`、regular persona、high threshold，以及 `zizmor.yml` 內的 exact line dispositions（既有 App trust/cleanup boundary 與 protected `main` self-dogfood boundary；數量以該檔為準）。
- `Zizmor Action` 是獨立 hosted early-development gate，使用 official action 與 Zizmor 對應的 reviewed image digest（版本以 `ci.yml` 為準）、`online-audits: false`、high threshold，且不啟用 Advanced Security、SARIF 或 annotations。Action 會把公開、無權限且非 credential 的 compatibility placeholder 傳給 Zizmor process；不會提供 GitHub credential。Checkout 仍使用 job 的 `contents: read` token，但設有 `persist-credentials: false`。這不是完整離線或 network-isolated：container 仍可能有 residual egress，raw CLI output 也會留在無 secrets 的 job log；final PR CI 是 action/container runtime acceptance。它取代舊 matrix `Zizmor` check name，但不取代 local `iac:zizmor` gate。
- `Grype Path (high, fixed)` 使用 `anchore/scan-action` 與 Grype（版本以 `ci.yml` 為準），nested exact-SHA checkout、trusted mode-0600 config、`only-fixed` High/Critical blocking policy、無 cache/SARIF/upload。DB/tool download 或掃描失敗 fail closed；summary 只保留 sanitized counts/metadata，config/index/JSON cleanup 失敗亦 blocking。Medium 與 unfixed findings 刻意不在此 gate。
- `GitHub Actions Scanner (experimental)` 固定 Snyk Labs signed commit 與 lock digest（值以 `.github/scripts/github-actions-scanner.sh` 的 `SCANNER_SHA` / `SCANNER_LOCK_SHA256` 為準，且必須與 `ci.yml` 的 checkout `ref` 及 `Verify scanner source` step 的 `expected_sha` / `expected_lock` 同步，否則驗證 step 失敗），tokenless `npm ci --ignore-scripts` 後只跑 wrapper `RULES` 列出的 production rules；目前的 finding 基線看 job summary，不寫進文件。finding 與任何 network/rule/output failure 都是 informational，後者明確標成 `incomplete`，永不偽裝成 `clean`。Scanner identity 固定為 `${{ github.repository }}` + `${{ github.sha }}`；只有非 Dependabot 的 push/workflow_dispatch，或同 repo、非 Dependabot user 且 association 為 OWNER/MEMBER/COLLABORATOR 的 PR，才把 current-repo read token 限定給 Node scanner child。Fork、Dependabot、其他 association/event 一律 tokenless `incomplete`，不 fallback。Raw scanner output/token 不會進 summary；source/cache/results cleanup 失敗 blocking。此 unsupported research scanner 的 commit 只允許 manual source/support/lock/baseline review，不由 Renovate 更新。
- Scanner-only rollback 會移除 hosted scanner jobs（`Zizmor Action`、`Grype Path`、`GitHub Actions Scanner`）、scanner wrapper、scanner Renovate/docs，並恢復 matrix `Zizmor` check；local E2 atoms、`zizmor.yml` 與 `mise run all` gate 保留。若 required-check policy 仍引用舊 `Zizmor`，必須先協調改為 `Zizmor Action`，不可直接發布。
- `self-supply-chain.yml` — meta 消費自家 `scorecard.yml`（`publish: false`，改走 filtered 路徑）；無 dependency-submission job（meta 無編譯語言 manifest，純配置）。
- `self-dependency-review.yml` — meta 的 PR-time dependency review，透過 `dependency-review.yml` reusable。
- `self-mise-audit.yml` — meta 以本地路徑呼叫自家 `mise-audit.yml`，改到 `mise.toml` 或該 reusable 的 PR 會跑到 PR 自己的版本。
- `license-inventory.yml` — 每週（與 `workflow_dispatch`）以 ci-read App 讀取 org 內各 repo 的 dependency graph SBOM，以 `dependency-review.yml` 的 `deny_licenses` 預設值，加上 `license-inventory.yml` 的 `INVENTORY_ONLY_DENY`，檢查既有相依（`.github/scripts/license-inventory.py`）；有命中或有 repo 讀不到 SBOM 時開立或更新本 repo 的 issue，兩者皆無時關閉該 issue。
- `lib-dead-code.yml` — 每週（與 `workflow_dispatch`）以 ci-read App clone org 內所有有根目錄 `go.mod` 的 repo（`dev`，沒有 `dev` 時用預設分支），把 library（libdcf、ZenQuery）與 require 它們的 module 組成 `go.work`，逐個 consumer 跑 deadcode（production 與 `-test` 各一次），列出沒有任何 consumer 走得到的 library 函式與 package（`.github/scripts/lib-dead-code.py`）；有結果或有 build 載入失敗時開立或更新本 repo 的 issue，兩者皆無時關閉。只回報，不擋 PR。
- `mise-tools-image.yml` — 手動（`workflow_dispatch`）建置並推送私有 image `ghcr.io/nics-dp/mise-tools`，僅 linux/amd64：以 `mise oci build` 打包 mise 本體、`atoms` input 指定之 atom（逗號分隔的 task 名稱，空值為全部 atom）的 `#MISE tools=` pin 聯集（由 `.github/scripts/mise-tools-toml.py` 產生；同一工具在不同 atom 釘不同版本即失敗，指定不存在的 atom 也失敗；只收錄所指定 atom 自身的 pin，不追蹤 `#MISE depends=`，須一併列出被相依的 atom，例如 `sbom:grype` 需加上 `sbom:enrich,sbom:source`）與 `go_version` input 指定的 Go toolchain，base image 是 `Build image` step 的 `--from` 值，必須帶 git 與 CA 憑證（container job 的 checkout、mise 的 `git::` task include 與 Go module 下載都需要）。每次建置以 `mise oci push` 推到可變的 `tag` input（預設 `experiment`），並以 runner 內建的 Docker Buildx 確認遠端 manifest digest 與本地 layout 一致；每次重建都會產生新 digest；job summary 與 job output 的 digest 才是不可變的引用，consumer 應釘 `ghcr.io/nics-dp/mise-tools@<digest>`。registry 憑證只存在 `RUNNER_TEMP` 並於 `always()` 清除。每個推送的 digest 會以 `actions/attest-build-provenance` 產生 build provenance attestation（存於本 repo 的 attestations，不推到 registry）；consumer 以 `gh attestation verify oci://<image>@<digest> --repo nics-dp/meta --signer-workflow nics-dp/meta/.github/workflows/mise-tools-image.yml` 確認 image 由本 workflow 建出。

---

## 共用設定檔 (`configs/`)

Atoms 跑時用 `curl` 抓 raw GitHub 設定，跑完 trap cleanup 清除暫存檔。

| 檔案                        | 用途                                       | 由哪些 atom 拉取                          |
| --------------------------- | ------------------------------------------ | ----------------------------------------- |
| `eslint.config.js`          | ESLint flat config + security plugin       | `node:lint-check`, `node:lint-fix`        |
| `.prettierrc.json` + `.prettierignore` | Prettier shared                  | `node:format-check`, `node:format-fix`    |
| `.oxfmtrc.json`             | Oxfmt (Oxc formatter) shared               | `node:oxfmt-check`, `node:oxfmt-fix`      |
| `lighthouserc.json`         | Lighthouse CI shared                       | `node:lighthouse`                         |
| `playwright.config.ts`      | Playwright base (env-driven `PW_*`)        | `node:e2e`, `node:e2e-install`            |

Consumer 可透過 `META_CONFIG_BASE` env 覆寫 raw URL 來源（forking nics-dp/meta 時用）。

**`.golangci.yml` 例外**：不在 `configs/` 共享。各 Go consumer repo **自家 commit** `.golangci.yml`（含 `gofumpt.module-path: <module>` 顯式設定，繞過 golangci-lint 之 gci↔gofumpt false positive）。`go:lint-check` / `go:lint-fix` atom **不再 curl**，直接讀 repo 自家檔。

**`vitest.config.ts` / `knip.json` 例外**：entries/ignores、setup files 等本質 repo-specific，不在 `configs/` 共享。各 web consumer repo **自家 commit** root `vitest.config.ts` / `knip.json`，工具自動發現。`node:test` / `node:knip` / `node:bench-compare` **不再 curl**，並於缺檔時明確報錯（非靜默 fallback 預設行為）。

---

## Renovate

Consumer repo 之 `renovate.json` 引用 org preset：

```json
{
  "extends": ["github>nics-dp/meta:renovate-preset"]
}
```

`renovate-preset.json` 以 native managers（`github-actions`、`gomod`、`dockerfile`、`mise` 等）為主，另加 regex customManagers 處理 native manager 辨識不到的釘版（清單以 `renovate-preset.json` 為準）：
- `air-verse/air` — dev compose（`compose.ya?ml` / `deploy/compose.*.ya?ml` 內 `go install github.com/air-verse/air@vX`）
- `.mise/tasks/*` 任務 header 內 `"aqua:<pkg>"="<ver>"` / `"github:<pkg>"="<ver>"` 釘版（generic，只配對數字開頭版本，`="latest"` 掃描器不動）
- `.mise/tasks/*` 任務 header 內 `bun="<ver>"`（映射 oven-sh/bun）
- `.github/workflows/*.yml` 行首 `*_version: "x.y.z"` mapping key 且帶行尾 `# renovate: datasource=<ds> depName=<dep>` marker（傳給 go-release / security-sarif / image-release 的 reusable workflow input；regex manager 看不懂 YAML 結構，所以只認有 marker 的行，且 marker 不可寫在 `run: |` 等 block scalar 內；依 depName 進對應 `<lang> toolchain` 群組）。README 一律不寫語言版本（寫「版本見 `mise.toml`」，Go 為 `go.mod` 的 `toolchain` 行），所以沒有 README manager。
- `go.work` 的 `toolchain goX.Y.Z` 行（workspace 模式下 Go 與 mise 以 `go.work` 選 toolchain，gomod manager 只讀 `go.mod`；抽成 `go` 進 `go toolchain` 群組，`go` 指令不動）
- `jdx/hk` — `hk.pkl` 的 `Config.pkl`（`amends`）／`Builtins.pkl`（`import`）`package://` 釘版；兩個 URL 必須同版，URL 內的 release tag 與 `hk@` 版本一起更新（放在 preset 是因為 consumer 直接複製 `hk.pkl`）

gomod 更新後的 `go mod tidy` 放在獨立 preset `renovate-gomod-tidy.json`，由 `renovate-preset.json` 的 `extends` 引入。`postUpdateOptions` 是可合併的陣列，consumer 的 packageRule 只能追加、拿不掉 `gomodTidy`；`go.mod` 沒有 Go package 的 consumer（Hugo module）要在自家 `renovate.json` 加 `"ignorePresets": ["github>nics-dp/meta:renovate-gomod-tidy"]`，否則 tidy 看不到 Hugo 的 import，會刪掉主題的 require 與 `go.sum` 紀錄。

> workflow（`.github/workflows/**`）內以 `go install …@vX` 釘版的工具（quill、parlay、govulncheck）、gosec 的 `github:securego/gosec` pin（`go:sast` header 與 `security-sarif.yml` 寫入的 `mise.toml` 行都帶 `v` 前綴，preset 的 task-header manager 只比對數字開頭的版本）與各 workflow 的 `jdx/mise-action` `version:` pin **不在「org preset」customManager 覆蓋範圍**（preset 只含上列 regex customManagers，供 consumer extend），而是由 meta repo 自家 `renovate.json` 的 self customManagers 追蹤。Self managers 也同步抽取 ShellCheck atom pin、Zizmor atom + official-action CLI input，以及 Grype workflow input；package rules 將 Zizmor action+CLI 與 Anchore action+Grype 各自分組；與其他更新一樣，核准湊滿且 check 全過後由 Renovate 合併，image `support/versions` digest 與 scanner policy 由人工覆核。Snyk Labs scanner commit 刻意沒有 manager，只能手動驗 signed source、support/lock diff 與完整 baseline。consumer repo 無此類 workflow/self-validation 工具釘版，故 preset 不需涵蓋。

---

## Consumer Repo 設置步驟

1. 從 `templates/facades/mise.<archetype>.toml` (`go-service`/`go-lib`/`frontend`/`python`/`image`) 複製為 repo 自家 `mise.toml`
   - Go：版本寫在 `go.mod` 的 `toolchain goX.Y.Z`，`mise.toml` 不寫 `go`（facade 的 `idiomatic_version_file_enable_tools` 讓 mise 與 CI 讀它）。`go` 指令是模組的最低相容版本，必須低於 `toolchain`，例如 `go X.Y.0` 配 `toolchain goX.Y.1`：兩者同版時 go 指令會刪掉 `toolchain` 行。`toolchain` 升級後 `go` 可以留在原本的版本，Renovate 不會更新它。`ci:toolchain-pins` 以 `toolchain` 行為準，沒有 `toolchain` 行時才比對 `go` 指令；位於已追蹤 `go.work` 目錄樹下的 `go.mod` 例外，workspace 模式以 `go.work` 選 toolchain，所以它的 `go` 指令不比對。
   - Python／Node：python facade 把 Python 版本寫在 `mise.toml` 的 `[tools]`（`python`）；沒有 facade 釘 Node（frontend facade 只用 `bun`），需要 Node 的 consumer 要自己在 `[tools]` 加 `node`，或提供 `.nvmrc` 並加上下述設定。`ci:toolchain-pins` 會比對 `.python-version`／`.nvmrc`，但 mise 與 CI 的 mise-action 只有在 `[settings].idiomatic_version_file_enable_tools` 列出 `python`／`node` 時才讀這兩個檔案，預設不讀；要讓它們成為唯一來源，consumer 必須自己加上這個設定。
2. 確認 `[task_config].includes = ["git::https://github.com/nics-dp/meta.git//.mise/tasks?ref=main"]`
3. 加 repo-specific tasks/tools/env at end
4. 寫 `.github/workflows/ci.yml`，用 matrix 呼叫 `nics-dp/meta/.github/workflows/mise-task.yml@main`
5. 設 org 變數 + secrets:
   - org **變數** `CI_READ_APP_CLIENT_ID`（nics-dp-ci-read App 的 client-id；reusable 經 `vars` 自動取得）
   - org **secret** `CI_READ_APP_PRIVATE_KEY`（caller 以 `secrets:` 顯式傳 `ci_read_app_private_key`：Go 私模 + CodeQL private repo + release/snapshot）
   - `DOCKERHUB_USERNAME` + `DOCKERHUB_TOKEN` (Docker image repos)

驗證：`mise tasks ls` 應只顯示範本內的 facade 名 + repo-specific extras（atoms hidden）；`mise run --dry-run ci test sbom` resolve 無誤；`mise doctor project` 列出本機還缺的前置條件（見「本機前置檢查」）。

### 本機 git hooks（hk）

本 repo 以 [hk](https://hk.jdx.dev/) 管理本機 git hooks，設定在根目錄 `hk.pkl`：commit 階段跑只看 staged 檔的本機檢查（CI 不重跑這些），push 階段跑與 CI 共用的驗證閘門：

| hook         | 內容                                                                                           |
| ------------ | ---------------------------------------------------------------------------------------------- |
| `pre-commit` | `betterleaks` 掃 staged 檔（`ci:betterleaks` 掃的是 PR 的 base..HEAD，兩者互補）；staged 檔含 mise 設定檔時觸發 `mise fmt --check`（該指令不帶檔案參數，檢查的是這裡載入的所有 mise 設定檔，不限 staged） |
| `commit-msg` | Conventional Commits 格式                                                                      |
| `pre-push`   | `mise run all`，即 `auto-release.yml` 跑的整套驗證閘門                                          |

每台開發機安裝一次（Git ≥ 2.54）：

```sh
mise use -g hk            # 或任何讓 hk 在 PATH 上的方式
hk install --global --mise
```

全域 launcher 走 `mise x`；hk 會從 repo 目錄一路向父目錄尋找 project config（`hk.local.pkl`／`hk.pkl` 及其 `.config/` 變體），repo 與所有父目錄都沒有時才略過；`HK=0 git commit` 可單次跳過。反過來說，全域安裝後**任何**在這條搜尋路徑上找得到 `hk.pkl` 的 repo（包括剛 clone、尚未審閱的外部 repo）在 commit／push 時都會以你的權限執行其中的指令；hk 沒有 `mise trust`／`direnv allow` 那樣的信任閘門。在不信任的 repo 內停用：

```sh
for e in pre-commit commit-msg pre-push prepare-commit-msg; do
  git config --local hook.hk-$e.enabled false
done
```

或不加 `--global`，只在信任的 repo 內執行 `hk install --mise`。

個人覆寫寫在 `hk.local.pkl`（已 gitignore）。hk 只選用一個設定檔（`hk.local.pkl` 優先於 `hk.pkl`，不會合併），所以該檔第一行必須是 `amends "./hk.pkl"`，否則共用 hooks 會整組消失。

Consumer repo 要套用時：

1. 複製 `hk.pkl`
2. 在自家 `mise.toml` 的 `[tools]` 加上 `betterleaks`（版本見本 repo `mise.toml`）：hk builtin 只呼叫工具、不會安裝，facade 範本也沒有宣告它
3. 把 `pre-push` 改成自家的驗證 facade（`release-check` 或 `all`）

---

## 相關文件

- [GitHub: Reusing Workflows](https://docs.github.com/en/actions/learn-github-actions/reusing-workflows)
- [mise: Tasks](https://mise.jdx.dev/tasks/)
