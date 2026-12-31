---
id: merge-meta-bumps
tests: []
---

# meta 的版本更新 PR 通過檢查後，由專用 App 合併，不用再湊核准

各 repo 以 commit SHA 引用 meta 的 reusable workflow，meta 的 `main` 前進後，Renovate 會在各 repo 開 PR 更新這些 SHA。本合約規定專用 App 什麼時候可以合併這種 PR。人或 Renovate 仍可依各 repo 的規則合併它；其他 PR 不在本合約內。

- **App**：GitHub 上的機器身分，用私鑰登入，權限和能存取的 repo 分開設定。
- **bypass 名單**：名單上的身分可以略過該 ruleset 的全部要求，不只核准。模式「只限 PR」表示不能略過規則直接 push，但仍能合併任何 PR；只合併符合條件的 PR，靠的是本合約的 workflow。

## 前提

這些設定在 GitHub 上，本 repo 的測試檢查不到，要在實作合併前完成：

- App 的權限只有 contents 和 pull requests 寫入，checks 和 commit statuses 讀取。GitHub 因為 PR 改到 workflow 檔而拒絕合併時，才加上 workflows 寫入。
- App 只裝在引用 meta reusable workflow，而且每個 PR 都會有第 4 條指名的兩個 check 的 repo。
- App 在 org ruleset「Branch: main/dev」的 bypass 名單裡，模式是只限 PR；它不在 ci-gate ruleset 的 bypass 名單裡。
- App 的私鑰只放在本 repo 的一個 Environment（GitHub 存放密鑰的地方），而且只有 `main` 分支能讀取。

## 合約

workflow 每小時執行一次，對 App 安裝的每個 repo 檢查開著的 PR。第 1 到 6 條全部成立才合併：

1. PR 由 `renovate[bot]` 開立，來源分支在同一個 repo，目標是預設分支。
2. 內容只有 meta 的 SHA：和目標分支相比，只有 `.github/workflows/` 底下既有的 workflow 檔裡，`uses: nics-dp/meta/.github/workflows/<檔名>@<SHA>` 的 SHA 不同。註解或 script 裡的相同文字不算 `uses`。多改一個字元，或新增、刪除、改名任何檔案，都不合併。
3. 每一處新的 SHA 都等於 meta `main` 目前最新的 commit。
4. 檢查都通過：PR 最新的 commit 上，每個 check 與 commit status 都已完成，結果是 success、neutral 或 skipped。重跑只看最後一次：同一個 workflow 由同一種事件觸發的同名 check、同一個 context 的 commit status，只看最新的一筆。不同 workflow 的同名 check 各自都要通過；分不出是不是重跑時，視為不符合。GitHub Actions 回報的 `ci-gate / ci-gate` 和 GitHub Advanced Security 回報的 `CodeQL` 必須存在，而且是 success。
5. PR 已經跟上目標分支的最新 commit。
6. 沒有未處理的 review：沒有人要求修改，也沒有未解決的 review 留言，不論由人或 Bot（例如 Copilot）開啟，也不論留言的那段內容之後是否改過。每個 commit 都有有效簽章。

合併與不合併時：

7. 合併的就是檢查過的 commit：檢查後 PR 有新的 commit 時，這次不合併，也不算失敗。合併方式是 merge commit。
8. 任何一項資料沒有完整讀到（分頁沒讀完、API 回錯、缺少欄位），就視為不符合，不合併。
9. 不合併時不動那個 PR，下次執行再檢查。summary 和 log 只寫合併了幾個 PR、每個條件各擋下幾個、幾個 repo 失敗，不寫 repo 名稱、PR 編號、檔名、檔案內容或 API 的原始錯誤訊息。同一支程式可以在本機用自己的 GitHub 登入執行，只查詢不合併，列出每個 PR 和第一個不符合的條件。
10. 一個 repo 查詢或合併失敗時，其他 repo 照常處理，最後整個 job 失敗。

PR 要能自己開、自己跟上：

11. `renovate-preset.json` 的「meta reusable workflows」規則設定 `dependencyDashboardApproval: false`（不用勾選就開 PR）和 `rebaseWhen: behind-base-branch`（目標分支一前進就更新 PR）。

## 原因

不用再湊核准：同樣的內容要不要採用，在合併進 meta 的 `main` 時就決定了，每個 repo 再決定一次，只會讓各 repo 停在舊版。meta 的 `main` 要求 5 個核准，但管理者可以略過；略過核准合併的版本，也會由本 App 帶進各 repo。

第 1、2 條（只處理 Renovate 開的、只改 SHA 的 PR）：App 可以略過核准。只看作者不夠，因為有寫入權限的人可以在 Renovate 的分支上加 commit，所以要比對內容。

第 3 條（等於 `main` 最新的 commit）：引用未合併分支或 PR 中途 commit 的 SHA，GitHub 也會照樣執行，那些內容沒有人決定要採用。只認最新的 commit，也不會退回舊版。

第 4 條（檢查都通過）：沒有人工審查時，只剩各 repo 的 CI 能發現新版和它不相容。指名兩個 check，是因為 check 還沒開始跑時，「沒有失敗」也會成立；連回報的來源一起比對，是因為其他 App 也能用同樣的名稱回報。發版和排程用的 workflow 不在 PR 上執行，那些部分不相容，要到執行時才會發現。

第 5 條（跟上目標分支）：檢查通過的內容，才會等於合併後的內容。檢查到合併之間的幾秒內，目標分支仍可能前進：ci-gate ruleset 啟用並要求跟上目標分支後，由 GitHub 擋下；啟用前接受這段空窗。

第 6 條（沒有未處理的 review）：這是人攔住某次更新的方法。Copilot 的留言也算，和 ruleset 對其他 PR 的要求一致；代價是有這種留言的 PR，要等人看過並標成已解決才會合併。檢查到合併之間的幾秒內才加上的 review 擋不住，因為 bypass 也略過這項要求；這種情況用 revert 處理。簽章原本由 ruleset 要求，bypass 會一起略過，所以自己檢查；code scanning 由第 4 條的 `CodeQL` 涵蓋；code quality 和 secret scanning 不另外檢查，因為第 2 條只允許改 SHA。

第 7 條（合併檢查過的 commit）：檢查和合併之間，分支可能又被推了新的 commit。

第 8 條（資料不完整就不合併）：GitHub 分頁回傳 check 和留言，少讀一頁就可能漏掉失敗的那個。

第 9 條（不動 PR，只寫數量）：等 CI 或等更新是正常情況，不需要通知人。本 repo 是公開的，執行紀錄不限組織成員能看，引用它的 repo 則不是公開的，所以要查是哪個 PR 時在本機查。

第 10 條（失敗不影響其他 repo）：一個 repo 的問題不該讓其他 repo 停在舊版，但也不能看起來像成功。

第 11 條（PR 自己開、自己跟上）：等人勾選，或落後目標分支卻沒有更新，第 5 條就一直不成立，PR 會停在那裡。
