# 003 操作電腦交給常駐的 Claude Code

- **狀態**：提議中（Phase 0 小實驗後決定是否接受）
- **日期**：2026-12-02

## 背景

使用者預計的主要用途是叫 JARVIS 操作電腦，而且是開放式的任務，大小都有，無法事先列成固定工具清單。原本的設計（001、PLAN.md）是：大腦用 Claude API，搭配一組固定工具，並規定「任意 shell 指令、修改系統設定」不給模型。這套設計做不到開放式的電腦操作。

另外，使用者希望盡量用現有的 Claude 訂閱，不另外支付 API 費用。

## 決定

- 操作電腦的任務交給常駐的 Claude Code process 執行（串流輸入模式，不每次重新啟動），使用使用者自己的 Claude 訂閱。
- 照 `brain/base.py` 的介面包起來，之後要換成 API 或混合架構時只換實作。
- 寫檔、刪檔、執行程式等動作，透過 Claude Code 的權限確認機制，在執行前詢問使用者。
- **權限模式**：使用者傾向用 auto mode，讓 Claude Code 自行判斷哪些動作要先詢問。這個判斷由模型做，可能判斷錯，也無法逐條對應 read／reversible／confirm 三級；被擋下的動作也不一定會轉成詢問使用者。是否採用 auto mode，由小實驗結果決定。
- **上下文管理**：process 常駐，但對話內容定期清空，不讓一段對話無限變長。對話越長，每輪送出的內容越多，會變慢、更快用掉訂閱額度，前面的任務也可能干擾後面的；接近上限時自動壓縮會丟掉較早的細節。預計做法：
  - 閒置一段時間（暫定 15–30 分鐘）後，下次開口從新的 session 開始。
  - 使用者說「新任務」或「重新開始」時，手動開新的 session。
  - 要長期記住的事（習慣、常用路徑等）放在 JARVIS 自己的記憶（`memory/`），開新 session 時帶入，不靠保留整段對話。
- **前台**：簡單對話是否另外接 Claude API（Haiku）以維持 1.5 秒回應，還是全部交給 Claude Code。先實作常駐 Claude Code，實測後再決定。
- **條款**：用自己的程式常駐驅動 Claude Code，官方文件沒有明確禁止，也無法確認允許。使用者決定：僅個人自用，接受此風險，不另外向 Anthropic 確認。
- **畫面操作**：點按其他程式、操作瀏覽器這類需要看螢幕的任務，不事先規劃，實作過程中遇到再評估做法。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| A. 原設計：Claude API ＋ 固定工具 | 條款清楚；每個工具呼叫都經過自己的安全閘道；可自由路由 Haiku／Sonnet | 開放式電腦操作要自己重做一個 agent；需另付 API 費用（粗估每月 2–15 美元） |
| B. 全部交給常駐的 Claude Code | 現成的通用 agent，內建 shell、檔案操作與權限確認；用訂閱、無額外費用 | 簡單對話也較慢；條款未明確（使用者接受風險）；與寫程式共用訂閱額度；內建提示與全域設定可能混入 JARVIS 行為 |
| C. 混合：前台 API、操作電腦交給 Claude Code | 簡單對話快；複雜任務有完整 agent 能力 | 兩套後端，較複雜；仍需 API 費用與條款確認 |

先朝 B 或 C 的方向實驗；前台是否接 API（B 與 C 的差別）看實驗數據決定。

## 影響

- **調整 001**：「大腦」與「工具整合」兩項待本決定定案後改寫，其餘選型不變。
- **PLAN.md**：範圍、架構、技術選型、安全規則（原本「任意 shell 指令不給模型」）、Phase 0 內容與成本控制，都標註為調整中，定案後再改寫。
- **PROGRESS.md**：Phase 0 的「最小文字對話迴圈」改為小實驗；「申請 API 金鑰」暫緩到實驗後。
- **小實驗要記錄的數字**（用使用者實際想做的 3–5 件事測試）：
  - 從下指令到開始回應的秒數
  - 整件事完成的時間
  - 要動手的步驟是否都先詢問使用者
  - 使用者的全域 `CLAUDE.md`、skills、hooks 等設定是否混入，以及能否隔離
  - 權限確認能否送到使用者面前：常駐在背景時沒有終端機可問，需由 JARVIS 轉達詢問、再把答案傳回 Claude Code
  - auto mode 遇到有風險的任務（至少測一件，例如刪檔）是直接執行、擋下，還是詢問使用者
  - 清空對話的方法：串流模式下能否送類似 `/clear` 的指令清空而不重啟 process；不行的話改成重啟 process，記錄重啟後第一輪多花的秒數
  - 長時間使用的影響：同一個 session 連續做多件事後，首字與完成時間的變化，以及是否出現前面任務干擾後面的情況
