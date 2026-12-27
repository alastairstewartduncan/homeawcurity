"""The Beer Fridge app: drinkability and the drink matrix, compressor cycles from the fridge's
temperature, door statistics, history, notifications and Ask the fridge (without an AI)."""
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from camhub import fridgeapp, fridgebar  # noqa: E402
from camhub.beerfridge import BeerFridge  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.extras import Extras  # noqa: E402
from camhub.fridgeapp import FridgeApp, cycles, cycle_stats, score  # noqa: E402
from camhub.fridgebar import Bartender, pick_skills  # noqa: E402


class Events:
    def __init__(self):
        self.got = []

    def publish(self, e):
        self.got.append(e)


class Health:
    def _raise(self, *a, **k):
        pass

    def _clear(self, *a, **k):
        pass


class Hub:
    pass


def sawtooth(t0, minutes, off=25, on=10, lo=2.5, hi=5.0):
    """A fridge: warms slowly while resting, cools quickly while the compressor runs."""
    pts = []
    period = off + on
    for i in range(minutes):
        p = i % period
        v = lo + (hi - lo) * p / off if p < off else hi - (hi - lo) * (p - off) / on
        pts.append((t0 + i * 60, round(v, 2)))
    return pts


def make(tmp_path, now=dt.datetime(2026, 12, 21, 20, 0).timestamp(), days=3):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"server": {"port": 8080}, "cameras": [],
                             "extra_readings": [{"id": "f1", "name": "Beer fridge", "url": "http://x/fridge", "path": ""},
                                                {"id": "g1", "name": "Garage", "url": "http://x/garage", "path": ""}]}))
    hub = Hub()
    hub.config = Config(str(p))
    hub.events = Events()
    hub.health = Health()
    hub.cameras = {}
    clock = [now]
    hub.extras = Extras(hub, folder=str(tmp_path / "stats"), clock=lambda: clock[0], opener=lambda url: b"4")
    hub.beer_fridge = BeerFridge(hub, folder=str(tmp_path / "stats"), clock=lambda: clock[0])
    hub.fridge_app = FridgeApp(hub, folder=str(tmp_path / "stats"), clock=lambda: clock[0])
    hub.fridge_bar = Bartender(hub)
    start = int(now) - days * 86400
    rows = [(t, "f1", v) for t, v in sawtooth(start, days * 1440)]
    rows += [(t, "g1", 6.0 + (t % 7) / 10) for t, _ in sawtooth(start, days * 1440)]
    hub.extras.db.executemany("INSERT INTO readings VALUES (?,?,?)", rows)
    hub.extras.db.commit()
    hub.extras.latest = {"f1": {"t": int(now), "value": 4.0}, "g1": {"t": int(now), "value": 6.5}}
    return hub, clock


def test_score_and_words():
    assert score(4, 3, 5) == 100
    assert score(3, 3, 5) == 90
    assert score(1, 3, 5) == 66
    assert score(30, 3, 5) == 0
    assert fridgeapp.words_for(95) == "Perfect" and fridgeapp.words_for(5) == "Criminal"


def test_cycles_found_from_a_sawtooth():
    pts = sawtooth(0, 24 * 60)
    runs = cycles(pts)
    assert 38 <= len(runs) <= 42
    st = cycle_stats(runs, 24 * 3600)
    assert 8 <= st["avg_on"] <= 12
    assert 20 <= st["avg_off"] <= 28
    assert 22 <= st["duty"] <= 34
    assert st["kwh"] > 0


def test_gap_splits_and_noise_ignored():
    pts = sawtooth(0, 200) + sawtooth(200 * 60 + 3600, 200)
    assert all(r["on"] < 3600 for r in cycles(pts))
    flat = [(i * 60, 4.0 + (0.05 if i % 2 else 0)) for i in range(300)]
    assert cycles(flat) == []


def test_matrix_and_best_cellars():
    m = fridgeapp.matrix({"fridge": 4.0, "garage": 11.0, "garden": 1.0})
    assert len(m["rows"]) == len(fridgeapp.DRINKS) and len(m["rows"][0]["scores"]) == len(fridgeapp.MATRIX_TEMPS)
    best = {b["key"]: b for b in fridgeapp.best_cellars({"fridge": 4.0, "garage": 11.0, "garden": 1.0})}
    assert best["lager"]["cellar"] == "fridge"
    assert best["stout"]["cellar"] == "garage" and "beats the fridge" in best["stout"]["line"]


