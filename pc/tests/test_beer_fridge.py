"""The beer fridge and garage: door-left-open and warm alerts, records, the beer stock, pint of the
day, the Alexa answers and the website card."""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from camhub import alexa, beerfridge, pint  # noqa: E402
from camhub.beerfridge import BeerFridge, Watch  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.extras import Extras  # noqa: E402


class Events:
    def __init__(self):
        self.got = []

    def publish(self, e):
        self.got.append(e)


class Health:
    def __init__(self):
        self.problems = {}
        self.cleared = []

    def _raise(self, key, kind, cam, title, msg, extra=None):
        self.problems.setdefault(key, {"kind": kind, "title": title, "message": msg})

    def _clear(self, key, title=None, message=None, quiet=False):
        if self.problems.pop(key, None) is not None:
            self.cleared.append((key, title))


class Hub:
    pass


def make(tmp_path, start=dt.datetime(2026, 12, 8, 18, 0).timestamp()):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"server": {"port": 8080}, "cameras": []}))
    hub = Hub()
    hub.config = Config(str(p))
    hub.events = Events()
    hub.health = Health()
    hub.cameras = {}
    clock = [start]
    vals = {"fridge": b"4.0", "garage": b"9.0"}
    hub.extras = Extras(hub, folder=str(tmp_path / "stats"), clock=lambda: clock[0],
                        opener=lambda url: vals["garage" if "garage" in url else "fridge"])
    hub.beer_fridge = BeerFridge(hub, folder=str(tmp_path / "stats"), clock=lambda: clock[0])
    return hub, clock, vals


S = dict(beerfridge.DEFAULTS)


def feed(w, pts, t0=0):
    out = []
    for i, v in enumerate(pts):
        out += w.add(t0 + i * 60, v, S)
    return out


def test_quick_open_is_counted_but_not_an_alert():
    w = Watch()
    got = feed(w, [4.0] * 20 + [6.5, 6.0, 4.8, 4.2, 4.1] + [4.0] * 5)
    kinds = [(k, on) for k, on, _ in got]
    assert ("opened", True) in kinds and ("shut", True) in kinds
    assert not any(k == "door" for k, _ in kinds)


def test_door_left_open_alerts_then_clears():
    w = Watch()
    got = feed(w, [4.0] * 20 + [6.0, 7.0, 7.6, 8.0, 8.3, 8.5, 8.7, 8.8])
    door = [i for k, on, i in got if k == "door" and on]
    assert door and door[0]["base"] == 4.0 and door[0]["minutes"] >= 5
    assert w.flags["door"]
    got = feed(w, [7.0, 5.5, 4.4], t0=28 * 60)
    assert ("door", False) in [(k, on) for k, on, _ in got] and not w.flags["door"]


def test_slow_compressor_cycle_is_not_the_door():
    w = Watch()
    pts = [3.0 + 0.1 * (i % 25) for i in range(120)]     # 3.0 up to 5.4 over 25 minutes, again and again
    assert not [k for k, _, _ in feed(w, pts) if k in ("opened", "door")]


def test_warm_and_cold():
    w = Watch()
    got = feed(w, [9.0] * 22)
    assert [i for k, on, i in got if k == "warm" and on][0]["minutes"] >= 20
    got = feed(w, [6.5], t0=22 * 60)
    assert ("warm", False) in [(k, on) for k, on, _ in got]
    w2 = Watch()
    assert not [k for k, _, _ in feed(w2, [4.0, -1.5]) if k == "cold"]   # one odd reading isn't enough
    assert ("cold", True) in [(k, on) for k, on, _ in feed(w2, [-1.5], t0=120)]


def test_alerts_reach_health_and_rules(tmp_path):
    hub, clock, vals = make(tmp_path)
    ex, bf = hub.extras, hub.beer_fridge
    ex.add({"name": "Beer fridge", "url": "https://x/fridge-proxy.php"})
    ex.add({"name": "Garage", "url": "https://x/garage"})
    for v in [4.0] * 15 + [6.5, 7.5, 8.0, 8.2, 8.4, 8.5, 8.6, 8.7]:
        clock[0] += 60
        vals["fridge"] = str(v).encode()
        ex.read_all()
        bf.check()
    assert "fridge:door" in hub.health.problems
    assert "door left open" in hub.health.problems["fridge:door"]["title"]
    ev = [e for e in hub.events.got if e.get("type") == "fridge"]
    assert ev and ev[0]["what"] == "door"
    from camhub.homelinks import describe, event_keys
    assert "fridge" in event_keys(ev[0]) and describe(ev[0]).startswith("Beer fridge")
    s = bf.summary()
    assert s["fridge"]["state"]["door"] and s["openings"]["today"] == 1
    assert s["fridge"]["records"]["highest"]["high"] == 8.7 and s["garage"]["now"] == 9.0
    assert s["fridge"]["url"].endswith("fridge-proxy.php")
    # Shut again: the alert clears.
    for v in [6.0, 4.4]:
        clock[0] += 60
        vals["fridge"] = str(v).encode()
        ex.read_all()
        bf.check()
    assert "fridge:door" not in hub.health.problems and hub.health.cleared
    # The garage near freezing only alerts when turned on.
    vals["garage"] = b"0.5"
    clock[0] += 60
    ex.read_all()
    bf.check()
    assert "garage:cold" not in hub.health.problems
    bf.update_settings({"garage_alert": True})
    clock[0] += 60
    ex.read_all()
    bf.check()
    assert "garage:cold" in hub.health.problems


