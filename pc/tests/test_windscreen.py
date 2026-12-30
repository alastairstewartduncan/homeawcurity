"""Scrape the windscreen warnings, and one alert per frost.  Run:  python -m pytest tests"""
import datetime
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub.area import Area  # noqa: E402
from camhub.climate import Climate  # noqa: E402
from camhub.windscreen import Windscreen, clean_settings, from_forecast, from_garden  # noqa: E402
from camhub.wxinsights import WeatherMore  # noqa: E402
from test_climate import Health  # noqa: E402

D = datetime.datetime
H = datetime.timedelta(hours=1)
# The evening of the real day this runs on: area.py's frost_tonight() reads the real clock too.
EVE = D.now().replace(hour=18, minute=0, second=0, microsecond=0)


def fc(start, temps, **k):
    """An hourly forecast from a local time."""
    k = {"code": 0, "wind": 3, "hum": 95, **k}
    return [{"time": (start + i * H).astimezone(datetime.timezone.utc).isoformat(timespec="minutes"),
             "temp": t, "low": t - 0.3, "gust": 5, "rain_prob": 5, **k} for i, t in enumerate(temps)]


def night(temps, **k):
    s = D(2026, 12, 30, 18)
    return from_forecast(fc(s, temps, **k), s, D(2026, 12, 31, 8))


def test_icy_or_not():
    hard = night([1, 0, -1, -2, -3, -3, -4, -4, -4, -4, -4, -4, -4, -4, -4])
    assert hard["icy"] and hard["minutes"] == 15 and hard["low"] == -4.3 and hard["why"] == "clear skies"
    # 2 degrees and clear: the glass still freezes. The same under cloud doesn't.
    assert night([2] * 15)["icy"] and night([2] * 15)["minutes"] == 5
    assert not night([2] * 15, code=8)["icy"]
    assert not night([2] * 15, hum=60)["icy"]          # dry air, nothing to freeze
    assert not night([-2] * 9 + [1, 3, 5, 6, 7, 8])["icy"]      # melted by the time you go
    assert not night([8] * 15)["icy"]


def test_rain_then_freeze_and_snow():
    s = D(2026, 12, 30, 18)
    h = fc(s, [3, 2, 1] + [-1] * 12, code=8, hum=60)
    assert not from_forecast(h, s, D(2026, 12, 31, 8))["icy"]
    h[1]["code"] = 12
    r = from_forecast(h, s, D(2026, 12, 31, 8))
    assert r["icy"] and r["minutes"] == 10 and "rain" in r["why"]
    r = night([0] * 15, code=24)
    assert r["icy"] and "snow" in r["why"]


def test_forecast_that_stops_short_is_not_used():
    assert night([-5] * 6) is None and from_forecast([], EVE, EVE + 14 * H) is None


def test_garden_sensor_without_a_forecast():
    now, leave = D(2026, 12, 30, 18), D(2026, 12, 31, 8)
    pts = [(now - datetime.timedelta(days=n) + i * H, 6 - 0.4 * i) for n in range(1, 8) for i in range(15)]
    r = from_garden(pts + [(now, 3.0)], now, leave)
    assert r["icy"] and r["low"] == pytest.approx(-2.6) and r["source"] == "garden"
    assert not from_garden(pts + [(now, 9.0)], now, leave)["icy"]
    assert from_garden(pts, now, leave) is None                 # no reading now
    assert from_garden(pts[-30:] + [(now, 3.0)], now, leave) is None     # too few nights


def test_open_meteo_when_there_is_no_key(tmp_path):
    hub, clock, _ = make(tmp_path, MILD)
    hub.area.settings["metoffice_key"] = ""
    om = [{"time": h["time"], "temp": h["temp"], "wind": 3, "cloud": 5, "rain_mm": 0, "words": ""} for h in fc(EVE - 2 * H, COLD)]
    hub.bbq = types.SimpleNamespace(settings={"enabled": True, "open_meteo": True},
                                    data={"om": om, "at": (EVE - H).isoformat(), "errors": {}})
    o = hub.windscreen.outlook()
    assert o["icy"] and o["go_out"] == "07:50" and "Open-Meteo" in o["source"]
    hub.bbq.data["at"] = (EVE - 24 * H).isoformat()         # an old forecast isn't trusted
    assert hub.windscreen.outlook() is None


def test_settings():
    s = clean_settings({"leave_at": "7:15", "days": [0, 4, 4, 9]})
    assert s["leave_at"] == "07:15" and s["days"] == [0, 4] and s["enabled"] and s["warn_at"] == "18:00"
    for bad in ({"leave_at": "13:00"}, {"warn_at": "09:00"}, {"leave_at": "soon"}, {"days": 3}):
        with pytest.raises(ValueError):
            clean_settings(bad)


