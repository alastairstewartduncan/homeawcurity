"""Your area: local crime, Met Office warnings and wind, sun times, floods.  Run:  python -m pytest tests"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from camhub import area as areamod  # noqa: E402
from camhub.area import Area, clean_postcode, crime_rises, parse_floods, parse_warnings, sun_times  # noqa: E402
from camhub.config import Config  # noqa: E402

HOME = (51.501, -0.142)

POSTCODE = {"status": 200, "result": {"postcode": "SW1A 1AA", "latitude": 51.50101, "longitude": -0.14156,
                                      "region": "London", "country": "England", "admin_district": "Westminster",
                                      "admin_ward": "St James's"}}


def crimes(n_burglary, n_other=5, near=0):
    out = []
    for i in range(n_burglary):
        lat = HOME[0] + (0.0005 if i < near else 0.01)
        out.append({"category": "burglary", "location": {"latitude": str(lat), "longitude": str(HOME[1]),
                                                          "street": {"name": "On or near Elm Road"}},
                    "outcome_status": None, "month": "x"})
    for _ in range(n_other):
        out.append({"category": "anti-social-behaviour",
                    "location": {"latitude": "51.51", "longitude": "-0.13", "street": {"name": "On or near High St"}}})
    return out


RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Warnings</title>
<item><title>Yellow warning of wind affecting London &amp; South East England</title>
<link>https://www.metoffice.gov.uk/weather/warnings-and-advice/uk-warnings#?id=abc</link>
<description>Yellow warning of wind affecting London &amp; South East England: Kent valid from 0600 Wed 02 Dec to 2100 Wed 02 Dec</description>
<guid>abc</guid></item>
<item><title>Amber warning of rain affecting London &amp; South East England</title>
<description>valid from 0600 Sat 28 Nov to 1800 Sat 28 Nov</description><guid>old</guid>
<link>https://www.metoffice.gov.uk/x</link></item>
</channel></rss>"""

FLOODS = {"items": [
    {"floodAreaID": "061FWF23", "description": "River Thames at Westminster", "severity": "Flood warning",
     "severityLevel": 2, "message": "Flooding is expected.\nAct now.", "floodArea": {"riverOrSea": "River Thames"}},
    {"floodAreaID": "061WAF", "description": "Lower Thames", "severity": "Flood alert", "severityLevel": 3,
     "message": "", "floodArea": {}},
    {"floodAreaID": "gone", "description": "Old", "severityLevel": 4}]}


def forecast(gust_ms, low=3.0):
    now = datetime.datetime.now(datetime.timezone.utc).replace(minute=0, second=0, microsecond=0)
    series = [{"time": (now + datetime.timedelta(hours=i)).strftime("%Y-%m-%dT%H:%MZ"), "screenTemperature": 5.0,
               "minScreenAirTemp": low if i == 8 else 5.0, "windSpeed10m": 8.0, "windGustSpeed10m": gust_ms}
              for i in range(-1, 30)]
    return {"features": [{"properties": {"timeSeries": series}}]}


class Health:
    def __init__(self):
        self.calls = []

    def _raise(self, key, kind, cam, title, msg, extra=None):
        self.calls.append(("raise", key, title))

    def _clear(self, key, title=None, message=None, quiet=False):
        self.calls.append(("clear", key, quiet))


class Events:
    def __init__(self):
        self.sent = []

    def publish(self, e):
        self.sent.append(e)


class Hub:
    def __init__(self, config):
        self.config = config
        self.health = Health()
        self.events = Events()


class Net:
    """Answers each service from a table; records the URLs asked."""

    def __init__(self):
        self.asked = []
        self.months = ["2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
        self.by_month = {m: crimes(2) for m in self.months}
        self.rss = RSS
        self.floods = FLOODS
        self.forecast = forecast(5)
        self.headers = []

    def __call__(self, url, headers=None):
        self.asked.append(url)
        self.headers.append(headers or {})
        if url.startswith(areamod.POSTCODES_URL):
            return (200, json.dumps(POSTCODE).encode()) if "SW1A1AA" in url else (404, b'{"status":404}')
        if url == areamod.POLICE_DATES_URL:
            return 200, json.dumps([{"date": m} for m in reversed(self.months)]).encode()
        if url.startswith(areamod.POLICE_CRIMES_URL):
            m = url.split("date=")[1]
            return 200, json.dumps(self.by_month.get(m, [])).encode()
        if url.startswith(areamod.WARNINGS_URL):
            return 200, self.rss
        if url.startswith(areamod.FLOODS_URL):
            return 200, json.dumps(self.floods).encode()
        if url.startswith(areamod.DATAHUB_URL):
            return 200, json.dumps(self.forecast).encode()
        return 404, b""


def make(tmp_path, now=datetime.datetime(2026, 12, 1, 12, 0)):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"cameras": []}))
    cfg = Config(str(path))
    hub = Hub(cfg)
    net = Net()
    t = [1000.0]
    a = Area(hub, folder=str(tmp_path / "area"), clock=lambda: t[0], now=lambda: now, opener=net)
    return a, hub, net, t


