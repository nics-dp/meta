---
id: renovate-automerge-after-approvals
tests:
  - test_listed_repositories_automerge_every_update
  - test_other_repositories_automerge_only_security_fixes
  - test_failing_checks_block_the_merge
  - test_merges_with_a_merge_commit
---

# Renovate 在 ruleset 要求的核准湊滿、check 全過後，自己合併 PR

`renovate-preset.json` 是各 repo 共用的 Renovate 設定。本合約規定 Renovate 什麼時候合併自己開的 PR；哪些更新會開 PR 不在本合約內。「安全修補」指 Renovate 依 `vulnerabilityAlerts` 開的 PR，其餘都是「一般更新」。

## 前提

Renovate 不在 org ruleset 的 bypass 名單。這項設定在 GitHub 上，本 repo 的測試檢查不到；不成立時，核准沒湊滿也會合併，第 1 條的名單就必須清空。

## 合約

1. 名單內的 repo 全部自動合併：preset 用一條規則列出 repo 的完整名稱（`nics-dp/<repo>`，不用萬用字元），這些 repo 的 PR 都由 Renovate 合併，包含 major。名單只列預設分支要求核准的 repo；repo 取消核准規則前，要先移出名單。
2. 核准沒湊滿就不合併：核准數未達 ruleset 的要求時，GitHub 拒絕合併，Renovate 在之後的執行再試。
3. 名單外的 repo 只自動合併安全修補：一般更新不自動合併。
4. repo 可以自己關閉：repo 在自己 `renovate.json` 的 `packageRules` 設 `automerge: false` 時，該規則比對到的一般更新不自動合併；同一個 PR 只要有一項更新關閉，整個 PR 都不自動合併。寫在最上層無效，因為 preset 的規則會蓋過它。安全修補不受影響。
5. check 沒全過就不合併：適用所有引用 preset 的 repo，包含安全修補。preset 設 `platformAutomerge: false`，而且任何一層都不設 `ignoreTests`。PR 上沒有任何 check 時也不合併。
6. 優先用 merge commit 合併：`automergeStrategy` 是 `merge-commit`。

## 原因

第 1 條（名單內的 repo 全部自動合併）：核准湊滿就代表有人看過，不必再有人回來按合併。明列名單，新 repo 才不會在還沒有核准規則時就開始自動合併。

第 2 條（核准沒湊滿就不合併）：自動合併只省下按合併的動作，不取代審查。

第 3 條（名單外的 repo 只自動合併安全修補）：沒有核准規則的 repo，自動合併等於沒有人看過就進預設分支。安全修補例外，因為修補版越早合併，漏洞暴露的時間越短。

第 4 條（repo 可以自己關閉）：有些更新要人工一起改別的值，例如成對的 SHA256，合併前需要人處理。

第 5 條（check 沒全過就不合併）：GitHub 內建的 auto-merge 只等必要 check，多數 repo 沒有設；Renovate 會等 PR 上所有已回報的 check。

第 6 條（優先用 merge commit 合併）：org ruleset 只接受 merge 與 rebase；不指定時，Renovate 會依 repo 設定先試 squash。
