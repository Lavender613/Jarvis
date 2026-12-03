# 進度

> 每次工作結束時更新（`/wrap-up`）。保持精簡：只留目前狀態，歷史交給 git log。

## 目前狀態

- **Phase**：0 準備
- **最後更新**：2026-12-02

## 本階段待辦（Phase 0）

- [x] 決定平台並寫入 `CLAUDE.md`：開發與執行都在同一台 Windows 11（PowerShell），只用本機 git
- [ ] 申請 Claude API 金鑰，在 Console 設每月花費上限（暫緩：等小實驗決定前台是否接 API，見 003）
- [x] 建立 `uv` 專案、`ruff`、`pyright`、`pytest` 設定與目錄骨架，確認 `/wrap-up` 的本機檢查能跑
- [x] 撰寫 JARVIS 人設 prompt 初稿（`prompts/persona.md`）
- [ ] 小實驗：從 Python 常駐一個 Claude Code（包在 `brain/base.py` 介面後），在終端機打字叫它做事；用 3–5 件實際任務記錄回應秒數、完成時間、是否先詢問、全域設定能否隔離；另外測權限確認能否轉到使用者面前，以及 auto mode 遇到有風險的任務（例如刪檔）怎麼處理（見 003）
- [ ] 加入第一個工具（查時間），確認模型會自己呼叫
- [ ] 列出 50 條常用指令，存成 `evals/commands.yaml`

## 下一步

- 使用者：想好 3–5 件實際想叫 JARVIS 做的電腦操作，當作小實驗的測試題其中至少一件帶風險（例如刪檔），用來測權限確認。
- 程式：小實驗的骨架已完成：`brain/base.py` 介面、`brain/claude_code.py` 常駐實作、`python -m jarvis` 終端機打字對話，以及權限確認與 AskUserQuestion 轉到終端機詢問（只用假的 claude 程式測過）。每輪的耗時、用到的工具、權限確認結果寫進 `logs/jarvis.jsonl`，實驗數字從這裡整理。實測要等使用者決定用哪個 Claude 帳號（不用這台電腦的公司帳號）。之後用測試題實測、記錄數字，並確認權限轉達的格式（見上方待辦與 `decisions/003-claude-code-computer-operation.md`）。依結果決定 003 是否接受、前台是否接 API，再改寫 PLAN.md 標「調整中」的段落與 `persona.md` 的 shell 規則。

## 待決定

- 聲音風格（Phase 2 選 TTS 時決定）：英式管家男聲，還是自然的台灣中文？人設已定為「沉穩管家帶點冷幽默」、跟著使用者語言回答，可作為參考。
- 是否接公司帳號（信箱、行事曆），或只接個人帳號？
- 每月 API 預算上限（前台若決定接 API 才需要）。
- 前台簡單對話：另外接 Claude API，還是全部交給 Claude Code？（常駐 Claude Code 實作並實測後決定，見 003）

## 已知問題

（無）

## 之後再做

（範圍外但想到的點子記在這裡）

- 畫面操作（點按其他程式、操作瀏覽器）：不事先規劃，實作過程中遇到再評估做法（見 003）。
