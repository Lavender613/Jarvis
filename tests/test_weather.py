import asyncio
import contextlib
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from pydantic import SecretStr

import jarvis.tools.server as server_module
from jarvis.config import Settings
from jarvis.tools.server import get_weather, server
from jarvis.tools.weather import WeatherError, fetch_forecast, match_county, parse_forecast


def _slot(start: str, end: str, **values: str) -> dict[str, Any]:
    return {"StartTime": start, "EndTime": end, "ElementValue": [values]}


T0, T1, T2 = "2026-12-07T18:00:00+08:00", "2026-12-08T06:00:00+08:00", "2026-12-08T18:00:00+08:00"

# 照 F-D0047-091 實際回傳的格式縮減（2026-12-07 實測），時段故意不照順序
SAMPLE = {
    "success": "true",
    "records": {
        "Locations": [
            {
                "Location": [
                    {
                        "LocationName": "臺北市",
                        "WeatherElement": [
                            {
                                "ElementName": "天氣現象",
                                "Time": [
                                    _slot(T1, T2, Weather="多雲時晴", WeatherCode="03"),
                                    _slot(T0, T1, Weather="陰時多雲", WeatherCode="06"),
                                ],
                            },
                            {
                                "ElementName": "最高溫度",
                                "Time": [
                                    _slot(T0, T1, MaxTemperature="27"),
                                    _slot(T1, T2, MaxTemperature="30"),
                                ],
                            },
                            {
                                "ElementName": "最低溫度",
                                "Time": [
                                    _slot(T0, T1, MinTemperature="23"),
                                    _slot(T1, T2, MinTemperature="24"),
                                ],
                            },
                            {
                                "ElementName": "12小時降雨機率",
                                "Time": [
                                    _slot(T0, T1, ProbabilityOfPrecipitation="20"),
                                    _slot(T1, T2, ProbabilityOfPrecipitation="-"),
                                ],
                            },
                            {
                                "ElementName": "最大舒適度指數",
                                "Time": [
                                    _slot(
                                        T0,
                                        T1,
                                        MaxComfortIndex="25",
                                        MaxComfortIndexDescription="舒適",
                                    ),
                                    _slot(
                                        T1,
                                        T2,
                                        MaxComfortIndex="27",
                                        MaxComfortIndexDescription="悶熱",
                                    ),
                                ],
                            },
                        ],
                    }
                ]
            }
        ]
    },
}


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("臺北市", ["臺北市"]),
        ("台北", ["臺北市"]),
        (" 台 中 ", ["臺中市"]),
        ("花蓮", ["花蓮縣"]),
        ("台北市信義區", ["臺北市"]),
        ("新竹", ["新竹市", "新竹縣"]),
        ("東京", []),
        ("", []),
    ],
)
def test_match_county(name: str, expected: list[str]) -> None:
    assert match_county(name) == expected


def test_parse_forecast_merges_elements_in_time_order() -> None:
    assert parse_forecast(SAMPLE, "臺北市") == [
        {
            "start": "2026-12-07T18:00+08:00",
            "end": "2026-12-08T06:00+08:00",
            "weather": "陰時多雲",
            "temp_max": 27,
            "temp_min": 23,
            "rain_chance": 20,
            "comfort": "舒適",
        },
        {
            "start": "2026-12-08T06:00+08:00",
            "end": "2026-12-08T18:00+08:00",
            "weather": "多雲時晴",
            "temp_max": 30,
            "temp_min": 24,
            "rain_chance": None,
            "comfort": "悶熱",
        },
    ]


def test_parse_forecast_missing_county() -> None:
    with pytest.raises(WeatherError):
        parse_forecast(SAMPLE, "臺中市")


def test_parse_forecast_unexpected_format() -> None:
    with pytest.raises(WeatherError):
        parse_forecast({"success": "true", "records": {}}, "臺北市")


class _Api(BaseHTTPRequestHandler):
    status = 200
    body: dict[str, Any] = SAMPLE
    seen: list[tuple[str, str | None]] = []

    def do_GET(self) -> None:  # noqa: N802
        type(self).seen.append((self.path, self.headers.get("Authorization")))
        payload = json.dumps(self.body).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@contextlib.contextmanager
def _serve(status: int, body: dict[str, Any]) -> Iterator[tuple[str, type[_Api]]]:
    handler = type("Handler", (_Api,), {"status": status, "body": body, "seen": []})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}/forecast", handler
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_fetch_forecast_sends_key_in_header() -> None:
    with _serve(200, SAMPLE) as (url, handler):
        assert fetch_forecast("臺北市", "CWA-TEST", url=url) == SAMPLE
    [(path, auth)] = handler.seen
    assert auth == "CWA-TEST"
    assert "CWA-TEST" not in path


def test_fetch_forecast_rejected_key() -> None:
    with _serve(401, {}) as (url, _), pytest.raises(WeatherError, match="授權碼"):
        fetch_forecast("臺北市", "CWA-BAD", url=url)


def test_fetch_forecast_not_success() -> None:
    with _serve(200, {"success": "false"}) as (url, _), pytest.raises(WeatherError):
        fetch_forecast("臺北市", "CWA-TEST", url=url)


@pytest.fixture
def fetched(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """授權碼用假的、氣象署換成 SAMPLE，記錄查了哪個縣市，不會真的連網路。"""
    calls: list[tuple[str, str]] = []

    def fake_fetch(county: str, api_key: str) -> dict[str, Any]:
        calls.append((county, api_key))
        return SAMPLE

    settings = Settings.model_construct(cwa_api_key=SecretStr("CWA-TEST"), home_location="台北市")
    monkeypatch.setattr(server_module, "_weather_settings", lambda: settings)
    monkeypatch.setattr(server_module, "fetch_forecast", fake_fetch)
    return calls


def test_get_weather_defaults_to_home(fetched: list[tuple[str, str]]) -> None:
    result = get_weather()
    assert result["location"] == "臺北市"
    assert result["source"] == "中央氣象署"
    assert len(result["periods"]) == 2
    assert fetched == [("臺北市", "CWA-TEST")]


def test_get_weather_ambiguous_does_not_fetch(fetched: list[tuple[str, str]]) -> None:
    assert get_weather("新竹") == {"status": "ambiguous", "candidates": ["新竹市", "新竹縣"]}
    assert fetched == []


def test_get_weather_not_found(fetched: list[tuple[str, str]]) -> None:
    assert get_weather("東京")["status"] == "not_found"
    assert fetched == []


def test_get_weather_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings.model_construct(cwa_api_key=None, home_location="臺北市")
    monkeypatch.setattr(server_module, "_weather_settings", lambda: settings)
    with pytest.raises(RuntimeError, match="JARVIS_CWA_API_KEY"):
        get_weather()


def test_get_weather_is_registered_as_read() -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == "get_weather"]
    assert tool.meta == {"jarvis/permission": "read"}
