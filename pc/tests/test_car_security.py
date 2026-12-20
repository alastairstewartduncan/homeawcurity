"""Car security: people hanging around your car, and your car moving or leaving.
Run:  python -m pytest tests"""
import contextlib
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import autoresponse, carwatch, smart  # noqa: E402
from camhub import faces as facemod  # noqa: E402

from test_smart import drain, make, person, vehicle  # noqa: E402

SPOT = [[0.5, 0.5], [0.8, 0.5], [0.8, 0.85], [0.5, 0.85]]
CAR = (0.52, 0.52, 0.78, 0.82)
RNG = np.random.default_rng(7)
TEXTURE = RNG.integers(0, 255, (360, 640), dtype=np.uint8)


def picture(car=CAR, day=False, texture=TEXTURE):
    """Night (black and white) or day (colour) picture, with a car-like pattern where the car is."""
    img = np.full((360, 640, 3), (60, 140, 90) if day else (90, 90, 90), np.uint8)
    if car is not None:
        x1, y1, x2, y2 = int(car[0] * 640), int(car[1] * 360), int(car[2] * 640), int(car[3] * 360)
        patch = texture[y1:y2, x1:x2]
        img[y1:y2, x1:x2] = np.dstack([patch] * 3)
    return img


@contextlib.contextmanager
def at_hour(hour):
    real = smart.datetime.datetime

    class Fixed(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 12, 18, hour, 0)
    smart.datetime.datetime = Fixed
    try:
        yield
    finally:
        smart.datetime.datetime = real


def with_spot(tmp_path, presence=False):
    hub, w, q, engine, path = make(tmp_path, presence=presence)
    hub.smart.update_camera("front", {"spots": [{"kind": "car", "points": SPOT, "name": "the drive"}]})
    return hub, w, q


def park(w, start=1.0, day=False):
    """Watching starts with the car already on the drive."""
    f = picture(day=day)
    w.on_frame(f, start, False, None, False)
    for t in (1, 2, 3):
        w.on_frame(f, start + t, False, [vehicle(CAR)], False)
    assert len(w.parked) == 1 and w.parked[0].get("mine") == "the drive"


def test_settings_are_checked():
    out = carwatch.clean_settings({"when": "sometimes", "linger_seconds": 2, "moved": 0})
    assert out == {**carwatch.DEFAULT_CAR_SECURITY, "linger_seconds": 5, "moved": False}
    assert carwatch.clean_settings({"when": "away", "linger_seconds": "45"})["linger_seconds"] == 45
    assert carwatch.should_alert("night_or_away", False, True) and not carwatch.should_alert("night", False, True)