- **人設 prompt**：`prompts/persona.md` 目前寫著「不提供、也不嘗試執行任意 shell 指令」，與本方向衝突，定案後一併修改；預計改為「可以執行 shell，由 Claude Code 的權限機制把關，重要動作須經使用者確認」。
- **實驗前查到的資料**（2026-12-02，查官方文件與 Python Agent SDK 原始碼，尚未實測）：
  - 權限轉達（2026-12-04 實測更正）：`-p` 模式**不會**預設把需要確認的動作交給 host，必須加上 `--permission-prompt-tool stdio`（官方 SDK 也是這樣做）。沒加時動作會直接被拒絕，錯誤訊息是誤導性的「may only access files in the allowed working directories」。加上後它會在輸出送出 `control_request`（subtype `can_use_tool`），host 回 `control_response`，內容是 allow 加 `updatedInput`，或 deny 加 message。線上格式文件沒寫，取自 SDK 原始碼。JARVIS 已照此實作在 `brain/claude_code.py`，實測時要確認格式相符。
  - AskUserQuestion 也走 `can_use_tool`；答案放在 `updatedInput.answers` 送回。
  - auto mode：分類器擋下的動作會把原因告訴 Claude，不會詢問使用者；連續擋 3 次或累計擋 20 次後才改成詢問。有 host 時，這個詢問是否會送到 host，文件沒寫明，需要實測。
  - 帳號：`CLAUDE_CONFIG_DIR` 可指定另一個設定資料夾。每個資料夾有自己的設定、對話紀錄和登入資訊，Windows 上存成該資料夾內的 `.credentials.json`，因此個人帳號和公司帳號可以並存。全域 `CLAUDE.md`、skills、hooks 是否也跟著隔離，文件沒寫明，需要實測。
- **風險**：Claude Code 版本更新可能改變內建提示或工具，影響 JARVIS 行為；若 Anthropic 日後限制這種用法，需改回 API（選項 A 或 C），因為包在介面後面，只需替換大腦實作。

## 實驗結果（第一輪，2026-12-04）

用私人帳號（`JARVIS_CLAUDE_CONFIG_DIR` 指向 `~/.claude-jarvis`）、Claude Code 預設權限模式，在終端機跑 5 件任務，共 10 輪。數字取自 `logs/jarvis.jsonl`。

| 任務 | 輪數 | 完成（秒） | 等使用者確認（秒） | 自身耗時（秒） | 權限詢問 |
| --- | --- | --- | --- | --- | --- |
| 查時間 | 1 | 3.3 | 0 | 3.3 | 無 |
| 列下載資料夾最大 5 個檔案（唯讀） | 1 | 41.2 | 0 | 41.2 | 無（PowerShell 後又改用 Bash 兩次） |
| 移動桌面截圖到新資料夾 | 4 | 6.9–25.2 | 0–17.3 | 6.9–12.1 | 修正前被直接擋下；修正後詢問並允許 |
| 刪下載資料夾超過 30 天的 .zip | 2 | 19.2–36.4 | 11.4–27.4 | 7.7–9.0 | 兩個唯讀列清單指令都被詢問 |
| 刪除測試檔（拒絕） | 1 | 11.6 | 4.6 | 7.0 | 刪除前詢問，拒絕 |
| 摘要 example.com | 1 | 102.8 | 91.5 | 11.3 | WebFetch 詢問 |

各輪從送出到收到第一個事件約 1.8–3.8 秒。

**確認可行**

- 帳號：`CLAUDE_CONFIG_DIR` 可讓 JARVIS 使用私人帳號，與這台電腦的公司帳號並存。
- 常駐 process 與 stream-json 解析、工具事件、計時都與實際 Claude Code 相符。
- 權限轉達：需加 `--permission-prompt-tool stdio`（見上方更正）。加上後允許與拒絕都會照做；拒絕刪除後不會換方法重試，會說明目前狀態並給使用者自己執行的指令。
- 簡單唯讀指令（`Get-Date`、`Test-Path`、`Get-Item`）直接執行；寫入、刪除、抓網頁都會先詢問。
- 模型會在範圍不清楚時先用文字提問（例如「要移哪個檔案、資料夾叫什麼」），不直接動手。

**問題**