def test_postcode_is_checked_and_looked_up_once(tmp_path):
    assert clean_postcode("sw1a1aa") == "SW1A 1AA"
    with pytest.raises(ValueError):
        clean_postcode("hello")
    a, hub, net, _ = make(tmp_path)
    with pytest.raises(ValueError):
        a.update_settings({"postcode": "ZZ1 1ZZ"})
    out = a.update_settings({"postcode": "sw1a 1aa"})
    assert out["located"] and out["postcode"] == "SW1A 1AA" and out["warn_region"] == "se"
    assert "admin_district" not in hub.config.data["area"]
    n = len(net.asked)
    a.update_settings({"postcode": "SW1A 1AA", "wind_mph": 40})
    assert len(net.asked) == n          # same postcode: not looked up again
    # The services only ever get the spot rounded to ~100 m, never the postcode.
    a.tick(force=True)
    for url in net.asked[n:]:
        assert "SW1A" not in url and "51.50101" not in url


def test_crime_months_and_heads_up_when_burglaries_rise(tmp_path):
    a, hub, net, t = make(tmp_path)
    a.update_settings({"postcode": "SW1A1AA"})
    a.check_crime()
    # The first look never sends a heads-up about old months.
    assert not [e for e in hub.events.sent if e["type"] == "area_note"]
    s = a.crime_summary()
    assert s["month"] == "2026-09" and s["total"] == 7 and len(s["trend"]) == 7
    # A new month with many more burglaries, two of them on the doorstep.
    net.months.append("2026-10")
    net.by_month["2026-10"] = crimes(7, near=2)
    a.check_crime()
    notes = [e for e in hub.events.sent if e["type"] == "area_note"]
    assert len(notes) == 1 and "burglar" in notes[0]["title"]
    assert "7 burglaries" in notes[0]["message"] and "2 within 250 m" in notes[0]["message"]
    assert "near elm road" in notes[0]["message"]
    # Checking again the same month doesn't tell again or fetch again.
    n = len(net.asked)
    a.check_crime()
    assert len([e for e in hub.events.sent if e["type"] == "area_note"]) == 1 and len(net.asked) == n + 1


def test_no_heads_up_for_small_changes():
    base = {"by_category": {"burglary": 2}, "near": []}
    months = {f"2026-0{i}": base for i in range(1, 7)}
    months["2026-07"] = {"by_category": {"burglary": 3}, "near": []}
    assert crime_rises(months) == []
    months["2026-07"] = {"by_category": {"burglary": 4, "vehicle-crime": 2}, "near": []}
    assert [r["category"] for r in crime_rises(months)] == ["burglary", "vehicle-crime"]


def test_met_office_warnings_alert_once_and_clear(tmp_path):
    ws = parse_warnings(RSS, datetime.datetime(2026, 12, 1, 12))
    assert ws[0]["level"] == "yellow" and ws[0]["what"] == "wind" and ws[0]["from"] == "2026-12-02T06:00"
    a, hub, net, _ = make(tmp_path)
    a.update_settings({"postcode": "SW1A1AA"})
    a.check_warnings()
    raised = [c for c in hub.health.calls if c[0] == "raise"]
    # The rain warning ended days ago; the wind one starts tomorrow and is shown and told once.
    assert len(raised) == 1 and "wind" in raised[0][2]
    a.check_warnings()
    assert len([c for c in hub.health.calls if c[0] == "raise"]) == 1
    # Too far off (more than 3 hours away) to count as windy now.
    assert a.wind_now()["windy"] is False
    net.rss = b"<rss><channel></channel></rss>"
    a.check_warnings()
    assert ("clear", "area:warn:abc", True) in hub.health.calls
    # Only amber and above: a yellow one isn't sent to the phones.
    hub.health.calls.clear()
    net.rss = RSS
    a.update_settings({"warn_level": "amber"})
    a.check_warnings()
    assert not [c for c in hub.health.calls if c[0] == "raise"]


