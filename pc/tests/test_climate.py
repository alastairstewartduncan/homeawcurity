"""Garden temperature log and frost alerts.  Run:  python -m pytest tests"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub.climate import Climate, clean_settings  # noqa: E402
from test_homelinks import drain, setup  # noqa: E402


class Health:
    def __init__(self):
        self.calls = []

    def _raise(self, key, kind, cam, title, msg):
        self.calls.append(("raise", key, title, msg))

    def _clear(self, key, title=None, message=None, quiet=False):
        self.calls.append(("clear", key, title))


def make(tmp_path, readings, frost_switch=""):
    devices = [{"id": "s1", "kind": "sonoff", "name": "Garden", "host": "192.168.0.7", "mode": "lan",
                "device_key": "K"},
               {"id": "d1", "kind": "webhook", "name": "Hook", "url": "http://x"}]
    links, calls, _, _ = setup(tmp_path, [], devices)
    hub = links.hub
    hub.home_links = links
    hub.health = Health()
    published = []
    hub.events.publish = lambda e: published.append(e)
    now = [1_800_000_000]
    it = iter(readings)
    cl = Climate(hub, folder=str(tmp_path / "stats"), clock=lambda: now[0], reader=lambda d: next(it))
    if frost_switch:
        cl.update_settings({"frost_switch": frost_switch})
    return cl, hub, calls, published, now


def test_readings_are_logged_and_graphed(tmp_path):
    rs = [{"on": True, "temperature": 5.0 + i * 0.1, "humidity": 80} for i in range(20)]
    cl, hub, _, _, now = make(tmp_path, rs)
    for _ in range(12):
        cl.sample()
        now[0] += 300
    # Before writing to disk, the graph still shows them.
    assert len(cl.history("s1", 24)["points"]) == 12
    cl.flush()
    assert cl._buffer == []
    h = cl.history("s1", 24)
    assert len(h["points"]) == 12 and h["min"] == 5.0 and h["max"] == 6.1
    # The week view is averaged into half hours.
    assert len(cl.history("s1", 168)["points"]) <= 3
    s = cl.summary(24)
    assert s["sensors"][0]["name"] == "Garden" and s["sensors"][0]["latest"]["temperature"] == 6.1
    assert [x["id"] for x in s["switches"]] == ["s1"]


def test_frost_alert_once_and_clears_when_warmer(tmp_path):
    temps = [3.0, 1.5, 0.5, 2.5, 3.2]
    cl, hub, calls, published, _ = make(tmp_path, [{"temperature": t} for t in temps], frost_switch="s1")
    for _ in temps:
        cl.sample()
    raised = [c for c in hub.health.calls if c[0] == "raise"]
    assert len(raised) == 1 and "1.5°C" in raised[0][2] and "Garden has been switched on" in raised[0][3]
    assert [c[0] for c in hub.health.calls] == ["raise", "clear"]       # cleared at 3.2 (2 + 1)
    assert [e["type"] for e in published] == ["frost"]
    drain(cl.hub.home_links)
    assert [(c[0], c[1]) for c in calls] == [("s1", "on"), ("s1", "off")]


def test_settings():
    assert clean_settings({}) == {"frost_alert": True, "frost_below": 2.0, "frost_switch": ""}
    assert clean_settings({"frost_below": "-50"})["frost_below"] == -30.0
    try:
        clean_settings({"frost_below": "cold"})
        assert False
    except ValueError:
        pass


def test_frost_event_for_rules():
    from camhub.homelinks import event_keys

    assert event_keys({"type": "frost"}) == {"frost"}


def test_current_reading_for_home_screen(tmp_path):
    rs = [{"on": True, "temperature": t, "humidity": 70} for t in (4.0, 2.5, 6.0)]
    cl, hub, _, _, now = make(tmp_path, rs)
    assert cl.current() == []
    for _ in range(3):
        cl.sample()
        now[0] += 60
    c = cl.current()[0]
    assert c["name"] == "Garden" and c["temperature"] == 6.0 and c["humidity"] == 70
    assert c["low"] == 2.5 and c["high"] == 6.0 and c["age"] == 60 and c["frosty"] is False
    # After a restart it uses the last saved reading.
    cl.flush()
    cl.latest.clear()
    c = cl.current()[0]
    assert c["temperature"] == 6.0 and c["low"] == 2.5
    # Too old: nothing shown.
    cl.latest.clear()
    now[0] += 7 * 3600
    assert cl.current() == []


def test_month_year_and_going_back(tmp_path):
    import sqlite3  # noqa: F401
    cl, hub, _, _, now = make(tmp_path, [])
    t0 = now[0]
    # Two years of hourly readings, written straight to the log.
    rows = [(t0 - i * 3600, "s1", 5 + (i % 24) * 0.1, 80, None) for i in range(2 * 366 * 24)]
    cl.db.executemany("INSERT INTO climate VALUES (?,?,?,?,?)", rows)
    cl.db.commit()
    m = cl.history("s1", 720)
    assert not m["daily"] and 700 <= len(m["points"]) <= 1442
    y = cl.history("s1", 8760)
    assert y["daily"] and 364 <= len(y["points"]) <= 367
    p = y["points"][10]
    assert p["lo"] <= p["temperature"] <= p["hi"] and "day" in p
    # A year back: the same number of days, ending a year ago, and the earliest reading is known.
    back = cl.history("s1", 8760, end=t0 - 8760 * 3600)
    assert back["points"][-1]["t"] <= t0 - 8760 * 3600 + 86400
    assert back["first"] == min(r[0] for r in rows)
    s = cl.summary(8760, end=t0 - 8760 * 3600)
    assert s["live"] is False and s["end"] == t0 - 8760 * 3600 and s["hours"] == 8760
    assert cl.summary(24)["live"] is True


def test_extras_days_all_never_before_1971(tmp_path):
    from camhub.extras import EARLIEST, Extras
    import types
    hub = types.SimpleNamespace(config=types.SimpleNamespace(data={}, path=str(tmp_path / "config.json"), save=lambda: None))
    ex = Extras(hub, folder=str(tmp_path / "stats"))
    ex.db.execute("INSERT INTO readings VALUES (?,?,?)", (int(__import__("time").time()), "f", 4.0))
    days = ex.days("f", 100000)
    assert days and days[-1]["low"] == 4.0
    assert EARLIEST.year == 1971
