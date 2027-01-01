"""The Samsung TV apps: linking a TV with a code, what a linked TV may ask for, and the app files."""
import io
import json
import os
import re
import sys
import types
import xml.dom.minidom
import zipfile

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import tvapps  # noqa: E402
from camhub.server import create_app  # noqa: E402
from camhub.tvapps import TvApps  # noqa: E402
from test_summaries_tv import make_hub  # noqa: E402


@pytest.fixture
def hub(tmp_path):
    hub = make_hub(tmp_path)
    hub.detector = types.SimpleNamespace(available=True)
    for c in hub.cameras.values():
        c.status = lambda c=c: {"id": c.id, "name": c.cfg["name"], "online": True, "recording": False}
    hub.now = [1_800_000_000.0]
    hub.tv_apps = TvApps(hub, clock=lambda: hub.now[0])
    return hub


def signed_in(hub):
    c = TestClient(create_app(hub))
    assert c.post("/api/login", json={"password": "pw123456"}).status_code == 200
    return c


def link(hub, tv, me, app="home"):
    # Sent as plain text, as the TV app does.
    asked = tv.post("/tv/link", content=json.dumps({"app": app})).json()
    assert re.fullmatch(r"\d{6}", asked["code"])
    assert tv.get("/tv/link/" + asked["id"]).json() == {"state": "waiting"}
    r = me.post("/api/tvapps/link", json={"code": asked["code"][:3] + " " + asked["code"][3:]})
    assert r.status_code == 200, r.text
    got = tv.get("/tv/link/" + asked["id"]).json()
    assert got["state"] == "linked"
    # Handed over once only.
    assert tv.get("/tv/link/" + asked["id"]).json() == {"state": "gone"}
    return got["key"], r.json()


def test_link_use_and_remove_a_tv(hub):
    me, tv = signed_in(hub), TestClient(create_app(hub))
    key, info = link(hub, tv, me)
    r = tv.get(f"/tv/app/{key}/status")
    assert r.status_code == 200 and [c["name"] for c in r.json()["cameras"]] == ["Front", "Back"]
    assert r.headers["access-control-allow-origin"] == "*"
    assert tv.get(f"/tv/app/{key}/home").json()["headline"]
    # The key is no use anywhere else, and isn't kept as it is.
    assert tv.get("/api/status").status_code == 401
    assert tv.get("/api/status", headers={"Authorization": "Bearer " + key}).status_code == 401
    with open(hub.tv_apps._path) as f:
        assert key not in f.read()

    # Still linked after a restart.
    hub.tv_apps = TvApps(hub)
    me = signed_in(hub)
    assert hub.tv_apps.check(key)
    listed = me.get("/api/tvapps").json()["tvs"]
    assert [t["id"] for t in listed] == [info["id"]] and "mark" not in listed[0]
    assert me.delete("/api/tvapps/" + info["id"]).status_code == 200
    assert not hub.tv_apps.check(key)


def test_a_removed_tv_is_told(hub):
    me, tv = signed_in(hub), TestClient(create_app(hub))
    key, info = link(hub, tv, me)
    me.delete("/api/tvapps/" + info["id"])
    r = tv.get(f"/tv/app/{key}/status")
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == "*"


def test_a_tv_can_only_look(hub):
    me, tv = signed_in(hub), TestClient(create_app(hub))
    key, _ = link(hub, tv, me)
    for method, path in [("GET", "cameras"), ("GET", "cameras/front/settings"), ("POST", "clips/delete"),
                         ("DELETE", "clips/front_20261126_030000"), ("POST", "home/seen"), ("POST", "cameras/front/ptz"),
                         ("GET", "tvapps"), ("POST", "tvapps/link"), ("PUT", "fridgeapp/settings"), ("GET", "ring"),
                         ("GET", "status/../cameras"), ("GET", "clips/..%2F..%2Fx/video"), ("GET", "")]:
        r = tv.request(method, f"/tv/app/{key}/{path}")
        assert r.status_code in (401, 403, 404, 405), (method, path, r.status_code)
        assert "Front" not in r.text
    assert tvapps.allowed("GET", "clips/front_20261126_030000/video") and tvapps.allowed("HEAD", "days")
    assert tvapps.allowed("GET", "weather/full") and tvapps.allowed("GET", "skylapse/2026-12-30/video")
    assert not tvapps.allowed("DELETE", "skylapse/2026-12-30") and not tvapps.allowed("GET", "skylapse/settings/video")
    assert not tvapps.allowed("GET", "weather/ask")
    assert not tvapps.allowed("POST", "days") and not tvapps.allowed("GET", "smart/pics/../../config.json")


