# 026 對話與權限確認搬進桌面視窗：雙向逐行 JSON

- **狀態**：已接受
- **日期**：2026-12-08

## 背景

025 的外殼只跑排程，要對話還得另開終端機（`uv run python -m jarvis`），權限確認也只能在終端機打 y／n。Phase 4 第 2 步要把對話和權限確認搬進視窗，讓外殼常駐後不需要終端機。

## 決定

背景模式（`--background`）除了排程，也啟動 Claude Code，對話在視窗裡進行。沿用 025 的標準輸入輸出，改成雙向，一樣每行一筆 JSON、一律 ASCII 跳脫（外殼寫入時也跳脫，避免 Windows 管線依系統字碼頁解碼）。

外殼 → Python（標準輸入）：

- `{"type":"say","text":"..."}`：使用者說的話。
- `{"type":"permission","id":"p1","allow":true,"answers":{...}}`：回覆權限詢問；`answers` 只有 AskUserQuestion 需要（題目 → 答案，複選用逗號分隔）。
- `quit`（純文字）：結束，和 025 相同。

Python → 外殼（標準輸出，在 025 的 `ready`、`notice`、`warning`、`error`、`stopped` 之外）：

- `chat_ready`：Claude Code 已啟動，可以輸入。
- `chat_error`：Claude Code 無法啟動或中途失效；只回報，排程照跑，下一句會重新啟動 Claude Code。
- `text`（逐字串流）、`tool`（工具名稱與參數摘要）、`turn_done`（`is_error`、`error`、`timing`）。
- `reset`（`reason`：`user` 或 `idle`）：清空對話，規則沿用終端機版的 `reset_reason`。
- `permission_request`：`id`、`form`（`permission` 時帶 `title`、`description`、`detail`；`question` 時帶 `questions` 的題目與選項）。

其他規則：

- 有權限詢問時外殼自動叫出視窗（使用者決定）：縮在系統列時看不到詢問，Claude Code 會一直等下去。
- 外殼結束或重啟時，還沒回覆的詢問一律當成拒絕。
- 外殼只把通知與狀態存進最近 50 筆歷史，對話事件（`text`、`tool`、`turn_done`、`permission_request`、`reset`）只轉給視窗，避免逐字串流把通知擠掉。
- 外殼等 Python 結束的時間從 10 秒改成 15 秒，要比 Python 等 Claude Code 結束的 10 秒長。
- 視窗分成「對話」「通知」兩個分頁；權限詢問在對話裡以卡片顯示（允許／拒絕；提問可點選項或打字）。輸入法選字時按 Enter 不會送出。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| 沿用標準輸入輸出、改成雙向（採用） | 延續 025，不開網路埠、不加套件 | 只有外殼能對話；終端機另開仍是另一個 Claude Code |
| Python 開本機 WebSocket，外殼和終端機共用 | 終端機和視窗看到同一段對話 | 要新增套件、處理連接埠，025 已經排除 |
| 權限詢問改發 Windows 通知、不叫出視窗 | 不打斷使用者 | 通知容易漏看，Claude Code 會卡住等回覆 |

## 影響

- 終端機對話模式不變；外殼在跑時另開終端機仍可對話（各自一個 Claude Code，排程只由外殼跑）。
- 權限卡片標題直接用 Claude Code 給的 `title`，沒有時顯示工具名稱（例如 `mcp__jarvis__forget`），還不夠口語；Phase 2 語音權限確認時一起整理（見 PROGRESS「之後再做」）。
- 背景模式的 `turn` 日誌多一個 `source: "desktop"` 欄位，用來區分對話來自視窗還是終端機。
- 改了 `desktop/`，要重新 `npm run tauri build` 並重新安裝。
