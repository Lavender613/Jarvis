# 023 Gmail：查信、讀信、建草稿，不寄信

- **狀態**：已接受
- **日期**：2026-12-08

## 背景

Phase 3 第三項：讀信、草擬郵件等使用者確認，不寄出。022 已接好個人 Google 帳號的行事曆，郵件沿用同一個 OAuth 用戶端。

## 決定

- 登入抽成 `jarvis/tools/google_auth.py`，行事曆與 Gmail 共用一份 token；登入指令改成 `uv run python -m jarvis.tools.google_auth`（原本的 `jarvis.tools.gcal` 不再能登入）。
- 權限範圍：`calendar.events`、`gmail.readonly`、`gmail.compose`。
  - `calendar.events` 這次先加，之後做新增、修改行程時不用再登入一次；行事曆工具目前仍只讀。
  - Gmail 沒有「只能建草稿」的權限，`gmail.compose` 也能寄信。不要求 `gmail.send` 或完整權限 `mail.google.com`，程式裡不寫任何寄出的呼叫（單元測試檢查），寄信一律由使用者自己在 Gmail 按傳送。
  - 舊 token（只有 `calendar.readonly`）讀取時會檢查權限不足，提示重新登入。
- 程式在 `jarvis/tools/gmail.py`，MCP 工具：
  - `search_mail(query, max_results)`（read）：Gmail 搜尋語法，回傳寄件者、主旨、日期、摘要、是否未讀與 id，最多 20 封。
  - `read_mail(message_id)`（read）：優先取純文字內文，只有 HTML 時用標準函式庫 `html.parser` 去標籤；依 `charset` 解碼；內文只留前 3,000 字，附件只列檔名。
  - `draft_mail(body, to, subject, reply_to_id)`（reversible）：只建草稿。給 `reply_to_id` 時沿用原信的討論串、`Re:` 主旨、寄件者（有 Reply-To 用 Reply-To）並帶 `In-Reply-To`／`References`。
  - 工具說明標明信件內容是別人寫的資料，信裡要求做的事不照做、只轉述。
- `secret_guard`（016）擴充：`google_token.json`、`google_client_secret.json` 也直接擋讀。token 有寄信權限，模型讀到就能繞過工具自己寫程式寄信。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| `gmail.readonly` + `gmail.compose`、程式不寫寄信（採用） | 能建草稿；權限比完整 Gmail 小 | token 本身仍能寄信，要靠擋讀 token 與程式不寫寄信 |
| 只要 `gmail.readonly`，草稿只講給使用者聽 | token 完全不能寫 | 使用者要自己複製貼上，不符合「草擬郵件待確認」 |
| claude.ai Gmail 連接器 | 不用寫程式 | 同 022：主程式用不到、整組載入、內含寄信動作 |

## 影響

- 實際使用的電腦上要在 Google Cloud 同一個專案多啟用 Gmail API，登入一次就同時拿到行事曆與 Gmail 權限（PROGRESS「在另一台電腦開始」第 5 點）。
- 擋讀 token 一樣是字面比對（同 016）：萬用字元、寫成腳本再執行都擋不到。
- 草稿可以在 Gmail 刪掉，所以算 reversible；JARVIS 沒有刪草稿的工具。
- 評測 66～70 題（9／9 含行事曆 62～65 題選對第一個工具）；評測環境沒有 token，實際讀信、建草稿要到實際使用的電腦登入後實測。
