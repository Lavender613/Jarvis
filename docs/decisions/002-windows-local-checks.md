# 002 開發平台與本機檢查

- **狀態**：已接受（「不推上 GitHub」部分被 005 取代）
- **日期**：2026-12-02

## 背景

Phase 0 待辦原本要決定平台並設定 GitHub Actions CI。實際上專案只在一台 Windows 11 電腦上開發，git 只在本機使用、不推上 GitHub，CI 沒有地方跑。

## 決定

- 開發與執行平台：同一台 Windows 11，終端機用 PowerShell。
- 不設 CI。`ruff check`、`pyright`、`pytest` 由 `/wrap-up` 在本機執行，有失敗就不 commit。
- Phase 0 驗收標準的「CI 通過」改為「本機檢查全部通過」。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| GitHub Actions CI | 每次推送自動檢查 | 需要推上 GitHub，與只用本機 git 的做法不合 |
| `/wrap-up` 本機檢查 | 不需遠端、每次收尾必跑 | 靠收尾流程自律，沒跑 `/wrap-up` 就不會檢查 |
| git pre-commit hook | commit 時強制檢查 | 多一層設定；目前收尾流程已涵蓋 |

## 影響

- `CLAUDE.md`：新增「開發環境」，常用指令改成 PowerShell 可直接執行（拆掉 `&&`）。
- `PLAN.md`：新增「開發環境」，Phase 0 驗收標準改為本機檢查通過。
- `PROGRESS.md`：移除 CI 待辦。
- 執行平台同為這台 Windows 11：之後音訊裝置、開機自啟、系統列等平台相關功能都以 Windows 為準。
