# 006 JARVIS 自訂工具以 MCP server 提供

- **狀態**：已接受
- **日期**：2026-12-07

## 背景

003 決定大腦交給常駐的 Claude Code，原本「加入第一個工具（查時間）」的做法要重新定義。Claude Code 本身就能用 shell 查時間，真正要驗證的是：JARVIS 自己寫的工具能否接進 Claude Code、模型會不會自己選用、結果能否正確回到回答中。之後的提醒、記憶、主動任務等工具都會走這條路。

## 決定

- JARVIS 自訂工具寫在 `jarvis/tools/server.py`，是一個 stdio MCP server（官方 Python SDK `mcp` 2.x 的 `MCPServer`），伺服器名稱 `jarvis`，在 Claude Code 內的工具名是 `mcp__jarvis__<工具名>`。
- 啟動 Claude Code 時以 `--mcp-config` 傳入設定（`python -m jarvis.tools.server`，用 `PYTHONPATH` 指向 repo），並加 `--strict-mcp-config`，只載入 JARVIS 自己的 MCP。
- 每個工具用 `jarvis_tool(permission)` 註冊，標註 `read` / `reversible` / `confirm`；等級存在工具的 `meta`（`jarvis/permission`），並轉成 MCP annotations（`read` → readOnlyHint，`confirm` → destructiveHint）。`confirm` 等級的實際把關之後與「刪除另加確認」一起做。
- 啟動 Claude Code 時設定 `ENABLE_TOOL_SEARCH=false`，讓 MCP 工具一開始就完整載入。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| A. MCP server（採用） | Claude Code 原生支援；工具邏輯與權限標註都在 JARVIS 自己的程式裡；之後換成 API 大腦也能沿用 MCP | 多一個子 process；需要新增 `mcp` 套件 |
| B. 只靠 Claude Code 內建工具（shell） | 不用寫任何東西 | 無法加入 JARVIS 專屬能力（記憶、提醒）；無法標註權限等級 |
| C. 用 skill 或 prompt 教它執行腳本 | 簡單 | 依賴模型照做；skill 目前已為隔離關掉 |

## 實測結果（2026-12-07，auto mode、Claude Code 2.1.337）

- `claude_init` 顯示 `mcp_servers: ["jarvis"]`，工具清單含 `mcp__jarvis__get_time`；auto mode 下呼叫不會詢問權限。
- **預設（tool search 開啟）**：MCP 工具被延後載入，模型要先 `ToolSearch` 才能呼叫。問「現在幾點」「離今天結束還有多久」都改用 PowerShell `Get-Date`，沒用 `get_time`；指名要用時才會呼叫（先 ToolSearch 再呼叫，約 5.9 秒），結果正確回到回答中。
- **`ENABLE_TOOL_SEARCH=false`**：兩輪共 4 個問到「幾點」的問題，3 次自己呼叫 `get_time`（約 2.3–4.9 秒）；另 1 次（「30 分鐘後是幾點」）沿用同一對話上一題的結果，沒有再查。問日期、星期時直接用系統提示裡的日期回答，不呼叫工具（約 1 秒），符合預期。

### 開應用程式：工具與內建能力比較（2026-12-07）

`open_app` 用 `Get-StartApps` 找程式、`shell:AppsFolder\<AppID>` 開啟。同一組 6 句指令各跑一次（每句前清空對話），一組可用 `open_app`，另一組用 `--disallowedTools` 關掉，只能用內建 PowerShell：

| 指令 | 用工具 | 只靠內建 |
| --- | --- | --- |
| 打開記事本 | 3.3 秒，開啟 | 7.1 秒，`Start-Process notepad` |
| 開小算盤 | 2.9 秒，開啟 | 6.2 秒，`Start-Process calc` |
| 幫我開 LINE | 2.5 秒，開啟 | 8.4 秒，自己猜安裝路徑再開 |
| 打開 VS Code | 2.8 秒，開啟 | 3.3 秒，`Start-Process code` |
| 開 Teams（有兩個版本） | 3.6 秒，列出兩個版本問要開哪個 | 7.9 秒，直接開 `msteams:`，沒有問 |
| 打開星際導航儀（不存在） | 10.9 秒，查兩次後請使用者給正確名稱 | 31.0 秒，跑三次指令遞迴搜尋使用者資料夾 |

- 兩組都沒有跳出權限確認，模型有工具時每次都自己選用 `open_app`。
- 用工具快約 2–5 秒，找不到時快約 20 秒，行為也比較一致（有歧義會先問、不會到處搜尋檔案）。內建方式慢的原因推測是 PowerShell 啟動加上 auto mode 判斷，沒有逐段量測。
- 每句只跑一次，樣本少；工具只確認 `os.startfile` 沒有出錯，沒有檢查視窗是否真的出現。

## 影響

- 新增相依套件 `mcp`（2.x，API 與 1.x 的 FastMCP 不同）。
- 關掉 tool search 後，Claude Code 其他原本延後載入的內建工具（Cron、Worktree 等）也會完整載入，每輪送出的內容變多；與「之後再做」的「用 `--tools` 改成白名單」一起處理可抵銷。
  - 實測（2026-12-07，開／關交錯各 6 次，「你好」「謝謝」兩輪）：速度沒有差別，第一輪中位數都約 3.4–3.5 秒（首字約 3.3 秒）、第二輪約 1.5 秒；每輪送出的 token 從約 1.79 萬增加到約 4.16 萬（約 2.3 倍），大部分是快取讀取。這對訂閱額度的實際影響沒有量。
- 之後新增工具只要在 `server.py` 用 `jarvis_tool(...)` 註冊；工具一多時可考慮拆成多個模組。
- `PLAN.md` 的工具整合已寫「Claude Code 內建工具＋ MCP」，不需修改。
