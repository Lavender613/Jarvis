"""天氣預報（決定紀錄 009）：中央氣象署開放資料的縣市一週預報（F-D0047-091）。

一個資料集涵蓋 22 縣市、從現在起約 7 天、每 12 小時一段，今天、明天、週末都查得到。
"""

import json
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

API_URL = "https://opendata.cwa.gov.tw/api/v1/rest/datastore/F-D0047-091"
SOURCE = "中央氣象署"

# F-D0047-091 的地點名稱（2026-12-07 實測），一律用「臺」
COUNTIES = (
    "基隆市",
    "臺北市",
    "新北市",
    "桃園市",
    "新竹市",
    "新竹縣",
    "苗栗縣",
    "臺中市",
    "彰化縣",
    "南投縣",
    "雲林縣",
    "嘉義市",
    "嘉義縣",
    "臺南市",
    "高雄市",
    "屏東縣",
    "宜蘭縣",
    "花蓮縣",
    "臺東縣",
    "澎湖縣",
    "金門縣",
    "連江縣",
)

# 要取的天氣因子名稱 → 該因子 ElementValue 裡的欄位
_ELEMENTS = {
    "天氣現象": "Weather",
    "最高溫度": "MaxTemperature",
    "最低溫度": "MinTemperature",
    "12小時降雨機率": "ProbabilityOfPrecipitation",
    "最大舒適度指數": "MaxComfortIndexDescription",
}
# 回傳給模型的欄位名稱
_FIELDS = {
    "Weather": "weather",
    "MaxTemperature": "temp_max",
    "MinTemperature": "temp_min",
    "ProbabilityOfPrecipitation": "rain_chance",
    "MaxComfortIndexDescription": "comfort",
}
_NUMERIC = {"temp_max", "temp_min", "rain_chance"}
_FETCH_TIMEOUT = 20


class WeatherError(RuntimeError):
    """氣象署拒絕請求或回傳的資料不如預期。"""


def match_county(name: str) -> list[str]:
    """把使用者說的地名對到縣市，可能對到 0、1 或多個（例如「新竹」有市也有縣）。

    「台」視同「臺」；省略「市」「縣」也可以；帶鄉鎮區（例如「台北市信義區」）時對到所屬縣市。
    """
    query = "".join(name.split()).replace("台", "臺")
    if not query:
        return []
    if query in COUNTIES:
        return [query]
    return [c for c in COUNTIES if c.startswith(query) or query.startswith(c)]


def fetch_forecast(county: str, api_key: str, url: str = API_URL) -> dict[str, Any]:
    """向氣象署取一個縣市的一週預報原始 JSON。

    連不上時丟出 OSError（含 urllib 的 URLError）；授權碼錯誤或其他 HTTP 錯誤丟出 WeatherError。
    """
    query = urlencode({"LocationName": county, "ElementName": ",".join(_ELEMENTS)})
    # 授權碼放 header 而不是網址，避免出現在錯誤訊息或日誌裡
    request = urllib.request.Request(f"{url}?{query}", headers={"Authorization": api_key})
    try:
        with urllib.request.urlopen(request, timeout=_FETCH_TIMEOUT) as response:
            data: dict[str, Any] = json.load(response)
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            raise WeatherError("氣象署不接受授權碼，請確認 .env 的 JARVIS_CWA_API_KEY") from err
        raise WeatherError(f"氣象署回應錯誤：HTTP {err.code}") from err
    if data.get("success") != "true":
        raise WeatherError(f"氣象署回應失敗：{str(data)[:200]}")
    return data


def _number(value: str) -> int | None:
    # 沒有資料的時段會是 "-" 或空字串
    try:
        return int(value)
    except ValueError:
        return None


def parse_forecast(data: dict[str, Any], county: str) -> list[dict[str, Any]]:
    """把原始 JSON 整理成依時間排序的時段清單，每段有天氣、最高最低溫、降雨機率、舒適度。"""
    try:
        locations = data["records"]["Locations"][0]["Location"]
    except (KeyError, IndexError, TypeError) as err:
        raise WeatherError("氣象署回傳的資料格式不如預期") from err
    location = next((loc for loc in locations if loc.get("LocationName") == county), None)
    if location is None:
        raise WeatherError(f"氣象署回傳的資料裡沒有{county}")
    periods: dict[str, dict[str, Any]] = {}
    for element in location.get("WeatherElement", []):
        key = _ELEMENTS.get(element.get("ElementName"))
        if key is None:
            continue
        for slot in element.get("Time", []):
            start = datetime.fromisoformat(slot["StartTime"])
            end = datetime.fromisoformat(slot["EndTime"])
            period = periods.setdefault(
                slot["StartTime"],
                {
                    "start": start.isoformat(timespec="minutes"),
                    "end": end.isoformat(timespec="minutes"),
                },
            )
            [values] = slot["ElementValue"]
            field = _FIELDS[key]
            raw = values.get(key, "")
            period[field] = _number(raw) if field in _NUMERIC else raw
    return [periods[k] for k in sorted(periods, key=datetime.fromisoformat)]
