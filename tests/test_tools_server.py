import asyncio
from datetime import datetime

from jarvis.tools.server import get_time, server


def test_get_time_returns_local_time() -> None:
    result = get_time()
    now = datetime.fromisoformat(result["iso"])
    assert now.tzinfo is not None
    assert abs((datetime.now().astimezone() - now).total_seconds()) < 5
    assert result["date"] == now.strftime("%Y-%m-%d")
    assert result["weekday"] in "一二三四五六日"


def test_get_time_is_registered_as_read() -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == "get_time"]
    assert tool.meta == {"jarvis/permission": "read"}
    assert tool.annotations is not None and tool.annotations.read_only_hint is True
