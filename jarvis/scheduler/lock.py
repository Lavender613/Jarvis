"""排程只跑一份（決定紀錄 025）：桌面外殼常駐時，另開終端機對話不能再送一次提醒。

用 Windows 的檔案鎖（msvcrt.locking）；程式結束或當掉時系統會自動釋放，不會留下死鎖。
"""

import msvcrt
from pathlib import Path
from typing import IO

LOCK_FILE = "scheduler.lock"


class SchedulerLock:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / LOCK_FILE
        self._file: IO[bytes] | None = None

    def acquire(self) -> bool:
        """拿到鎖回傳 True；已被其他 JARVIS 拿走回傳 False。"""
        if self._file is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 不用 with：檔案要開著到 release 才放掉鎖
        file = open(self.path, "a+b")
        try:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            file.close()
            return False
        self._file = file
        return True

    def release(self) -> None:
        if self._file is None:
            return
        try:
            self._file.seek(0)
            msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self._file.close()
            self._file = None
