# 029 日誌記錄工具呼叫的輸入、結果與被擋下的動作

- **狀態**：已接受
- **日期**：2026-12-08

## 背景

`turn` 事件原本只記工具名稱（`tools`），看不出實際執行了什麼指令、成功還是失敗，也看不出哪些動作被 hook 或使用者擋下。「定期自我改進報告」和動作把關的檢討（007、016、017 的「影響」）都需要這些資料。另外 003 用 auto mode，日誌沒有記錄權限模式，無法確認它真的生效。

## 決定

- `turn` 新增 `tool_calls` 欄位，每個工具呼叫一筆：
  - `name`：工具名稱。
  - `input`：輸入的 JSON，拿掉 `description`（Bash、PowerShell 的說明，和 command 重複），超過 200 字截斷。
  - `status`：`ok`、`error` 或 `denied`；沒收到結果（例如 Claude Code 中途失效）就沒有這個欄位。
  - `error`：失敗或被擋下時的訊息，截到 200 字。成功的結果不記，因為可能是信件、網頁、檔案內容。
- 原本的 `tools` 欄位保留，舊日誌和既有統計方式照常可用。
- `claude_init` 新增 `permission_mode`（取自 init 事件的 `permissionMode`）。
- 大腦介面新增 `ToolResult` 事件，`ToolUse` 加 `id`，`TurnDone` 加 `denied_ids`；其他呼叫端不處理 `ToolResult` 也不受影響。

## 事件格式（2026-12-08 實測，Claude Code stream-json）

- 工具結果以 `type: "user"` 的訊息送回，內容是 `tool_result` 區塊（`tool_use_id`、`is_error`、`content`），`content` 可能是字串或 text 區塊清單。
- `result` 事件的 `permission_denials` 列出被拒絕的呼叫（`tool_name`、`tool_use_id`、`tool_input`）。hook 直接 deny（`secret_guard` 擋讀 `.env`）和使用者在權限詢問按拒絕都會列進去，兩者的 `tool_result` 都是 `is_error: true`、內容是拒絕原因。
- 要分辨是 hook 擋下還是使用者拒絕，看同一輪的 `permissions`：有對應的詢問紀錄就是使用者拒絕。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| 每個工具一筆，帶狀態（採用） | 輸入、結果、拒絕原因放在一起，統計方便 | `turn` 這行變長 |
| 另外加 `blocked` 清單 | 被擋下的動作一眼可見 | 和工具清單重複，要靠 id 對應 |
| 記成功結果的內容 | 可以回頭看工具回了什麼 | 信件、網頁、檔案內容進日誌，量大且有隱私疑慮 |

## 影響

- 日誌含實際執行的指令與路徑，只留在本機（`logs/` 不進版控）；保留期限與按月分檔留給「定期自我改進報告」一併決定。
- `result` 事件另有 `total_cost_usd`、`usage`、`modelUsage`，這次沒有記錄，做自我改進報告時再加。
- `claude_init` 每輪都會出現一次（每輪 Claude Code 都會送 init），這次沒有改。