def test_off_without_a_car_or_spot(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    assert not hub.smart.car_security_on(w.rules)
    hub.smart.update_camera("front", {"spots": [{"kind": "car", "points": SPOT}]})
    assert hub.smart.car_security_on(w.rules)
    hub.smart.update_settings({"car_security": {"enabled": False}})
    assert not hub.smart.car_security_on(w.rules)


def test_someone_hanging_around_the_car_at_night(tmp_path):
    hub, w, q = with_spot(tmp_path)
    park(w)
    f = picture()
    with at_hour(2):
        # Walking past along the pavement at the top of the picture: nothing.
        for i, x in enumerate([0.1, 0.3, 0.5, 0.7, 0.9]):
            w.on_frame(f, 10 + i, True, [vehicle(CAR), person(x, 0.3, h=0.2)], False)
        assert not drain(q, "car_security")
        # Standing at the driver's door, moving about a bit, for over 20 s.
        for i in range(25):
            w.on_frame(f, 100 + i, True, [vehicle(CAR), person(0.5 + (i % 3) * 0.01, 0.8, h=0.3)], False)
    got = drain(q, "car_security")
    assert len(got) == 1
    e = got[0]
    assert e["car_event"] == "lingering" and e["person"] and e["car"] == "the drive"
    assert e["title"] == "Front: someone hanging around the drive" and e.get("alert") is not False
    assert "Car security" in hub.cameras["front"].seen


def test_lingering_by_day_with_someone_home_is_fine(tmp_path):
    hub, w, q = with_spot(tmp_path, presence=True)
    hub.presence.report("phone", "Phone", True)
    park(w, day=True)
    f = picture(day=True)
    with at_hour(12):
        for i in range(30):
            w.on_frame(f, 100 + i, True, [vehicle(CAR), person(0.5, 0.8, h=0.3)], False)
    assert not drain(q, "car_security")
    # Nobody home: the same alerts, even by day.
    hub.presence.report("phone", "Phone", False)
    w.carwatch.last_linger = -1e9
    with at_hour(12):
        for i in range(30):
            w.on_frame(f, 200 + i, True, [vehicle(CAR), person(0.5, 0.8, h=0.3)], False)
    got = drain(q, "car_security")
    assert len(got) == 1 and got[0]["car_event"] == "lingering"


def test_car_leaving_at_night(tmp_path):
    hub, w, q = with_spot(tmp_path)
    park(w)
    with at_hour(3):
        # The car isn't found for a while (hard to make out in the dark), but it's still there.
        f = picture()
        for t in range(20, 60, 3):
            w.on_frame(f, t, True, [], False)
        assert len(w.parked) == 1 and not drain(q, "car_security")
        # Then it really goes: the drive is empty.
        empty = picture(car=None)
        for t in range(60, 90, 3):
            w.on_frame(empty, t, True, [], False)
    got = drain(q, "car_security")
    assert len(got) == 1 and got[0]["car_event"] == "left"
    assert got[0]["title"] == "Front: the drive has gone" and got[0].get("alert") is not False
    assert not w.parked


def test_car_being_moved(tmp_path):
    hub, w, q = with_spot(tmp_path)
    park(w)
    moved = (0.42, 0.5, 0.68, 0.8)
    with at_hour(1):
        for i, box in enumerate([(0.5, 0.52, 0.76, 0.82), (0.47, 0.51, 0.73, 0.81), moved, moved, moved]):
            w.on_frame(picture(car=box), 20 + i, True, [vehicle(box)], False)
    got = drain(q, "car_security")
    assert len(got) == 1 and got[0]["car_event"] == "moved" and "has moved" in got[0]["message"]


def test_family_driving_off_is_quiet(tmp_path):
    hub, w, q = with_spot(tmp_path)
    park(w)
    w.carwatch.family_seen(30, "Sarah")
    with at_hour(23):
        empty = picture(car=None)
        for t in range(40, 70, 3):
            w.on_frame(empty, t, True, [], False)
    got = drain(q, "car_security")
    assert len(got) == 1 and got[0]["alert"] is False and got[0]["family"]
    assert "Sarah" in got[0]["message"]


def test_driving_off_by_day_when_home_is_noted_quietly(tmp_path):
    hub, w, q = with_spot(tmp_path, presence=True)
    hub.presence.report("phone", "Phone", True)
    park(w, day=True)
    with at_hour(10):
        empty = picture(car=None, day=True)
        for t in range(40, 70, 3):
            w.on_frame(empty, t, True, [], False)
    got = drain(q, "car_security")
    assert len(got) == 1 and got[0]["alert"] is False
    assert autoresponse.weight_of(got[0]) == (0.0, None)


def test_your_marked_car_counts_without_a_spot(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    f = picture()
    car = hub.smart.store.add_car("Golf")
    hub.smart.store.add_car_sample(car["id"], facemod.vehicle_signature(f, CAR))
    assert hub.smart.car_security_on(w.rules)
    w.on_frame(f, 1, False, None, False)
    for t in (2, 3, 4):
        w.on_frame(f, t, False, [vehicle(CAR)], False)
    assert w.parked and w.parked[0]["mine"] == "Golf"
    with at_hour(2):
        for t in range(20, 50, 3):
            w.on_frame(picture(car=None), t, True, [], False)
    got = drain(q, "car_security")
    assert len(got) == 1 and got[0]["title"] == "Front: Golf has gone"


def test_night_vision_switching_on_is_not_the_car_leaving(tmp_path):
    hub, w, q = with_spot(tmp_path)
    park(w, day=True)
    other = np.random.default_rng(99).integers(0, 255, (360, 640), dtype=np.uint8)
    with at_hour(17):
        # Dusk: the picture turns black and white and the car looks different, and isn't found.
        f = picture(texture=other)
        for t in range(20, 60, 3):
            w.on_frame(f, t, True, [], False)
    assert len(w.parked) == 1 and not drain(q, "car_security")
