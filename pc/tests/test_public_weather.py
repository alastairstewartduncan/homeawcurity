"""The public weather website and extra readings.  Run:  python -m pytest tests"""
import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import publicweather as pw  # noqa: E402
from camhub.extras import Extras, clean_reading, parse, pick  # noqa: E402
from test_alerts import make_config  # noqa: E402


class Hub:
    def __init__(self, config):
        self.config = config
        self.cameras = {}


class FakeWeather:
    def summary(self, days=30, device=None):
        return {
            "temperature": {"sensors": [{"id": "secret-device-id", "name": "Garden"}], "device": "secret-device-id",
                            "now": {"t": 1, "temperature": 3.21, "humidity": 80.4},
                            "today": {"day": "2026-12-08", "low": -1.0, "high": 4.0, "avg": 1.5, "hum": 80, "low_at": "06:00",
                                      "high_at": "14:00", "n": 10},
                            "days": [{"day": "2026-12-07", "low": 1.0, "high": 6.0, "avg": 3.0, "hum": 70}],
                            "records": None, "trend": {}, "months": []},
            "daylight": {"settings": {"camera": "front-cam-id"}, "cameras": [{"id": "front-cam-id", "name": "Front"}],
                         "now": {"light": True, "words": "Sunny", "since": 1, "latest": {"level": 140}},
                         "today": None, "days": [], "stats": None, "sun_today": {"sunrise": "07:52", "sunset": "15:52", "length": 480}},
            "noise": None,
        }


def test_settings_checked():
    cur = dict(pw.DEFAULTS)
    out = pw.clean_settings({"port": 8091, "title": "  My   weather ", "enabled": 1, "address": "https://Duncan.co.uk/x"}, cur)
    assert out["port"] == 8091 and out["title"] == "My weather" and out["enabled"] is True and out["address"] == "duncan.co.uk"
    assert pw.clean_settings({"port": 80}, cur)["port"] == 80
    for bad in ({"port": 8080}, {"port": 22}, {"port": "x"}, {"address": "a b"}, {"https_cert": "/no/such/file"}):
        with pytest.raises(ValueError):
            pw.clean_settings(bad, cur)
    with pytest.raises(ValueError):
        pw.clean_settings({"port": 8443}, cur, away_port=8443)
    assert pw.clean_settings({"title": ""}, cur)["title"] == pw.DEFAULTS["title"]


def test_limiter():
    t = [0.0]
    lim = pw.Limiter(per_minute=3, clock=lambda: t[0])
    assert all(lim.allow("a") for _ in range(3)) and not lim.allow("a") and lim.allow("b")
    t[0] = 61
    assert lim.allow("a")


def test_public_app_shows_only_the_weather(tmp_path):
    from fastapi.testclient import TestClient

    config, _ = make_config(tmp_path)
    hub = Hub(config)
    hub.weather = FakeWeather()
    site = pw.PublicWeather(hub)
    c = TestClient(pw.make_app(site))
    r = c.get("/")
    assert r.status_code == 200 and "Content-Security-Policy" in r.headers and "<script src=\"site.js\">" in r.text
    assert c.get("/site.js").status_code == 200 and c.get("/site.css").status_code == 200
    d = c.get("/api/weather.json").json()
    raw = json.dumps(d)
    assert d["temperature"]["now"]["temperature"] == 3.2 and d["daylight"]["now"]["words"] == "Sunny"
    for secret in ("secret-device-id", "front-cam-id", "settings", "password", "cameras"):
        assert secret not in raw
    # Nothing of the recorder can be reached, and nothing can be changed.
    for path in ("/api/clips", "/api/live/front.jpg", "/login", "/static/app.js", "/index.html", "/../config.json", "/api/weather"):
        assert c.get(path).status_code == 404, path
    assert c.post("/api/login", json={"password": "x"}).status_code == 405
    assert c.put("/api/weather.json").status_code == 405
    assert len(site.visits) == 1


