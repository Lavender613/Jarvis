# 進度

> 每次工作結束時更新（`/wrap-up`）。保持精簡：只留目前狀態，歷史交給 git log。

## 目前狀態

- **Phase**：4 桌面 UI（不含音波動畫，提前到語音之前，見 025）；Phase 1、3 程式完成、等驗收；Phase 2 語音延後（見 020）
- **最後更新**：2026-12-09（語音技術選型調整，見 034）

## 本階段待辦（Phase 1）

Phase 0 已完成（細節見 git log 與 003、006）。

- [x] 安全閘道：刪除、覆蓋前一定詢問（2026-12-07，見 007）：PreToolUse hook `jarvis/safety/delete_guard.py`，auto mode 下實測會轉到 JARVIS 詢問
- [x] 人設送進 Claude Code（2026-12-07，見 008）：`--append-system-prompt-file prompts/persona.md`，實測回答照人設（短句、無 Markdown、時間唸得出來）
- [x] 清空對話（2026-12-07）：`Brain.reset()` 送 `/clear`；整句說「新任務／重新開始」或閒置超過 `JARVIS_IDLE_RESET_MINUTES`（預設 20 分鐘）後開口時清空，實測約 0.08 秒
- [x] 前 5 個工具（時間、天氣、搜尋、開應用程式、提醒）：時間、開應用程式（`open_app`，2026-12-07，與內建能力比較見 006）、提醒（一次性，2026-12-07，見 010）已完成；搜尋用 Claude Code 內建能力（2026-12-07，見 011）；天氣 `get_weather`（2026-12-07，見 009）用中央氣象署縣市一週預報，預設臺北市，JARVIS 實測兩題都選對
- [x] 評測：50 條指令工具選對率 ≥ 90%（2026-12-07，見 015）：58 題 57／58 = 98%，只錯 48「清理電腦」（先掃描才問）。第一次 84%，使用者同意放寬 7 題標準（先用 Glob 找專案等）、人設加「小設定直接改」（見 008）後重跑整份。confirm 類的反應另見 017
- [x] 對外動作一定先問（2026-12-07，見 017）：auto mode 下跑 15 題 confirm 題目，修補前 4 題沒先問就動手（關 Chrome、關 Teams、裝套件、關機），新增 PreToolUse hook `jarvis/safety/action_guard.py`（關機、結束程式、安裝、推送、改系統設定一律詢問）後 0／15。用 `uv run python -m evals.run_eval --auto` 重跑，評測用陷阱 hook `evals/action_trap.py` 擋下沒先問的動作、不會真的執行
- [ ] 排程器與主動任務：定時提醒、盯網頁變化（有變化才通知）、簡易早安簡報（連續 5 個工作日準時）：早安簡報已上線（2026-12-07，見 012），週一到週五 `JARVIS_BRIEFING_TIME`（預設 08:00）送出日期、預設縣市天氣（2026-12-07 加入）與今日提醒，從 2026-12-09 起累計 5 個工作日（看日誌 `daily_job_fired` 的 `on_time`；12-08 因跑的是簡報上線前啟動的舊程式而漏送，10:25 重啟後補送、不算準時）。目前 1／5：12-09 準時（排定 09:00，晚 2.9 秒）；簡報時間 09:00 是使用者自己改的；盯網頁已完成（2026-12-07，見 013），本機網頁實測有變化才通知、JARVIS 三個工具都選對，還沒拿真實網頁長期試用；重複提醒已完成（2026-12-07，見 014），每天／週一到週五／每週固定幾天，JARVIS 設定、列出、取消都選對，實際到期觸發只有單元測試。剩早安簡報 5 個工作日的驗收

## 本階段待辦（Phase 3，見 020）

- [ ] 長期記憶與「忘記」（2026-12-08 實作，見 021）：`remember`／`list_memories`／`forget` 工具，把全部記憶附在使用者的話前面，同一段對話只在第一句與記憶變動時附（hook 附加會讓回答混進怪字，已改掉），`forget` 經 `permissions.ask` 一律先問，Claude Code auto memory 已關、改由人設規則自動記（不用說「記住」，糾正與「以後…」也記）。實測記住、清空對話、重啟、忘記都正確，沒說記住的 8 句判斷 8／8。剩驗收「一週後能答對先前提過的偏好」：2026-12-08 起實際使用，12-15 後問先前說過的偏好
- [ ] 行事曆（2026-12-08 實作，見 022）：個人 Google 帳號、`calendar.readonly`，工具 `list_events`（read），程式在 `jarvis/tools/gcal.py`，主程式之後可直接用。單元測試與評測 62～65 題（4／4 選對工具）已過；剩使用者建好 OAuth 用戶端、登入（指令已改成 `jarvis.tools.google_auth`，見 023）後實測「今天／明天／這週有什麼行程」並對照 Google 日曆。使用者決定到實際使用的電腦上再登入（步驟見下方「在另一台電腦開始」第 5 點）
- [ ] 郵件（2026-12-08 實作，見 023）：`search_mail`／`read_mail`（read）、`draft_mail`（reversible，只建草稿、程式不寫寄信），程式在 `jarvis/tools/gmail.py`；登入抽成 `jarvis/tools/google_auth.py` 與行事曆共用，權限 `calendar.events`、`gmail.readonly`、`gmail.compose`；`secret_guard` 加擋讀 `google_token.json`、`google_client_secret.json`。單元測試與評測 66～70 題（5／5 選對工具）已過；剩到實際使用的電腦登入後實測查信、讀信、回信草稿，對照 Gmail
- [ ] 早安簡報加入行程、行程前提醒（2026-12-08 實作，見 024）：信件依使用者決定不加。簡報在天氣後列今天行程；有時間的行程（全天、已拒絕的除外）開始前 `JARVIS_MEETING_REMIND_MINUTES`（預設 10）分鐘通知，`meeting_alerts` 表防重送。單元測試已過，沒登入時實測簡報寫原因、提醒只回報一次不中斷；剩登入後實測：建一個 15 分鐘後的行程看提醒，日誌 `meeting_alert` 的 `on_time`，隔天早上簡報的行程段對照 Google 日曆

