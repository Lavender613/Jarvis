"""JARVIS 自訂工具的 MCP server（決定紀錄 006）。

由常駐的 Claude Code 以 stdio 啟動（`python -m jarvis.tools.server`），
工具名稱在 Claude Code 內會變成 `mcp__jarvis__<工具名>`。
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

SERVER_NAME = "jarvis"

Permission = Literal["read", "reversible", "confirm"]

_F = TypeVar("_F", bound=Callable[..., Any])

server = MCPServer(SERVER_NAME)


def jarvis_tool(permission: Permission) -> Callable[[_F], _F]:
    """註冊工具並標註權限等級；等級同時轉成 MCP 的 annotations，讓 Claude Code 也看得到。"""
    annotations = ToolAnnotations(
        read_only_hint=permission == "read",
        destructive_hint=permission == "confirm",
    )
    return server.tool(annotations=annotations, meta={"jarvis/permission": permission})


@jarvis_tool("read")
def get_time() -> dict[str, str]:
    """取得使用者電腦目前的本機日期、時間、星期與時區。問到現在幾點、今天日期時使用。"""
    now = datetime.now().astimezone()
    return {
        "iso": now.isoformat(timespec="seconds"),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "weekday": "一二三四五六日"[now.weekday()],
        "utc_offset": now.strftime("%z"),
        "timezone": now.tzname() or "",
    }


if __name__ == "__main__":
    server.run("stdio")