def test_the_weather_app_gets_the_station(hub):
    from camhub.publicweather import PublicWeather
    from test_public_weather import FakeWeather
    hub.weather = FakeWeather()
    hub.public_weather = PublicWeather(hub)
    me, tv = signed_in(hub), TestClient(create_app(hub))
    key, info = link(hub, tv, me, app="weather")
    assert info["name"] == "A.S.D Weather"
    w = tv.get(f"/tv/app/{key}/weather/full").json()
    assert w["temperature"]["now"]["temperature"] == 3.2 and w["daylight"]["now"]["words"] == "Sunny"
    # What tvweather.js reads without checking it's there first.
    assert {"insights", "forecast", "warnings", "days", "skies", "pub", "bbq", "badges", "more", "review",
            "today", "noise", "extras", "sensors", "pint"} <= set(w)
    assert {"now", "today", "records", "trend", "months", "h48", "hourly"} <= set(w["temperature"])
    assert {"now", "sun_today", "stats", "today"} <= set(w["daylight"])
    assert tv.get(f"/tv/app/{key}/weather").status_code == 403


def test_linking_needs_signing_in_and_a_fresh_code(hub):
    me, tv = signed_in(hub), TestClient(create_app(hub))
    asked = tv.post("/tv/link", json={"app": "fridge"}).json()
    assert tv.post("/api/tvapps/link", json={"code": asked["code"]}).status_code == 401
    assert tv.get("/api/tvapps").status_code == 401
    assert tv.get("/api/tvapps/home.wgt").status_code == 401
    wrong = f"{(int(asked['code']) + 1) % 10 ** 6:06d}"
    assert me.post("/api/tvapps/link", json={"code": wrong}).status_code == 404
    assert me.post("/api/tvapps/link", json={}).status_code == 404
    hub.now[0] += tvapps.CODE_LIFE + 1
    assert me.post("/api/tvapps/link", json={"code": asked["code"]}).status_code == 404
    assert tv.get("/tv/link/" + asked["id"]).json() == {"state": "gone"}


def test_waiting_codes_are_limited(hub):
    t = hub.tv_apps
    first = t.ask_to_link("home", "1.1.1.1")
    for _ in range(tvapps.MAX_WAITING_PER_IP):
        assert t.ask_to_link("home", "1.1.1.1")
    assert t.link_state(first["id"])["state"] == "gone" and len(t.waiting) == tvapps.MAX_WAITING_PER_IP
    for i in range(tvapps.MAX_WAITING):
        t.ask_to_link("home", f"2.2.2.{i}")
    assert len(t.waiting) == tvapps.MAX_WAITING and t.ask_to_link("home", "3.3.3.3") is None


def test_changing_the_password_unlinks_tvs(hub):
    asked = hub.tv_apps.ask_to_link("home", "x")
    hub.tv_apps.approve(asked["code"])
    key = hub.tv_apps.link_state(asked["id"])["key"]
    assert hub.tv_apps.check(key)
    hub.config.server["secret"] = "another"
    assert not hub.tv_apps.check(key)


def test_app_files(hub, monkeypatch):
    monkeypatch.setattr("camhub.tv.lan_ip", lambda: "192.168.0.20")
    me = signed_in(hub)
    ids = set()
    for app, a in tvapps.APPS.items():
        r = me.get(f"/api/tvapps/{app}.wgt")
        assert r.status_code == 200 and a["file"] in r.headers["content-disposition"]
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert sorted(z.namelist()) == ["config.xml", "icon.png", "index.html"]
        app_el = xml.dom.minidom.parseString(z.read("config.xml")).getElementsByTagName("tizen:application")[0]
        assert re.fullmatch(r"[A-Za-z0-9]{10}", app_el.getAttribute("package"))
        assert app_el.getAttribute("id").startswith(app_el.getAttribute("package") + ".")
        ids.add(app_el.getAttribute("id"))
        page = z.read("index.html").decode()
        assert '"address": "http://192.168.0.20:8080"' in page and f'"app": "{app}"' in page
        assert "/*SETTINGS*/" not in page and z.read("icon.png")[:4] == b"\x89PNG"
    assert len(ids) == 3
    assert me.get("/api/tvapps/other.wgt").status_code == 404


def test_tv_pages_open_without_signing_in(hub):
    tv = TestClient(create_app(hub))
    for page, app in (("/tv/home", "home"), ("/tv/weather", "weather"), ("/tv/fridge", "fridge")):
        r = tv.get(page)
        assert r.status_code == 200 and f"app: '{app}'" in r.text and "/static/tvapp.js?v=" in r.text
    assert tv.get("/tv/hello").json() == {"asd": "home-security"}