def test_recommend_prefers_stock():
    rec = fridgeapp.recommend(4.0, 10, [{"name": "Guinness", "style": "stout", "count": 4}], n=21)
    keys = [r["key"] for r in rec]
    assert keys.index("stout") < keys.index("red_wine")
    assert rec[0]["score"] >= 75


def test_summary_history_and_routes(tmp_path):
    hub, clock = make(tmp_path)
    bf = hub.beer_fridge
    bf.add_beer({"name": "Peroni", "count": 6})
    for i in range(5):
        bf._log(int(clock[0]) - i * 3600, "opened", {"temp": 5})
    fa = hub.fridge_app
    assert fa.fill_cycle_days() >= 2
    s = fa.summary()
    assert s["temps"]["fridge"] == 4.0 and s["drinkability"]["score"] >= 75
    assert s["doors"]["today"] >= 1 and s["doors"]["all_time"] == 5
    assert s["compressor"]["last24"]["runs"] >= 35
    assert 0 < s["index"]["score"] <= 1000 and s["index"]["title"]
    assert any(a["got"] for a in s["achievements"])
    for period in ("day", "week", "month", "year"):
        h = fa.history(period)
        assert h["series"]["fridge"], period
        assert h["stats"]["fridge"]["low"] <= h["stats"]["fridge"]["high"]
    assert fa.history("month")["compressor"]["runs"] >= 35
    app = FastAPI()
    fridgeapp.add_routes(app, hub)
    fridgebar.add_routes(app, hub)
    c = TestClient(app)
    assert c.get("/api/fridgeapp").status_code == 200
    assert c.get("/api/fridgeapp/history?period=week&offset=-1").status_code == 200
    assert c.get("/api/fridgeapp/widget").json()["temps"]["fridge"] == 4.0
    assert c.put("/api/fridgeapp/settings", json={"watts": 90, "bartender": "Barry<script>"}).json()["bartender"] == "Barryscript"
    assert c.put("/api/fridgeapp/settings", json={"beer_oclock_time": "25:00"}).status_code == 400
    assert c.get("/api/fridgeapp/ask").json()["source"] is None


def test_ask_without_ai_answers_and_pours(tmp_path):
    hub, clock = make(tmp_path)
    hub.beer_fridge.add_beer({"name": "Peroni", "count": 3})
    bar = hub.fridge_bar
    assert "Peroni" in bar.offline("what's in the fridge?")
    assert "door" in bar.offline("how many times was the door opened?").lower()
    assert "compressor" in bar.offline("is the compressor ok?").lower()
    out = bar.offline("I'm having a Peroni")
    assert "2 left" in out
    assert "Stout" in bar.offline("is the stout ready?")
    job = bar.start("what should I drink?")
    for _ in range(50):
        if job["done"]:
            break
        time.sleep(0.05)
    assert job["done"] and job["answer"]
    assert pick_skills("a guinness and a gin") == ["stout", "spirits"]


def test_ask_with_ai_uses_tools(tmp_path, monkeypatch):
    hub, clock = make(tmp_path)
    hub.config.data["ai"] = {"sources": [{"id": "s1", "name": "Test", "kind": "openai", "model": "m"}]}
    replies = iter(['{"tool": "doors", "args": {}}', '{"answer": "Opened 0 times today, love."}'])
    seen = []

    def fake_chat(src, system, prompt, **k):
        seen.append(prompt)
        return next(replies)
    monkeypatch.setattr(fridgebar.ai, "chat", fake_chat)
    job = {"id": "x", "question": "door?", "steps": [], "started": time.time(), "skills": []}
    hub.fridge_bar.answer(job, [])
    assert job["answer"] == "Opened 0 times today, love."
    assert "RESULT of doors" in seen[-1]


def test_notifications(tmp_path):
    hub, clock = make(tmp_path)
    bf = hub.beer_fridge
    fa = hub.fridge_app
    # Friday 17:30: beer o'clock (2026-12-25 is a Friday)
    clock[0] = dt.datetime(2026, 12, 25, 17, 30).timestamp()
    hub.extras.latest["f1"]["t"] = int(clock[0])
    bf.add_beer({"name": "Peroni", "count": 1})
    clock[0] += 30 * 60
    fa.tick()
    kinds = [e["kind"] for e in hub.events.got if e["type"] == "fridge_note"]
    assert "beer_oclock" in kinds and "ready" in kinds and "low" in kinds
    n = len(hub.events.got)
    fa.tick()
    assert len(hub.events.got) == n      # each only once
    assert fa.notes_log()[0]["title"]


