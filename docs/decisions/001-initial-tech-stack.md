# 001 初始技術選型

- **狀態**：提議中（Phase 0 驗證後改為已接受）。「大腦」與「工具整合」兩項已由 `003-claude-code-computer-operation.md` 取代（2026-12-07）：大腦改為常駐的 Claude Code，工具改用 Claude Code 內建工具。「語音管線框架」「語音轉文字」「文字轉語音」三項已由 `034-voice-stack.md` 取代（2026-12-09）。
- **日期**：2026-12-02

## 背景

需要選定語音管線、模型、工具整合與記憶的技術，原則是：回應品質好、延遲低、聲音不出電腦、每個外部服務都可替換。

## 決定

- **語言**：Python 3.12，`uv` 管理套件。語音與 AI 相關套件最齊全。
- **語音管線框架**：Pipecat。內建串流、插話與 VAD，省去大量底層音訊處理。
- **喚醒詞**：openWakeWord。免費、本機執行，有現成的 hey jarvis 模型。
- **語音轉文字**：faster-whisper 本機執行。中文品質佳、免費、資料不出電腦。
- **大腦**：Claude API。複雜任務用 Sonnet，簡單指令路由到 Haiku 以降低延遲與成本。
- **工具整合**：MCP。行事曆、郵件、檔案、Home Assistant 都有現成 server。
- **文字轉語音**：ElevenLabs 為主（角色聲），edge-tts 為免費備援。
- **記憶**：SQLite ＋ sqlite-vec。單機足夠，不需要架伺服器。
- **桌面 UI**：Tauri。輕量、跨平台。

## 考慮過的選項

| 模組 | 選擇 | 其他選項 | 沒選的原因 |
| --- | --- | --- | --- |
| 語言 | Python | TypeScript | 語音與本機模型生態較弱 |
| 管線 | Pipecat | LiveKit Agents、自寫 asyncio | LiveKit 偏向 WebRTC 多人場景；自寫成本高 |
| 喚醒詞 | openWakeWord | Porcupine | 商用授權與帳號限制 |
| STT | faster-whisper | 雲端 Whisper、Deepgram | 需上傳音訊、有費用；保留為備援 |
| TTS | ElevenLabs | OpenAI TTS、Piper | 角色感較弱；Piper 中文品質一般 |
| UI | Tauri | Electron、PySide | Electron 較重；PySide 做動畫較麻煩 |

## 影響

- 每個外部服務都要包在介面後面（`stt/base.py`、`tts/base.py`、`brain/base.py`），換掉時只動實作。
- 開工前再確認各服務最新版本與價格。
- Pipecat 若在 Phase 2 證實不適合，另開一份決定記錄改用自寫管線。
