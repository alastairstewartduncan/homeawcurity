"""The nightly AI weather review and Ask about the weather.  Run:  python -m pytest tests"""
import datetime
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import ai  # noqa: E402
from camhub import publicweather as pw  # noqa: E402
from camhub import weatherai as wa  # noqa: E402
from test_alerts import make_config  # noqa: E402

TODAY = datetime.date(2026, 12, 8)


def log_days(start, end, temp=lambda d: 5.0):
    """Temperature and sky days from start to end (inclusive)."""
    t, s, d = [], [], start
    while d <= end:
        a = temp(d)
        t.append({"day": d.isoformat(), "low": a - 3, "high": a + 3, "avg": a, "hum": 80, "low_at": "06:10", "high_at": "13:40"})
        s.append({"day": d.isoformat(), "light": 400, "est_light": 0, "dark": 1000, "est_dark": 0, "unknown": 40,
                  "sun": 30 if d.day % 2 else 200, "rain": 0 if d.day % 3 else 90, "snow": 0, "lying": 0,
                  "sunrise": "08:00", "sunset": f"16:{max(0, 30 - (d - start).days % 30):02d}"})
        d += datetime.timedelta(days=1)
    return t, s


class FakeWeather:
    def __init__(self, tdays, sdays, records=None):
        self.tdays, self.sdays, self.records = tdays, sdays, records

    def finish_days(self):
        pass

    def summary(self, days=30, device=None):
        return {"temperature": {"days": self.tdays, "records": self.records, "sensors": [{"id": "x", "name": "Garden"}]},
                "daylight": {"days": self.sdays, "today": None}, "noise": None}


class Hub:
    def __init__(self, config, weather):
        self.config = config
        self.weather = weather
        self.cameras = {}


def make(tmp_path, tdays, sdays, records=None, ai_source=True):
    extra = {"ai": {"sources": [{"id": "s1", "name": "Test AI", "kind": "openai", "model": "m"}], "default_source": "s1"}} if ai_source else {}
    config, _ = make_config(tmp_path, extra)
    hub = Hub(config, FakeWeather(tdays, sdays, records))
    rv = wa.WeatherReview(hub, folder=str(tmp_path / "stats"), now=lambda: datetime.datetime(2026, 12, 8, 0, 40))
    return rv, hub


def test_seasons():
    assert wa.season_of(datetime.date(2026, 12, 7)) == ("winter", datetime.date(2026, 12, 1))
    assert wa.season_of(datetime.date(2027, 2, 3)) == ("winter", datetime.date(2026, 12, 1))
    assert wa.season_of(datetime.date(2026, 10, 1)) == ("autumn", datetime.date(2026, 9, 1))
    assert wa.season_of(datetime.date(2026, 4, 1))[0] == "spring"
    assert wa.season_of(datetime.date(2026, 7, 1))[0] == "summer"


def test_facts_compare_day_week_year_and_season():
    yday = TODAY - datetime.timedelta(days=1)
    # A year and a half of log: last year 2° colder at the same time of year; the last week warming up.
    t, s = log_days(datetime.date(2025, 6, 1), yday,
                    temp=lambda d: (3.0 if d.year == 2025 else 5.0) + (2.0 if (yday - d).days < 7 else 0.0))
    t[-1].update({"low": -1.5, "high": 11.0, "avg": 8.0})
    by = wa.merge_days({"temperature": {"days": t}, "daylight": {"days": s}})
    f = wa.facts(by, yday, forecast={"day": TODAY.isoformat(), "low": 1.0, "high": 6.0})
    assert f["day"] == "2026-12-07"
    assert f["the_day"]["high"] == 11.0
    assert f["vs_day_before"]["avg"] == 1.0
    assert f["week_change"] == pytest.approx(2.1, abs=0.1)
    assert f["vs_last_year"] > 3
    assert f["season"]["name"] == "winter" and f["season"]["day_of_season"] == 7
    assert f["season_change"] is not None
    assert f["same_day_last_year"]["avg"] == 3.0
    assert f["rank_in_30_days"]["warmest_high"] == 1
    assert "whole log" in str(f["warmest_for_days"])
    assert f["frosty_nights_in_a_row"] == 1
    assert f["forecast_next"]["high"] == 6.0
    json.dumps(f)       # goes to the model as JSON


def test_plain_review_without_ai(tmp_path):
    yday = TODAY - datetime.timedelta(days=1)
    t, s = log_days(TODAY - datetime.timedelta(days=40), yday)
    rv, _ = make(tmp_path, t, s, ai_source=False)
    rec = rv.write()
    assert rec["day"] == "2026-12-07"
    assert rec["by"]["source"] == "the app"
    assert "Monday 7 December" in rec["summary"]
    assert rec["points"]
    # Kept, and the website only gets the words.
    assert rv.review()["day"] == "2026-12-07"
    pub = rv.public()
    assert set(pub) == {"day", "headline", "summary", "points", "outlook"}


