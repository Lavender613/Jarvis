# 010 提醒：SQLite 共用儲存，主程式到期通知

- **狀態**：已接受
- **日期**：2026-12-07

## 背景

提醒是 Phase 1 前 5 個工具之一。JARVIS 的工具跑在 Claude Code 啟動的 MCP 子 process 裡（006），但「時間到了發通知」要由常駐的 JARVIS 主程式負責，兩邊需要一個共用的地方交換提醒。004 也要求通知管道在 Phase 1 實作時決定。

## 決定

- **儲存**：SQLite（Python 內建 `sqlite3`），檔案在 `JARVIS_DATA_DIR`（預設 `data/`，已在 `.gitignore`）下的 `jarvis.db`，表 `reminders`（`due` 存 Unix 時間，`status` 為 `pending`／`done`／`cancelled`）。程式在 `jarvis/scheduler/reminders.py`。
- **分工**：MCP 工具 `set_reminder`（reversible）、`list_reminders`（read）、`cancel_reminder`（reversible）只寫資料庫；主程式每 5 秒用 `take_due` 取出到期項目並通知。取出時用 `BEGIN IMMEDIATE` 交易標成 `done`，同一筆只通知一次。
- **路徑傳遞**：MCP server 的工作資料夾是家目錄、讀不到 repo 的 `.env`，所以 `mcp_config()` 把資料夾轉成絕對路徑，用環境變數 `JARVIS_DATA_DIR` 傳給它。
- **時間參數**：`after_minutes`（「25 分鐘後」）或 `at`（本機時間 ISO 8601）擇一，相對時間不用模型自己換算。
- **通知管道（Phase 1）**：終端機印出，加上 Windows 通知（PowerShell 呼叫系統內建 WinRT toast，借用 Windows PowerShell 的 AppID，不需新增套件）。通知直接送出，不經過 Claude，不耗訂閱額度。Windows 通知失敗時在終端機與日誌回報，不中斷對話。
- **錯過的提醒**：JARVIS 沒開時到期的提醒，下次啟動時照樣送出，並標明「錯過的提醒，原定 MM/DD HH:MM」（到期超過 60 秒才送出就算錯過）。
- **範圍**：只有一次性提醒；重複提醒跟排程器、早安簡報一起做。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| A. SQLite 共用（採用） | 內建；兩個 process 同時存取有鎖；之後排程器、盯網頁可共用同一個資料庫 | 要自己管 schema |
| B. JSON 檔 | 最簡單、好讀 | 兩個 process 同時寫會互相覆蓋，要自己做檔案鎖 |
| C. MCP server 自己計時並通知 | 不用共用儲存 | MCP server 隨 Claude Code 重啟或 `/clear` 生命週期不受 JARVIS 控制；JARVIS 關掉時提醒消失 |
| D. Windows 工作排程器 | 不用 JARVIS 常駐 | 每個提醒都在系統留一個工作，取消與清理麻煩；不符合「JARVIS 主程式負責主動任務」的方向 |

通知管道另考慮過：只印終端機（不看終端機就看不到）、`win11toast` 等套件（要新增相依套件；PowerShell 直接呼叫已足夠）。

## 實測結果（2026-12-07，auto mode）

- 「1 分鐘後提醒我站起來伸展」→ 呼叫 `set_reminder(after_minutes=1)`，4.9 秒；到期後 1.3 秒內觸發（檢查間隔 5 秒）。
- 「再設一個 30 分鐘後提醒我喝水」「我有哪些提醒？」「把喝水那個取消」→ 依序選對 `set_reminder`、`list_reminders`、`cancel_reminder`，各約 2 秒，沒有權限詢問。
- 設好 1 分鐘提醒後關掉 JARVIS，過 2 分鐘再啟動 → 立即以「錯過的提醒」送出。
- Windows 通知指令都回傳成功（exit code 0），通知是否真的出現在畫面上要使用者目視確認。

## 影響

- 新增設定 `JARVIS_DATA_DIR`（`.env.example` 已加）。
- 新增 `jarvis/scheduler/`：`reminders.py`（儲存與到期檢查）、`notify.py`（Windows 通知）。之後的排程器、盯網頁可放在同一個套件、共用 `jarvis.db`。
- 借用 PowerShell 的 AppID，通知來源會顯示為 Windows PowerShell；Phase 4 做 Tauri 桌面 UI 時改用 JARVIS 自己的通知。
- `PLAN.md` 不需修改。
