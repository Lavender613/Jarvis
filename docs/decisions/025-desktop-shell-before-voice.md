# 025 桌面外殼提前到語音之前：Tauri 管理背景 Python

- **狀態**：已接受
- **日期**：2026-12-08

## 背景

Phase 1、3 的程式都已完成，剩下的驗收要等工作日累計、一週記憶，或要到實際使用的電腦登入 Google；Phase 2 語音也要在那台做（見 020）。早安簡報要準時、行程提醒要送得出去，前提是 JARVIS 一直開著，現在靠使用者每天手動在終端機啟動。Phase 4 的驗收標準「開機自啟、常駐系統列」跟語音無關，筆電上就能做也能測。

## 決定

Phase 4 中跟語音無關的部分提前到 Phase 2 之前，完成順序變成 1 → 3 → 4（不含音波動畫）→ 2。Phase 4 拆成幾步，各開一次對話：

1. 外殼：系統列、開機自啟、管理背景 Python、視窗顯示狀態與最近通知（本次）。
2. 對話與權限確認搬進視窗。
3. 設定頁。
4. 音波動畫：Phase 2 語音完成後再做。

架構：

- `desktop/` 是 Tauri 2 專案（前端 vanilla TypeScript，不用框架）。外殼啟動時以 `uv run python -m jarvis --background` 開 Python，工作資料夾是 repo（預設是編譯時 `desktop/` 的上一層，可用環境變數 `JARVIS_REPO_DIR` 覆寫），不跳主控台視窗。
- 兩邊用標準輸入輸出溝通，不開網路埠：Python 每行輸出一筆 JSON（`ready`、`notice`、`warning`、`error`、`stopped`，一律 ASCII 跳脫，避免管線編碼不同）；外殼要結束時寫入 `quit` 並關閉標準輸入，等 10 秒，沒結束才強制結束。
- 背景模式只跑排程（提醒、早安簡報、盯網頁、行程提醒），不開 Claude Code；Windows 通知照舊由 Python 發，視窗另外列出最近 30 筆。
- 排程只跑一份：`data/scheduler.lock` 用 Windows 檔案鎖（程式結束或當掉時系統自動釋放）。背景模式拿不到鎖就回報錯誤並結束；終端機對話模式拿不到鎖就只對話、不跑排程，避免同一個提醒送兩次。
- 關閉視窗只縮到系統列，從系統列選「結束」才連同 Python 一起結束。開機自啟用官方 `tauri-plugin-autostart`（寫入 `HKCU\...\Run`，帶 `--hidden` 只放系統列），預設關閉，由系統列選單勾選。`tauri-plugin-single-instance` 讓第二次開啟只叫出原本的視窗。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| 外殼提前、標準輸入輸出（採用） | 不用新增 Python 套件、不開網路埠；Python 生命週期跟著外殼 | 只有外殼能跟背景 Python 溝通，終端機另開的對話看不到視窗通知 |
| 外殼提前、Python 開本機 WebSocket | 外殼和終端機都能連同一個 Python | 要新增套件、要處理連接埠與本機其他程式連入 |
| 只用工作排程器開機啟動終端機版 | 不用 Rust、最快 | 開機跳出終端機視窗、沒有系統列；Phase 4 仍要重做 |
| 照順序等 Phase 2 之後再做 | 不改計畫 | 等待期間早安簡報、行程提醒還是靠手動開 |

## 影響

- `PLAN.md`「開發階段與驗收標準」註明完成順序；開發環境要多裝 Rust（rustup，stable MSVC）與 Visual Studio Build Tools（已有）。
- 外殼用 `env!("CARGO_MANIFEST_DIR")` 找 repo，安裝檔要在使用的那台電腦上自己 build；repo 搬家要重新 build 或設 `JARVIS_REPO_DIR`。
- 背景 Python 靠 PATH 找 `uv`；開機自啟時沿用使用者的 PATH。
- 終端機對話模式不變（`uv run python -m jarvis`）；外殼在跑時另開終端機只能對話，第 2 步把對話搬進視窗後就不需要。
- 強制結束時只結束 `uv` 本身，Python 可能殘留；正常流程靠 `quit` 讓它自己結束，不會走到這一步。
- 圖示目前用 Tauri 範本預設圖示，之後設定頁或有空時換成 JARVIS 自己的。
- 「匯出全部記憶」使用者認為目前不需要，從 PLAN「安全與隱私」移到 PROGRESS「之後再做」。
