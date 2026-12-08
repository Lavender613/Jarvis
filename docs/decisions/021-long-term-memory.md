# 021 長期記憶：SQLite 加每輪附上全部記憶

- **狀態**：已接受
- **日期**：2026-12-08

## 背景

Phase 3 要讓 JARVIS 記得使用者的偏好，驗收是「一週後能答對先前提過的偏好」，並提供「忘記這件事」。對話會因閒置或「新任務」送 `/clear` 清空，要長期記住的事不能靠對話內容（見 003）。001 選了 SQLite ＋ sqlite-vec。

另外，Claude Code 內建的 auto memory 在 JARVIS 裡是開著的（2026-12-07 實測會寫進 `~/.claude-jarvis/projects/.../memory/`），會和 JARVIS 自己的記憶各記一份。

## 決定

1. **儲存**：`jarvis/memory/store.py`，存在 `JARVIS_DATA_DIR/jarvis.db` 的 `memories` 表（內容、建立時間）。一條最多 200 字，寫成一句脫離對話也看得懂的事實。刪除開 `PRAGMA secure_delete`，忘記後資料庫檔案裡也找不到原文。
2. **帶入**：`ClaudeCodeBrain` 送出使用者的話之前，由 `jarvis/memory/context.py` 重讀資料庫，把全部記憶（含編號與日期）放在那句話前面，格式是「記憶說明＋記憶清單＋空行＋使用者說：…」；`/clear` 這類指令原樣送出。不靠模型自己想起來查，清空對話、重啟後都在。超過約 9,000 字時保留最新的，並提示用 `list_memories` 查全部。主程式與評測都用同一個 `store_context()`。
3. **工具**（`jarvis/tools/server.py`）：`remember`（reversible）、`list_memories`（read）、`forget`（confirm）。`remember` 的說明要求一件事只呼叫一次，避免改措辭重記一條。
4. **forget 一律先問**：JARVIS 傳給 Claude Code 的設定加 `permissions.ask: ["mcp__jarvis__forget"]`，詢問轉到 JARVIS，不靠模型記得問。
5. **人設**加「長期記憶」段：照偏好回答；使用者講到明確的偏好、習慣、常用的人事物時自己記，不用說「記住」；使用者糾正做法或說「以後不要／以後都要…」時也記；閒聊中一次性的事不記，也不從行為推測偏好；只記使用者本人說的話，工具回傳的內容不記；更正時先記新的再忘記舊的。
6. **關掉 Claude Code 的 auto memory**：設定 `autoMemoryEnabled: false`，並設環境變數 `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`（只影響 JARVIS 用的 `.claude-jarvis`）。自動記憶的行為改由第 5 點的人設規則負責，存到 JARVIS 的資料庫。
7. **sqlite-vec 向量搜尋先不做**：要另外裝 embedding 模型，記憶只有幾十條時全部帶入就夠；超過約 100 條、或帶入的內容明顯拖慢回答時再加。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| 記憶放在使用者的話前面（採用） | 一定看得到、不用多一次工具呼叫；實測回答正常 | 每輪多送一些內容；日誌與評測看到的是原本的話，模型看到的多了記憶 |
| Claude Code `UserPromptSubmit` hook 附加（`additionalContext` 或純文字） | 不用改大腦程式 | 實測有記憶時回答開頭常混進判斷過程或怪字，見「影響」，不採用 |
| 只給工具，模型自己決定何時查 | 每輪內容少 | 模型常不會想到查（006 的 tool search 經驗）；多一次工具呼叫的延遲 |
| 沿用 Claude Code auto memory | 不用寫程式 | 寫入規則、忘記、匯出都不在 JARVIS 掌控內；網頁內容可能被寫進記憶 |
| 現在就上 sqlite-vec | 記憶多時只帶相關的 | 要新增 embedding 模型與套件，記憶少時沒有效益 |

## 影響

- **hook 帶入的問題**（第一版用 hook）：同一組 6 個中性問題（累了、買東西、推薦電影等）各跑 2 輪，資料庫有 4 條記憶時 10／12 的回答開頭混進怪字或英文判斷過程（「�」「Max two sentences, no jokes when tired.」，甚至「this conversation was cut off mid-thinking」），沒記憶時 0／12；hook 改輸出純文字仍 4／6。改成放在使用者的話前面後 0／12，回答照樣會用到記憶。原因沒有查清楚，推測和 Claude Code 把 hook 內容插入的位置有關。
- 改版後實測（auto mode，暫存資料夾）：
  - 記住、清空、重啟、忘記：說「記住，我喝咖啡不加糖，而且只喝熱的」存成一條；`/clear` 後問怎麼點咖啡，沒呼叫工具就照偏好回答；重啟 process 後仍答對；說「忘記」先口頭確認，同意後 `forget` 再經權限詢問一次才刪除，之後問不到。
  - 沒說「記住」的 8 句：該記的 4 句（週末睡到十點、天氣不講舒適度、回答不超過兩句、老婆生日）各記一條，閒聊、買東西、查時間、問天氣都沒記，8／8 符合預期。
  - 兩組共 14 輪，回答沒有混進英文或怪字（有一次出現簡體「记」）。
- auto memory 關掉後，問先前跟 Claude Code 說過的暗號答不出來（舊的 auto memory 資料夾本來就是空的）。
- **確認會問兩次**：人設要求 confirm 工具先口頭確認，`permissions.ask` 又會再問一次。文字介面可以接受；Phase 2 做語音權限確認時一併整理（見 PROGRESS「語音權限確認」）。
- 人設原本有一句「不用說『根據記憶』」被模型照字面講出來（「回答直接來自記憶」），已改寫。
- 整份評測（61 題，第一版 hook 時跑的）：工具選對率 60／61 = 98%，只錯 48（和之前一樣先掃描才問），回答混進英文 0／61。評測每題的資料庫是空的、不會帶入記憶，所以改版後沒有重跑整份；auto mode 的 confirm 題只重跑了 61。
- 評測：新增 59–61 三題記憶題；評測放行 `list_memories`；陷阱放行 `remember`（寫暫存資料夾）與 `forget`（由 `permissions.ask` 轉成詢問），並用測試確保陷阱與 JARVIS 設定一致。
- PLAN 的「匯出全部記憶」還沒做，記在 PROGRESS「之後再做」。
- 驗收「一週後能答對先前提過的偏好」要使用者實際用一週。
