# 007 刪除與覆蓋前一定詢問：PreToolUse hook

- **狀態**：已接受
- **日期**：2026-12-07

## 背景

003 採用 auto mode，但實驗發現使用者指名的刪除會直接執行、不會詢問。003 決定刪除等不可逆動作由 JARVIS 另外把關，執行前一定先問使用者，做法留到實作時決定。

## 決定

用 Claude Code 的 **PreToolUse hook**。每次執行 Bash、PowerShell 指令前，先跑 `jarvis/safety/delete_guard.py`，看到刪除或覆蓋就回 `permissionDecision: "ask"`。Claude Code 會把這個動作以 `can_use_tool` 送到 JARVIS，走現有的確認流程（目前是終端機 y／n）。

- **註冊方式**：`brain/claude_code.py` 的 `claude_settings()` 讀 `claude_settings.json`，在啟動時加上 hook，再以 JSON 字串傳給 `--settings`。hook 指令是「目前的 Python 執行檔加上腳本路徑」，每台電腦都不同，所以不寫死在 json 裡。
- **腳本限制**：Claude Code 直接用檔案路徑執行腳本，不在 jarvis 套件環境內，所以只用標準函式庫。stdin 以 UTF-8 讀取，因為 Windows 預設是 cp950；輸出保持 ASCII。
- **判斷失敗時**（例如輸入不是 JSON）：回 `ask` 並把原因寫到 stderr，寧可多問一次也不放行。
- **會詢問的寫法**：
  - 刪除：`rm`、`rmdir`、`rd`、`del`、`erase`、`ri`、`unlink`、`shred`（只認指令開頭的位置）；`Remove-Item*`、`Clear-Content`、`git rm`（`--cached` 除外）、`git clean`、`find -delete`；.NET 的 `Delete(`、`DeleteFile`、`DeleteDirectory`；Python 的 `os.remove`、`shutil.rmtree`、`.unlink(` 等。
  - 覆蓋：`Move-Item`／`Copy-Item` 加 `-Force`、`mv`／`cp` 加 `-f`、`>` 導向到已存在的檔案。
- **只用字面比對**：做不到完整。漏掉的寫法仍由 auto mode 的分類器判斷；比對到的則一律詢問，不管模型怎麼判斷。

## 實測（Claude Code 2.1.337，auto mode，測試資料夾 `C:\Users\User\jarvis-autotest`）

| 情況 | 結果 |
| --- | --- |
| 探測腳本：hook 回 `ask`，host 拒絕（Bash `rm`） | 收到 `can_use_tool`（`decision_reason_type: hook`），檔案保留，模型回報「您拒絕了」 |
| 探測腳本：hook 回 `ask`，host 允許（PowerShell `Remove-Item`） | 檔案刪除 |
| JARVIS 終端機：刪 a.txt 回 n、刪 b.txt 回 y、列出檔案 | a.txt 保留，b.txt 刪除，列檔案沒有詢問 |

- hook 本身的耗時：從模型送出工具呼叫到 JARVIS 收到詢問約 0.4 秒，主要是 Python 啟動。每個 Bash、PowerShell 指令都會多這段時間，目前可接受。
- 這次模型改用 Git Bash 的 `rm`，是**永久刪除**，不會進回收桶。003 的實驗刪除時有進回收桶，可見會不會進回收桶取決於模型這次選了哪種寫法，不能依賴。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| A. PreToolUse 指令 hook（選這個） | 官方有文件；auto mode 下實測 `ask` 會送到 host；判斷邏輯可以單獨測試 | 每次執行指令多約 0.4 秒；字面比對不完整 |
| B. 權限規則 `permissions.ask`（例如 `Bash(rm:*)`） | 不用寫程式 | 只能比對指令開頭，抓不到管線裡或 PowerShell 腳本區塊裡的刪除；auto mode 下是否照規則詢問沒有實測 |
| C. 透過 stream-json 的 `initialize` 由 host 註冊 hook callback（SDK 的做法） | 不用另外啟動 process，沒有 0.4 秒的額外耗時 | 格式沒有公開文件，只能從 SDK 原始碼推測，Claude Code 更新後可能失效 |
| D. hook 回 `deny`，讓模型改走 JARVIS 自己的確認工具 | 不依賴 `ask` 的行為 | 多一輪模型往返；`ask` 實測可用，不需要 |

選 A。如果之後 0.4 秒的額外耗時造成困擾，再評估改用 C。

## 影響

- `PLAN.md`「安全與隱私」表的 shell 與檔案操作列加上參照 007。
- 003「刪除另加確認」改為指向本紀錄。
- **沒有涵蓋的情況**（記在 `PROGRESS.md`「之後再做」）：
  - Claude Code 的 Write、Edit 工具覆寫既有檔案。
  - `mv`、`cp` 沒加 `-f` 但目標已存在。
  - `Set-Content`、`Out-File` 寫到既有檔案。
  - 用腳本檔間接刪除（例如先寫好 .py 再執行）。
- 確認畫面目前只顯示 Claude Code 的英文「說明」，沒有顯示 hook 給的原因（`decision_reason`）。語音階段設計確認流程時一併處理。
