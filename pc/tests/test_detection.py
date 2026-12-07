"""Person detection: the YOLOX detector, the closer look at small movement, and doubtful
people only counting when seen twice (detector.py, camera.py)."""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from camhub import camera as cam_mod  # noqa: E402
from camhub import detector as det_mod  # noqa: E402
from camhub.config import DEFAULT_MOTION, Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402
from camhub.storage import Storage  # noqa: E402

FRAME = np.zeros((360, 640, 3), np.uint8)


class FakeFinder:
    available = True

    def __init__(self, whole, near=()):
        self.whole, self.near, self.near_calls = list(whole), list(near), []

    def find(self, img, min_conf=0.35, wanted=None):
        return [f for f in self.whole if f[1] >= min_conf]

    def find_near(self, frame, box, pad=0.35, min_conf=0.35, wanted=None):
        self.near_calls.append(box)
        return [f for f in self.near if f[1] >= min_conf]


def test_yolox_kinds_and_thresholds():
    finder = FakeFinder([("person", 0.45, (0.1, 0.1, 0.2, 0.5)),     # passes: 0.5 setting eased to 0.4
                         ("person", 0.3, (0.5, 0.1, 0.6, 0.5)),      # too doubtful
                         ("truck", 0.6, (0.0, 0.5, 0.4, 0.9)),
                         ("dog", 0.5, (0.7, 0.7, 0.8, 0.8)),
                         ("chair", 0.9, (0.3, 0.3, 0.4, 0.4)),
                         ("person", 0.9, (0.0, 0.8, 0.9, 0.9))])     # far wider than tall: not a person
    d = det_mod.PersonDetector(finder=finder)
    assert d.available and d.model == "YOLOX"
    got = d.detect_all(FRAME, 0.5, 0.5, 0.45)
    assert [(k, label) for k, label, _, _ in got] == [("person", "person"), ("vehicle", "vehicle"), ("animal", "dog")]
    assert [k for k, _, _ in d.detect_objects(FRAME, 0.5, 0.5)] == ["person", "vehicle"]


def test_closer_look_at_small_movement():
    far = ("person", 0.55, (0.80, 0.20, 0.83, 0.30))
    finder = FakeFinder([], near=[far])
    d = det_mod.PersonDetector(finder=finder)
    # Small movement where nobody was found: looked at again, and the far-off person is found.
    got = d.detect_all(FRAME, 0.5, 0.5, None, focus=(0.78, 0.18, 0.85, 0.32))
    assert [k for k, *_ in got] == ["person"] and len(finder.near_calls) == 1
    # Big movement: no second look (the whole picture was good enough).
    d.detect_all(FRAME, 0.5, 0.5, None, focus=(0.0, 0.0, 0.8, 0.8))
    assert len(finder.near_calls) == 1
    # Someone already found there: no second look either.
    finder.whole = [("person", 0.8, (0.79, 0.19, 0.84, 0.31))]
    d.detect_all(FRAME, 0.5, 0.5, None, focus=(0.78, 0.18, 0.85, 0.32))
    assert len(finder.near_calls) == 1


def test_falls_back_without_yolox():
    class Missing:
        available = False
    d = det_mod.PersonDetector(finder=Missing())
    assert d.model in (None, "MobileNet-SSD")


def make_cam(tmp_path, found, **motion):
    (tmp_path / "config.json").write_text(json.dumps({"storage": {"path": str(tmp_path / "rec")}, "cameras": []}))
    cfg = Config(str(tmp_path / "config.json"))

    class Detector:
        available = True
        model = "YOLOX"

        def __init__(self):
            self.found, self.focus = found, []

        def detect_objects(self, frame, pc, vc, focus=None):
            self.focus.append(focus)
            return list(self.found)

    return cam_mod.Camera({"id": "drive", "name": "Drive", "main_url": "", "sub_url": "",
                           "motion": {**DEFAULT_MOTION, **motion}}, Storage(cfg), EventBus(), Detector())


def test_doubtful_person_needs_a_second_sighting(tmp_path):
    cam = make_cam(tmp_path, [("person", 0.45, (0.4, 0.2, 0.5, 0.7))])
    assert cam._detect(FRAME) == []                          # first time: wait and see
    objs = cam._detect(FRAME)                                 # seen again in the same place
    assert len(objs) == 1 and objs[0]["kind"] == "person"
    # Somewhere else entirely: doubtful again.
    cam.detector.found = [("person", 0.45, (0.0, 0.0, 0.1, 0.3))]
    assert cam._detect(FRAME) == []
    # A sure one counts straight away.
    cam.detector.found = [("person", 0.85, (0.7, 0.2, 0.8, 0.7))]
    assert len(cam._detect(FRAME)) == 1


