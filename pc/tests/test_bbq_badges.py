"""Barbecue score (bbq.py) and weather badges (badges.py).  Run:  python -m pytest tests"""
import datetime
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import badges, bbq  # noqa: E402
from camhub import publicweather as pw  # noqa: E402
from test_alerts import make_config  # noqa: E402

TODAY = datetime.date(2026, 12, 8)


def utc(day, hour):
    return datetime.datetime(day.year, day.month, day.day, hour, tzinfo=datetime.timezone.utc).isoformat(timespec="minutes")


def open_meteo_answer(start, days, temp=lambda d, h: 12, rain=lambda d, h: 10, gust=lambda d, h: 10):
    times, t, p = [], [], []
    for i in range(days):
        day = start + datetime.timedelta(days=i)
        for hour in range(24):
            times.append(f"{day.isoformat()}T{hour:02d}:00")
            t.append(temp(i, hour)); p.append(rain(i, hour))
    n = len(times)
    return {"hourly": {"time": times, "temperature_2m": t, "apparent_temperature": t, "precipitation_probability": p,
                       "precipitation": [0] * n, "cloud_cover": [20] * n, "wind_speed_10m": [5] * n,
                       "wind_gusts_10m": [gust(i // 24, i % 24) for i in range(n)], "weather_code": [1] * n}}


def test_scores_make_sense():
    warm = {"local": datetime.datetime(2026, 7, 1, 19), "temp": 22, "feels": 22, "rain_p": 5, "rain_mm": 0,
            "wind": 5, "gust": 10, "cloud": 10}
    cold_wet = {"local": datetime.datetime(2026, 12, 8, 19), "temp": 4, "feels": 1, "rain_p": 90, "rain_mm": 3,
                "wind": 20, "gust": 40, "cloud": 100}
    s1, why1 = bbq.score_hour(warm, datetime.datetime(2026, 7, 1, 21, 20))
    s2, why2 = bbq.score_hour(cold_wet, datetime.datetime(2026, 12, 8, 15, 55))
    assert s1 >= 9 and s2 == 0
    assert any("Dry" in t for _, t in why1) and any("Rain likely" in t for _, t in why2)
    assert any("Gusts of 40 mph" in t for _, t in why2)
    assert bbq.word_for(10) == "Perfect barbecue evening" and bbq.word_for(0) == "Cook indoors"


def test_outlook_merges_met_office_then_open_meteo():
    om = bbq.parse_open_meteo(open_meteo_answer(TODAY, 10, temp=lambda d, h: 8 + d * 2, rain=lambda d, h: 80 if d == 3 else 5))
    # The Met Office covers the first two days (3-hourly), and says it's warmer than Open-Meteo.
    mo_answer = {"features": [{"properties": {"timeSeries": [
        {"time": utc(TODAY + datetime.timedelta(days=d), h) + "Z", "maxScreenAirTemp": 20, "minScreenAirTemp": 18,
         "feelsLikeTemp": 19, "probOfPrecipitation": 0, "totalPrecipAmount": 0, "windSpeed10m": 2,
         "windGustSpeed10m": 4, "significantWeatherCode": 1} for d in range(2) for h in (15, 18, 21)]}}]}
    mo = bbq.parse_metoffice(mo_answer)
    assert mo[0]["temp"] == 19 and mo[0]["gust"] == round(4 * bbq.MS_TO_MPH, 1) and mo[0]["words"] == "Sunny"
    o = bbq.outlook(mo, om, TODAY)
    assert len(o["days"]) == 10
    assert o["days"][0]["src"] == "Met Office" and o["days"][2]["src"] == "Open-Meteo"
    assert o["days"][0]["score"] > o["days"][2]["score"]
    assert o["days"][3]["score"] < o["days"][4]["score"]      # the rainy evening
    assert o["best"] in (o["days"][0]["day"], o["days"][9]["day"])
    assert all(d["hours"] for d in o["days"])


def test_fetch_asks_both_and_keeps_home_vague(tmp_path):
    config, _ = make_config(tmp_path, {"area": {"postcode": "X", "lat": 51.123456, "lon": -1.987654, "metoffice_key": "k"}})
    asked = []

    class Area:
        settings = config.data["area"]

        def located(self):
            return True

        def spot(self):
            return round(self.settings["lat"], 3), round(self.settings["lon"], 3)

    class Hub:
        pass
    hub = Hub()
    hub.config, hub.area = config, Area()

    def opener(url, headers=None):
        asked.append((url, headers))
        if "open-meteo" in url:
            return 200, json.dumps(open_meteo_answer(TODAY, 10)).encode()
        return 403, b""
    b = bbq.Barbecue(hub, folder=str(tmp_path), opener=opener, now=lambda: datetime.datetime(2026, 12, 8, 10))
    b.fetch()
    om_url = next(u for u, _ in asked if "open-meteo" in u)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(om_url).query)
    assert q["latitude"] == ["51.12"] and q["longitude"] == ["-1.99"] and q["forecast_days"] == ["10"]
    assert next(h for u, h in asked if "metoffice" in u)["apikey"] == "k"
    st = b.status()
    assert "Met Office" in st["errors"]["mo"] and len(st["days"]) == 10 and st["source"] == "Open-Meteo"
    # Kept on disk for a restart, and the website gets only scores.
    b2 = bbq.Barbecue(hub, folder=str(tmp_path), opener=opener, now=lambda: datetime.datetime(2026, 12, 8, 10))
    pub = b2.public()
    assert len(pub["days"]) == 10 and "51.1" not in json.dumps(pub)
    b2.update_settings({"website": False, "from": 30})
    assert b2.public() is None and b2.settings["from"] == 20


def series(start, n, f):
    return [{"day": (start + datetime.timedelta(days=i)).isoformat(), **f(i)} for i in range(n)]


def test_badges():
    start = datetime.date(2026, 1, 1)
    days = series(start, (TODAY - start).days + 1, lambda i: {
        "low": 5.0 if i not in (320, 330) else -2.0 if i == 320 else -5.0,
        "high": 12.0 + (16 if 180 <= i <= 183 else 0),
        "sun": 300 if i == 150 else 0, "rain": 0 if 100 <= i < 115 else 30, "snow": 20 if i == 335 else 0, "lying": 0})
    b = badges.earn(days, TODAY)
    ids = {x["id"]: x for x in b["earned"]}
    assert ids["warmest-2026"]["value"] == 28.0 and ids["warmest-2026"]["title"].endswith("so far")
    assert ids["first25-2026"]["day"] == (start + datetime.timedelta(days=180)).isoformat()
    assert "heatwave-" + (start + datetime.timedelta(days=180)).isoformat() in ids
    assert ids["firstfrost-2026/27"]["day"] == (start + datetime.timedelta(days=320)).isoformat()
    assert ids["hardfrost-2026/27"]["value"] == -5.0
    assert ids["firstsnow-2026/27"]["new"] is True       # 3 days ago
    assert ids["dry-2026"]["value"] == 15 and ids["sunniest-2026"]["value"] == 300
    assert "record-high" in ids and "logged-100" in ids and "first30-2026" not in ids
    assert b["earned"][0]["day"] >= b["earned"][-1]["day"]
    assert any(n["id"] == "logged-365" for n in b["next"])
    assert "Winter 2026/27" in b["groups"] and "2026" in b["groups"]


def test_badges_next_and_winter_across_new_year():
    days = series(datetime.date(2026, 10, 1), 69, lambda i: {"low": 3.0, "high": 10.0})
    b = badges.earn(days, TODAY)
    nxt = {n["id"]: n for n in b["next"]}
    assert "firstfrost-2026/27" in nxt and "3.0°C" in nxt["firstfrost-2026/27"]["text"]
    assert badges.winter_of(datetime.date(2027, 2, 1)) == "2026/27"
    assert badges.earn([], TODAY)["earned"] == []


def test_website_carries_both(tmp_path):
    from fastapi.testclient import TestClient
    from test_public_weather import FakeWeather, Hub

    config, _ = make_config(tmp_path)
    hub = Hub(config)
    hub.weather = FakeWeather()

    class Fun:
        def __init__(self, v):
            self.v = v

        def public(self):
            return self.v
    hub.bbq = Fun({"days": [{"day": "2026-12-08", "score": 2}], "best": "2026-12-08"})
    hub.badges = Fun({"earned": [{"id": "firstfrost", "title": "First frost"}], "next": [], "count": 1, "new": 1})
    site = pw.PublicWeather(hub)
    c = TestClient(pw.make_app(site))
    d = c.get("/api/weather.json").json()
    assert d["bbq"]["best"] == "2026-12-08" and d["badges"]["count"] == 1
    assert c.get("/fun.js").status_code == 200 and c.get("/fun.css").status_code == 200
    assert '<script src="/fun.js">' in c.get("/").text
