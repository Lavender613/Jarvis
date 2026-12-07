---
description: 收尾本次工作：更新進度與決策紀錄，然後 commit 並 push
---

本次工作要結束了。請依序做：

1. 用 `git status` 與 `git diff` 回顧這次對話改了什麼。
2. 更新 `docs/PROGRESS.md`：
   - 勾掉完成的待辦，新增這次發現的待辦。
   - 改寫「下一步」，讓下一個新對話看了就知道從哪裡開始。
   - 有未解決的問題就寫進「已知問題」；範圍外的點子寫進「之後再做」。
   - 更新「最後更新」日期。如果本 Phase 驗收標準全部達成，提醒我打 tag 並進入下一個 Phase。
3. 如果這次改到架構、技術選型、資料格式或安全規則：照 `docs/decisions/000-template.md` 新增一份決定紀錄，並同步修改 `docs/PLAN.md` 相關段落。沒有就跳過。
4. 執行 `uv run ruff check .`、`uv run pyright`、`uv run pytest`（如果專案已建立），有失敗先告訴我，不要 commit。
5. 列出準備 commit 的檔案與一行 commit 訊息讓我確認，我同意後再 commit。
6. commit 後執行 `git push` 推到個人 GitHub（`origin`）。推送失敗就附上錯誤訊息告訴我，不要用 force push 或其他方式硬推。

最後用三行以內告訴我：完成了什麼、下一步是什麼、有沒有需要我決定的事。

$ARGUMENTS
