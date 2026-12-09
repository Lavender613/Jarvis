# 031 記下做法：JARVIS 把使用者認可的多步驟做法存成 Claude Code skill

- **狀態**：已接受
- **日期**：2026-12-09

## 背景

長期記憶（021）記的是事實與偏好，例如「預設縣市臺北」。它記不住多步驟的做法，例如「整理下載資料夾時圖片放 images、安裝檔放 installers、其他不動」。每次都要重新摸索或重講一次。

Hermes Agent 的做法：完成複雜任務、修過錯或被糾正後，自己寫一份 `SKILL.md`，下次類似任務自動載入（見 `PROGRESS.md`「之後再做」的 Hermes 借鑑第 1 項）。Claude Code 本身就支援 skill，只是 003、028 用 `--disallowedTools Skill` 關掉了。

## 決定

- **什麼時候寫**（同日已調整，見「調整」）：JARVIS 主動提議，使用者同意才寫（使用者決定）。觸發時機是完成好幾個步驟、摸索過才成功，或使用者糾正了某件事的做法之後；同一件事只問一次。不採用 Hermes 預設的全自動寫入。
- **怎麼寫、怎麼把關**：新增 MCP 工具 `save_skill(name, description, steps)` 與 `delete_skill(name)`，等級都是 confirm，加進 `permissions.ask`，一律跳權限卡片，卡片上看得到全文。人設規定不准用 Write、Bash 等其他方式寫 skill 資料夾。
  - 提議時原本打算用 `permissions.ask` 管「寫入 skill 資料夾」這件事，改成專用工具的原因：Claude Code 的權限規則比對 Windows 路徑的寫法沒有把握，而且這樣做跟 `forget` 一致。
- **放在哪裡**：常駐 Claude Code 的設定資料夾底下，`<JARVIS_CLAUDE_CONFIG_DIR>\skills\<名稱>\SKILL.md`（`Settings.claude_skills_dir`）。內容帶個人習慣，不進版控；跟寫程式用的 `~\.claude\skills` 分開。主程式把 `JARVIS_CLAUDE_CONFIG_DIR` 傳給 MCP server，server 才知道要寫到哪裡。
- **格式**：`jarvis/memory/skills.py` 的 `SkillStore`。
  - 名稱只能用小寫英文、數字、連字號，最長 64 字。
  - description 最長 200 字，因為每一輪都會送出；steps 最長 4,000 字。
  - description 用 JSON 字串寫進 frontmatter，含冒號、引號也不會壞。
  - 同名再存一次就是更新，工具回傳修改前的內容。
  - `delete_skill` 只刪資料夾裡只有 `SKILL.md` 的 skill；資料夾裡還有其他檔案，就不是 `save_skill` 建的，不刪。
- **載入**：`--disallowedTools` 拿掉 `Skill`（只留 `Agent`），`JARVIS_CLAUDE_TOOLS` 預設加上 `Skill`。評測陷阱把 `Skill` 當成不改變狀態的工具放行，`save_skill`、`delete_skill` 當成會先問的工具。
- **跟長期記憶的分工**（同日已調整，見「調整」）：糾正的是多步驟做法裡的步驟時，不另外用 `remember`。問了要不要記下做法、使用者說不用時，才記成偏好。

## 實測（2026-12-09，Claude Code 2.1.340）

