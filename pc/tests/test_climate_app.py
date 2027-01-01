"""The Room Climate app (climateapp.py): bringing rooms, garden and garage together, mould and
window advice, insights and the made-up example.  Run:  python -m pytest tests"""
import datetime as dt
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from camhub.climate import Climate  # noqa: E402
from camhub.climateapp import ClimateApp, add_routes, dew_point, mould, trend, water  # noqa: E402
from camhub.extras import Extras  # noqa: E402
from test_rooms import KITCHEN, LOUNGE, two_rooms  # noqa: E402

NOW = dt.datetime(2027, 1, 20, 15, 0).timestamp()


def house(tmp_path, garden=True):
    d, hub, _, clock = two_rooms(tmp_path)
    clock.t = NOW
    hub.doors = d
    hub.climate = hub.extras = hub.home_links = None
    if garden:
        hub.home_links = SimpleNamespace(data={"devices": [{"id": "g", "kind": "sonoff", "host": "1.2.3.4", "name": "Garden"}]},
                                         device=lambda i: None)
        hub.climate = Climate(hub, folder=str(tmp_path / "stats"), clock=clock)
        hub.config.data["extra_readings"] = [
            {"id": "f", "name": "Beer fridge", "url": "http://x", "path": "current.fridge", "unit": "°C"},
            {"id": "a", "name": "Garage", "url": "http://x", "path": "current.garage", "unit": "°C"},
            {"id": "p", "name": "Pond level", "url": "http://x", "path": "", "unit": "cm"}]
        hub.extras = Extras(hub, folder=str(tmp_path / "stats"), clock=clock)
        hub.extras.latest = {"a": {"t": int(NOW), "value": 8.04}, "f": {"t": int(NOW), "value": 4}}
    return ClimateApp(hub, clock), hub, clock


def fill(hub, lounge=(20, 50), kitchen=(18, 82), garden=(4, 85), days=2):
    times = range(int(NOW) - days * 86400, int(NOW) + 1, 600)
    for dev, (t, h) in ((LOUNGE, lounge), (KITCHEN, kitchen)):
        hub.doors.rooms.db.executemany("INSERT INTO climate VALUES (?,?,?,?,NULL)", [(x, dev, t, h) for x in times])
        hub.doors.rooms.latest[dev] = {"t": NOW, "temperature": t, "humidity": h}
    if hub.climate:
        hub.climate.db.executemany("INSERT INTO climate VALUES (?,'g',?,?,NULL)", [(x, *garden) for x in times])
        hub.climate.latest["g"] = {"t": int(NOW), "temperature": garden[0], "humidity": garden[1], "on": False, "name": "Garden"}
        hub.extras.db.executemany("INSERT INTO readings VALUES (?,'a',8)", [(x,) for x in times])


def test_damp_air_sums():
    assert dew_point(20, 50) == pytest.approx(9.3, abs=.1)
    assert water(20, 50) == pytest.approx(8.6, abs=.1)
    assert mould(20, 50, 4) == ("low", 64)
    assert mould(18, 82, 4)[0] == "high"
    assert mould(20, 70) == ("watch", None) and mould(20, None) == (None, None)


def test_trend():
    pts = [{"t": t * 300, "temperature": 18 + t / 10} for t in range(24)]
    assert trend(pts) == 1.2
    assert trend(pts[:3]) is None and trend([]) is None


def test_places_from_every_source(tmp_path):
    app, hub, _ = house(tmp_path)
    fill(hub)
    s = app.summary()
    assert [(p["name"], p["kind"]) for p in s["places"]] == [("Kitchen", "room"), ("Living room", "room"), ("Garage", "other"), ("Garden", "garden")]
    kitchen, lounge, garage, garden = s["places"]
    assert kitchen["mould"] == "high" and lounge["mould"] == "low" and garage["humidity"] is None and garage["temperature"] == 8.0
    assert garage["low"] == 8 and len(garden["day"]) > 20 and kitchen["trend"] == 0
    assert s["house"]["warmest"]["name"] == "Living room" and s["house"]["rooms"] == 2
    titles = [n["title"] for n in s["notes"]]
    assert titles == ["Mould could grow in the kitchen", "Open a window in the kitchen"]
    # The extras' own tables are untouched by the view the graphs read.
    assert hub.extras.history("a")


def test_no_window_advice_when_outside_is_damper_or_unknown(tmp_path):
    app, hub, _ = house(tmp_path)
    fill(hub, kitchen=(18, 65), garden=(19, 95))
    assert [n["title"] for n in app.summary()["notes"]] == ["Keep the windows shut for now"]
    hub.climate.latest["g"]["t"] -= 7200
    notes = app.summary()["notes"]
    assert [n["title"] for n in notes] == ["Not heard from lately: Garden"]


def test_works_with_nothing_set_up(tmp_path):
    app, hub, _ = house(tmp_path, garden=False)
    hub.doors.settings["sensors"].clear()
    s = app.summary()
    assert s["places"] == [] and s["house"] is None and s["notes"] == []
    assert app.history(24)["places"] == [] and app.insights(7)["places"] == []


def test_a_sensor_with_no_reading_yet(tmp_path):
    app, hub, _ = house(tmp_path, garden=False)
    s = app.summary()
    assert [p["temperature"] for p in s["places"]] == [None, None] and s["house"] is None and s["notes"] == []


def test_history_and_insights(tmp_path):
    app, hub, _ = house(tmp_path)
    fill(hub)
    h = app.history(24)
    assert h["live"] and h["first"] == int(NOW) - 2 * 86400 and len(h["places"]) == 4
    assert h["places"][0]["points"][-1][1:3] in ([20.0, 50.0], [18.0, 82.0])
    old = app.history(24, int(NOW) - 86400)
    assert not old["live"] and max(p[0] for p in old["places"][0]["points"]) <= NOW - 86400
    assert app.history(8760)["daily"]
    k, l = app.insights(7)["places"][:2]
    assert (k["name"], k["damp"], k["comfy"]) == ("Kitchen", 100, 0)
    assert (l["name"], l["damp"], l["comfy"], l["overnight"]) == ("Living room", 0, 100, 0.0)


def test_example_never_mixes_with_real_readings(tmp_path):
    app, hub, _ = house(tmp_path)
    s = app.summary(example=True)
    assert s["example"] and len(s["places"]) == 7 and s["house"]["rooms"] == 5
    assert app.insights(30, example=True)["places"][0]["overnight"] is not None
    assert [p["name"] for p in app.summary()["places"]] == ["Kitchen", "Living room", "Garage"]
    assert hub.doors.rooms.db.execute("SELECT COUNT(*) FROM climate").fetchone()[0] == 0
    with pytest.raises(KeyError):
        app.live.graph("ex1", 24)


def test_routes(tmp_path):
    app, hub, _ = house(tmp_path)
    hub.climate_app = app
    web = FastAPI()
    add_routes(web, hub)
    c = TestClient(web)
    assert c.get("/api/climateapp").json()["places"]
    assert c.get("/api/climateapp/history?hours=168&example=1").json()["hours"] == 168
    assert c.get("/api/climateapp/insights?days=30").status_code == 200
    assert c.get("/api/climateapp/history?end=99999999999999").status_code == 200
