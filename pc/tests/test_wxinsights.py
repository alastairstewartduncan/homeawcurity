"""Garden vs the Met Office, rain gauge, garden jobs, spoken warnings, on this day.  Run:  python -m pytest tests"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import wxinsights as wi  # noqa: E402
from test_alerts import make_config  # noqa: E402

NOW = datetime.datetime(2026, 12, 8, 17, 0)


class Hub:
    def __init__(self, config):
        self.config = config
        self.cameras = {}


class FakeArea:
    def __init__(self, forecast, made, warnings=(), frost=None):
        self.data = {"forecast": forecast, "forecast_at": made}
        self.settings = {"metoffice_key": "k", "warn_level": "yellow"}
        self._warnings = list(warnings)
        self._frost = frost

    def located(self):
        return True

    def spot(self):
        return 51.5, -0.1

    def current_warnings(self):
        return self._warnings

    def frost_tonight(self):
        return self._frost

    def sun(self):
        return {"sunset": "15:52"}

    def _hour_now(self):
        return None


def hours(start, n, temp=5.0, rain=10, gust=10):
    return [{"time": (start + datetime.timedelta(hours=i)).astimezone(datetime.timezone.utc).isoformat(timespec="minutes"),
             "temp": temp + (i % 24) / 6, "low": temp + (i % 24) / 6 - 0.5, "rain_prob": rain, "gust": gust, "code": 7}
            for i in range(n)]


def test_settings_checked():
    out = wi.clean_settings({"gust_mph": 500, "quiet_from": "22:00", "obs_key": " abc ", "voice": 1}, wi.DEFAULTS)
    assert out["gust_mph"] == 100 and out["quiet_from"] == "22:00" and out["obs_key"] == "abc" and out["voice"] is True
    assert wi.clean_settings({"obs_key": "********"}, out)["obs_key"] == "abc"
    for bad in ({"quiet_to": "later"}, {"gust_mph": "x"}, {"obs_key": "a b"}):
        try:
            wi.clean_settings(bad, wi.DEFAULTS)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_quiet_hours_wrap_midnight():
    at = lambda h, m=0: datetime.datetime(2026, 12, 8, h, m)  # noqa: E731
    assert wi.in_quiet(at(23), "21:30", "07:30") and wi.in_quiet(at(6), "21:30", "07:30")
    assert not wi.in_quiet(at(12), "21:30", "07:30") and wi.in_quiet(at(13), "12:00", "14:00")


def test_station_parsing():
    st = wi.parse_nearest([{"geohash": "gcpvj0", "area": "London Heathrow", "region": "London"}])
    assert st == {"geohash": "gcpvj0", "name": "London Heathrow", "region": "London"}
    assert wi.parse_nearest({"features": [{"properties": {"geohash": "x1"}}]})["geohash"] == "x1"
    obs = wi.parse_obs([{"datetime": "2026-12-08T10:00Z", "temperature": 4.2, "humidity": 90, "wind_speed": 10,
                         "wind_gust": 20, "mslp": 1012, "weather_code": 12}, {"datetime": "nonsense"}])
    assert len(obs) == 1 and obs[0]["temp"] == 4.2 and obs[0]["wind"] == 11.5 and obs[0]["code"] == 12
    assert wi.code_words(12) == "Light rain" and wi.wet_code(12) and not wi.wet_code(7)


def test_day_ahead_and_accuracy():
    day = datetime.date(2026, 12, 8)
    eve = datetime.datetime(2026, 12, 7, 18)
    noon = datetime.datetime(2026, 12, 7, 13)
    rows = lambda made, base: [{"target": int((made + datetime.timedelta(hours=i)).timestamp()), "temp": base + i % 5,  # noqa: E731
                                "low": base, "rain": 60, "gust": 10, "code": 12} for i in range(36)]
    snaps = {int(noon.timestamp()): rows(noon, 0), int(eve.timestamp()): rows(eve, 3)}
    f = wi.day_ahead(snaps, day)
    assert f["high"] == 7 and f["low"] == 3 and f["rain"] == 60 and f["made"].startswith("2026-12-07T18")
    assert wi.day_ahead({}, day) is None
    acc = wi.accuracy([{"fc_high": 7, "fc_low": 3, "fc_rain": 60, "high": 6, "low": 1, "rain": 30, "st_high": 7, "st_low": 2},
                       {"fc_high": 8, "fc_low": 2, "fc_rain": 10, "high": 4, "low": 0, "rain": 0}])
    assert acc["days"] == 2 and acc["right"] == 1 and acc["rain_pct"] == 100 and acc["high_bias"] == 2.5
    assert any("too warm" in w for w in acc["words"])


def test_rain_gauge_spells_and_months():
    today = datetime.date(2026, 12, 8)
    days = []
    for i in range(10, -1, -1):
        d = today - datetime.timedelta(days=i)
        days.append({"day": d.isoformat(), "rain": 120 if i in (9, 8, 4) else 0, "snow": 0})
    g = wi.rain_gauge(days, today, [0] * 24)
    assert g["now"] == {"kind": "dry", "from": "2026-12-05", "to": "2026-12-08", "days": 4}
    assert g["longest_dry"]["days"] == 4 and g["wettest"]["rain"] == 120 and g["last_rain"] == "2026-12-04"
    assert {m["month"] for m in g["months"]} == {"2026-11", "2026-12"}
    assert any("4 dry days" in w for w in g["words"])
    assert wi.rain_gauge([], today) is None


def test_garden_jobs_winter_frost_and_wind():
    nowu = datetime.datetime.now(datetime.timezone.utc)
    fc = [{"time": (nowu + datetime.timedelta(hours=i)).isoformat(), "temp": 2, "low": -2, "rain": 5, "gust": 45 if i == 5 else 15}
          for i in range(24)]
    c = {"recent": [{"low": -1, "high": 4, "avg": 2}] * 7, "dry_days": 1, "rain_12h": 30, "hum": 92, "temp": 2,
         "fc": fc, "frost": {"low": -2, "at": "06:00"}, "sunset": "15:52", "light": True}
    jobs = wi.garden_jobs(c, datetime.datetime(2026, 12, 8, 10))
    ids = [j["id"] for j in jobs]
    assert ids[:3] == ["frost", "grit", "wind"] and all(j["state"] == "do" for j in jobs[:3])
    mow = next(j for j in jobs if j["id"] == "mow")
    assert mow["state"] == "no" and "6°C" in mow["text"]
    assert "water" not in ids


def test_garden_jobs_summer():
    c = {"recent": [{"low": 12, "high": 24, "avg": 18}] * 7, "dry_days": 4, "rain_12h": 0, "hum": 55, "temp": 22, "fc": [], "light": True}
    jobs = {j["id"]: j for j in wi.garden_jobs(c, datetime.datetime(2026, 6, 20, 11))}
    assert jobs["water"]["state"] == "do" and jobs["mow"]["state"] == "go" and jobs["washing"]["state"] == "go"
    assert jobs["plant"]["state"] == "go"
    nowu = datetime.datetime.now(datetime.timezone.utc)
    c["fc"] = [{"time": (nowu + datetime.timedelta(hours=2)).isoformat(), "temp": 20, "rain": 80, "gust": 10}]
    jobs = {j["id"]: j for j in wi.garden_jobs(c, datetime.datetime(2026, 6, 20, 11))}
    assert jobs["water"]["state"] == "wait" and jobs["mow"]["state"] == "wait"


def test_on_this_day():
    today = datetime.date(2026, 12, 8)
    garden = {"2025-12-08": {"low": -3, "high": 2, "avg": 0}, "2024-12-08": {"low": 5, "high": 11, "avg": 8},
              "2026-12-08": {"low": 1, "high": 6}}
    light = {"2025-12-08": {"sun": 200, "rain": 0, "snow": 0, "lying": 0}}
    o = wi.on_this_day(today, garden, light, now_day=garden["2026-12-08"])
    assert [r["label"] for r in o["years"]] == ["A year ago", "2 years ago"]
    assert o["years"][0]["words"] == "Sunny, frosty" and o["years"][0]["vs_today"] == 4.0
    assert o["record"]["warmest"]["high"] == 11
    o = wi.on_this_day(today, {"2026-12-01": {"low": 1, "high": 3}}, {})
    assert o["years"] == [] and o["looking_back"][0]["label"] == "A week ago" and o["first_anniversary"] == "2027-12-01"


def test_forecast_kept_scored_and_warnings_spoken(tmp_path):
    config, _ = make_config(tmp_path)
    hub = Hub(config)
    made = datetime.datetime(2026, 12, 7, 18, 0)
    warn = {"id": "w1", "level": "yellow", "what": "wind", "from": "2026-12-08T18:00:00", "to": "2026-12-09T06:00:00"}
    hub.area = FakeArea(hours(made, 36), made.isoformat(timespec="minutes"), [warn], frost={"low": -1.0, "at": "05:00"})
    said = []
    clock = [NOW]
    wm = wi.WeatherMore(hub, folder=str(tmp_path / "stats"), now=lambda: clock[0], clock=lambda: clock[0].timestamp(),
                        speak=said.append)
    wm.keep_forecast()
    wm.keep_forecast()     # the same forecast twice is kept once
    with wm._lock:
        assert wm.db.execute("SELECT COUNT(*) FROM fc").fetchone()[0] == 36
    clock[0] = datetime.datetime(2026, 12, 9, 9, 0)
    wm.score_days()
    rows = wm.acc_rows()
    assert rows and rows[0]["day"] == "2026-12-08" and rows[0]["fc_high"] is not None
    # Spoken warnings: nothing in quiet hours, then once each.
    wm.update_settings({"voice": True})
    clock[0] = datetime.datetime(2026, 12, 8, 23, 0)
    assert wm.speak_warnings() == []
    clock[0] = datetime.datetime(2026, 12, 8, 17, 0)
    first = wm.speak_warnings()
    assert len(first) == 2 and "yellow warning for wind" in first[0] and "Frost tonight" in first[1]
    assert wm.speak_warnings() == []
    # The summary for the pages works with no garden sensor or camera at all.
    s = wm.summary()
    assert s["compare"]["has_forecast"] and s["rain"] is None and "obs_key" not in s["settings"]
    assert "obs_key" not in str(wm.public())


def test_spoken_time():
    now = datetime.datetime(2026, 12, 8, 10)
    assert wi.spoken_time(datetime.datetime(2026, 12, 8, 18), now) == "6 pm tonight"
    assert wi.spoken_time(datetime.datetime(2026, 12, 9, 9, 30), now) == "9:30 am tomorrow"
    assert wi.spoken_time(datetime.datetime(2026, 12, 11, 12), now) == "midday on Friday"


def test_alexa_garden_questions():
    from camhub import alexa
    assert alexa.topic_of("should I mow the lawn") == "garden"
    assert alexa.topic_of("do I need to water the plants") == "garden"
    assert alexa.topic_of("is it cold outside") == "temperature"
