"""The Beer Fridge page of the public weather website: what strangers see, and what they can't."""
import datetime as dt
import json
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fridge_app import make  # noqa: E402

from camhub import fridgebar, publicfridge  # noqa: E402
from camhub import publicweather as pw  # noqa: E402

DAY = 86400


@pytest.fixture
def web(tmp_path):
    hub, clock = make(tmp_path, days=10)
    bf = hub.beer_fridge
    bf.add_beer({"name": "Peroni", "count": 6})
    for i in range(3):                                  # today: three openings, strangers mustn't see them
        bf._log(int(clock[0]) - i * 3600, "opened", {"temp": 5})
    for i in range(4):                                  # nine days ago
        bf._log(int(clock[0]) - 9 * DAY - i * 3600, "opened", {"temp": 5})
    hub.fridge_app.update_settings({"fridge_lat": 53.761234, "fridge_lon": -2.701234, "ai_source": "secret-source"})
    site = pw.PublicWeather(hub)
    return hub, clock, site, TestClient(pw.make_app(site))


def ask(c, q, **kw):
    r = c.post("/api/beer-fridge/ask", json={"q": q, **kw})
    assert r.status_code == 200, r.text
    for _ in range(100):
        j = c.get("/api/beer-fridge/ask/" + r.json()["id"]).json()
        if j["done"]:
            return j
        time.sleep(0.02)
    raise AssertionError("no answer")


def test_page_and_link(web):
    hub, clock, site, c = web
    assert "data-public" in c.get("/beer-fridge").text and 'id="fridge-link"' in c.get("/").text
    for f in publicfridge.FILES:
        assert c.get("/beer-fridge-files/" + f).status_code == 200
    for f in ("app.js", "index.html", "..%2fserver.py"):
        assert c.get("/beer-fridge-files/" + f).status_code == 404
    b = c.get("/api/weather.json").json()["beer_fridge"]
    assert b["temperature"] == 4.0 and b["score"] >= 75 and b["ask"] is True
    site.update({"fridge": False})
    assert c.get("/api/weather.json").json()["beer_fridge"] is None
    for p in ("/beer-fridge", "/api/beer-fridge", "/api/beer-fridge/history", "/api/beer-fridge/ask"):
        assert c.get(p).status_code == 404
    assert c.post("/api/beer-fridge/ask", json={"q": "hi"}).status_code == 404


def test_everything_shows_but_nothing_private(web):
    hub, clock, site, c = web
    d = c.get("/api/beer-fridge").json()
    assert d["temps"]["fridge"] == 4.0 and d["compressor"]["last24"]["runs"] >= 35 and d["stock"][0]["name"] == "Peroni"
    assert d["matrix"]["rows"] and d["recommend"] and d["achievements"] and d["index"]["score"]
    raw = json.dumps(d)
    for secret in ("53.76", "secret-source", "http://x", '"f1"', "settings", "readings", "alerts", "notes", "where", '"door": true', '"door": false'):
        assert secret not in raw, secret
    # Doors are a week behind: the four old ones, not today's three.
    assert d["doors"]["all_time"] == 4 and d["doors"]["last"] is None
    assert d["doors"]["as_of"] == dt.date.fromtimestamp(clock[0] - 7 * DAY).isoformat()
    h = c.get("/api/beer-fridge/history?period=day").json()
    assert h["series"]["fridge"] and h["doors_hidden"] and h["doors_total"] == 0 and h["drunk"] == 0
    old = c.get("/api/beer-fridge/history?period=day&offset=-9").json()
    assert old["doors_total"] == 4 and not old["doors_hidden"]
    assert hub.fridge_app.history("day")["doors_total"] == 3     # the owner's own app is unchanged
    assert c.get("/api/beer-fridge/history?period=year&offset=-99999").json()["offset"] == -10
    site.update({"fridge_live": True, "fridge_stock": False})
    d = c.get("/api/beer-fridge").json()
    assert d["doors"]["today"] == 3 and d["doors"]["all_time"] == 7 and "as_of" not in d["doors"]
    assert d["stock"] == [] and d["stock_total"] is None and "Peroni" not in json.dumps(d)


def test_a_reading_kept_off_the_website_stays_off(web):
    hub, clock, site, c = web
    next(r for r in hub.config.data["extra_readings"] if r["id"] == "g1")["public"] = False
    site.forget()
    d = c.get("/api/beer-fridge").json()
    assert d["temps"]["garage"] is None and d["h24"]["garage"] == [] and not d["has"]["garage"]
    assert "garage" not in d["range24"] and not any("garage is" in f for f in d["facts"])
    h = c.get("/api/beer-fridge/history?period=week").json()
    assert h["series"]["garage"] == [] and "garage" not in h["stats"]
    next(r for r in hub.config.data["extra_readings"] if r["id"] == "f1")["public"] = False
    assert c.get("/beer-fridge").status_code == 404


def test_ask_changes_nothing(web):
    hub, clock, site, c = web
    assert "Hands off" in ask(c, "I'm having a Peroni")["answer"]
    assert hub.beer_fridge.stock()[0]["count"] == 6
    a = ask(c, "How many times was the door opened today?")["answer"]
    assert "4 times" in a and "week behind" in a
    assert "Peroni" in ask(c, "What's in the fridge?")["answer"]
    assert "Campari" in ask(c, "How do I make a negroni?")["answer"] and "banknote" in ask(c, "Is my door seal ok?")["answer"]
    site.update({"fridge_stock": False})
    assert "Peroni" not in ask(c, "What's in the fridge?")["answer"]
    # Only the page's own JSON, not too long, and nothing else can be sent anywhere.
    assert c.post("/api/beer-fridge/ask", content='{"q":"x"}', headers={"Content-Type": "text/plain"}).status_code == 415
    assert c.post("/api/beer-fridge/ask", json={"q": "x" * 20000}).status_code == 413
    assert c.post("/api/beer-fridge", json={}).status_code == 405
    assert c.post("/api/beer-fridge/ask/", json={"q": "x"}).status_code == 405
    assert c.put("/api/beer-fridge/ask", json={"q": "x"}).status_code == 405


def test_ask_limits_and_ai(web, monkeypatch):
    hub, clock, site, c = web
    hub.config.data["ai"] = {"sources": [{"id": "s1", "name": "My AI", "kind": "openai", "model": "gpt"}]}
    calls = []

    def fake(src, system, prompt, **k):
        calls.append((system, prompt, k["purpose"]))
        if len(calls) == 1:
            return '{"tool": "pour", "args": {"beer": "Peroni"}}'
        if len(calls) == 2:
            return '{"answer": "Cheers, love."}'
        raise fridgebar.ai.AIError("secret key trouble")
    monkeypatch.setattr(fridgebar.ai, "chat", fake)
    site.update({"fridge_ask_daily": 2})
    ask(c, "Pour me one of those")                       # tries to pour: not a tool here
    assert hub.beer_fridge.stock()[0]["count"] == 6
    assert "public website" in calls[0][0] and "- pour(" not in calls[0][0] and calls[0][2] == "Ask the fridge (website)"
    n = len(calls)
    j = ask(c, "What should I drink?")
    assert j["answer"] and "secret" not in json.dumps(j) and "My AI" not in json.dumps(j)
    n = len(calls)
    assert ask(c, "What should I drink?")["answer"] and len(calls) == n      # past the daily limit: plain rules
    codes = [c.post("/api/beer-fridge/ask", json={"q": "hello"}).status_code for _ in range(12)]
    assert codes[0] == 200 and codes[-1] == 429
    # The owner's bartender still pours.
    assert "pour" in hub.fridge_bar.tools
