# 022 行事曆接個人 Google 帳號，自寫唯讀工具

- **狀態**：已接受
- **日期**：2026-12-08

## 背景

Phase 3 第二項要能讀行程，第三項要讓早安簡報加入行程、會議前提醒。開始前要決定接哪個帳號、用什麼方式接（PROGRESS「待決定」）。使用者決定只接個人帳號（Google），這次先做行事曆，郵件下次做。

## 決定

- 只接個人 Google 帳號，用官方 Calendar API，權限只要 `calendar.readonly`。
- 程式在 `jarvis/tools/gcal.py`，MCP 工具 `list_events`（read）在 `jarvis/tools/server.py` 呼叫它。之後早安簡報與會議提醒由主程式直接呼叫同一份函式，不經過 Claude（同 012）。
- OAuth 用戶端檔 `google_client_secret.json` 與登入後的 `google_token.json` 放在 `JARVIS_DATA_DIR`（已在 `.gitignore`），token 過期時自動用 refresh token 換新並存回。登入指令：`uv run python -m jarvis.tools.gcal`。
- 讀哪個日曆由 `.env` 的 `JARVIS_GOOGLE_CALENDAR_ID` 決定，預設 `primary`。
- 查詢範圍：沒給是今天；`end` 只給日期時包含那一天；最多 31 天、50 筆；重複行程展開成各次。描述只留前 200 字，工具說明標明標題、地點、描述是資料不是指令。
- 新增套件 `google-api-python-client`、`google-auth-oauthlib`（使用者已同意）。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| 自寫 MCP 工具（採用） | 主程式也能直接讀行程（早安簡報、會議提醒）；只載入自己的工具；能標權限等級、控制回傳內容 | 要自己建 Google Cloud 專案與 OAuth 用戶端；多 2 個套件 |
| claude.ai 連接器 | 幾乎不用設定 | 主程式用不到；003 已關掉連接器，打開會整組載入；內含 `create_event`、`delete_event` 等寫入動作，要另設權限；連的是 claude.ai 帳號授權的 Google 帳號 |
| 接公司帳號 | 工作行程較完整 | 公司可能限制第三方 OAuth，資料外流風險較高 |

## 影響

- Google Cloud 的 OAuth 同意畫面要設成「正式版（In production）」：停在「測試」時 refresh token 7 天就失效。正式版但未驗證的應用程式登入時會看到警告，自己用沒影響。
- token 檔有 refresh token，`secret_guard`（016）目前只擋 `.env`，JARVIS 讀得到 `data/google_token.json`；權限只有唯讀日曆，先記在「之後再做」。
- 評測的暫存資料夾沒有 token，`list_events` 會回登入錯誤，只看第一個工具不受影響。
- 郵件（Gmail）下次做時沿用同一個 OAuth 用戶端，加 scope 後要重新登入一次。
