"""The sky time-lapse (skylapse.py) and its place on the weather website.  Run:  python -m pytest tests"""
import datetime
import json
import os
import shutil
import sys
import threading

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import auth, skylapse  # noqa: E402
from camhub import publicweather as pw  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402
from camhub.storage import Storage  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")
DAY = datetime.date(2026, 12, 8)


class SkyCam:
    """A camera looking at a sky that gets lighter then darker. The live picture is a different
    colour from the full quality one, so we can tell which was used."""
    def __init__(self):
        self.id = "garden"
        self.level = 120
        self._frame = np.full((360, 640, 3), (0, 255, 0), np.uint8)
        self.hires_calls = 0

    def status(self):
        return {"online": True}

    def hires_frame(self, timeout=8):
        self.hires_calls += 1
        img = np.full((1440, 2560, 3), 60, np.uint8)
        img[:500] = (230, 160, self.level)      # BGR: a bluish sky on top
        return img


class FakeDaylight:
    def __init__(self, cam):
        self.cam = cam
        self.state = True
        self.latest = {"sun": True, "falling": None, "snow_lying": False}

    def camera(self):
        return "garden", self.cam

    def outdoor(self):
        return 4.26, 80


def make_hub(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "server": {"password_hash": auth.hash_password("pw123456")},
        "storage": {"path": str(tmp_path / "rec")},
        "cameras": [{"id": "garden", "name": "Garden"}]}))
    config = Config(str(cfg_path))

    class Hub:
        pass

    hub = Hub()
    hub.config = config
    hub.storage = Storage(config)
    hub.events = EventBus()
    cam = SkyCam()
    hub.cameras = {"garden": cam}
    hub.daylight = FakeDaylight(cam)
    return hub


def test_settings_checked():
    s = skylapse.clean_settings({"every": 5, "seconds": "x", "keep_top": 250, "website": 1, "junk": 3})
    assert s["every"] == 30 and s["seconds"] == skylapse.DEFAULTS["seconds"] and s["keep_top"] == 100
    assert s["website"] is True and "junk" not in s
    assert skylapse.clean_settings({}, {"keep_top": 50})["keep_top"] == 50
    # Off the website unless asked.
    assert skylapse.DEFAULTS["website"] is False


def test_strip_and_crop():
    assert skylapse.strip(["#000000"] * 3) == ["#000000"] * 3
    cols = [f"#{i:06x}" for i in range(200)]
    out = skylapse.strip(cols, 10)
    assert len(out) == 10 and out[0] == cols[0] and out[-1] == cols[-1]
    img = np.zeros((720, 1280, 3), np.uint8)
    img[:360] = 255
    top = skylapse.crop_top(img, 50)
    assert top.shape == img.shape and top.mean() > 250       # only the white top half is left
    assert skylapse.sky_colour(img) == "#ffffff"


def test_shoots_only_in_daylight_and_at_its_pace(tmp_path):
    hub = make_hub(tmp_path)
    t = [1000.0]
    sl = skylapse.SkyLapse(hub, clock=lambda: t[0])
    noon = datetime.datetime.combine(DAY, datetime.time(12, 0))
    assert sl.shoot(noon)
    assert not sl.shoot(noon)                 # not due yet
    t[0] += sl.settings["every"]
    assert sl.shoot(noon + datetime.timedelta(seconds=90))
    hub.daylight.state = False
    t[0] += 1000
    assert not sl.shoot(noon + datetime.timedelta(hours=8))   # dark
    shots = sl.frames[DAY.isoformat()]
    assert len(shots) == 2
    meta = shots[0][2]
    assert meta["temp"] == 4.3 and meta["sky"] == "Sunny" and meta["colour"].startswith("#")
    # Uses the full quality (privacy-covered) picture, not the live one.
    assert hub.cameras["garden"].hires_calls == 2 and meta["colour"] != "#00ff00"


def test_postcode_window_decides_when_its_light(tmp_path):
    hub = make_hub(tmp_path)

    class Area:
        def located(self):
            return True

        def spot(self):
            return 51.5, -0.1

    hub.area = Area()
    hub.daylight.state = False      # the camera disagrees, but the sun times win
    sl = skylapse.SkyLapse(hub)
    a, b = sl.window(DAY)
    assert 6 <= a.hour <= 8 and 16 <= b.hour <= 17
    assert sl.is_light(datetime.datetime.combine(DAY, datetime.time(12)))
    assert not sl.is_light(datetime.datetime.combine(DAY, datetime.time(22)))


