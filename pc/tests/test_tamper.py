"""Camera tamper alerts (tamper.py), on made-up pictures."""
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from camhub import tamper  # noqa: E402


def scene(seed=1, w=640, h=360):
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 90, np.uint8)
    img[: h // 3] = (200, 170, 120)      # sky
    for _ in range(60):
        x, y = int(rng.integers(0, w)), int(rng.integers(h // 4, h))
        cw, ch = int(rng.integers(15, 110)), int(rng.integers(15, 100))
        col = tuple(int(c) for c in rng.integers(20, 235, 3))
        cv2.rectangle(img, (x, y), (x + cw, y + ch), col, -1)
    for _ in range(25):
        p1 = (int(rng.integers(0, w)), int(rng.integers(0, h)))
        p2 = (int(rng.integers(0, w)), int(rng.integers(0, h)))
        cv2.line(img, p1, p2, tuple(int(c) for c in rng.integers(0, 255, 3)), 3)
    return img


NOISE = [np.random.default_rng(i).integers(0, 8, (360, 640, 3), dtype=np.uint8) for i in range(5)]
WIDE = scene(1, w=1100)


def noisy(img, rng):
    n = NOISE[int(rng.integers(0, len(NOISE)))]
    return cv2.add(img, n)


class Run:
    def __init__(self, sens="normal"):
        self.w = tamper.TamperWatch(sens)
        self.t = 0.0
        self.rng = np.random.default_rng(7)
        self.changes = []

    def feed(self, img, seconds, noise=True):
        for _ in range(int(seconds)):
            self.t += 1.0
            ch = self.w.feed(noisy(img, self.rng) if noise else img, self.t)
            if ch:
                self.changes.append((round(self.t), ch["state"], ch["kind"]))
        return self

    def kinds(self, state="problem"):
        return [k for _, s, k in self.changes if s == state]


BASE = WIDE[:, :640].copy()


def learnt(sens="normal"):
    return Run(sens).feed(BASE, 60)


def test_quiet_when_nothing_happens():
    r = learnt().feed(BASE, 300)
    assert r.changes == []


def test_covered():
    r = learnt()
    r.feed(np.full_like(BASE, 60), 30)
    assert r.kinds() == ["covered"]
    r.feed(BASE, 15)
    assert r.kinds("ok") == ["covered"]


def test_black():
    r = learnt()
    r.feed(np.zeros_like(BASE), 30)
    assert r.kinds() == ["dark"]


def test_blurred():
    r = learnt()
    r.feed(cv2.GaussianBlur(BASE, (0, 0), 12), 30)
    assert r.kinds() == ["blurred"]


def test_needs_to_last():
    r = learnt()
    r.feed(np.full_like(BASE, 60), 10).feed(BASE, 60)
    assert r.changes == []


def test_moved_and_turned_back():
    r = learnt()
    r.feed(WIDE[:, 250:890].copy(), 40)
    assert r.kinds() == ["moved"]
    r.feed(WIDE[:, 250:890].copy(), 60)      # the new view counts as usual now
    assert r.kinds() == ["moved"]
    r.feed(BASE, 30)
    assert r.kinds("ok") == ["moved"]


def test_completely_different_view():
    r = learnt()
    r.feed(scene(9), 40)
    assert r.kinds() == ["moved"]


def test_someone_walking_past():
    r = learnt()
    img = BASE.copy()
    cv2.rectangle(img, (250, 100), (350, 350), (40, 40, 40), -1)
    r.feed(img, 8).feed(BASE, 30)
    assert r.changes == []


def test_slow_darkening_is_not_tamper():
    r = learnt()
    for i in range(240):
        f = 1.0 - 0.95 * i / 240
        r.feed((BASE.astype(np.float32) * f).astype(np.uint8), 1)
    assert r.kinds() == [], r.changes


def test_night_switch_is_ignored():
    r = learnt()
    night = cv2.cvtColor(cv2.cvtColor(BASE, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    night = cv2.GaussianBlur((night * 0.6).astype(np.uint8), (0, 0), 1.5)
    r.feed(np.zeros_like(BASE), 2).feed(night, 120).feed(BASE, 60)
    assert r.changes == []
    r.feed(np.full_like(BASE, 60), 30)        # covered at night (grey) is still noticed
    assert r.kinds() == ["covered"]


def test_pc_turning_the_camera_is_not_tamper():
    r = learnt()
    assert r.w.pause(r.t) is None
    r.feed(WIDE[:, 300:940].copy(), 100)
    assert r.changes == []


def test_turning_clears_a_moved_alert():
    r = learnt()
    r.feed(WIDE[:, 250:890].copy(), 40)
    ch = r.w.pause(r.t)
    assert ch["state"] == "cleared" and ch["kind"] == "moved"


def test_before_after_picture():
    jpg = tamper.before_after(BASE, np.zeros_like(BASE))
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[1] > img.shape[0] * 3


def test_sun_and_shadows_are_not_tamper():
    r = learnt()
    bright = cv2.convertScaleAbs(BASE, alpha=1.3, beta=10)
    shade = BASE.copy()
    shade[:, :320] = (shade[:, :320] * 0.5).astype(np.uint8)
    r.feed(bright, 60).feed(shade, 60).feed(BASE, 30)
    assert r.changes == []


def test_parked_van_is_not_tamper():
    r = learnt()
    img = BASE.copy()
    cv2.rectangle(img, (0, 150), (260, 360), (230, 230, 230), -1)
    r.feed(img, 120)
    assert r.changes == []


def test_sensitivity_changes_how_long():
    r = learnt("high")
    r.feed(np.full_like(BASE, 60), 20)
    assert r.kinds() == ["covered"]
    r = learnt("low")
    r.feed(np.full_like(BASE, 60), 30)
    assert r.kinds() == []


def test_health_sends_tamper_alerts_with_a_picture(tmp_path):
    import json
    from camhub.config import Config
    from camhub.events import EventBus
    from camhub.health import HealthMonitor

    p = tmp_path / "config.json"
    p.write_text(json.dumps({"storage": {"path": str(tmp_path / "rec")}, "cameras": []}))

    class Store:
        def put_pic(self, data, prefix):
            assert data[:2] == b"\xff\xd8"
            return "e_1.jpg"

    class Cam:
        id, cfg, clip = "front", {"name": "Front"}, None
        tamper = tamper.TamperWatch()

    class Hub:
        config = Config(str(p))
        events = EventBus()
        cameras = {}
        smart = type("S", (), {"store": Store()})()

    hub = Hub()
    h = HealthMonitor(hub)
    cam = Cam()
    hub.cameras["front"] = cam
    h.attach(cam)
    q = hub.events.subscribe()
    h.on_tamper(cam, {"state": "problem", "kind": "covered", "before": BASE, "after": np.zeros_like(BASE)})
    h.on_tamper(cam, {"state": "problem", "kind": "covered", "before": BASE, "after": np.zeros_like(BASE)})
    e = q.get_nowait()
    assert q.empty()
    assert e["kind"] == "camera_tamper" and e["tamper"] == "covered" and e["picture"] == "/api/smart/pics/e_1.jpg"
    assert e["title"] == "Front: camera covered" and h.status()[0]["picture"]
    h.on_tamper(cam, {"state": "ok", "kind": "covered"})
    assert q.get_nowait()["state"] == "ok" and h.status() == []
    h.update({"tamper_sensitivity": "high", "tamper_alerts": False})
    assert cam.tamper.sensitivity == "high" and cam.tamper.enabled is False
