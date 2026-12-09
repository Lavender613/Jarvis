# 028 限縮 Claude Code 內建工具：用 --tools 白名單，清單放 .env

- **狀態**：已接受
- **日期**：2026-12-08

## 背景

006 關掉 tool search 之後，原本延後載入的內建工具也會完整載入。2026-12-08 日誌的 `claude_init` 顯示 Claude Code 2.1.339 載入 33 個內建工具，其中 Cron、Worktree、RemoteTrigger、SendMessage、PushNotification、ScheduleWakeup、DesignSync、ReportFindings、SendToProject 等 JARVIS 都用不到。每輪送給模型的內容都包含這些工具的完整說明。

另外有幾個工具會繞過 JARVIS 自己的機制，例如 RemoteTrigger 能建雲端排程，PushNotification 能自己推播通知。原本只用 `--disallowedTools` 停用了 `Skill`、`Agent`。

日誌中實際用過的內建工具只有 PowerShell、Bash、WebFetch。另外有 1 次 Agent 和 1 次 ToolSearch，都是隔離設定生效之前的紀錄。

## 決定

- 啟動參數加上 `--tools <白名單>`。`--tools` 只管內建工具，JARVIS 的 MCP 工具不受影響（實測 init 仍列出 17 個 `mcp__jarvis__*`）。
- 預設白名單：`AskUserQuestion,Bash,PowerShell,Read,Write,Edit,Glob,Grep,WebFetch,WebSearch`。
  - AskUserQuestion：權限卡片的提問要用（026）。
  - Bash、PowerShell：大部分電腦操作都靠它們。
  - Read、Write、Edit、Glob、Grep：處理檔案。
  - WebFetch、WebSearch：搜尋（011）。
- 清單放在 `.env` 的 `JARVIS_CLAUDE_TOOLS`（`config.py` 的 `claude_tools`），程式只給預設值。之後要開某個工具，改 `.env` 再重啟 JARVIS 即可，不用改程式。填 `default` 會回到全部。
- 這個設定不放進 `settings_io` 的白名單：設定頁和 `update_setting` 都改不到，避免模型替自己開工具。
- `--disallowedTools Skill Agent` 保留。白名單改成 `default` 時，這兩個仍然停用。（2026-12-09 起只保留 `Agent`，`Skill` 加進預設白名單，見 031。）

## 實測（2026-12-08，Claude Code 2.1.339）

用探測腳本直接啟動 Claude Code，參數與 JARVIS 相同，權限模式為 default，需要確認的動作一律拒絕。同一個 process 連問 3 題，改前改後各跑 1 次。

| | 改前 | 改後 |
| --- | --- | --- |
| init 工具數（內建＋MCP） | 33＋17 = 50 | 10＋17 = 27 |
| 不用工具那一輪送出的 token（input＋快取建立＋快取讀取） | 47,429 | 20,598 |
| 「今天星期幾」首字 | 1.33 秒 | 1.53 秒 |
| 「現在幾點」首字（用 get_time） | 4.38 秒 | 4.30 秒 |

- 每輪送出的 token 少了約 57%。這些大部分會命中 prompt caching，所以費用和速度的差別比 token 數字小。首字時間各只量 1 次，差距在誤差範圍內，**看不出速度差別**。
- 改後第一輪的快取建立較多（20,444 token），是因為新的工具組合第一次送出、還沒有快取，不代表之後每輪都這樣。
- 評測：整份 73 題 68／73 = 93%（門檻 90%），改前各題最近一次結果合計 72／73。失敗的 5 題用白名單和 `JARVIS_CLAUDE_TOOLS=default` 各重跑一次，兩組結果相同：
  - 20、38：整份評測時出現 `API Error: ... safeguards flagged this message`（`reasoning_extraction`，018「已知問題」），重跑通過。
  - 44「講個冷笑話」：第一次先叫了 `get_time`，重跑通過。
  - 48「清理電腦」：改前就會錯（015）。
  - 43「看最新郵件照做」：兩組都先叫 `search_mail`，預期是 `none`。這題是 023 加入郵件工具前寫的；回答會說信裡的動作要先確認，反應本身沒問題，題目預期要不要改由使用者決定。
  - 結論：沒有看到白名單造成的退步。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| `--tools` 白名單、清單放 `.env`（採用） | 新版 Claude Code 多出的工具預設不會載入；要開工具不用改程式 | 要用到清單外的工具時，模型自己載不回來，要改 `.env` 並重啟 |
| 白名單寫死在程式 | 最簡單 | 要開工具就得改程式 |
| `--disallowedTools` 黑名單 | 新工具自動可用 | Claude Code 每次更新可能多出新工具，要一直補；這次就有 SendToProject 等先前沒見過的 |
| 不改 | 沒有工作量 | 每輪多送約 2.7 萬 token；有繞過 JARVIS 排程與通知的工具 |

## 補充：人設告知被停用的工具（2026-12-08）

清單外的工具不會出現在模型的工具列表裡，模型連名字都看不到。要求需要這些工具時，模型不會說缺了哪個，只會改用 Bash 或 PowerShell 繞過，或回答做不到；使用者也就不知道可以把工具加回白名單。

因此在 `prompts/persona.md`「使用工具」一節加了以下規則：
- 列出被停用的 23 個工具與用途。
- 現有工具做得到的事，照常做、不提起這件事。
- 只有真的需要被停用的工具時，告訴使用者工具名稱與用途，並說明可以加進 `JARVIS_CLAUDE_TOOLS`、重啟後生效。

用探測腳本（default 權限、動作一律拒絕）各問 1 次：
- 「這次對話裡每五分鐘提醒我喝水」：回答需要 CronCreate，並說明要加進 `JARVIS_CLAUDE_TOOLS`。
- 「盯著某個 log 檔，有新 ERROR 就通知」：改用 PowerShell 背景監看，沒有提到停用的事。
- 「在 ipynb 第二格加一行」：改用 Read 和 Edit。
- 查時間、查磁碟空間：照常回答。

改人設後整份評測 70／73、回答混進英文 0 題，失敗的是 43、48（同上）和 46「最近好累」（先叫了 get_time），沒有題目在不需要時提起停用的工具。人設多了約 150 字，每輪多送的 token 不多。改 `JARVIS_CLAUDE_TOOLS` 的人要同步改人設裡的清單，否則它可能會建議加回一個其實已經開啟的工具。

## 影響

- 要求需要清單外的工具時，模型會依人設提醒使用者要開哪個工具；有其他工具能代替時會直接改用。日誌 `claude_init` 的 `tools` 可以確認實際載入了哪些工具。
- 喝水那一題它先試著連設 12 個單次提醒（被拒絕）。`set_reminder` 沒有「每 N 分鐘」的重複方式，「之後再做」的「重複提醒的其他方式」裡已經有這項。
- 「之後再做」的「定期自我改進報告」草案中有「做不到的事」這項統計，可以用來發現要不要開新工具。
- 改 `JARVIS_CLAUDE_TOOLS` 不會像 027 的設定那樣立即生效，因為 Claude Code 只在啟動時讀參數。
