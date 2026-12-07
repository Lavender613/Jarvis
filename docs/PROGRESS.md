# 進度

> 每次工作結束時更新（`/wrap-up`）。保持精簡：只留目前狀態，歷史交給 git log。

## 目前狀態

- **Phase**：0 準備
- **最後更新**：2026-12-07

## 本階段待辦（Phase 0）

- [x] 決定平台並寫入 `CLAUDE.md`：開發與執行都在同一台 Windows 11（PowerShell），只用本機 git
- [x] ~~申請 Claude API 金鑰~~：延到 Phase 2 評估前台是否接 API 時再決定（003 已接受，目前不需要）
- [x] 建立 `uv` 專案、`ruff`、`pyright`、`pytest` 設定與目錄骨架，確認 `/wrap-up` 的本機檢查能跑
- [x] 撰寫 JARVIS 人設 prompt 初稿（`prompts/persona.md`）
- [x] 小實驗：從 Python 常駐一個 Claude Code（包在 `brain/base.py` 介面後），在終端機打字叫它做事；用 3–5 件實際任務記錄回應秒數、完成時間、是否先詢問、全域設定能否隔離；另外測權限確認能否轉到使用者面前，以及 auto mode 遇到有風險的任務（例如刪檔）怎麼處理；上下文管理則測能否不重啟就清空對話，以及長時間使用後耗時的變化（見 003）
  - [x] 第一輪（2026-12-04）：私人帳號、預設權限模式跑 5 件任務，結果記在 003「實驗結果」
  - [x] 隔離帳號同步下來的連接器、外掛、skills，並確認全域 `CLAUDE.md` 是否載入（2026-12-07，見 003「隔離元件」）
  - [x] auto mode（含刪檔）（2026-12-07，見 003「auto mode」）：不再詢問複雜唯讀指令，但指名的刪除也直接執行（進回收桶）
  - [x] 不重啟清空對話（2026-12-07，見 003「清空對話」）：送 `/clear` 即可，約 0.1 秒、不耗額度；重啟 process 約多 1 秒
  - [x] 長時間使用後的耗時（2026-12-07，見 003「長時間使用」）：20 輪、約 5 萬 token 內不變慢、無干擾，用量隨長度增加
- [x] 加入第一個工具（查時間），確認模型會自己呼叫（2026-12-07，見 006）：JARVIS 自訂 MCP server 的 `get_time`；需關掉 tool search，模型才會自己選用，否則改用 shell
- [x] 列出 50 條常用指令，存成 `evals/commands.yaml`（2026-12-07：草稿直接當初版，之後依實際使用紀錄調整，見「之後再做」）

## 下一步

- 003 已接受（2026-12-07）：使用 auto mode、刪除另加確認、前台暫不接 API。
- 006 已接受（2026-12-07）：JARVIS 自訂工具寫在 `jarvis/tools/server.py`（MCP），用 `jarvis_tool("read"|"reversible"|"confirm")` 註冊。
- Phase 0 待辦已全部完成，下一步進入 Phase 1（文字大腦、工具與主動任務，見 `PLAN.md`）。
- 啟動方式：`.env` 設 `JARVIS_CLAUDE_CONFIG_DIR=C:\Users\<使用者>\.claude-jarvis` 後執行 `uv run python -m jarvis`；權限模式由 `JARVIS_CLAUDE_PERMISSION_MODE` 決定（目前設為 auto）。

## 在另一台電腦開始

clone 不會帶到的東西（例如在家接手時）：

1. 工具：安裝 Git、`uv`、Claude Code；Python 3.12 與 `.venv` 由 `uv sync` 建立。
2. clone 後在專案資料夾設定作者（不設會用那台電腦的全域身分）：
   ```powershell
   git clone https://github.com/Lavender613/Jarvis.git
   cd Jarvis
   git config user.name Lavender613
   git config user.email 199866476+Lavender613@users.noreply.github.com
   uv sync
   ```