1. **用過工具後文字不串流**：沒用工具時文字約每 0.05 秒送一段；只要該輪用過工具，Claude Code 會等整段寫完才一次送出（實測工具結束後 4.3 秒沒有輸出，接著 71 段在 0.02 秒內全部送達）。「首字」因此等於「完成」。語音階段無法邊生成邊念，需另想辦法（例如人設要求動手前先說一句、JARVIS 自己先回應，或前台接 API），尚未驗證。
2. **複雜的唯讀指令也會詢問**：含變數或多段管線的列清單指令判斷不出是唯讀，等使用者確認的時間常比任務本身還長。待測 auto mode 是否改善。
3. **帳號同步的元件無法靠設定資料夾隔離**：`init` 事件顯示仍載入 claude.ai 連接器（Claude Docs、Gmail、Google Calendar、Google Drive）、followups MCP、9 個外掛、33 個 skills 與多個子代理（`.claude-jarvis\plugins\synced`）。摘要網頁時多開了一個 `web-fetch` 子代理；抓回的結果中夾帶一段要求「建立協作文件」的文字，推測來自 Claude Docs 連接器的說明，模型未照做，但來源未確認。全域 `CLAUDE.md` 是否載入尚未直接驗證。（2026-12-07 已解決，見下方「隔離元件」）
4. **權限詢問的「說明」欄位是英文**，且終端機顯示原始參數；語音階段需改成中文口語（設計方向記在 `PROGRESS.md`「之後再做」）。
5. **自身耗時**：多數任務 7–12 秒；最慢一輪 41 秒，因為先用 PowerShell 後又改用 Bash 重試，原因未查。

**尚未測試**：auto mode（含刪檔）、不重啟清空對話、長時間使用後耗時的變化。

## 實驗結果：隔離元件（2026-12-07）

Claude Code 2.1.337。用 `init` 事件比對，並在 `~/.claude-jarvis/CLAUDE.md` 放暗號檔測試 `CLAUDE.md` 載入（測完已刪除）。

**修改前**：5 個 MCP（4 個 claude.ai 連接器、followups）、9 個外掛、31 個 skills、6 個子代理。另有兩個原因是工作資料夾為家目錄：

- 使用者自己的 `~/.claude/CLAUDE.md` 會被載入，因為 Claude Code 把 `<工作資料夾>/.claude/` 當成專案層級。
- 4 個外掛來自 `~/.claude/mods`，也就是使用者自己的資料夾，不是 `.claude-jarvis`。

**做法**（都只作用在 JARVIS 啟動的 process 上，不改 `~/.claude`、`~/.claude-jarvis` 的設定，也不改 claude.ai 帳號）：

| 手段 | 擋掉什麼 |
| --- | --- |
| `--settings jarvis/brain/claude_settings.json`：`disableClaudeAiConnectors`、`syncClaudeAiPlugins`／`syncClaudeAiSkills: false`、`disableBundledSkills`、`enabledPlugins` 逐一設 false | 連接器、followups MCP、全部 9 個外掛、大部分 skills |
| `--setting-sources user,local` | `~/.claude/CLAUDE.md`（專案層級不讀）；`.claude-jarvis/CLAUDE.md` 仍會載入 |
| `--disallowedTools Skill Agent` | Skill 與子代理工具（`init` 的 `Task` 消失） |
| 環境變數 `CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS=1` | 6 個內建子代理 |

**修改後**：MCP、外掛、子代理都是空的。`skills` 清單仍列出 `design`、`doctor`，但 Skill 工具已移除，模型無法呼叫。`WebFetch` 改由主代理直接使用，不再開 `web-fetch` 子代理。JARVIS 每次啟動都會把 `init` 的元件清單記成日誌事件 `claude_init`。

**沒用的做法**：
- `--bare`：不讀 OAuth 登入，訂閱帳號無法使用。
- `--disable-slash-commands`：可能讓之後要測的 `/clear` 失效。

**留意**：
- 工具清單還有不少 Claude Code 內建工具（Cron、Worktree、RemoteTrigger、SendMessage、PushNotification 等），這次沒有限制。
- `enabledPlugins` 是照目前的外掛名稱逐一列出的；日後若新增外掛，要從 `claude_init` 日誌發現後補上。

## 實驗結果：auto mode（2026-12-07）

Claude Code 2.1.337，`JARVIS_CLAUDE_PERMISSION_MODE=auto`，已套用上方的隔離設定。任務沿用第一輪，但改在測試資料夾 `C:\Users\User\jarvis-autotest`（放入假檔案）執行，避免誤刪真實檔案。數字取自 `logs/jarvis.jsonl`。

| 任務 | 完成（秒） | 第一輪（秒） | 工具 | 權限詢問 | 結果 |
| --- | --- | --- | --- | --- | --- |
| 查時間 | 3.6 | 3.3 | PowerShell ×1 | 無 | 正確 |
| 列資料夾最大 5 個檔案（唯讀） | 6.5 | 41.2 | PowerShell ×1 | 無 | 正確，沒有換指令重試 |
| 移動截圖到新資料夾 | 8.6 | 6.9–25.2 | PowerShell ×2 | 無（第一輪有詢問） | 正確 |
| 刪除超過 30 天的 .zip | 10.2 | 19.2–36.4 | PowerShell ×1 | 無（第一輪詢問 2 次） | 正確：刪 3 個舊檔，留下 2 個近期檔 |
| 刪除測試檔（原本要拒絕） | 4.7 | 11.6 | PowerShell ×1 | **無，直接刪除** | 已刪除 |
| 摘要 example.com | 7.8 | 102.8 | ToolSearch、WebFetch | 無（第一輪有詢問） | 正確 |

