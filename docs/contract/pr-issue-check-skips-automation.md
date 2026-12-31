---
id: pr-issue-check-skips-automation
tests:
  - test_bot_author_is_skipped
  - test_machine_account_is_skipped
  - test_other_authors_are_checked
  - test_every_later_step_obeys_the_guard
---

# `pr-issue-check` 不檢查自動化帳號開的 PR

`.github/workflows/pr-issue-check.yml` 檢查 PR 有 linked issue，而且讀得到的 linked issue 都設定了 `version`。本合約只規定 PR 作者如何影響這項檢查，適用於由 `pull_request` 觸發、目標分支是 `enforce_base`、而且不是從 fork 開的 PR。其他情況的處理與說明不在本合約內。

## 合約

1. 略過 Bot：PR 作者的 `user.type` 是 `Bot` 時略過檢查，check 結果為成功；不要求 linked issue，也不要求 linked issue 設定 `version`。例：`renovate[bot]`、`dependabot[bot]`。
2. 略過機器帳號：PR 作者的 `user.login` 是 `nics-dp-bot` 時略過檢查，check 結果為成功；不要求 linked issue，也不要求 linked issue 設定 `version`。帳號名稱要完全相同，例如 `nics-dp-bot2` 不略過。
3. 其他作者照常檢查：作者不符合第 1、2 條時不略過，後續檢查照常執行。
4. 略過時留下說明：因第 1 或第 2 條略過時，job summary 的標題含 `skipped`，內文寫明 PR 由自動化帳號開立，所以沒有檢查。

## 原因

第 1 條（略過 Bot）：自動化 PR 沒有對應的人工 issue；要求 bot 自己開 issue，每次更新依賴都會在 Project 多一筆用完即丟的項目。

第 2 條（略過機器帳號）：`nics-dp-bot` 開的也是自動化 PR，但它是一般 GitHub 帳號，`user.type` 是 `User`，第 1 條認不出來，所以比對帳號名稱。

第 3 條（其他作者照常檢查）：這項檢查讓每支人工 PR 都對得到 issue 與版本，略過的範圍不能擴大到一般使用者。

第 4 條（略過時留下說明）：略過時 check 一樣是綠燈，審查者要能分辨「有檢查而且通過」與「沒有檢查」。
