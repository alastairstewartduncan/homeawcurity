import datetime
from types import SimpleNamespace

from camhub import festive


class Cfg:
    def __init__(self, data=None):
        self.data = data or {}
        self.saved = 0

    def save(self):
        self.saved += 1


def test_season_dates():
    d = datetime.date
    assert festive.in_season(d(2026, 12, 1)) and festive.in_season(d(2026, 12, 25))
    assert festive.in_season(d(2027, 1, 6))
    assert not festive.in_season(d(2027, 1, 7)) and not festive.in_season(d(2026, 11, 30))


def test_status_modes():
    june, xmas = datetime.date(2026, 6, 1), datetime.date(2026, 12, 24)
    assert festive.status(Cfg(), xmas)["active"] is True          # on by default in the season
    assert festive.status(Cfg(), june)["active"] is False
    assert festive.status(Cfg({"festive": {"mode": "always"}}), june)["active"] is True
    assert festive.status(Cfg({"festive": {"mode": "off"}}), xmas)["active"] is False
    assert festive.settings(Cfg({"festive": {"mode": "nonsense"}}))["mode"] == "season"


def test_routes():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    hub = SimpleNamespace(config=Cfg())
    app = FastAPI()
    festive.add_routes(app, hub)
    c = TestClient(app)
    assert c.get("/api/festive").json()["settings"]["mode"] == "season"
    r = c.put("/api/festive", json={"mode": "off"}).json()
    assert r["active"] is False and hub.config.data["festive"] == {"mode": "off"} and hub.config.saved == 1
    assert c.put("/api/festive", json={"mode": "party"}).status_code == 400
