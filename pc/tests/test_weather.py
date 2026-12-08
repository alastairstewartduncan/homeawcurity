"""Daylight log, the camera as a weather detector, and the temperature history.  Run:  python -m pytest tests"""
import datetime
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import sky  # noqa: E402
from camhub.daylight import Daylight, clean_settings  # noqa: E402
from camhub.weather import Weather, slope_per_week  # noqa: E402
from test_alerts import make_config  # noqa: E402

DAY = datetime.datetime(2026, 12, 7)


class Hub:
    def __init__(self, config):
        self.config = config
        self.cameras = {}


class Cam:
    def __init__(self, frame, online=True):
        self.frame, self.online = frame, online

    def status(self):
        return {"online": self.online, "name": "Front"}

    def raw_frame(self):
        return self.frame


def colour(level, h=90, w=160):
    f = np.zeros((h, w, 3), np.uint8)
    f[:, :, 0] = max(0, level - 30)
    f[:, :, 1] = level
    f[:, :, 2] = min(255, level + 30)
    return f


def grey(level, h=90, w=160):
    return np.full((h, w, 3), level, np.uint8)


def make(tmp_path, start=DAY):
    config, _ = make_config(tmp_path)
    hub = Hub(config)
    t = [start.timestamp()]
    dl = Daylight(hub, folder=str(tmp_path / "stats"), clock=lambda: t[0],
                  now=lambda: datetime.datetime.fromtimestamp(t[0]))
    return dl, hub, t


def run(dl, t, minutes, light, level=120):
    for _ in range(minutes):
        dl.sample((light, level, "front", {}))
        t[0] += 60


def test_light_and_dark_counted_and_short_flashes_ignored(tmp_path):
    dl, hub, t = make(tmp_path)
    run(dl, t, 8 * 60, False, 5)            # 00:00-08:00 dark
    run(dl, t, 3, True)                     # headlights for 3 minutes: still dark
    assert dl.state is False
    run(dl, t, 8 * 60 - 3, True)            # 08:03-16:00 light (counted from 08:00 once settled)
    run(dl, t, 8 * 60, False, 5)            # 16:00-24:00 dark
    s = dl.summarise(DAY.date())
    assert s["light"] + s["dark"] == 1440 and s["unknown"] == 0
    assert 475 <= s["light"] <= 480
    assert s["light_from"] == "08:00" and s["dark_from"] == "16:00"
    assert [r[2] for r in s["runs"]] == ["D", "L", "D"]


def test_days_kept_for_good_and_summary(tmp_path):
    dl, hub, t = make(tmp_path)
    for _ in range(3):
        run(dl, t, 8 * 60, False, 5)
        run(dl, t, 8 * 60, True)
        run(dl, t, 8 * 60, False, 5)
    dl.flush()
    rows = dl.db.execute("SELECT day, light FROM days ORDER BY day").fetchall()
    assert [r[0] for r in rows] == ["2026-12-07", "2026-12-08", "2026-12-09"]
    # The minute rows can go; the days stay.
    dl.db.execute("DELETE FROM minutes")
    out = dl.summary(30)
    assert len(out["days"]) == 3 and out["stats"]["average_light"] in range(470, 490)
    assert out["today"]["light"] + out["today"]["dark"] == 0
    assert "daylight" in dl.line(DAY.date())


def test_gaps_filled_from_sunrise_and_sunset(tmp_path):
    dl, hub, t = make(tmp_path)

    class Area:
        def located(self):
            return True

        def spot(self):
            return 51.5, -0.12

        def _hour_now(self):
            return None
    hub.area = Area()
    run(dl, t, 60, False, 5)               # only the first hour seen
    s = dl.summarise(DAY.date())
    assert s["dark"] == 60 and s["unknown"] == 0
    assert 500 < s["est_light"] < 600      # London, 7 December: dawn to dusk about 9h10m
    assert s["sunrise"] and s["sunset"]


