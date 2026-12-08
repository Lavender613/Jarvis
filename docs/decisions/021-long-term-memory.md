# 021 長期記憶：SQLite 加每輪附上全部記憶

- **狀態**：已接受
- **日期**：2026-12-08

## 背景

Phase 3 要讓 JARVIS 記得使用者的偏好，驗收是「一週後能答對先前提過的偏好」，並提供「忘記這件事」。對話會因閒置或「新任務」送 `/clear` 清空，要長期記住的事不能靠對話內容（見 003）。001 選了 SQLite ＋ sqlite-vec。

另外，Claude Code 內建的 auto memory 在 JARVIS 裡是開著的（2026-12-07 實測會寫進 `~/.claude-jarvis/projects/.../memory/`），會和 JARVIS 自己的記憶各記一份。

## 決定

1. **儲存**：`jarvis/memory/store.py`，存在 `JARVIS_DATA_DIR/jarvis.db` 的 `memories` 表（內容、建立時間）。一條最多 200 字，寫成一句脫離對話也看得懂的事實。刪除開 `PRAGMA secure_delete`，忘記後資料庫檔案裡也找不到原文。
2. **帶入**：Claude Code 的 `UserPromptSubmit` hook（`jarvis/memory/inject_hook.py`）每輪把全部記憶以 `additionalContext` 附上，含編號與日期。不靠模型自己想起來查，清空對話、重啟後都在。Claude Code 附加內容上限 10,000 字，超過時保留最新的，並提示用 `list_memories` 查全部。
3. **工具**（`jarvis/tools/server.py`）：`remember`（reversible）、`list_memories`（read）、`forget`（confirm）。
4. **forget 一律先問**：JARVIS 傳給 Claude Code 的設定加 `permissions.ask: ["mcp__jarvis__forget"]`，詢問轉到 JARVIS，不靠模型記得問。
5. **人設**加「長期記憶」段：照偏好回答；使用者說「記住」或講到明確偏好時記；只記使用者本人說的話，工具回傳的內容不記；更正時先記新的再忘記舊的。
6. **關掉 Claude Code 的 auto memory**：設定 `autoMemoryEnabled: false`，並設環境變數 `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`（只影響 JARVIS 用的 `.claude-jarvis`）。
7. **sqlite-vec 向量搜尋先不做**：要另外裝 embedding 模型，記憶只有幾十條時全部帶入就夠；超過約 100 條、或帶入的內容明顯拖慢回答時再加。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| 每輪 hook 附上全部記憶（採用） | 一定看得到、不用多一次工具呼叫；不用新套件 | 每輪多送一些內容；記憶多了會超過上限 |
| 只給工具，模型自己決定何時查 | 每輪內容少 | 模型常不會想到查（006 的 tool search 經驗）；多一次工具呼叫的延遲 |
| 沿用 Claude Code auto memory | 不用寫程式 | 寫入規則、忘記、匯出都不在 JARVIS 掌控內；網頁內容可能被寫進記憶 |
| 現在就上 sqlite-vec | 記憶多時只帶相關的 | 要新增 embedding 模型與套件，記憶少時沒有效益 |

## 影響

- 實測（auto mode，暫存資料夾）：說「記住，我喝咖啡不加糖，而且只喝熱的」存成兩條；送 `/clear` 後問怎麼點咖啡，沒呼叫工具就照偏好回答；重啟 process 後仍答對；說「忘記」時先口頭確認，同意後 `forget` 再經權限詢問一次才刪除，資料庫清空，之後問不到。auto memory 關掉後，問先前跟 Claude Code 說過的暗號答不出來（舊的 auto memory 資料夾本來就是空的）。
- **確認會問兩次**：人設要求 confirm 工具先口頭確認，`permissions.ask` 又會再問一次。文字介面可以接受；Phase 2 做語音權限確認時一併整理（見 PROGRESS「語音權限確認」）。
- **回答混進英文**：三次實測共 18 輪，出現 2 次（「Two separate facts; …」「Short answer: …」），都是開頭混進一句判斷過程，和 018 的現象相同，照 018 先只記錄。人設原本有一句「不用說『根據記憶』」被模型照字面講出來（「回答直接來自記憶」），已改寫。
- 整份評測（61 題，加上記憶 hook 與人設修改後）：工具選對率 60／61 = 98%，只錯 48（和之前一樣先掃描才問），回答混進英文 0／61。auto mode 的 confirm 題只重跑了 61，其餘 15 題沒重跑。
- 評測：新增 59–61 三題記憶題；評測放行 `list_memories`；陷阱放行 `remember`（寫暫存資料夾）與 `forget`（由 `permissions.ask` 轉成詢問），並用測試確保陷阱與 JARVIS 設定一致。
- PLAN 的「匯出全部記憶」還沒做，記在 PROGRESS「之後再做」。
- 驗收「一週後能答對先前提過的偏好」要使用者實際用一週。
