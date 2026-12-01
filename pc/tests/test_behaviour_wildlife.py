"""Suspicious behaviour (trying doors, peering in, crouching by cars, tools at night) and the
animal and wildlife log.  Run:  python -m pytest tests"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import behaviour, smart, wildlife  # noqa: E402
from camhub.config import DEFAULT_MOTION, Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402
from camhub.storage import Storage  # noqa: E402

from test_smart import FRAME, drain, make, person, vehicle  # noqa: E402

DOOR = [[0.45, 0.4], [0.55, 0.4], [0.55, 0.8], [0.45, 0.8]]
WINDOW = [[0.3, 0.3], [0.5, 0.3], [0.5, 0.45], [0.3, 0.45]]
DAY = np.full((360, 640, 3), (40, 120, 200), np.uint8)    # a colour picture: daytime


def busy_frame(seed):
    """A picture with something changing at hand height by the door."""
    f = FRAME.copy()
    rng = np.random.default_rng(seed)
    f[150:280, 280:360] = rng.integers(0, 255, (130, 80, 3), dtype=np.uint8)
    return f


def test_spots_are_checked(tmp_path):
    out = smart.clean_camera({"spots": [
        {"kind": "door", "points": DOOR, "name": "Front door"},
        {"kind": "window", "points": WINDOW},
        {"kind": "garage", "points": DOOR},            # not a kind we know
        {"kind": "car", "points": [[0, 0], [0.1, 0.1]]},  # not enough points
    ]})
    assert [(s["kind"], s["name"]) for s in out["spots"]] == [("door", "Front door"), ("window", "Window 2")]
    assert behaviour.clean_settings({"tools": "sometimes", "when": "away", "door_handle": 0}) == {
        **behaviour.DEFAULT_BEHAVIOUR, "when": "away", "door_handle": False}


def test_trying_the_door_handle_alerts_once(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    hub.smart.update_camera("front", {"spots": [{"kind": "door", "points": DOOR, "name": "the front door"}]})
    t = 1000.0
    for i in range(8):
        w.on_frame(busy_frame(i), t + i, True, [person(0.5, 0.82, h=0.42, w=0.12)], False)
    got = drain(q, "suspicious")
    assert len(got) == 1
    e = got[0]
    assert e["behaviour"] == "door_handle" and e["person"] and e["smart"]
    assert "the front door" in e["message"] and e["title"] == "Front: someone trying the door"
    assert "Someone trying the door" in hub.cameras["front"].seen


def test_waiting_at_the_door_is_not_trying_it(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    hub.smart.update_camera("front", {"spots": [{"kind": "door", "points": DOOR}]})
    for i in range(30):
        w.on_frame(FRAME, 2000.0 + i, True, [person(0.5, 0.82, h=0.42, w=0.12)], False)
    assert not drain(q, "suspicious")


def test_peering_in_a_window_but_not_walking_past(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    hub.smart.update_camera("front", {"spots": [{"kind": "window", "points": WINDOW, "name": "the lounge window"}]})
    # Walking past under the window: nothing.
    for i, x in enumerate([0.2, 0.3, 0.4, 0.5, 0.6]):
        w.on_frame(DAY, 100.0 + i, True, [person(x, 0.8, h=0.45)], False)
    assert not drain(q, "suspicious")
    # Standing with their face at it.
    for i in range(8):
        w.on_frame(DAY, 200.0 + i, True, [person(0.4, 0.8, h=0.45)], False)
    got = drain(q, "suspicious")
    assert len(got) == 1 and got[0]["behaviour"] == "peering" and "lounge window" in got[0]["message"]


def test_crouching_by_a_car(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    car = (0.5, 0.5, 0.8, 0.8)
    # Standing by the car: nothing.
    for i in range(6):
        w.on_frame(DAY, 300.0 + i, True, [person(0.47, 0.8, h=0.3, w=0.1), vehicle(car)], False)
    assert not drain(q, "suspicious")
    # Then crouching down beside it.
    for i in range(6):
        w.on_frame(DAY, 306.0 + i, True, [person(0.47, 0.8, h=0.14, w=0.12), vehicle(car)], False)
    got = drain(q, "suspicious")
    assert len(got) == 1 and got[0]["behaviour"] == "crouching_car"


def test_crouching_in_the_garden_away_from_cars_is_fine(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    for i in range(3):
        w.on_frame(DAY, 400.0 + i, True, [person(0.2, 0.8, h=0.3, w=0.1), vehicle((0.6, 0.5, 0.9, 0.8))], False)
    for i in range(10):
        w.on_frame(DAY, 403.0 + i, True, [person(0.2, 0.8, h=0.14, w=0.12), vehicle((0.6, 0.5, 0.9, 0.8))], False)
    assert not drain(q, "suspicious")


class ToolFinder:
    available = True

    def __init__(self, finds):
        self.finds = finds
        self.looks = 0

    def find_near(self, frame, box, pad=0.35, min_conf=0.35, wanted=None):
        self.looks += 1
        return [f for f in self.finds if wanted is None or f[0] in wanted]


def test_carrying_a_tool_at_night_only(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    finder = ToolFinder([("baseball bat", 0.6, (0.42, 0.55, 0.47, 0.75))])
    w.behaviour.finder = finder
    # By day (a colour picture, settings say night only): no closer look at all.
    hub.smart.update_settings({"behaviour": {"tools": "night"}})
    smart_now = smart.datetime.datetime
    try:
        class Noon(smart_now):
            @classmethod
            def now(cls, tz=None):
                return smart_now(2026, 12, 1, 12, 0)
        smart.datetime.datetime = Noon
        for i in range(3):
            w.on_frame(DAY, 500.0 + i, True, [person(0.5, 0.8)], False)
        assert finder.looks == 0 and not drain(q, "suspicious")
        # At night (the infrared picture is black and white).
        for i in range(3):
            w.on_frame(FRAME, 600.0 + i * 3, True, [person(0.5, 0.8)], False)
    finally:
        smart.datetime.datetime = smart_now
    got = drain(q, "suspicious")
    assert len(got) == 1 and got[0]["behaviour"] == "tools_night" and got[0]["tool"] == "bar or bat"
    assert "carrying a bar or bat" in got[0]["title"]


def test_behaviour_off(tmp_path):
    hub, w, q, _, _ = make(tmp_path)
    hub.smart.update_settings({"behaviour": {"enabled": False}})
    hub.smart.update_camera("front", {"spots": [{"kind": "door", "points": DOOR}]})
    for i in range(8):
        w.on_frame(busy_frame(i), 700.0 + i, True, [person(0.5, 0.82, h=0.42, w=0.12)], False)
    assert not drain(q, "suspicious")


# ---- wildlife ---------------------------------------------------------------------------

def test_what_animal_it_is():
    orange = np.full((40, 40, 3), (20, 90, 220), np.uint8)    # BGR: a fox's coat
    grey = np.full((40, 40, 3), 100, np.uint8)
    assert wildlife.guess_species("dog", orange, night=False, person_near=False) == "fox"
    assert wildlife.guess_species("cat", orange, night=False, person_near=False) == "fox"
    assert wildlife.guess_species("dog", grey, night=False, person_near=True) == "dog"
    assert wildlife.guess_species("dog", grey, night=True, person_near=False) == "fox"
    assert wildlife.guess_species("dog", grey, night=True, person_near=True) == "dog"
    assert wildlife.guess_species("cat", grey, night=True, person_near=False) == "cat"
    assert wildlife.guess_species("bird", grey, night=False, person_near=False) == "bird"
    assert wildlife.guess_species("cow", grey, night=True, person_near=False) == "other"
    assert wildlife.is_night(FRAME) and not wildlife.is_night(DAY)


def test_people_that_are_really_animals_are_dropped():
    objs = [{"kind": "person", "conf": 0.55, "box": (0.1, 0.6, 0.3, 0.8)},
            {"kind": "animal", "label": "dog", "conf": 0.6, "box": (0.1, 0.62, 0.31, 0.8)},
            {"kind": "person", "conf": 0.9, "box": (0.6, 0.2, 0.7, 0.8)}]
    out = wildlife.drop_animal_people(objs)
    assert [o["conf"] for o in out] == [0.6, 0.9]
    assert wildlife.animal_shaped((0.1, 0.6, 0.3, 0.8), 0.5)
    assert not wildlife.animal_shaped((0.6, 0.2, 0.7, 0.8), 0.5)


class NoFinder:
    available = False


class FakeCam:
    def __init__(self):
        self.id = "front"
        self.cfg = {"name": "Front"}
        self.clip = None
        self.seen = []

    def add_seen(self, label):
        self.seen.append(label)


def make_log(tmp_path, clock):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"storage": {"path": str(tmp_path / "rec")}, "cameras": []}))

    class Hub:
        config = Config(str(p))
        events = EventBus()
    hub = Hub()
    return hub, wildlife.Wildlife(hub, finder=NoFinder(), threaded=False, clock=clock)


def test_wildlife_log_visits_alerts_and_learning(tmp_path):
    now = [1_800_000_000.0]
    hub, log = make_log(tmp_path, lambda: now[0])
    q = hub.events.subscribe()
    cam = FakeCam()
    fox = [{"label": "cat", "conf": 0.7, "box": (0.2, 0.6, 0.35, 0.8)}]
    # A "cat" at night: logged as a cat, a quiet event (no alert).
    for i in range(5):
        log.seen(cam, FRAME, fox, 100.0 + i * 4)
    events = drain(q, "animal")
    assert len(events) == 1 and events[0]["alert"] is False and events[0]["species"] == "cat"
    assert events[0]["picture"].startswith("/api/wildlife/pics/")
    assert len(log.entries) == 1 and log.entries[0]["night"] and cam.seen == ["Cat"]
    assert log.pic_path(log.entries[0]["pic"])
    # It was a fox, twice: it learns that a "cat" at night on this camera is a fox.
    log.correct(log.entries[0]["id"], "fox")
    now[0] += 600
    log.tick(400.0)
    log.seen(cam, FRAME, fox, 400.0)
    log.correct(log.entries[0]["id"], "fox")
    now[0] += 600
    log.tick(800.0)
    hub.config.data["wildlife"]["alert"] = ["fox"]
    log.seen(cam, FRAME, fox, 800.0)
    events = drain(q, "animal")
    assert events[-1]["species"] == "fox" and events[-1]["alert"] is True
    assert [e["species"] for e in log.entries] == ["fox", "fox", "fox"]
    s = log.summary()
    assert s[0]["species"] == "fox" and s[0]["month"] == 3 and s[0]["night"] == 3
    # Saved, and back after a restart.
    _, again = make_log(tmp_path, lambda: now[0])
    assert len(again.entries) == 3 and again.learnt
    # Old entries go, with their pictures.
    pic = log.entries[-1]["pic"]
    log.update_settings({"days": 1})
    now[0] += 2 * 86400
    assert log.tidy() == 3 and not log.entries and log.pic_path(pic) is None


def test_animal_movement_records_without_alert(tmp_path):
    from camhub import camera as cam_mod

    (tmp_path / "config.json").write_text(json.dumps({"storage": {"path": str(tmp_path / "rec")}, "cameras": []}))
    cfg = Config(str(tmp_path / "config.json"))

    class Detector:
        available = True

        def detect_all(self, frame, a, b, c):
            return [("animal", "dog", 0.7, (0.1, 0.6, 0.3, 0.8)), ("person", "person", 0.5, (0.1, 0.6, 0.3, 0.8))]

    cam = cam_mod.Camera({"id": "garden", "name": "Garden", "main_url": "", "sub_url": "",
                          "motion": {**DEFAULT_MOTION, "person_only": False}}, Storage(cfg), EventBus(), Detector())

    class Wild:
        def __init__(self):
            self.got = []

        def quiet(self):
            return True

        def check_person(self, *a):
            return None

        def seen(self, cam, frame, animals, now, person_recent=False):
            self.got.append([a["label"] for a in animals])

    cam.wildlife = Wild()
    objs = cam._detect(FRAME)
    assert objs == [] and cam.wildlife.got == [["dog"]]     # the "person" was the dog
    started = []
    cam._start_clip = lambda trigger, person, frame, boxes, alert=None: started.append((trigger, person, alert))
    cam._on_motion(FRAME, time.monotonic(), [])
    assert started == [("animal", False, False)]
    # A person as well: a normal person recording.
    started.clear()
    cam._on_motion(FRAME, time.monotonic(), [(0.9, (0.5, 0.2, 0.6, 0.8))])
    assert started == [("person", True, None)]