**載入位置與時機**（探測腳本，default 權限）：
- 放在 `.claude-jarvis\skills\` 的 skill 會出現在 init 的 `skills` 清單，模型會自己叫 `Skill` 使用；叫 `Skill` 不會跳權限詢問。
- 對話中新寫的 skill 不會馬上生效（寫完 3 秒後還看不到），送 `/clear` 後就能用。所以 `save_skill` 回傳並由 JARVIS 告知「清空對話後才會生效」。

**完整情境**（auto mode，權限詢問一律允許，暫存資料夾放 5 個檔案）：
1. 「整理資料夾：圖片放 images、PDF 放 docs」：照做，並問要不要記下來。
2. 「安裝檔一律放 installers，其他不動」：照做，再問一次要不要記下整套做法。
3. 「好，記下來」：叫 `save_skill`，收到權限詢問（全文在卡片上），存成 `organize-folder`。
4. `/clear` 後換一個新資料夾，只說「整理一下」：先叫 `Skill` 載入 `organize-folder`，結果完全照做（`.exe` 進 installers、`.txt` 不動）。

第一次跑時，第 2 步同時用 `remember` 記了一條一樣的規則（同一件事記兩份）。人設加上「跟長期記憶的分工」那條後重跑，記憶是空的，其他結果相同。模型寫的 skill 自己多加了一條「目的地有同名檔案不覆蓋、先跳過」，回答裡也告訴了使用者。

**評測**：整份 70／73（030 時 71／73）。選錯的是 43、48（原因同 028），以及 32 出現 `API Error: ... safeguards flagged this message`（`reasoning_extraction`，018「已知問題」），單獨重跑通過。沒有題目誤叫 `save_skill`。

**token**：同一題、不用工具，`--tools` 沒有 Skill 時每輪送出 21,813 token，加上 Skill 後是 22,434，多約 620（3%）。這是還沒有自己記的 skill 的情況；之後每多一個 skill，多送它的名稱與描述。

## 調整：不在對話中提議，改在每週檢討紀錄時決定（2026-12-09，使用者決定）

原本是做完多步驟的事或被糾正後，JARVIS 當場問要不要記下。使用者的意見：當下常常自己也不知道要不要；一件事常不常做，要累積一段時間才看得出來。之後的「定期自我改進報告」本來就要每週看紀錄，在那時一起決定比較準。

- 人設改成不主動提議。使用者自己說「把這個做法記下來」時才用 `save_skill`，一樣走權限卡片。
- 被糾正時，照長期記憶的規則用 `remember` 記成偏好（原本「不另外 remember」那條拿掉）。
- 這次的要求和記下的做法不同時，以這次為準，不問要不要更新；差異留給每週檢討。
- `PROGRESS.md`「定期自我改進報告」草案加上「skill 候選」：找一週內重複的同類要求，列出候選與草稿步驟給使用者決定。
- `save_skill`、`delete_skill`、權限卡片與存放位置都不變。

實測（同上的完整情境，第 3 步改成使用者說「把這套整理做法記下來」）：
- 第 1 步做完沒有提議。
- 第 2 步被糾正時用 `remember` 記成偏好。
- 第 3 步叫 `save_skill`，跳出權限詢問。
- `/clear` 後說「整理一下」，載入 skill 照做，結果正確。

整份評測 70／73，回答混進英文 2 題。選錯的是 43、48（原因同 028），以及 44「講個冷笑話」先叫了 `list_memories`（028 時這題也出現過先叫 `get_time`）；沒有題目叫 `save_skill`。

這樣同一條規則會同時在記憶和 skill 裡，是使用者明確要求的結果，可以接受；之後的每週檢討可以順便看有沒有重複。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| JARVIS 提議、同意才寫，用 confirm 工具寫入（最初採用，後改為下一列） | 不會累積一次性的流程；寫入一定經過權限卡片 | 要多回答一次；模型可能該提議時沒提議 |
| 使用者要求才寫，每週檢討紀錄時決定新增哪些（調整後採用） | 有一週的紀錄可看，判斷準；對話中不打擾 | 要等每週檢討才會新增；日誌要記回答內容才看得出做法 |
| 全自動寫入（Hermes 預設） | 不打擾 | 一開始容易記一堆用一次的流程；做法可能是模型自己想的 |
| `permissions.ask` 管 Write 寫 skill 資料夾 | 不用新工具 | 規則比對 Windows 路徑的寫法沒把握；Bash、PowerShell 寫入擋不到 |
| 做法存進長期記憶（021） | 不用改架構 | 每輪都附上全部內容；長步驟塞不進一條 200 字的限制 |

## 影響

- **繞過的路**：模型仍可能不照人設、用 Write 或 PowerShell 直接寫 skill 資料夾（建新檔案不會被 030 攔下）。目前只靠人設；真的發生再考慮在 hook 擋寫入 skill 資料夾。
- **既有的 skill 現在也叫得到**：init 的 `skills` 一直列著 `design`、`doctor` 兩個（003），開了 Skill 工具之後模型也能叫它們，目前沒有關掉的方法（未查證有沒有設定可以關）。
- 028 的「`--disallowedTools Skill Agent` 保留」改成只保留 `Agent`；改 `JARVIS_CLAUDE_TOOLS` 時要記得留著 `Skill`。
- 評測集沒有加題：這個功能要先做過一件事才會觸發，`run_eval` 每題都是單句，測不到。
- Hermes 有批准佇列（pending／diff）和時間軸（`/journey`），JARVIS 目前改用權限卡片當場確認；要看有哪些 skill、修改或刪除，可以直接用對話（「你記了哪些做法」靠 init 清單回答，未實測）。之後做 Hermes 借鑑第 2 項的時間軸時一併顯示。