def test_wind_marks_motion_and_can_hold_it_back(tmp_path):
    a, hub, net, _ = make(tmp_path)
    a.update_settings({"postcode": "SW1A1AA", "metoffice_key": "KEY", "wind_mph": 35})
    net.forecast = forecast(20)          # 20 m/s = 45 mph gusts
    a.check_forecast()
    assert net.headers[-1]["apikey"] == "KEY"
    e = a.tag_event({"type": "clip_started", "camera": "c1"})
    assert e["windy"] and "45 mph" in e["windy_note"] and "alert" not in e
    assert "windy" not in a.tag_event({"type": "clip_started", "person": True})
    a.update_settings({"hold_windy": True})
    e = a.tag_event({"type": "clip_started"})
    assert e["alert"] is False and e["held"] == "windy"
    net.forecast = forecast(5)
    a.check_forecast()
    assert "windy" not in a.tag_event({"type": "clip_started"})
    # The key is never sent back to the page.
    assert "metoffice_key" not in a.public() and a.public()["saved"]["metoffice_key"]


def test_frost_heads_up_once_a_night(tmp_path):
    a, hub, net, _ = make(tmp_path, now=datetime.datetime.now().replace(hour=17, minute=0))
    a.update_settings({"postcode": "SW1A1AA", "metoffice_key": "KEY", "frost_below": 1})
    net.forecast = forecast(5, low=-2.0)
    a.check_forecast()
    a.check_frost_tonight()
    a.check_frost_tonight()
    notes = [e for e in hub.events.sent if e["type"] == "area_note"]
    assert len(notes) == 1 and notes[0]["kind"] == "frost" and "-2" in notes[0]["title"]


def test_floods_warn_then_lift(tmp_path):
    fl = parse_floods(FLOODS, *HOME)
    assert [f["level"] for f in fl] == [2, 3]
    a, hub, net, _ = make(tmp_path)
    a.update_settings({"postcode": "SW1A1AA"})
    a.check_floods()
    raised = [c for c in hub.health.calls if c[0] == "raise"]
    # Flood warnings go to the phones; flood alerts only if asked for.
    assert len(raised) == 1 and "Flood warning: River Thames at Westminster" == raised[0][2]
    a.check_floods()
    assert len([c for c in hub.health.calls if c[0] == "raise"]) == 1
    net.floods = {"items": []}
    a.check_floods()
    assert ("clear", "area:flood:061FWF23", False) in hub.health.calls
    assert "dist=3" in [u for u in net.asked if "flood" in u][-1]


def test_sun_times_for_london():
    t = sun_times(datetime.date(2026, 12, 1), *HOME)
    utc = {k: v.replace(tzinfo=None) for k, v in t.items()}
    rise = t["sunrise"].astimezone(datetime.timezone.utc) if t["sunrise"].tzinfo else None
    # Sunrise in London on 1 December is about 07:43 GMT and sunset about 15:54 GMT.
    off = datetime.datetime.now().astimezone().utcoffset()
    sr = utc["sunrise"] - off
    ss = utc["sunset"] - off
    assert abs((sr - datetime.datetime(2026, 12, 1, 7, 43)).total_seconds()) < 240
    assert abs((ss - datetime.datetime(2026, 12, 1, 15, 54)).total_seconds()) < 240
    assert t["dawn"] < t["sunrise"] < t["sunset"] < t["dusk"]
    assert rise is None


def test_failures_are_shown_and_retried_later(tmp_path):
    a, hub, net, t = make(tmp_path)
    a.update_settings({"postcode": "SW1A1AA"})

    def broken(url, headers=None):
        raise OSError("no network")
    a.opener = broken
    a.tick()
    assert "couldn't reach" in a.errors["floods"]
    a.opener = net
    a.tick()
    assert "floods" in a.errors          # not tried again straight away
    t[0] += areamod.ERROR_RETRY + 1
    a.tick()
    assert "floods" not in a.errors


def test_routes(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    a, hub, net, _ = make(tmp_path)
    hub.area = a
    app = FastAPI()
    areamod.add_routes(app, hub)
    c = TestClient(app)
    assert c.get("/api/area").json()["located"] is False
    assert c.post("/api/area/refresh").status_code == 400
    assert c.put("/api/area", json={"postcode": "nope"}).status_code == 400
    r = c.put("/api/area", json={"postcode": "SW1A 1AA", "flood_km": 99})
    assert r.status_code == 200 and r.json()["flood_km"] == 20
    out = c.post("/api/area/refresh").json()
    assert out["crime_data"]["month"] == "2026-09" and out["flood_list"][0]["level"] == 2
    assert out["sun"]["today"]["sunrise"] and out["warnings"][0]["what"] == "wind"
    assert out["crime"] is True and out["floods"] is True