def make(tmp_path, temps, low=None):
    """Everything that can warn about a frost, sharing one clock and one forecast."""
    clock = [EVE]
    sent = []
    cfg = types.SimpleNamespace(path=str(tmp_path / "config.json"), data={}, save=lambda: None)
    dev = {"id": "s1", "kind": "sonoff", "name": "Garden", "host": "h"}
    hub = types.SimpleNamespace(config=cfg, health=Health(), events=types.SimpleNamespace(publish=sent.append),
                                home_links=types.SimpleNamespace(data={"devices": [dev]}, device=lambda i: dev))
    hub.area = Area(hub, now=lambda: clock[0])
    hub.area.settings.update({"lat": 53.8, "lon": -2.7, "metoffice_key": "K"})
    hub.area.data["forecast"] = fc(EVE - 2 * H, temps)
    hub.area.frost_tonight = lambda: {"low": low, "at": "06:00"} if low is not None else None
    hub.windscreen = Windscreen(hub, now=lambda: clock[0])
    hub.garden = [1.5]
    hub.climate = Climate(hub, clock=lambda: clock[0].timestamp(), reader=lambda d: {"temperature": hub.garden[0]})
    hub.wx_more = WeatherMore(hub, now=lambda: clock[0], speak=lambda t: None)
    return hub, clock, sent


def notes(sent):
    return [e for e in sent if e["type"] == "area_note"]


COLD, MILD = [1, 0] + [-2] * 20, [9] * 22


def test_one_warning_for_one_frost(tmp_path):
    hub, clock, sent = make(tmp_path, COLD, low=-2.3)
    ws = hub.windscreen
    # 5 pm: the garden is already cold, but the evening warning is on its way, so it isn't sent.
    clock[0] = EVE - H
    hub.climate.sample()
    hub.area.check_frost_tonight()
    assert ws.tick() is None and notes(sent) == [] and hub.health.calls == []
    assert [e["type"] for e in sent] == ["frost"]       # smart home rules still run
    clock[0] = EVE
    for _ in range(3):
        ws.tick()
        hub.area.check_frost_tonight()
        hub.climate.sample()
    n = notes(sent)
    assert len(n) == 1 and n[0]["title"] == "Scrape the windscreen tomorrow: go out by 07:50"
    assert "Bring in anything" in n[0]["message"] and hub.health.calls == []
    # The Echo says the same thing, not a frost warning of its own.
    assert [w for k, w in hub.wx_more.to_say() if k.startswith("frost")] == [ws.told["say"]]
    # In the night, after a restart, the sensor alert still knows.
    hub.windscreen = Windscreen(hub, now=lambda: clock[0])
    hub.climate.frosty.clear()
    clock[0] = EVE + 9 * H
    hub.climate.sample()
    assert hub.health.calls == []
    # Turned off after it was sent: the old note doesn't follow.
    clock[0] = EVE + H
    hub.windscreen.update_settings({"enabled": False})
    hub.area.check_frost_tonight()
    assert len(notes(sent)) == 1


def test_sensor_alert_still_goes_when_nothing_was_said(tmp_path):
    hub, clock, sent = make(tmp_path, COLD)
    clock[0] = EVE - H
    hub.climate.sample()
    assert hub.health.calls == []
    hub.area.data["forecast"] = fc(EVE, MILD)       # the forecast turned milder before the warning
    clock[0] = EVE
    assert hub.windscreen.tick() is None and notes(sent) == []
    hub.climate.sample()
    assert [c[0] for c in hub.health.calls] == ["raise"] and "1.5°C" in hub.health.calls[0][2]
    hub.climate.sample()
    assert len(hub.health.calls) == 1


def test_much_colder_than_forecast_is_news(tmp_path):
    hub, clock, _ = make(tmp_path, COLD, low=-2.3)
    hub.windscreen.tick()
    hub.climate.update_settings({"frost_below": -5})
    clock[0] = EVE + 8 * H
    hub.garden[0] = -5.5
    hub.climate.sample()
    assert [c[0] for c in hub.health.calls] == ["raise"]


def test_not_a_driving_day_gives_the_plain_frost_note(tmp_path):
    hub, _, sent = make(tmp_path, COLD, low=-2.3)
    hub.windscreen.update_settings({"days": []})
    hub.windscreen.tick()
    assert [e["title"] for e in notes(sent)] == ["Frost likely tonight: down to -2°C"]
    hub2, _, sent2 = make(tmp_path / "b", MILD)
    hub2.windscreen.tick()
    assert notes(sent2) == [] and hub2.windscreen.told["kind"] == "clear"


def test_turned_off_leaves_everything_as_it_was(tmp_path):
    hub, _, sent = make(tmp_path, COLD, low=-2.3)
    hub.windscreen.update_settings({"enabled": False})
    assert hub.windscreen.tick() is None
    hub.area.check_frost_tonight()
    hub.climate.sample()
    assert len(notes(sent)) == 1 and len(hub.health.calls) == 1
    assert any(k.startswith("frost") for k, _ in hub.wx_more.to_say())
