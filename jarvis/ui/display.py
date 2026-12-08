"""通知與狀態的輸出方式（決定紀錄 025）：終端機印文字，桌面外殼模式每行一筆 JSON。"""

import json
import sys
import threading
from datetime import datetime
from typing import Any, Protocol, TextIO


class Display(Protocol):
    def notice(self, title: str, body: str) -> None:
        """提醒、簡報、網頁變化等要讓使用者看到的通知。"""
        ...

    def warn(self, text: str) -> None:
        """功能失敗或暫時查不到等狀況。"""
        ...


class TerminalDisplay:
    def notice(self, title: str, body: str) -> None:
        print(f"\n  [{title}] " + body.replace("\n", "\n  "), flush=True)

    def warn(self, text: str) -> None:
        print(f"\n  [{text}]", flush=True)


class JsonDisplay:
    """給桌面外殼讀的輸出：每行一筆 JSON，一律轉成 ASCII，避免管線編碼不同造成亂碼。"""

    def __init__(self, stream: TextIO | None = None) -> None:
        self._stream = stream
        # 通知來自不同執行緒（asyncio.to_thread），一行要整行寫完
        self._lock = threading.Lock()

    def emit(self, kind: str, **fields: Any) -> None:
        data = {"type": kind, "ts": datetime.now().astimezone().isoformat("T", "seconds")}
        line = json.dumps({**data, **fields}, ensure_ascii=True)
        stream = self._stream or sys.stdout
        with self._lock:
            stream.write(line + "\n")
            stream.flush()

    def notice(self, title: str, body: str) -> None:
        self.emit("notice", title=title, body=body)

    def warn(self, text: str) -> None:
        self.emit("warning", text=text)


TERMINAL = TerminalDisplay()