def test_still_doubtful_person_does_not_start_recording(tmp_path):
    cam = make_cam(tmp_path, [])
    fg = np.zeros((180, 320), np.uint8)
    fg[40:120, 130:160] = 255                                # movement around x 0.4-0.5
    cam._fg = fg
    moving = {"kind": "person", "conf": 0.45, "box": (0.4, 0.2, 0.5, 0.7), "ignored": False,
              "moving": cam._moved_in((0.4, 0.2, 0.5, 0.7))}
    still = {"kind": "person", "conf": 0.45, "box": (0.8, 0.2, 0.9, 0.7), "ignored": False,
             "moving": cam._moved_in((0.8, 0.2, 0.9, 0.7))}
    sure_still = {**still, "conf": 0.9}
    assert moving["moving"] and not still["moving"]
    # Only the one where something moves counts, however sure the model is about the others
    # (a parked car or a boat cover taken for a person never moves).
    assert [b for _, b in cam._people([moving, still, sure_still])] == [(0.4, 0.2, 0.5, 0.7)]


def test_biggest_patch_and_focus(tmp_path):
    fg = np.zeros((180, 320), np.uint8)
    fg[10:12, 10:12] = 255                                    # a speck
    fg[100:140, 250:270] = 255                                # someone
    x1, y1, x2, y2 = cam_mod._biggest_patch(fg)
    assert 0.75 < x1 < 0.8 and 0.8 < x2 < 0.87 and 0.5 < y1 < 0.57 and 0.75 < y2 < 0.8
    assert cam_mod._biggest_patch(np.zeros((10, 10), np.uint8)) is None
    cam = make_cam(tmp_path, [("person", 0.9, (0.7, 0.5, 0.8, 0.8))])
    cam._detect(FRAME, focus=(0.78, 0.55, 0.84, 0.78))
    assert cam.detector.focus == [(0.78, 0.55, 0.84, 0.78)]


def test_still_person_keeps_recording_going(tmp_path):
    cam = make_cam(tmp_path, [])

    class Clip:
        person = True
    cam.clip = Clip()
    cam.last_activity = 0.0
    now = time.monotonic()
    cam._still_person(now, [(0.9, (0.4, 0.2, 0.5, 0.7))])
    assert cam.last_activity == now and cam.last_person[0] == now


def test_person_that_never_shifts_becomes_a_fixture(tmp_path):
    box = (0.6, 0.5, 0.7, 0.9)
    cam = make_cam(tmp_path, [("person", 0.9, box)])
    t = 1000.0
    looks = [cam._fixture(box, t + i * 10) for i in range(6)]
    assert looks == [False, False, False, True, True, True]
    # Someone somewhere else still counts.
    assert cam._fixture((0.1, 0.2, 0.2, 0.6), t + 60) is False
    # Forgotten after a long time unseen.
    assert cam._fixture(box, t + 60 + cam.FIXTURE_FORGET + 1) is False
    # And _detect drops it.
    cam2 = make_cam(tmp_path, [("person", 0.9, box)])
    seen = []
    for _ in range(6):
        for sp in cam2._spots:
            sp["first"] -= 30
        seen.append(len(cam2._detect(FRAME)))
    assert seen[0] == 1 and seen[-1] == 0


def test_detector_cost_is_tracked():
    finder = FakeFinder([("person", 0.9, (0.1, 0.1, 0.2, 0.5))])
    d = det_mod.PersonDetector(finder=finder)
    assert d.cost == 0.0
    d.detect_all(FRAME, 0.5, 0.5, None)
    assert d.cost > 0.0


def test_smart_rules_only_get_still_people_during_a_visit(tmp_path):
    cam = make_cam(tmp_path, [])
    still = {"kind": "person", "conf": 0.8, "box": (0.1, 0.1, 0.2, 0.5), "moving": False}
    walker = {**still, "moving": True}
    car = {"kind": "vehicle", "conf": 0.9, "box": (0.5, 0.5, 0.9, 0.9)}
    # A still "person" on its own: not passed on (vehicles still are).
    assert cam._for_smart([still, car], 1000.0) == [car]
    # Someone walks up, then stands still: still looked at for a minute.
    assert cam._for_smart([walker], 1010.0) == [walker]
    assert cam._for_smart([still], 1050.0) == [still]
    assert cam._for_smart([still], 1080.0) == []
    assert cam._for_smart(None, 1080.0) is None