def test_garage_found_next_to_the_fridge(tmp_path):
    """Only the fridge was added (current.fridge): the garage in the same answer is added once."""
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"server": {"port": 8080}, "cameras": [], "extra_readings": [
        {"id": "f1", "name": "Beer fridge", "url": "https://x/fridge-proxy.php", "path": "current.fridge"}]}))
    hub = Hub()
    hub.config = Config(str(p))
    answer = json.dumps({"current": {"fridge": 4.5, "garage": 10.9}, "history": []}).encode()
    hub.extras = Extras(hub, folder=str(tmp_path / "stats"), opener=lambda url: answer)
    hub.beer_fridge = BeerFridge(hub, folder=str(tmp_path / "stats"))
    hub.extras.read_all()
    g = hub.beer_fridge.reading("garage")
    assert g and g["path"] == "current.garage" and g["url"] == "https://x/fridge-proxy.php"
    assert hub.extras.latest[g["id"]]["value"] == 10.9
    assert hub.beer_fridge.reading("fridge")["id"] == "f1"
    hub.extras.remove(g["id"])
    hub.extras.read_all()
    assert len(hub.extras.readings) == 1      # removed stays removed


def test_garage_found_by_its_path(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"server": {"port": 8080}, "cameras": [], "extra_readings": [
        {"id": "f1", "name": "Beer fridge", "url": "https://x/p", "path": "current.fridge"},
        {"id": "g1", "name": "ESP32 two", "url": "https://x/p", "path": "current.garage"}]}))
    hub = Hub()
    hub.config = Config(str(p))
    hub.extras = Extras(hub, folder=str(tmp_path / "stats"), opener=lambda url: b"4")
    hub.beer_fridge = BeerFridge(hub, folder=str(tmp_path / "stats"))
    assert hub.beer_fridge.reading("garage")["id"] == "g1"


def test_fridge_location(tmp_path):
    hub, _ = make(tmp_path)
    fa = hub.fridge_app
    assert fa.where() is None
    hub.area = type("A", (), {"settings": {"lat": 53.8, "lon": -2.6, "postcode": "PR1 1AA"}})()
    assert fa.where()["source"] == "postcode"
    fa.update_settings({"fridge_lat": 53.80001, "fridge_lon": -2.60001})
    assert fa.where() == {"lat": 53.80001, "lon": -2.60001, "source": "set"}
    fa.update_settings({"fridge_lat": None, "fridge_lon": None})
    assert fa.where()["source"] == "postcode"
    import pytest
    with pytest.raises(ValueError):
        fa.update_settings({"fridge_lat": 200, "fridge_lon": 0})


def test_barry_becomes_claire_once(tmp_path):
    hub, clock = make(tmp_path)
    fa = hub.fridge_app
    assert fa.cfg["bartender"] == "Claire" and hub.fridge_bar.name == "Claire"
    hub.config.data["fridge_app"] = {"bartender": "Barry"}               # settings saved before the change
    assert FridgeApp(hub, folder=str(tmp_path / "stats")).cfg["bartender"] == "Claire"
    fa.update_settings({"bartender": "Barry"})                           # chosen again: it stays
    assert FridgeApp(hub, folder=str(tmp_path / "stats")).cfg["bartender"] == "Barry"
    hub.config.data["fridge_app"] = {"bartender": "Doris"}
    assert FridgeApp(hub, folder=str(tmp_path / "stats")).cfg["bartender"] == "Doris"


def test_claire_knows_cocktails_fridges_and_bars(tmp_path):
    hub, clock = make(tmp_path)
    bar = hub.fridge_bar
    assert "Campari" in bar.offline("make me a negroni")
    assert "coffee liqueur" in bar.offline("espresso martini please") and "vermouth" in bar.offline("a martini")
    assert "having a" in bar.offline("what cocktail should I have?")
    assert "seal" in bar.offline("how do I check the door seal?") and "Defrost" in bar.offline("when should I defrost it?")
    assert "compressor runs" in bar.offline("is the compressor ok?")          # still the real numbers
    assert "cocktails" in pick_skills("best cocktail?")
    assert "bars" in pick_skills("how do I stock a home bar?") and "fridges" in pick_skills("my fridge seal is loose")