def test_reading_uses_the_camera(tmp_path):
    dl, hub, t = make(tmp_path)
    dl._stop.wait = lambda s: False        # no real pause between the two pictures
    hub.cameras = {"front": Cam(colour(150))}
    r = dl.reading()
    assert r[0] is True and r[2] == "front"
    hub.cameras["front"].frame = grey(150)  # night vision: black and white
    assert dl.reading()[0] is False
    hub.cameras["front"].frame = colour(20)  # colour but too dim
    assert dl.reading()[0] is False
    hub.cameras["front"].online = False
    assert dl.reading() is None


def test_settings_checked():
    assert clean_settings({"dark_level": 500})["dark_level"] == 120
    try:
        clean_settings({"dark_level": "x"})
        assert False
    except ValueError:
        pass


# ---- the sky -------------------------------------------------------------------------------

def scene(seed=0, h=270, w=480):
    rng = np.random.default_rng(seed)
    base = rng.integers(40, 200, (h // 10, w // 10), dtype=np.uint8)
    import cv2

    g = cv2.resize(base, (w, h), interpolation=cv2.INTER_CUBIC)
    return np.dstack([g, g, g])


def with_specks(frame, n, seed):
    rng = np.random.default_rng(seed)
    f = frame.copy()
    h, w = f.shape[:2]
    for _ in range(n):
        y, x = rng.integers(2, h - 6), rng.integers(2, w - 3)
        f[y:y + 4, x:x + 2] = 255
    return f


def test_falling_specks_seen_as_rain_or_snow():
    a = scene()
    n, cells, big = sky.specks(a, with_specks(a, 150, 1))
    assert n > 60 and cells >= 10 and not big
    assert sky.specks(a, a.copy())[0] == 0
    w = sky.SkyWatch()
    for _ in range(12):                    # learns what's usual: nothing moving
        assert w.judge([a, a.copy()], False, 8.0)["falling"] is None
    out = [w.judge([with_specks(a, 150, i), with_specks(a, 150, i + 50)], False, 8.0)["falling"] for i in range(4)]
    assert out[-1] == "rain"
    out = [w.judge([with_specks(a, 150, i), with_specks(a, 150, i + 50)], False, -1.0)["falling"] for i in range(4)]
    assert out[-1] == "snow"


def test_a_person_walking_past_is_not_rain():
    a = scene()
    b = with_specks(a, 150, 1)
    b[50:200, 100:160] = 255                # something big moving too
    assert sky.specks(a, b)[2] is True


def test_sunshine_needs_hard_shadows():
    w = sky.SkyWatch()
    flat = colour(130)
    for _ in range(3):
        assert not w.judge([flat], True)["sun"]
    sunny = colour(200)
    sunny[:, :60] = [20, 40, 60]           # a dark shadow
    sunny[:, 60:] = [60, 200, 255]         # warm bright sunlit colour
    res = [w.judge([sunny], True)["sun"] for _ in range(5)]
    assert res[-1] is True
    assert sky.describe(True, True, None, False) == "Sunny"
    assert sky.describe(False, None, "snow", False) == "Snowing"


# ---- temperature history -------------------------------------------------------------------

class Climate:
    def __init__(self, tmp_path):
        import sqlite3
        import threading

        from camhub.climate import SCHEMA

        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(tmp_path / "climate.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self._buffer = []
        self.latest = {}

    def sensors(self):
        return [{"id": "s1", "name": "Garden"}]


def test_temperature_days_trends_and_records(tmp_path):
    config, _ = make_config(tmp_path)
    hub = Hub(config)
    cl = hub.climate = Climate(tmp_path)
    start = DAY - datetime.timedelta(days=20)
    rows = []
    for d in range(21):
        for hr in range(24):
            t = start + datetime.timedelta(days=d, hours=hr)
            # Gets 0.5°C colder each day; a 6°C swing through the day, coldest at 06:00.
            temp = 8 - 0.5 * d + 3 * np.cos((hr - 15) / 24 * 2 * np.pi)
            rows.append((int(t.timestamp()), "s1", round(float(temp), 2), 80.0, None))
    cl.db.executemany("INSERT INTO climate VALUES (?,?,?,?,?)", rows)
    w = Weather(hub, folder=str(tmp_path / "stats"), now=lambda: DAY.replace(hour=23, minute=30))
    out = w.summary(30)["temperature"]
    assert out["device"] == "s1"
    assert len(out["days"]) == 21 and out["days"][-1]["day"] == "2026-12-07"
    assert w.db.execute("SELECT COUNT(*) FROM tdays").fetchone()[0] == 20   # today isn't finished
    rec = out["records"]
    assert rec["highest"]["day"] == start.date().isoformat() and rec["highest"]["at"] == "15:00"
    assert rec["lowest"]["day"] == "2026-12-07"
    assert rec["frost_days"] > 0 and rec["longest_frost"]["days"] >= 2
    tr = out["trend"]
    assert tr["week_change"] < -3 and -3.6 < tr["per_week"] < -3.4
    assert out["months"][-1]["month"] == "2026-12"
    assert slope_per_week([(0, 1)]) is None


def test_widget_brief(tmp_path):
    from camhub.weather import brief_lines

    hub = Hub(make_config(tmp_path))

    class Cl:
        latest = {}

        def current(self):
            return [{"name": "Garden", "temperature": 4.3, "humidity": 87, "low": 2.1, "high": 7.6, "frosty": False}]

    class Area:
        def wind_now(self):
            return {"windy": True, "gust": 41.6}

        def current_warnings(self):
            return [{"level": "yellow", "what": "wind"}]

        def frost_tonight(self):
            return {"low": -1.2, "at": "05:00"}

    hub.climate, hub.area = Cl(), Area()
    w = Weather(hub, folder=str(tmp_path / "stats"), now=lambda: DAY)
    b = w.now_brief()
    assert b["temperature"] == 4.3 and b["gust"] == 42 and b["warning"] == "Yellow warning: wind"
    assert b["lines"][0] == "2.1° to 7.6° today · 87% humid · gusts 42 mph"
    assert b["lines"][1] == "Frost tonight, -1° at 05:00"
    assert brief_lines({"sky": "Sunny", "sun_min": 130, "rain_min": 25, "sunrise": "08:02", "sunset": "15:54"}) == \
        ["Sunny", "Sun 2h 10m · Rain 25m · Sunrise 08:02, sunset 15:54"]
    assert brief_lines({}) == []


def test_weather_widget_data(tmp_path):
    hub = Hub(make_config(tmp_path))

    class Cl:
        latest = {}

        def sensors(self):
            return [{"id": "s1", "name": "Garden"}]

        def current(self):
            return [{"name": "Garden", "temperature": 4.3, "humidity": 87, "low": 2.1, "high": 7.6, "frosty": False}]

        def history(self, dev, hours):
            return {"points": [{"t": 1, "temperature": 3.0}, {"t": 2, "temperature": None}, {"t": 3, "temperature": 4.3}]}

    hub.climate = Cl()
    w = Weather(hub, folder=str(tmp_path / "stats"), now=lambda: DAY)
    w.day_of = lambda dev, day: None
    b = w.widget()
    assert b["graph"] == [[1, 3.0], [3, 4.3]] and b["temperature"] == 4.3
    assert b["week"] == [] and b["updated"] == "00:00" and b["lines"]


def test_weather_widget_noise_and_light(tmp_path):
    hub = Hub(make_config(tmp_path))

    class Noise:
        def now_reading(self):
            return {"db": 41.2, "word": "Quiet", "listening": True}

        def summarise(self, day):
            return {}

        def _shown(self, s):
            return {"avg": 45.0, "bg": 33.0, "peak": 71.0, "peak_at": "08:12", "loud": 3, "hours": [40] * 24}

    hub.noise = Noise()
    w = Weather(hub, folder=str(tmp_path / "stats"), now=lambda: DAY)
    n = w.widget()["noise"]
    assert n["db"] == 41.2 and n["peak_at"] == "08:12" and len(n["hours"]) == 24