def test_stock_add_take_and_routes(tmp_path):
    hub, clock, _ = make(tmp_path)
    app = FastAPI()
    beerfridge.add_routes(app, hub)
    c = TestClient(app)
    b = c.post("/api/fridge/stock", json={"name": "Camden Hells", "count": 4, "abv": "4.6%"}).json()
    assert b["style"] == "lager" and b["abv"] == 4.6 and b["count"] == 4
    c.post("/api/fridge/stock", json={"name": "camden hells", "count": 2})       # same beer: topped up
    g = c.post("/api/fridge/stock", json={"name": "Guinness Draught", "count": 1}).json()
    assert g["style"] == "stout"
    assert [x["count"] for x in c.get("/api/fridge").json()["stock"] if x["name"] == "Camden Hells"] == [6]
    assert c.put(f"/api/fridge/stock/{g['id']}", json={"delta": -1}).json()["count"] == 0
    s = c.get("/api/fridge").json()
    assert [x["name"] for x in s["stock"]] == ["Camden Hells"] and s["out"][0]["name"] == "Guinness Draught"
    assert s["drunk"] == [{"name": "Guinness Draught", "count": 1}]
    assert c.post("/api/fridge/stock", json={"name": ""}).status_code == 400
    assert c.put("/api/fridge/settings", json={"warm_above": "9.5"}).json()["warm_above"] == 9.5
    assert c.delete("/api/fridge/stock/nope").status_code == 404


def test_pint_of_the_day():
    stock = [{"name": "Camden Hells", "style": "lager", "count": 6, "abv": 4.6},
             {"name": "Guinness", "style": "stout", "count": 4, "abv": 4.2}]
    d = dt.date(2026, 12, 8)
    cold = pint.choose(stock, {"temp": 3.0, "wet": True, "fridge": 4.0}, d)
    assert cold["name"] == "Guinness" and cold["kind"] == "cold" and "sit out" in cold["serve"]
    hot = pint.choose(stock, {"temp": 26.0, "high": 27.0, "sunny": True, "fridge": 4.0}, d)
    assert hot["name"] == "Camden Hells" and "just right" in hot["serve"]
    assert pint.choose(stock, {"temp": 3.0}, d)["name"] == pint.choose(stock, {"temp": 3.0}, d)["name"]
    empty = pint.choose([], {"temp": 3.0}, d)
    assert empty["empty"] and empty["name"] is None and "shop" in empty["text"]


def test_website_hides_stock_unless_ticked(tmp_path):
    hub, clock, _ = make(tmp_path)
    bf = hub.beer_fridge
    bf.add_beer({"name": "Guinness", "count": 3})
    site = {"temperature": {"now": {"temperature": 4.0}}, "daylight": {"now": {"words": "Cloudy"}}, "forecast": []}
    p = bf.public(site)
    assert p["name"] == "Guinness" and "stock" not in p and "left" not in p
    bf.update_settings({"stock_on_website": True})
    assert bf.public(site)["stock"] == [{"name": "Guinness", "style": "Stout", "count": 3}]
    bf.update_settings({"pint_on_website": False})
    assert bf.public(site) is None


def test_alexa_beer_answers(tmp_path):
    hub, clock, vals = make(tmp_path)
    assert alexa.topic_of("what beer have I got") == "stock"
    assert alexa.topic_of("how many beers are left") == "stock"
    assert alexa.topic_of("what's the pint of the day") == "pint"
    assert alexa.topic_of("how cold is the beer fridge") == "fridge"
    assert "no beer" in alexa.answer(hub, "what beer have I got")["speech"].lower()
    hub.beer_fridge.add_beer({"name": "Camden Hells", "count": 5})
    hub.beer_fridge.add_beer({"name": "Guinness", "count": 1})
    a = alexa.answer(hub, "what beer have I got")["speech"]
    assert "6 beers" in a and "5 Camden Hells and 1 Guinness" in a and "Running low on Guinness" in a
    p = alexa.answer(hub, "what's the pint of the day")["speech"]
    assert p.startswith("Today's pint is the ")
    hub.extras.add({"name": "Beer fridge", "url": "http://x"})
    f = alexa.answer(hub, "how cold is the beer")["speech"]
    assert "4 degrees" in f and "6 beers in it" in f


def test_widget(tmp_path):
    hub, clock, vals = make(tmp_path)
    ex, bf = hub.extras, hub.beer_fridge
    ex.add({"name": "Beer fridge", "url": "https://x/fridge-proxy.php"})
    ex.add({"name": "Garage", "url": "https://x/garage"})
    for _ in range(5):
        clock[0] += 600
        ex.read_all()
        bf.check()
    app = FastAPI()
    beerfridge.add_routes(app, hub)
    c = TestClient(app)
    c.post("/api/fridge/stock", json={"name": "Camden Hells", "count": 4})
    w = c.get("/api/fridge/widget").json()
    assert w["fridge"]["now"] == 4.0 and w["fridge"]["low"] == 4.0 and w["fridge"]["h24"]
    assert w["garage"]["now"] == 9.0 and w["bottles"] == 4 and w["kinds"] == 1
    assert w["pint"]["name"] == "Camden Hells" and len(w["openings"]["by_day"]) == 7
