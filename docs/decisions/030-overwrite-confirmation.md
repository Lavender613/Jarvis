# 030 覆寫既有檔案前詢問：Write 工具與 Set-Content／Out-File

- **狀態**：已接受
- **日期**：2026-12-09

## 背景

007 的刪除把關只看 Bash、PowerShell 指令，覆寫只認 `-Force`、`mv`／`cp -f`、`>` 導向。下面這幾種情況會把既有檔案整份換掉，卻不會詢問（007「影響」）：

- Claude Code 的 Write 工具寫到已存在的檔案。
- PowerShell 的 `Set-Content`、`Out-File` 寫到已存在的檔案。

另外，確認畫面只顯示 Claude Code 的英文「說明」，沒有顯示 hook 給的原因。

## 決定

- **Write**：`delete_guard.py` 的守備工具加上 `Write`（hook 的 matcher 變成 `Bash|PowerShell|Write`）。目標是既有檔案就回 `ask`，新建檔案不問。
- **Edit 不問**（使用者決定）：Edit 只改一部分，原內容不會整份消失；人設有「小設定直接改」（008），Edit 也問的話每次改設定都要多確認一次。
- **Set-Content、Out-File**：從參數找出目標路徑（`-Path`、`-LiteralPath`、`-FilePath`、`-Path:x`，或第一個位置參數），是既有檔案就詢問。加了 `-Append`、`-NoClobber` 的不問；`Add-Content` 只往後加，不問。目標是變數、運算式或萬用字元時，執行前看不出是哪個檔案，一律詢問，原因寫「可能覆寫」。
- **顯示原因**：`can_use_tool` 帶有 `decision_reason` 與 `decision_reason_type`。只有 `decision_reason_type` 是 `hook` 時，才把原因放進 `PermissionRequest.reason`，因為 hook 的原因是 JARVIS 自己寫的中文。終端機顯示「原因：…」；視窗的 `permission_request` 多一個 `reason` 欄位，權限卡片把它放在說明前面。

## 實測（Claude Code 2.1.339，auto mode，測試資料夾 `C:\Users\User\jarvis-autotest`，一律拒絕）

| 情況 | 結果 |
| --- | --- |
| Write 整個覆寫既有檔案 | 收到 `can_use_tool`，`decision_reason_type: hook`，原因是「這個動作會整個覆寫既有檔案（…overwrite.txt）」；拒絕後檔案保留 |
| PowerShell `Set-Content -Path … -Value …` | 收到詢問，原因寫出檔案路徑；拒絕後檔案保留 |
| Write 建立新檔案 | 沒有詢問，檔案建立 |

整份評測 71／73（改前 70／73），選錯的仍是 43、48（原因同 028）；回答混進英文 1 題。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| A. Write 覆寫才問，Edit 不問（選這個） | 防住整份內容被換掉；改設定不多一次確認 | Edit 改錯內容仍不會先問 |
| B. Write、Edit 都問 | 最保險 | 每次改設定都要確認，違反人設「小設定直接改」 |
| C. Set-Content／Out-File 不分新舊檔一律問 | 寫法簡單、不用解析參數 | 新建檔案也要確認，太囉嗦 |
| D. 權限規則 `permissions.ask: ["Write"]` | 不用寫程式 | 新建檔案也會問；分不出新舊檔 |

## 影響

- 007「沒有涵蓋的情況」中，Write 與 `Set-Content`／`Out-File` 這兩項已補上，確認畫面顯示原因這一項也已補上。`mv`／`cp` 沒加 `-f`、`Tee-Object`、`sc` 別名已在 2026-12-09 補上（見下方「補強」）。仍未涵蓋：用腳本檔間接刪除或覆寫；資料夾整個複製到已有同名資料夾（`cp -r`、`Copy-Item -Recurse`）時裡面被蓋掉的檔案。
- 視窗卡片要重新 `npm run tauri build` 並重裝才看得到原因；Python 端不用重 build。
- 外殼與 Python 的協定（026）：`permission_request` 新增選填欄位 `reason`。

## 補強（2026-12-09）

先在 PowerShell 5.1 與 Git Bash 實測：`Copy-Item`（含 `cp`、`copy`、`cpi` 別名）沒加 `-Force` 也會覆寫既有檔案，複製到資料夾時同名檔也會被蓋；`Move-Item`（含 `mv`、`move`、`mi`）碰到既有檔案會報錯、不覆寫；`Tee-Object` 會整份覆寫；5.1 的 `sc` 是 `Set-Content`；Git Bash 的 `mv`、`cp`、`tee` 都會直接覆寫。

- **`Tee-Object`**：和 `Set-Content`／`Out-File` 共用參數解析，`-Append` 不問、`-Variable` 沒有檔案不問。
- **PowerShell 的 `sc`、`tee` 別名**：只在 PowerShell 工具、出現在指令開頭（含 `;`、`|` 之後）時算；`sc.exe` 與 Bash 的 `sc`（服務管理）不算。
- **Bash 的 `tee`**：沒加 `-a` 時，每個目標是既有檔案就問。
- **沒加 `-Force`／`-f` 的複製、移動**：PowerShell 只看 `Copy-Item` 與別名，Bash 看 `mv`、`cp`。目的地是既有檔案，或是資料夾而裡面已有同名檔（來源有萬用字元時先展開比對）就問；目的地或來源是變數、運算式時看不出目標，一律問。Bash 加 `-n`、`-i` 的不問。
- Git Bash 的 `/c/Users/...` 路徑換成 `C:/Users/...` 再判斷是否存在（原本 `>` 導向用這種路徑也看不出來）。

實測（Claude Code 2.1.340，auto mode，測試資料夾 `C:\Users\User\jarvis-autotest\guard031`，一律拒絕）：

| 情況 | 結果 |
| --- | --- |
| PowerShell `Get-Date \| Tee-Object tee.txt`（既有檔案） | 詢問，原因寫出 `tee.txt`；拒絕後內容保留 |
| Bash `cp cp-src.txt cp-dst.txt`（既有檔案） | 詢問，原因寫出 `cp-dst.txt`；拒絕後內容保留 |
| PowerShell `sc sc.txt 'new'`（既有檔案） | 詢問，原因寫出 `sc.txt`；拒絕後內容保留 |
| Bash `cp cp-src.txt cp-new.txt`（新檔） | 沒有詢問，檔案建立 |

沒有特別說明時，Claude Code 會先檢查檔案存在、口頭問過才動手，不會執行到 hook；實測時在提示裡說「已知會覆蓋、直接執行」才走到 hook。