3. `.env`：複製 `.env.example`，填入 `JARVIS_MODEL_MAIN=claude-sonnet-5-5`、`JARVIS_MODEL_FAST=claude-haiku-5-5`、`JARVIS_CLAUDE_CONFIG_DIR=C:\Users\<使用者>\.claude-jarvis`（API 金鑰目前都沒用到）。
4. JARVIS 專用的 Claude Code 帳號：不要複製舊電腦的 `.claude-jarvis`（含登入資訊），重新登入：
   ```powershell
   $env:CLAUDE_CONFIG_DIR = "C:\Users\<使用者>\.claude-jarvis"; claude
   ```
   進去後執行 `/login`。

## 待決定

- 聲音風格（Phase 2 選 TTS 時決定）：英式管家男聲，還是自然的台灣中文？人設已定為「沉穩管家帶點冷幽默」、跟著使用者語言回答，可作為參考。
- 是否接公司帳號（信箱、行事曆），或只接個人帳號？
- 每月 API 預算上限（Phase 2 前台若決定接 API 才需要）。
- 前台是否接 API：Phase 2 做語音時再評估（見 003「決定」）。

## 已知問題

（無）

## 之後再做

（範圍外但想到的點子記在這裡）

- 依實際用法調整評測集：日誌的 `turn` 事件已記錄使用者說的話（`text`），用一段時間後統計最常叫 JARVIS 做的事，刪掉 `evals/commands.yaml` 中沒在用的、補上常用的；目前缺主動任務（盯網頁、早安簡報）的題目。

- 限縮 Claude Code 內建工具：目前仍載入 Cron、Worktree、RemoteTrigger、SendMessage、PushNotification 等 JARVIS 用不到的工具，可評估用 `--tools` 改成白名單（見 003「隔離元件」）。006 關掉 tool search 後這些工具會完整載入、每輪內容變多，做白名單時一併處理。
- 日誌補強：`turn` 事件記錄實際執行的指令（工具輸入摘要）與被擋下的動作；`claude_init` 記錄 `permissionMode`（見 003「auto mode」）。
- **刪除另加確認（已決定要做）**：auto mode 下指名的刪除不會詢問，JARVIS 要另外把關，執行前一定詢問；評估 hook 或權限規則，做法定案時另寫決定紀錄（見 003「決定」）。
- 人設尚未送進 Claude Code：`prompts/persona.md` 目前沒有傳給常駐的 Claude Code（例如 `--append-system-prompt`），實驗都是在沒有人設的情況下跑的。
- 清空對話實作：`Brain` 加 `reset()`（Claude Code 實作送 `/clear`），閒置 15–30 分鐘或使用者說「新任務」時呼叫（見 003「清空對話」）。
- 畫面操作（點按其他程式、操作瀏覽器）：不事先規劃，實作過程中遇到再評估做法（見 003）。
- 語音權限確認（Phase 2）：目前終端機直接印 Claude Code 的原始請求、要打 y／n，語音時聽不懂也無法輸入。設計方向：
  - 說：用 Claude Code 產生的「說明」欄位轉成一句中文口語，講清楚後果；細節（例如要刪的檔案清單）放螢幕，語音只講數量與大小。
  - 答：「好、可以」算同意，「不要、取消」算拒絕；聽不清楚就再問，沒回應一律當拒絕；刪檔、寄信等高風險動作要求明確說法（例如「確定刪除」），避免電視或旁人說話被誤判。
  - 測試任務跑完後先實測：在人設要求「說明」欄位用中文，看是否有效。
- 影片總結：ffmpeg 抽音訊 → faster-whisper 轉逐字稿 → Claude 總結；畫面重要的影片（投影片、操作教學）再每 N 秒抽圖一起給模型。可順便提早練習 Phase 2 的 STT。
- AI 看即時畫面玩遊戲：暫不做。即時遊戲需要「快層影像辨識＋慢層 LLM 決策」分層，目前成本高、研究仍早期（參考 AutoPILOT、Pixels2Play）；真要試先挑單機回合制遊戲，線上遊戲有封號風險。
