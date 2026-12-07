# 008 人設用 append-system-prompt-file 送進 Claude Code

- **狀態**：已接受
- **日期**：2026-12-07

## 背景

`prompts/persona.md` 定義了 JARVIS 的個性、回答方式（適合語音、不用 Markdown）與工具權限規則，但常駐的 Claude Code 一直沒收到它，之前的實驗都是在沒有人設的情況下跑的。

## 決定

`default_command()` 加上 `--append-system-prompt-file <persona.md 絕對路徑>`，接在 Claude Code 預設 system prompt 的後面。找不到人設檔時丟 `BrainError`，不啟動。

## 考慮過的選項

| 選項 | 優點 | 缺點 |
| --- | --- | --- |
| `--append-system-prompt-file`（採用） | 保留 Claude Code 的工具使用與權限流程說明；命令列只放路徑 | 預設 prompt 偏 CLI 工程師口吻，可能和人設衝突 |
| `--append-system-prompt <全文>` | 不用處理路徑 | 命令列已有 MCP、settings JSON，Windows 命令列有長度上限，人設變長會出問題 |
| `--system-prompt`（整段取代） | 完全掌控口吻 | 拿掉 Claude Code 的工具說明，shell、檔案操作、權限流程可能變差，要自己補 |

## 影響

- 實測（Claude Code 2.1.337，auto mode）：問「你是誰」「列出三個 Python 的優點」「現在幾點」，回答都是一到三句、不用 Markdown、列舉用「第一、第二」、時間寫成「下午四點零三分」，人設生效。
- 路徑由 repo 根目錄組出，因為 Claude Code 的工作資料夾是家目錄。
- 改 `persona.md` 後要重新啟動 JARVIS 才會生效（只在啟動時讀一次）。
- 之後如果預設 prompt 的口吻壓過人設（例如長回答又出現 Markdown），再評估改用整段取代。
- 2026-12-07 人設加入「小設定直接改」的例外（使用者決定）：馬上生效、一句話能改回、只影響外觀或聲光的設定（音量、亮度、深色模式等）不用先確認；開機自動啟動、網路、防火牆等仍要確認。起因是評測第 35 題深色模式會反問，和音量、亮度直接做不一致（見 015）。
