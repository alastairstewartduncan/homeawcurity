"""Garden noise in decibels from the camera's microphone.  Run:  python -m pytest tests"""
import datetime
import os
import queue
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import noise  # noqa: E402
from camhub.noise import NoiseLog, dbfs, energy_mean  # noqa: E402
from test_alerts import make_config  # noqa: E402

DAY = datetime.datetime(2026, 12, 7)


class Hub:
    def __init__(self, config):
        self.config = config
        self.cameras = {}


def tone(level_dbfs, n=800):
    """0.1 s of a sine wave whose RMS is level_dbfs."""
    amp = 32768 * 10 ** (level_dbfs / 20) * np.sqrt(2)
    s = (amp * np.sin(np.arange(n) * 2 * np.pi * 440 / 8000)).astype("<i2")
    return s.tobytes()


def make(tmp_path):
    config, _ = make_config(tmp_path)
    hub = Hub(config)
    t = [DAY.timestamp()]
    nl = NoiseLog(hub, folder=str(tmp_path / "stats"), clock=lambda: t[0],
                  now=lambda: datetime.datetime.fromtimestamp(t[0]))
    return nl, hub, t


def feed(nl, t, seconds, level):
    for _ in range(int(seconds * 10)):
        nl.add_chunk(tone(level), t[0])
        t[0] += 0.1


def test_dbfs_and_energy_mean():
    assert abs(dbfs(np.frombuffer(tone(-20), "<i2")) - -20) < 0.3
    assert dbfs(np.zeros(800, np.int16)) == noise.FLOOR_DBFS
    # One loud and one quiet second average near the loud one (energy, not plain average).
    assert 66 < energy_mean([70, 40]) < 68


def test_minutes_days_and_offset(tmp_path):
    nl, hub, t = make(tmp_path)
    assert nl.settings["offset"] == 100
    feed(nl, t, 60, -65)                     # 00:00 quiet night: 35 dB
    t[0] = DAY.timestamp() + 12 * 3600       # noon: 55 dB with a loud bang
    feed(nl, t, 55, -45)
    feed(nl, t, 5, -15)
    t[0] = DAY.timestamp() + 12 * 3600 + 120
    nl.flush()
    s = nl.summary(7)
    today = s["today"]
    assert abs(today["night_avg"] - 35) < 0.6
    assert today["day_avg"] > 70             # the bang counts fully in the energy average
    assert abs(today["peak"] - 85) < 0.6 and today["peak_at"] == "12:00"
    assert abs(today["bg"] - 35) < 0.6
    assert today["loud"] == 1
    assert len(s["today_minutes"]) == 2
    # Next day: yesterday is boiled down and kept.
    t[0] = DAY.timestamp() + 86400 + 60
    feed(nl, t, 60, -50)
    nl.flush()
    s = nl.summary(7)
    assert len(s["days"]) == 1 and s["days"][0]["day"] == "2026-12-07"
    assert s["stats"]["loudest"]["day"] == "2026-12-07"
    assert "garden noise averaged" in nl.line(DAY.date())
    # Changing the adjustment moves past readings too.
    nl.update_settings({"offset": 90})
    assert abs(nl.summary(7)["days"][0]["peak"] - 75) < 0.6


def test_match_to_sound_meter(tmp_path):
    nl, hub, t = make(tmp_path)
    feed(nl, t, 3, -60)
    nl.update_settings({"reading": 48})
    assert abs(nl.settings["offset"] - 108) < 0.5
    assert abs(nl.now_reading()["db"] - 48) < 0.5
    assert nl.now_reading()["word"] == "Quiet"


def test_listens_through_the_camera_sound(tmp_path):
    nl, hub, t = make(tmp_path)

    class Audio:
        problem = None

        def __init__(self):
            self.q = queue.Queue()
            self.subs = 0

        def subscribe(self):
            self.subs += 1
            for _ in range(20):
                self.q.put(tone(-40))
            self.q.put(None)   # sound ends
            return self.q

        def unsubscribe(self, q):
            self.subs -= 1

    class Cam:
        audio = Audio()

    hub.cameras["garden"] = Cam()
    nl._listen_once()
    assert Cam.audio.subs == 0 and not nl.listening
    assert abs(nl.level_dbfs(5) - -40) < 0.5
    assert nl.camera_id == "garden"


def test_settings_cleaned():
    s = noise.clean_settings({"offset": "999", "enabled": 0})
    assert s["offset"] == 160 and s["enabled"] is False