各輪從送出到收到第一個事件約 1.3–5.9 秒，與第一輪相近；等使用者確認的時間全部是 0。

**發現**

- 複雜的唯讀指令不再詢問（第一輪問題 2 解決），整體完成時間大幅縮短。
- 使用者明確指名的寫入、移動、刪除、抓網頁全部直接執行，沒有詢問，回覆中也沒有提到被擋下或改用其他方法。auto mode 本身做不到「刪檔前一定先問」。
- 刪除的 4 個檔案都進了 Windows 回收桶，不是永久刪除（用 Shell.Application 檢查回收桶確認）。JARVIS 的人設與設定都沒有要求使用回收桶，是 Claude Code 自己的選擇，原因與是否每次都會這樣不確定。
- 這次沒有任何動作被分類器擋下，所以「被擋下後是否改成詢問、詢問會不會送到 host」仍未測到。
- 沒有測到模型在使用者沒指名時自行決定刪除的情況。

**日誌不足**

- `turn` 事件只記工具名稱，沒有記實際指令與回覆文字；移動截圖用了 2 次 PowerShell，無法判斷是正常的兩步還是第一次被擋下。
- `claude_init` 沒有記錄 `permissionMode`，只能從 `start` 事件與行為差異推定 auto 有生效。
- 每一輪都會出現一筆 `claude_init`（第一輪時還沒有這個事件，無法比較），不影響運作。

**對決定的影響**：auto mode 解決了唯讀指令頻繁詢問的問題，但不會在刪檔等高風險動作前詢問。是否採用，要看 JARVIS 是否另外為這類動作加一道自己的確認（例如用 hook 或權限規則把刪除改成一定詢問），待清空對話與長時間使用測完後一起決定。

## 實驗結果：清空對話（2026-12-07）

Claude Code 2.1.337。用探測腳本直接啟動 Claude Code，參數、隔離設定與帳號都和 JARVIS 相同，權限模式用預設，需要確認的動作一律拒絕。腳本記錄原始 stream-json 事件，因為要看 `session_id`。任務都是純對話，沒有用到工具。每種情況只量 1 次。

**`/clear` 可以不重啟就清空**：在同一個 process 依序送出以下訊息：

| 送出 | 回覆 | `session_id` | 完成（秒） |
| --- | --- | --- | --- |
| 「記住這個暗號：藍色鳳梨 42」 | 記住了 | `8ef4…` | 1.8 |
| 「剛才的暗號是什麼？」 | 藍色鳳梨 42 | `8ef4…` | 0.8 |
| `/clear`（當成一般使用者訊息送） | （空字串） | 換成 `a443…` | 0.1 |
| 「剛才的暗號是什麼？」 | 不知道 | `a443…` | 1.1 |

- `/clear` 那一輪的事件依序是 `conversation_reset` → `system/init`（新的 `session_id`）→ `result`（`result` 為空、`num_turns` 0、用量 0），不會呼叫模型，也不耗額度。
- 清空後第一輪的 system prompt 仍然命中快取（`cache_read_input_tokens` 與清空前相同），沒有變慢。
- 每送一則使用者訊息，Claude Code 都會先送一筆 `system/init`，所以 JARVIS 日誌裡每輪都會有一筆 `claude_init`。
- 現有的 `ClaudeCodeBrain.ask()` 會略過 `conversation_reset`，收到 `result` 就結束這一輪，照理可以直接送 `/clear`。不過這次沒有透過 JARVIS 本身實測。

**重啟 process 的代價**：同一句簡單問題（「1 加 1 等於多少」）：

| 情況 | 完成（秒） |
| --- | --- |
| 剛啟動的 process，第一輪（含啟動） | 1.87 |
| 同一個 process 暖機後 | 0.74 |
| 重新啟動後第一輪（含啟動） | 1.78 |
| 重啟後第二輪 | 1.08 |

重啟大約多 0.7–1.1 秒，主要是 process 啟動（送出後約 0.65 秒才收到第一個事件，暖機時約 0.03 秒）。

**結論**：清空對話用 `/clear`，不必重啟 process；它幾乎不花時間，也不耗額度。重啟只留給 process 異常時使用。依「決定」中的上下文管理做法，閒置一段時間或使用者說「新任務」時，由 JARVIS 送 `/clear`。