def test_station_view_inside_the_app(tmp_path):
    """Weather tab > Station: the website's page and data from the app's own port, framed only by the app."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    config, _ = make_config(tmp_path)
    config.data.setdefault("public_weather", {})["noise"] = False   # the website hides noise; the app doesn't
    hub = Hub(config)
    hub.weather = FakeWeather()
    hub.public_weather = pw.PublicWeather(hub)
    app = FastAPI()
    pw.add_station_routes(app, hub)
    c = TestClient(app)
    r = c.get("/station/")
    assert r.status_code == 200 and r.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in r.headers["Content-Security-Policy"]
    # Every file the page asks for is relative, so it loads from /station/ as well as from the website's /.
    assert 'src="/' not in r.text and 'href="/' not in r.text
    for name in ("site.js", "site.css", "more.js", "fun.js", "fun.css", "pint.js", "pint.css", "logo.svg"):
        assert c.get("/station/" + name).status_code == 200, name
    assert c.get("/station/config.json").status_code == 404
    d = c.get("/station/api/weather.json").json()
    assert d["temperature"]["now"]["temperature"] == 3.2 and d["daylight"]["now"]["words"] == "Sunny"
    assert c.get("/station/sky/2026-12-08.mp4").status_code == 404


def test_insights():
    today = datetime.date(2026, 12, 8)
    days = []
    for i in range(30, 0, -1):
        d = today - datetime.timedelta(days=i)
        days.append({"day": d.isoformat(), "low": 2.0 if i != 3 else -1.5, "high": 8.0, "avg": 5.0})
    days.append({"day": today.isoformat(), "low": -3.0, "high": 12.0, "avg": 4.0})
    data = {"temperature": {"now": {"humidity": 97}, "today": days[-1], "records": {}, "trend": {"week_change": -1.2}},
            "days": days, "daylight": {}, "noise": {"stats": {"quietest_hour": 3, "loudest_hour": 17}}}
    txt = " | ".join(n["text"] for n in pw.insights(data, today, hour=16))
    assert "4.0° above the average" in txt
    assert "Frost today, down to -3.0°C" in txt
    assert "colder than last week" in txt and "Quietest around 03:00" in txt
    # In the morning the day's high isn't known yet, so it isn't compared.
    assert "above the average" not in " ".join(n["text"] for n in pw.insights(data, today, hour=8))
    assert pw.next_solstice(today) == (datetime.date(2026, 12, 21), "shortest")


def test_extra_readings(tmp_path):
    assert pick({"StatusSNS": {"DS18B20": {"Temperature": 4.5}}}, "StatusSNS.DS18B20.Temperature") == 4.5
    assert pick({"sensors": [{"t": "3.2 C"}]}, "sensors.0.t") == 3.2
    fridge = b'{"current":{"fridge":4.19,"garage":6.56,"pressure":null},"history":[{"ts":301,"fridge":4.19}]}'
    assert parse(fridge, "current.fridge") == 4.19 and parse(fridge, "current.garage") == 6.56
    assert parse(fridge, "current.pressure") is None and parse(b'{"_dead":true,"current":{"fridge":4}}', "current.fridge") is None
    assert parse(b"  -1.25\n", "") == -1.25 and parse(b'{"temp": true}', "temp") is None
    with pytest.raises(ValueError):
        clean_reading({"name": "Fridge", "url": "ftp://x"})
    config, _ = make_config(tmp_path)
    hub = Hub(config)
    answers = {"v": b'{"temperature": 4.2}'}
    ex = Extras(hub, folder=str(tmp_path / "stats"), opener=lambda url: answers["v"])
    r = ex.add({"name": "Beer fridge", "url": "http://192.168.0.50/temp", "path": "temperature"})
    assert ex.latest[r["id"]]["value"] == 4.2
    answers["v"] = b'{"temperature": 5.0}'
    ex.read_all()
    s = ex.summary()[0]
    assert s["now"] == 5.0 and s["today"]["low"] == 4.2 and s["today"]["high"] == 5.0
    pub = ex.summary(public_only=True)[0]
    assert "url" not in pub and "id" not in pub
    ex.change(r["id"], {"public": False})
    assert ex.summary(public_only=True) == []
    assert ex.test({"url": "http://x", "path": "temperature"})["value"] == 5.0
    ex.remove(r["id"])
    assert ex.summary() == []


def test_extra_reading_with_a_sign_in(tmp_path):
    import base64
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.headers.get("Authorization") == "Basic " + base64.b64encode(b"admin:fridge").decode()
            if not ok:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="ESP32 Temperature"')
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"temperature": 3.5}')

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/api"
    config, _ = make_config(tmp_path)
    ex = Extras(Hub(config), folder=str(tmp_path / "stats"))
    try:
        with pytest.raises(ValueError, match="sign-in"):
            ex.test({"url": url, "path": "temperature"})
        with pytest.raises(ValueError, match="wasn't accepted"):
            ex.test({"url": url, "path": "temperature", "user": "admin", "password": "nope"})
        r = ex.add({"name": "Beer fridge", "url": url, "path": "temperature", "user": "admin", "password": "fridge"})
        assert ex.latest[r["id"]]["value"] == 3.5
        ex.change(r["id"], {"public": True})          # a blank password keeps the saved one
        assert ex.read_one(ex.readings[0]) == 3.5
        for item in ex.summary() + ex.summary(public_only=True):
            assert "password" not in item and '"fridge"' not in json.dumps(item)
        assert "user" not in ex.summary(public_only=True)[0]
    finally:
        srv.shutdown()


def test_extra_days_kept_for_good_and_history_csv(tmp_path):
    import datetime as dt

    from camhub.weather import Weather

    config, _ = make_config(tmp_path)
    hub = Hub(config)
    t = [dt.datetime(2026, 1, 1, 12).timestamp()]
    ex = Extras(hub, folder=str(tmp_path / "stats"), clock=lambda: t[0], opener=lambda url: b"4")
    hub.extras = ex
    r = ex.add({"name": "Beer fridge", "url": "http://x"})
    t[0] += 3600
    ex.read_one(r)
    # A year and a half later the readings have gone, but the day is kept.
    t[0] += 550 * 86400
    ex.read_all()
    with ex._lock:
        assert ex.db.execute("SELECT COUNT(*) FROM readings WHERE t < ?", (int(t[0]) - 400 * 86400,)).fetchone()[0] == 0
    days = ex.days(r["id"], 100000)
    assert days[0] == {"day": "2026-01-01", "low": 4.0, "high": 4.0, "avg": 4.0}
    hub.weather = Weather(hub, folder=str(tmp_path / "stats"))
    csv = hub.weather.history_csv()
    assert csv.splitlines()[0].startswith("day,") and "Beer fridge average" in csv and "2026-01-01" in csv


def test_beer_garden_forecast():
    from camhub import pubgarden as pg

    warm = pg.advise({"temperature": {"now": {"temperature": 21.0, "humidity": 60}},
                      "daylight": {"now": {"light": True, "words": "Sunny"}},
                      "extras": [{"name": "Beer fridge", "now": 4.2}], "forecast": []})
    assert warm["score"]["value"] >= 9 and warm["where"]["place"].startswith("The garden")
    assert warm["beer"]["style"] == "Lager and pilsner" and warm["beer"]["name"] == "Beer fridge"
    assert "Sun cream" in warm["wear"] and any("Barbecue" in f for f in warm["food"])
    cold_wet = pg.advise({"temperature": {"now": {"temperature": 4.0}}, "daylight": {"now": {"light": False, "words": "Raining"}},
                          "extras": [{"name": "Garage", "now": 11.0}, {"name": "Beer fridge", "now": 12.0}]})
    assert cold_wet["score"]["value"] <= 2 and cold_wet["where"]["place"] == "The garage"
    assert cold_wet["beer"]["style"] == "Bitter, stout and porter" and any("waterproof" in w for w in cold_wet["wear"])
    assert pg.advise({"temperature": {"now": {}}})["score"] is None
    assert pg.beer_for(20)["style"] == "Too warm" and pg.beer_for(None) is None