@needs_ffmpeg
def test_makes_the_evening_video_and_shares_it_only_when_asked(tmp_path):
    from fastapi.testclient import TestClient

    hub = make_hub(tmp_path)
    clock = [0.0]
    now = [datetime.datetime.combine(DAY, datetime.time(8, 0))]
    sl = skylapse.SkyLapse(hub, clock=lambda: clock[0], now=lambda: now[0])
    hub.sky_lapse = sl
    for i in range(40):
        hub.cameras["garden"].level = 60 + i * 4
        assert sl.shoot(now[0])
        clock[0] += 120
        now[0] += datetime.timedelta(minutes=12)
    # Still light: not made yet.
    assert not sl.tick(now[0])
    # Dark for a while in the evening (no postcode): it's made.
    hub.daylight.state = False
    now[0] = datetime.datetime.combine(DAY, datetime.time(17, 30))
    assert sl.tick(now[0])
    info = sl.get(DAY.isoformat())
    assert info["video"] and info["picture"] and not info["partial"]
    assert info["pictures"] == 40 and 4 < info["seconds"] <= 8
    assert info["low"] == info["high"] == 4.3 and len(info["colours"]) == 40
    assert "mostly sunny" in info["text"]
    assert os.path.getsize(sl.path(DAY.isoformat(), ".mp4")) > 1000
    # Not made twice.
    assert not sl.tick(now[0])

    # The website: nothing until it's switched on.
    site = pw.PublicWeather(hub)
    hub.public_weather = site
    c = TestClient(pw.make_app(site))
    assert c.get(f"/sky/{DAY}.mp4").status_code == 404
    assert sl.public() == []
    sl.update_settings({"website": True})
    assert [x["date"] for x in sl.public()] == [DAY.isoformat()]
    r = c.get(f"/sky/{DAY}.mp4")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    assert "media-src 'self'" in r.headers["Content-Security-Policy"]
    assert c.get(f"/sky/{DAY}.jpg").status_code == 200
    for bad in (f"/sky/{DAY}.json", "/sky/..%2Fconfig.mp4", "/sky/2026-12-01.mp4"):
        assert c.get(bad).status_code == 404, bad
    # Only the last few days are shared.
    sl.update_settings({"website_days": 1})
    old = (DAY - datetime.timedelta(days=3)).isoformat()
    for ext in (".mp4", ".jpg", ".json"):
        shutil.copy(sl.path(DAY.isoformat(), ext), sl.path(old, ext))
    assert c.get(f"/sky/{old}.mp4").status_code == 404

    # The app's own routes.
    from fastapi import FastAPI
    app = FastAPI()
    skylapse.add_routes(app, hub)
    a = TestClient(app)
    d = a.get("/api/skylapse").json()
    assert d["items"][0]["date"] == DAY.isoformat() and d["settings"]["website"] is True
    assert a.get(f"/api/skylapse/{DAY}/video").status_code == 200
    assert a.put("/api/skylapse/settings", json={"keep_top": 40}).json()["settings"]["keep_top"] == 40
    assert a.delete(f"/api/skylapse/{old}").json()["ok"]

    # Memory is let go once the day is over.
    now[0] = datetime.datetime.combine(DAY + datetime.timedelta(days=1), datetime.time(9))
    sl.tick(now[0])
    assert DAY.isoformat() not in sl.frames


@needs_ffmpeg
def test_today_so_far_is_made_again_in_the_evening(tmp_path):
    hub = make_hub(tmp_path)
    clock = [0.0]
    now = [datetime.datetime.combine(DAY, datetime.time(9, 0))]
    sl = skylapse.SkyLapse(hub, clock=lambda: clock[0], now=lambda: now[0])
    for _ in range(6):
        sl.shoot(now[0])
        clock[0] += 120
        now[0] += datetime.timedelta(minutes=5)
    info = sl.make(DAY.isoformat(), manual=True)
    assert info["video"] and info["partial"]
    hub.daylight.state = False
    now[0] = datetime.datetime.combine(DAY, datetime.time(18))
    assert sl.tick(now[0])
    assert not sl.get(DAY.isoformat())["partial"]


def test_history_csv_reachable_on_the_website(tmp_path):
    """/history.csv used to be caught by the page's file route and answered 404."""
    from fastapi.testclient import TestClient

    hub = make_hub(tmp_path)

    class W:
        def history_csv(self):
            return "day,low\n2026-12-08,1.0\n"

    hub.weather = W()
    c = TestClient(pw.make_app(pw.PublicWeather(hub)))
    r = c.get("/history.csv")
    assert r.status_code == 200 and r.text.startswith("day,low")


def test_lock_stops_two_at_once(tmp_path):
    hub = make_hub(tmp_path)
    sl = skylapse.SkyLapse(hub)
    sl._lock.acquire()
    try:
        with pytest.raises(RuntimeError):
            sl.make(DAY.isoformat())
        assert threading.active_count() >= 1
    finally:
        sl._lock.release()