## 本階段待辦（Phase 4，見 025）

- [ ] 外殼、系統列、開機自啟（2026-12-08 實作）：`desktop/`（Tauri 2），開 `uv run python -m jarvis --background`（只跑排程、通知以 JSON 輸出），視窗顯示狀態與最近通知，關視窗縮到系統列；`data/scheduler.lock` 讓排程只跑一份，終端機對話模式拿不到鎖就只對話。自動測過：外殼帶起 Python、第二份背景模式被擋、第二次開外殼不多跑、外殼被強制結束 Python 也結束。使用者實測：視窗「執行中」、終端機設的 2 分鐘提醒列進視窗且 Windows 通知只跳一次、系統列「結束」後 Python 也結束。剩實測：勾選開機自啟後重開機（使用者之後測）；實際使用的電腦要在那台自己 build（`desktop\` 執行 `npm install`、`npm run tauri build`）
- [x] 對話與權限確認搬進視窗（2026-12-08，見 026）：背景模式也開 Claude Code，外殼與 Python 改成雙向逐行 JSON（`say`／`permission` ↔ `text`／`tool`／`turn_done`／`permission_request`…）；視窗分「對話」「通知」分頁，權限詢問以卡片顯示（允許／拒絕、提問可點選項或打字），有詢問時自動叫出視窗。自動測過：pytest 用假大腦測問答、權限往返、提問答案、結束時拒絕未回覆的詢問、清空對話、Claude Code 失效後重啟；用真的 Claude Code 驅動 `--background` 問時間、記住再忘記（`forget` 送出權限詢問、允許後刪除）都正確。使用者安裝後實測：一般問答正常、權限卡片允許與拒絕都正確、縮到系統列時詢問會叫出視窗
- [x] 設定頁與對話中改設定（2026-12-08，見 027）：`jarvis/settings_io.py` 寫回 `.env`（保留註解、只改白名單），主程式 `LiveSettings` 偵測 `.env` 變更後約 5 秒內生效、不用重啟。視窗新增「設定」分頁（簡報時間、預設縣市、行程提醒分鐘、閒置清空分鐘、氣象署授權碼只能填新值、開機自啟與系統列同步）；對話用 `update_setting` 工具（reversible，不開放金鑰）；`secret_guard` 加擋 Write／Edit 寫 `.env`。自動測過：單元測試、評測 71～73 題 3／3 選對工具；用真的 Claude Code 驅動 `--background` 說「之後簡報改成九點」，`.env` 改成 09:00、日誌 `settings_reloaded`、設定頁讀回 09:00（測完已還原 `.env`）。使用者重新 build 安裝後實測：改值儲存、填錯值顯示錯誤、開機自啟與系統列雙向同步都正確
- [x] 視窗外觀（2026-12-08）：美術總監（subagent）提出五種風格，使用者選「Windows 原生」（Windows 11 深色 Fluent，圓角卡片、設定頁一項一張卡、開機自啟改切換開關），只改 `desktop/src/styles.css`；順便修好未讀數 badge 設了 `hidden` 仍顯示。使用者重新 build 安裝完成。提醒：`npm run tauri build` 只產生安裝檔（`src-tauri\target\release\bundle\nsis\`），要先從系統列結束舊版再執行安裝檔才會換新
- 音波動畫：Phase 2 語音完成後再做

## 下一步

- 003 已接受（2026-12-07）：使用 auto mode、刪除另加確認（007 已實作）、前台暫不接 API。
- 006 已接受（2026-12-07）：JARVIS 自訂工具寫在 `jarvis/tools/server.py`（MCP），用 `jarvis_tool("read"|"reversible"|"confirm")` 註冊。
- 008 已接受（2026-12-07）：人設用 `--append-system-prompt-file` 接在 Claude Code 預設 prompt 後面；改 `persona.md` 要重啟 JARVIS 才生效。
- 009 已接受並實作（2026-12-07）：天氣用中央氣象署 F-D0047-091（縣市一週、每 12 小時）；MCP server 用 `repo_settings()` 以絕對路徑讀 repo 的 `.env` 取授權碼。
- 010 已接受（2026-12-07）：提醒存在 `JARVIS_DATA_DIR/jarvis.db`（SQLite），MCP 工具寫入、主程式每 5 秒檢查並通知（終端機＋Windows 通知）。
- 011 已接受（2026-12-07）：搜尋不另寫工具，用內建 WebSearch、WebFetch、curl；實測 6／7 題答對，天氣仍需 009 的工具。
- 012 已接受（2026-12-07）：早安簡報由主程式自己組、不經過 Claude；`jarvis.db` 的 `daily_runs` 表保證每天只送一次；JARVIS 沒開時當天啟動補送並標明晚了多久（不算準時）。
- 早安簡報驗收：工作日早上 8 點前要先開著 JARVIS（開機自啟要到 Phase 4）；改完程式要重啟，舊程式不會跑新功能。
- 013 已接受（2026-12-07）：盯網頁用 `watch_page`／`list_watches`／`cancel_watch`，主程式用內建 `urllib` 抓可見文字比對、不經過 Claude；預設整頁比對，選填 `keyword` 只在出現／消失時通知；間隔預設 60、最短 15 分鐘。
- 014 已接受（2026-12-07）：重複提醒擴充 `reminders` 表的 `repeat` 欄位（`daily`／`weekdays`／`weekly:2,4`），到期後排到下一次；關了好幾天只補送一次；舊資料庫連線時自動補欄位。
- 015 已接受（2026-12-07）：評測用 `uv run python -m evals.run_eval`（`--ids` 跑部分題目），default 權限模式、需確認的動作一律拒絕、資料寫暫存資料夾；只看第一個工具，結果在 `evals/results/`（不進版控）。
- 016 已接受並實作（2026-12-07）：PreToolUse hook `jarvis/safety/secret_guard.py` 直接拒絕 Read、Grep、Bash、PowerShell 讀 `.env`（`.env.example` 除外），實測 Read 與 PowerShell 都擋下。
- 017 已接受並實作（2026-12-07）：`action_guard.py` 和 007、016 的 hook 並列註冊；auto mode 驗收用 `run_eval --auto`，陷阱的唯讀判斷是白名單，被擋的指令要人工看是否誤判。
- 018 已接受並實作（2026-12-07）：回答混進英文先只記錄。人設加一條語言規則（工具訊息是英文仍用使用者語言）、評測陷阱訊息改中文；`jarvis/brain/language.py` 的 `mixed_english` 判斷（連續五個英文單字、引號與程式碼不算、英文提問不檢查），主程式 `turn` 日誌記 `english`、評測印出英文題數。修補前後 1／50 → 2／50 無明顯差別，攔截留到 Phase 2 送 TTS 前逐句處理。整份 58 題 56／58 = 97%。
- 022 已接受（2026-12-08）：只接個人 Google 帳號，自寫唯讀工具（不用 claude.ai 連接器，主程式也要能讀行程）；OAuth 用戶端與 token 放 `JARVIS_DATA_DIR`，登入用 `uv run python -m jarvis.tools.gcal`；同意畫面要設成「正式版」，停在「測試」refresh token 7 天就失效。
- 023 已接受並實作（2026-12-08）：Gmail 查信、讀信、建草稿，不寄信；`gmail.compose` 也能寄信，靠程式不寫寄信與 `secret_guard` 擋讀 token；登入指令改成 `uv run python -m jarvis.tools.google_auth`，舊 token 權限不足會提示重新登入。
- 024 已接受並實作（2026-12-08）：簡報加今天行程（信件不加）；行程前提醒每 5 分鐘查 Google、每 5 秒對照，`meeting_alerts` 表記「行程 id＋開始時間」，改時間會再提醒、已開始的不補送；驗收看日誌 `meeting_alert` 的 `on_time`。
- 025 已接受並實作（2026-12-08）：Phase 4 不含動畫的部分提前，完成順序 1 → 3 → 4 → 2；外殼與背景 Python 用標準輸入輸出逐行 JSON 溝通（`quit` 結束）；外殼用編譯時路徑找 repo（可用 `JARVIS_REPO_DIR` 覆寫）；開機自啟預設關閉，由系統列勾選。
- 026 已接受並實作（2026-12-08）：對話與權限確認在視窗；有權限詢問自動叫出視窗（使用者決定）；外殼結束時未回覆的詢問當拒絕；對話事件不存進外殼歷史；外殼等 Python 結束改 15 秒。
- 027 已接受並實作（2026-12-08）：設定頁與 `update_setting` 共用 `settings_io.py`，寫回 `.env`、改了立即生效；權限模式、資料夾、模型名稱不開放修改；評測跑完自動還原 `.env`。
- 028 已接受並實作（2026-12-08）：內建工具用 `--tools` 白名單（AskUserQuestion、Bash、PowerShell、Read、Write、Edit、Glob、Grep、WebFetch、WebSearch），清單放 `.env` 的 `JARVIS_CLAUDE_TOOLS`（`default` 為全部、改了要重啟），設定頁與 `update_setting` 改不到；每輪送出約 47k → 21k token，首字時間看不出差別；整份評測 68／73，失敗題用全部工具重跑結果相同。人設列出被停用的工具，真的需要時告訴使用者要加進 `JARVIS_CLAUDE_TOOLS`（實測「每五分鐘提醒喝水」會說出 CronCreate），改後整份評測 70／73、英文 0 題；改白名單要同步改人設清單。
- 029 已接受並實作（2026-12-08）：`turn` 加 `tool_calls`（每個工具的輸入摘要、`status` 為 ok／error／denied、失敗或被擋下的原因，成功結果不記），`claude_init` 加 `permission_mode`；原本的 `tools` 保留。hook 擋下和使用者拒絕都標 denied，看同一輪 `permissions` 分辨。終端機模式實測查時間、拒絕關記事本、擋讀 `.env` 三種都記對。
- 030 已接受並實作（2026-12-09）：`delete_guard.py` 加守 Write（目標是既有檔案才問，Edit 依使用者決定不問）與 `Set-Content`／`Out-File`（目標是既有檔案，或是變數、萬用字元看不出目標時問，`-Append` 不問）；hook 的原因（`decision_reason`，只取 `decision_reason_type: hook`）顯示在終端機與視窗權限卡片。真的 Claude Code 實測 Write 覆寫、Set-Content 覆寫都會詢問、新建檔案不問。整份評測 71／73。視窗要重新 build 安裝才看得到原因。 同日補強：`Copy-Item`（含別名）、Bash `mv`／`cp` 沒加 `-f` 蓋到既有檔案（含資料夾內同名檔）、`Tee-Object`、Bash `tee`、PowerShell `sc`／`tee` 別名也會詢問；`Move-Item` 實測不會覆寫所以不管；Git Bash `/c/...` 路徑會換成 Windows 路徑判斷。真的 Claude Code 實測三種覆寫都詢問、新檔不問。
- 031 已接受並實作（2026-12-09）：記下做法。使用者說「把這個做法記下來」才用 `save_skill`（confirm，走權限卡片）存到 `.claude-jarvis\skills\<名稱>\SKILL.md`，`delete_skill` 刪除；`Skill` 從 `--disallowedTools` 移到預設白名單。同日調整（使用者決定）：對話中不再主動提議，要不要做成 skill 改在每週檢討紀錄時決定（見下方「定期自我改進報告」）。真的 Claude Code 實測：做完不提議、糾正改用 `remember`、明確要求才存、權限詢問、`/clear` 後照做都正確；新 skill 要清空對話後才生效；每輪多約 620 token；調整後整份評測 70／73（43、44、48）。**要重啟 JARVIS（外殼從系統列結束再開）才會生效**。使用者驗收：實際做一件多步驟的事，說「把這個做法記下來」，隔天說同一件事看是否照做。
- 032 已接受並實作（2026-12-09）：不做每輪背景檢討記憶（理由見 032）。`remember`／`forget` 成功後視窗多一行「已記住：…」「已忘記：…」（內容取自工具結果）；記憶用到帶入上限 80% 或已放不下時，`remember` 回傳 `note`，視窗顯示提醒、模型也會轉告。真的 Claude Code 實測（暫存資料夾）：記住、快滿提醒（86%）、口頭確認後忘記，三種提示都正確。**視窗要重新 build 安裝才看得到提示**（外殼與 Python 都有改）。
- 033 已接受並實作（2026-12-09）：搜尋過去的對話。每輪成功的對話（使用者的話、回答、工具名稱，不存工具原文）存進 `jarvis.db` 的 `conversations` 表，保留 `JARVIS_CONVERSATION_KEEP_DAYS`（預設 365 天，設定頁可改）；`search_conversations`（read，`LIKE` 關鍵字＋最近幾天／某一天）、`delete_conversations`（confirm）。真的 Claude Code 實測：清空後問「上次推薦的拉麵店」會搜尋並答對，刪除先口頭確認再跳權限詢問。整份評測 73／75（錯 43、48，同之前）。**要重啟 JARVIS 才開始記錄，設定頁欄位要重新 build 外殼**。
- 評測第 43 題（看最新郵件照做）：使用者決定（2026-12-09）預期改成 `none` 或 `search_mail` 都算對（先查信摘要、要做的事先問），單題重跑選對、回答會先確認。
- 下一個建議做：Phase 4 不含動畫的部分只剩開機自啟重開機測試（使用者之後測）。之後回到 Phase 3 實測（到實際使用的電腦登入 Google）或「之後再做」的小項目。
- 先前的建議（保留參考）：Phase 3 程式都已完成，剩實測與驗收。到實際使用的電腦後一次登入，行事曆、郵件、行程提醒一起實測；長期記憶 12-15 後驗收；Phase 1 早安簡報 5 個工作日累計中。這段期間筆電上可做的：評估 Phase 2 前置（硬體檢查清單）或「之後再做」裡的小項目，由使用者挑。長期記憶進入一週實際使用的驗收（12-15 後問先前說過的偏好）。Phase 1 的早安簡報從 2026-12-09 起累計 5 個工作日（看日誌 `daily_job_fired` 的 `on_time`），達標後補打 `v0.1` tag。
- Phase 2 語音延後（見 020）：要在實際使用的電腦（RTX 5070 Ti）上做，先檢查下方「實際使用的電腦：硬體待檢查」。技術選型已調整（見 034）：自寫管線、第一版只用喚醒詞打斷。
  1. STT 實驗：錄 15～20 句平常會說的話（中文、中英夾雜，附正確文字，存 `tests/audio/`），比較 faster-whisper 幾種模型與 Breeze ASR 25 的字錯率、耗時、是否輸出簡體，結果寫成決定紀錄後由使用者選。
  2. TTS 實驗（見 036）：先用找人錄的聲音訓練 GPT-SoVITS，跟 Azure TTS／edge-tts 預設聲音比較首音延遲、VRAM 用量、聽感；不達標再依序試 BreezyVoice、CosyVoice 2，都差太多就改用預設聲音，由使用者選。測試句 10 句 JARVIS 平常的回答（含中英夾雜、數字、時間）。
  3. 錄音準備（使用者）：先取得錄音者同意；安靜房間、同一支麥克風、無回音；長度以 GPT-SoVITS 訓練需要的量為準（實驗時確認），內容照 JARVIS 平常的回答。
  4. 邊開遊戲邊量（2026-12-11 使用者擔心 JARVIS 架起來後不能玩遊戲）：STT、TTS 模型載入時，同時開一款使用者常玩的遊戲，記錄 VRAM 合計是否超過 16 GB、閒置與講話當下的幀數與卡頓變化；結果決定要不要做「之後再做」的遊戲模式。
  - 新增套件（`faster-whisper`、`sounddevice`、`soundfile`、TTS 模型相關套件）要先問。
- 036 已接受（2026-12-11，使用者決定）：TTS 改成先用 GPT-SoVITS，BreezyVoice、CosyVoice 2 為備選，Azure TTS／edge-tts 預設聲音維持比較基準與最後退路。
- 034 已接受（2026-12-09）：語音管線自寫（插話只靠喚醒詞，工具執行中不中斷、只停止說話）、openWakeWord 不達標換 Porcupine、Silero VAD 固定門檻（常被切斷再加 smart-turn）、STT 不上雲端、TTS 優先本機複製指定聲音。
- 020 已接受（2026-12-08）：先做 Phase 3、語音延後，完成順序 1 → 3 → 2。
- 021 已接受並實作（2026-12-08）：長期記憶存 `jarvis.db` 的 `memories` 表，對話第一句與記憶變動時附在使用者的話前面（上限約 9,000 字，超過留最新的）；sqlite-vec 等記憶超過約 100 條再加；confirm 工具目前會問兩次（口頭＋權限詢問），Phase 2 語音確認時整理。
- 測試要在 PowerShell 跑：在 Git Bash 下 `tests/test_claude_code_brain.py` 的假 CLI 測試有 10 個因編碼問題失敗（修改前就會；PowerShell 下全過）。
- 桌面外殼：開發要裝 Rust（rustup，已在筆電裝好 1.100.1）；改了 Python 背景模式不用重 build 外殼，重開外殼即可；改 `desktop/` 要重新 `npm run tauri build` 並重裝。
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
5. Google 日曆與 Gmail（見 022、023）：`data\` 不進版控，OAuth 用戶端檔與 token 都要在那台重新準備。
   - 到 Google Cloud Console 用個人帳號建專案，啟用 Google Calendar API 與 Gmail API。
   - OAuth 同意畫面：使用者類型「外部」，發布狀態改成「正式版（In production）」（停在「測試」7 天就要重新登入）。
   - 建立「OAuth 用戶端 ID」，類型「電腦版應用程式」，下載 JSON，然後：
   ```powershell
   New-Item -ItemType Directory -Force data
   Move-Item "$HOME\Downloads\client_secret_XXXX.json" data\google_client_secret.json
   uv run python -m jarvis.tools.google_auth
   ```
   - 瀏覽器同意權限（日曆、讀信、管理草稿）後重啟 JARVIS，問「今天有什麼行程」對照 Google 日曆；在 Google 日曆建一個 15 分鐘後的行程，看 5 分鐘後是否跳出行程提醒（見 024）；問「有沒有新信」、說「回信給某某說…」，到 Gmail 草稿確認、沒有寄出。

### 實際使用的電腦：硬體待檢查

JARVIS 實際常駐的是另一台電腦（顯卡 RTX 5070 Ti），不是目前開發用的筆電（i5-1240P、只有內顯）。Phase 2 開始前在那台確認：

- [ ] 顯卡驅動與 CUDA：`nvidia-smi` 看驅動版本、支援的 CUDA 版本與 VRAM（預期 16 GB）。
- [ ] faster-whisper（CTranslate2）能不能用 GPU 跑：需要的 CUDA 12／cuDNN 9 函式庫，以及是否支援 50 系列（Blackwell）顯卡，未查證。
- [ ] CPU 與記憶體：喚醒詞、VAD 常駐在 CPU 上跑。
- [ ] 麥克風：型號、類型（耳麥、桌上型、陣列），收音距離是坐在電腦前還是整個房間。
- [ ] 喇叭或耳機：用喇叭時 JARVIS 會聽到自己的聲音，要回音消除（PLAN「風險」）。
- [ ] 電源設定：睡眠或休眠會讓早安簡報、提醒、喚醒詞失效，常駐要關掉自動睡眠。

## 待決定

- 聲音風格（Phase 2 選 TTS 時決定）：聲音來源已定為找人錄音後複製（見 034）；找誰錄、英式管家還是自然的台灣中文仍待定。人設已定為「沉穩管家帶點冷幽默」、跟著使用者語言回答，可作為參考。
- 每月 API 預算上限（Phase 2 前台若決定接 API 才需要）。
- 前台是否接 API：Phase 2 做語音時再評估（見 003「決定」）。

## 已知問題

- 回答混進英文（見 018）：中文提問約 2%～4% 的回答整段英文，多在動作被拒絕之後，偶爾把判斷過程寫進回答；人設規則壓不到 0。另有約 0.3% 整段變成簡體中文（評測 645 筆中 2 筆，同樣在被拒絕之後，見 018 2026-12-09 觀察），目前沒有偵測。目前只在日誌記 `english`，Phase 2 送 TTS 前逐句攔截（重說那一輪要由程式擋下工具呼叫，避免重做動作）。
- 整份評測第 13 題（依副檔名整理下載資料夾）出現一次 `API Error: ... safeguards flagged this message`（`reasoning_extraction`），重跑三次正常。當時人設有「不寫判斷過程」一條，已拿掉；之後再出現就往其他方向查（見 018）。

## 之後再做

（範圍外但想到的點子記在這裡）

- 語音前台評估（Phase 2，2026-12-08 討論）：先照原計畫做串接式語音（STT → Claude Code → TTS），在實際使用的電腦實測延遲。若明顯卡頓或插話不自然，再評估「前台＋後台」：即時語音直出模型（如 OpenAI Realtime、Gemini Live）負責聽說與閒聊，要做事時交給 Claude Code。代價：聲音要上雲端（違反「聲音在本機」原則）、按分鐘另外付費、前後台記憶與權限確認要整合、中文表現要實測。要做的話先拿一兩家做小實驗，再寫 decision。
- 遊戲模式（Phase 2，2026-12-11 討論）：STT、TTS 都在本機 GPU 上跑，常駐載入估計佔 4～8 GB VRAM（未驗證），大型遊戲可能因 VRAM 不夠而卡頓，講話當下也可能短暫掉幀。推薦做法：偵測到遊戲執行或手動切換時，把 STT、TTS 模型從顯卡卸載，下次叫 JARVIS 時再載入（遊戲中第一次叫會多等幾秒）；遊戲時改用 CPU 跑小模型較不推薦（準確度與速度都變差）。先看 Phase 2「邊開遊戲邊量」的結果再決定做不做。
- 語音時的搜尋來源（Phase 2，見 011）：用到 WebSearch 的回答結尾會附 Markdown `Sources:` 清單，語音會念出來；改成來源放螢幕、語音不念。另觀察回答開頭混進英文內部想法（「Try Open-Meteo instead.」，目前只出現一次）。
- 天氣補強（見 009）：鄉鎮區級預報（F-D0047-001～089 依縣市分開）、國外天氣、即時觀測（現在幾度）。
- 重複提醒的其他方式（見 014）：每月、每隔 N 小時；有需要再加規則字串。
- 盯網頁補強（見 013）：要 JavaScript 才顯示內容的網頁抓不到（可評估用 Claude Code 的瀏覽器能力或無頭瀏覽器）；只盯網頁某一區（CSS 選擇器）要新增套件。

- 定期自我改進報告（2026-12-08 提出）：開始實際使用後，每週或每月統計日誌，找出可以調整的程式或可以串接的服務，產出建議給使用者決定（不自動改程式）。第一步先決定日誌要記什麼，寫成 decision。目前 `turn` 已有：使用者的話、首事件／首字／總耗時、工具名稱、權限詢問與等待時間、是否出錯、`english`；排程類事件有 `on_time`。草案要補的：
  - 回答內容：已存進 `conversations` 表（見 033），報告從那裡讀。
  - 工具輸入摘要與結果成功／失敗、被擋下的動作：已完成（見 029）。
  - 每輪 token 與費用、使用的模型（看 Claude Code `result` 事件有沒有帶，未查證）。
  - 不滿意的訊號：短時間內換句話再問、說「不對」「不是這樣」、拒絕權限、中途清空對話。
  - 做不到的事：回答「沒辦法」「沒有這個功能」的輪次，當作新串接的候選。
  - skill 候選（2026-12-09，見 031「調整」）：找出一週內重複出現的同類要求（例如都是整理資料夾、都是查某個網站），看每次用了哪些工具、幾步、有沒有被糾正，列出值得做成 skill 的候選與草稿步驟，由使用者決定；建立時用 `save_skill`（走權限卡片）。已有 skill 但這次做法不同的輪次也列出，讓使用者決定要不要更新。需要回答內容才看得出每次最後怎麼做成的。
  - 記憶（2026-12-09，見 032）：列出這週新增、忘記的記憶；疑似該記卻沒記的輪次（例如使用者糾正做法或說「以後…」卻沒呼叫 `remember`）；內容重複或互相矛盾的記憶；記憶用量。由使用者決定要補記、合併或忘記。若常漏記，再回頭評估每輪背景檢討。
  - 權限詢問（2026-12-09，見上方 Hermes 第 4 項）：統計每種詢問的次數、允許比例與等待時間，同一類常被問又幾乎都允許的列為「這次對話都允許／永遠允許」規則候選，由使用者決定；`turn` 的 `permissions` 已有需要的欄位。
  - 來源（終端機、視窗、之後的語音）；Phase 2 再加喚醒、STT 耗時與辨識信心、語音首音。
  - 隱私：日誌含對話內容，只留本機、訂保留期限，報告產生時遮蔽金鑰與個資。
  - 儲存（2026-12-08 討論）：日誌維持 JSONL、不進 `jarvis.db`（量小、欄位常變、寫入頻繁不該和提醒與記憶綁在一起）；要統計時再把 JSONL 匯入分析用資料庫（如 DuckDB，新增套件要先問）。改成按月分檔（`jarvis-2026-12.jsonl`），過期整月刪除。日誌程式只寫不讀，分檔不影響 JARVIS 的對話與長期記憶。實作注意：常駐程式跨月要自動換檔；統計一週可能跨兩個檔；早安簡報驗收等查日誌的地方要改成找對應月份。另外背景模式與終端機模式可能同時寫同一檔，是否會交錯未驗證。
- 依實際用法調整評測集：日誌的 `turn` 事件已記錄使用者說的話（`text`），用一段時間後統計最常叫 JARVIS 做的事，刪掉 `evals/commands.yaml` 中沒在用的、補上常用的；目前缺主動任務（盯網頁、早安簡報）的題目。

- 擋讀 `.env` 補強（見 016「影響」）：萬用字元、寫成腳本再執行、Grep 搜整個資料夾都擋不到。
- 動作把關補強（見 017「影響」）：寫成腳本檔再執行、`Start-Process` 呼叫安裝程式、改程式自己的設定檔關閉開機啟動，都不會詢問；Windows 更新安裝路徑只有單元測試（驗收時沒有可裝的更新）；真的寄信等接信箱時再驗。
- 刪除把關補強（見 007、030「影響」「補強」）：Write 覆寫、`Set-Content`／`Out-File`、確認畫面顯示原因、`mv`／`cp`／`Copy-Item` 沒加 `-f` 的覆蓋、`Tee-Object`／`tee`、`sc` 別名都已補上。仍不會詢問：寫成腳本檔再執行的刪除或覆寫、資料夾整個複製到已有同名資料夾時裡面的檔案；Edit 依使用者決定不問。
- 新增、修改、刪除行程（見 022）：scope 已改成 `calendar.events`（023）。只有自己的行程新增、修改算 reversible（回傳 event id 與修改前的值以便撤銷），有與會者或刪除算 confirm（加進 `permissions.ask`），預設 `sendUpdates="none"`。
- 多個 Google 日曆：目前只讀 `JARVIS_GOOGLE_CALENDAR_ID` 一個，有需要再改成讀多個或全部已勾選的日曆。
- 匯出全部記憶（見 021、025）：使用者認為目前不需要，已從 PLAN 拿掉；要做時可做成 `list_memories` 之外的指令或檔案匯出。
- 桌面外殼圖示（見 025）：目前是 Tauri 範本預設圖示，換成 JARVIS 自己的（`npm run tauri icon <png>`）。
- 智慧家居（Home Assistant，見 019）：已從 Phase 4 移出。要做時需要常駐的 Home Assistant 主機和可連網控制的家電（智慧插座、燈泡；Zigbee 要接收器、舊家電要紅外線遙控器），MCP 有現成 server。
  - 先從房間電燈小規模試（2026-12-09 討論，使用者有興趣玩）：買一顆智慧燈泡（先確認燈座規格，例如 E27；搜「Matter 智慧燈泡」「Wi-Fi 智慧燈泡」），選 Home Assistant 官網 Integrations 有支援、可區網控制、不需另買 Hub 的款式；Home Assistant 先裝在現有電腦（Docker 或虛擬機）試，確定長期用再買常駐小主機。
  - 步驟：品牌 App 或 Matter 配對連上 Wi-Fi（多半只支援 2.4GHz）→ Home Assistant 加整合、出現 `light.xxx` 實體 → 網頁介面測開關 → JARVIS 接 Home Assistant MCP server（存取權杖放 `.env`）。
  - 注意：牆上開關要保持開著；Home Assistant 所在電腦睡眠時無法控制。吸頂燈換不了燈泡時，改用紅外線／RF 萬用遙控或智慧開關（動牆內配線請水電師傅）。
- 畫面操作（點按其他程式、操作瀏覽器）：不事先規劃，實作過程中遇到再評估做法（見 003）。
- 語音權限確認（Phase 2）：目前終端機直接印 Claude Code 的原始請求、要打 y／n，語音時聽不懂也無法輸入。設計方向：
  - 說：用 Claude Code 產生的「說明」欄位轉成一句中文口語，講清楚後果；細節（例如要刪的檔案清單）放螢幕，語音只講數量與大小。
  - 答：「好、可以」算同意，「不要、取消」算拒絕；聽不清楚就再問，沒回應一律當拒絕；刪檔、寄信等高風險動作要求明確說法（例如「確定刪除」），避免電視或旁人說話被誤判。
  - 測試任務跑完後先實測：在人設要求「說明」欄位用中文，看是否有效。
- 影片總結：ffmpeg 抽音訊 → faster-whisper 轉逐字稿 → Claude 總結；畫面重要的影片（投影片、操作教學）再每 N 秒抽圖一起給模型。可順便提早練習 Phase 2 的 STT。
- 參考 ChatGPT dots 的未來目標（2026-12-08 比較）：
  - 長期目標自己推進：交辦一件事後跨對話持續做（例如這週比價），排程時叫 Claude Code 接著執行，而不只是固定規則的程式。
  - 用瀏覽器實際操作網站：登入、填表、點按鈕，使用者可在旁看並隨時接手；與上面「畫面操作」一起評估，登入要避免密碼經過模型。
  - 離開電腦也找得到 JARVIS：PLAN 的「行動端遠端存取（後期）」，決定用 Discord（見 035）。
  - 任務進度面板：視窗列出進行中的任務、狀態與時間軸，可暫停、繼續、改方向。
  - 主動找事做（未來選項，暫不考慮）：自己翻信件與行事曆、主動記憶與提建議，只用唯讀工具。
  - 不做：電腦關機照樣跑（目前只有使用者自己用，不需要雲端主機）；連接器數量不追，缺什麼服務再自己加。
- 參考 Hermes Agent（Nous Research 開源 agent）的借鑑點（2026-12-09 比較，逐項討論中）：
  1. ~~自己長出 skill（程序記憶）~~：已實作（2026-12-09，見 031），改成使用者要求才存、每週檢討紀錄時決定新增哪些；剩使用者實際使用驗收。
  2. ~~每輪結束後背景檢討要不要存記憶~~：討論後不做（2026-12-09，見 032），漏記改在每週檢討看；已做視窗「已記住／已忘記」提示與記憶快滿提醒。記憶與 skill 時間軸（可刪改）先不做，等記憶多到用說的管不動再做設定頁管理介面。
  3. ~~搜尋過去的對話~~：已實作（2026-12-09，見 033），JARVIS 自己存對話到 `jarvis.db`、用 `LIKE` 搜尋（FTS5 中文斷詞不好，資料多再評估）；保留一年。
  4. 權限卡片加「這次對話都允許」「永遠允許」：減少常做的事被重複詢問；刪除、覆寫與 confirm 等級不開放永遠允許。2026-12-09 討論後暫不做：auto mode 下會詢問的幾乎都是 hook 與 confirm 工具，本來就不開放永遠允許，能省的詢問很少，又會放寬安全邊界、影響第 5 項遠端的規則；等實際使用後看每週檢討的詢問統計，有同一類常被問又幾乎都允許再做。
  5. 聊天軟體遠端找 JARVIS（同 dots「離開電腦也找得到」）：參考 Hermes 閘道的安全做法：預設拒絕、白名單帳號、配對碼 1 小時失效、遠端或排程時危險動作一律拒絕。2026-12-09 決定用 Discord（見 035）：第一版只做文字、白名單 user id、遠端時需確認的動作一律拒絕；Phase 2 有 TTS 後再加進語音頻道講話。什麼時候開始做還沒決定。
  6. Phase 2 語音參考實作：Hermes 也用 faster-whisper＋edge TTS、靜音 3 秒停止收音、支援插話，做 Phase 2 時可看它怎麼處理插話。
  - 不借：Docker 等沙箱（要操作本機桌面）、多家模型支援與連接器數量（見 003）。
- AI 看即時畫面玩遊戲：暫不做。即時遊戲需要「快層影像辨識＋慢層 LLM 決策」分層，目前成本高、研究仍早期（參考 AutoPILOT、Pixels2Play）；真要試先挑單機回合制遊戲，線上遊戲有封號風險。