def test_ai_review_uses_facts_and_falls_back(tmp_path, monkeypatch):
    t, s = log_days(TODAY - datetime.timedelta(days=20), TODAY - datetime.timedelta(days=1))
    rv, _ = make(tmp_path, t, s)
    seen = {}

    def chat(src, system, prompt, **k):
        seen["prompt"], seen["purpose"] = prompt, k.get("purpose")
        return '```json\n{"headline": "Mild and bright", "summary": "A mild day.", "points": ["Warmer than last week"], "outlook": ""}\n```'
    monkeypatch.setattr(ai, "chat", chat)
    rec = rv.write()
    assert rec["headline"] == "Mild and bright" and rec["by"]["model"] == "m"
    assert '"day":"2026-12-07"' in seen["prompt"] and seen["purpose"] == "Weather review"

    monkeypatch.setattr(ai, "chat", lambda *a, **k: "not json at all")
    rec = rv.write()
    assert rec["by"]["source"] == "the app" and "wasn't readable" in rec["note"]

    def boom(*a, **k):
        raise ai.AIError("offline")
    monkeypatch.setattr(ai, "chat", boom)
    rec = rv.write()
    assert "offline" in rec["note"] and rec["summary"]
    assert len(rv.reviews()) == 1       # rewriting a day replaces it


def test_nightly_tick_once_a_day(tmp_path):
    t, s = log_days(TODAY - datetime.timedelta(days=10), TODAY - datetime.timedelta(days=1))
    rv, _ = make(tmp_path, t, s, ai_source=False)
    assert rv.tick(datetime.datetime(2026, 12, 8, 0, 10)) is None          # before 00:30
    assert rv.tick(datetime.datetime(2026, 12, 8, 0, 31))["day"] == "2026-12-07"
    assert rv.tick(datetime.datetime(2026, 12, 8, 9, 0)) is None           # already done
    rv.save_settings({"enabled": False})
    assert rv.tick(datetime.datetime(2026, 12, 9, 1, 0)) is None
    with pytest.raises(ValueError):
        rv.save_settings({"time": "25:00"})


def test_ask_answers_from_the_log(tmp_path, monkeypatch):
    t, s = log_days(datetime.date(2025, 9, 1), TODAY - datetime.timedelta(days=1))
    rv, _ = make(tmp_path, t, s)
    seen = {}

    def chat(src, system, prompt, **k):
        seen["prompt"] = prompt
        return "It was colder last autumn."
    monkeypatch.setattr(ai, "chat", chat)
    job = rv.ask("Was last autumn colder?", [("earlier q", "earlier a")])
    for _ in range(100):
        if job["done"]:
            break
        time.sleep(0.02)
    assert job["answer"] == "It was colder last autumn."
    p = seen["prompt"]
    assert "Seasons" in p and "autumn 2025" in p and "winter 2026/27" in p
    assert "Month by month" in p and "2026-11:" in p
    assert "Question: Was last autumn colder?" in p and "earlier q" in p


def test_website_shows_only_the_review(tmp_path):
    t, s = log_days(TODAY - datetime.timedelta(days=10), TODAY - datetime.timedelta(days=1))
    rv, hub = make(tmp_path, t, s, ai_source=False)
    hub.weather_review = rv
    rv.write()
    rec = rv.review()
    assert "facts" in rec
    d = pw.build(hub, dict(pw.DEFAULTS), now=datetime.datetime(2026, 12, 8, 9, 0))
    assert d["review"]["summary"] == rec["summary"]
    assert "facts" not in d["review"] and "by" not in d["review"]
    rv.save_settings({"website": False})
    assert pw.build(hub, dict(pw.DEFAULTS), now=datetime.datetime(2026, 12, 8, 9, 0))["review"] is None


def test_routes(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    t, s = log_days(TODAY - datetime.timedelta(days=10), TODAY - datetime.timedelta(days=1))
    rv, hub = make(tmp_path, t, s)
    hub.weather_review = rv
    monkeypatch.setattr(ai, "chat", lambda *a, **k: "Answer.")
    app = FastAPI()
    wa.add_routes(app, hub)
    c = TestClient(app)
    j = c.get("/api/weather/review").json()
    assert j["review"] is None and j["settings"]["time"] == "00:30" and j["sources"][0]["id"] == "s1"
    assert c.post("/api/weather/review/write", json={}).json()["writing"] == "2026-12-07"
    for _ in range(100):
        if not rv.writing:
            break
        time.sleep(0.02)
    j = c.get("/api/weather/review").json()
    assert j["review"]["day"] == "2026-12-07" and "facts" not in j["review"] and j["days"] == ["2026-12-07"]
    assert c.put("/api/weather/review/settings", json={"time": "nope"}).status_code == 400
    job = c.post("/api/weather/ask", json={"q": "Is it cold?"}).json()
    for _ in range(100):
        r = c.get("/api/weather/ask/" + job["id"]).json()
        if r["done"]:
            break
        time.sleep(0.02)
    assert r["answer"] == "Answer."
    assert c.post("/api/weather/ask", json={"q": ""}).status_code == 400
