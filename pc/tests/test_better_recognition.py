"""Better recognition: waiting for the best look, photo sets, "Was it right?", levels tuned on
your answers, the night spotlight, the AI second opinion and the weekly accuracy score.
Run:  python -m pytest tests"""
import datetime
import os
import sys
import threading
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import ai, faces as facemod, spotlight, stats, tuning  # noqa: E402
from tests.test_follow_learn import axis, kinds, like, with_alice  # noqa: E402
from tests.test_smart import FRAME, face, look, make, person  # noqa: E402


# ---- how good a look is ----------------------------------------------------------------

def test_face_quality_prefers_big_sharp_front_on_faces():
    rng = np.random.default_rng(1)
    crisp = rng.integers(0, 255, (112, 112, 3), dtype=np.uint8)
    smeared = cv2.GaussianBlur(crisp, (31, 31), 12)
    assert facemod.sharpness_of(crisp) > 0.9 > 0.2 > facemod.sharpness_of(smeared)
    # Nose half way between the eyes: facing the camera. Nose near one eye: side-on.
    assert facemod.yaw_of([40, 50, 80, 50, 60, 70, 0, 0, 0, 0]) == 0
    assert facemod.yaw_of([40, 50, 80, 50, 42, 70, 0, 0, 0, 0]) < -0.4
    assert facemod.angle_of(0.1) == "front" and facemod.angle_of(-0.5) == "left" and facemod.angle_of(0.5) == "right"
    good = {"size": 90, "score": 0.95, "yaw": 0.0, "sharp": 0.9}
    small = dict(good, size=30)
    side = dict(good, yaw=0.7)
    blur = dict(good, sharp=0.05)
    q = facemod.quality
    assert q(good) >= facemod.GOOD_QUALITY
    assert q(good) > q(side) and q(good) > q(blur) and q(good) > q(small)
    assert q(small) < facemod.GOOD_QUALITY
    assert q(dict(good, enhanced=True)) < q(good)


# ---- waiting for the best look ---------------------------------------------------------

def poor(feature, size=40):
    """A small, blurred, side-on look: found, but not a good look."""
    f = face(feature, size=size, score=0.9)
    f.update(yaw=0.6, sharp=0.1)
    return f


def test_a_poor_look_that_only_just_matches_waits_for_a_better_one(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    near = like(axis(0), axis(5), 0.42)          # just above the 0.40 level
    engine.next = [[poor(near)]]
    w.on_frame(FRAME, 100, True, [person(0.5, 0.9)], False)
    look(hub, w)
    assert "known_person" not in kinds(q)          # not decided on one poor look
    # The wait ends: decided from the best look of the visit.
    w.on_frame(FRAME, 112, False, [], False)
    got = kinds(q)
    assert got["known_person"][0]["title"].endswith("Alice") or "Alice" in got["known_person"][0]["title"]
    assert "stranger" not in got


def test_two_poor_looks_that_agree_are_enough(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    near = like(axis(0), axis(5), 0.42)
    for t in (100, 102):
        engine.next = [[poor(near)]]
        w.on_frame(FRAME, t, True, [person(0.5, 0.9)], False)
        look(hub, w)
    assert "known_person" in kinds(q)


def test_poor_unknown_faces_dont_make_a_stranger_until_the_end(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    for t in (100, 102, 104):
        engine.next = [[poor(axis(3))]]
        w.on_frame(FRAME, t, True, [person(0.5, 0.9)], False)
        look(hub, w)
    assert "stranger" not in kinds(q)              # three poor looks: still waiting
    w.on_frame(FRAME, 115, False, [], False)
    s = kinds(q)["stranger"][0]                    # decided on the best look at the end
    assert s["unconfirmed"] is False and "unknown visitor" in s["title"]


def test_a_good_look_at_a_stranger_alerts_without_waiting(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    for t in (100, 102):
        engine.next = [[face(axis(3), size=90)]]
        w.on_frame(FRAME, t, True, [person(0.5, 0.9)], False)
        look(hub, w)
    assert "stranger" in kinds(q)


# ---- photo sets ------------------------------------------------------------------------

def test_photo_set_knows_light_and_angle_and_says_whats_missing(tmp_path):
    store = facemod.KnownStore(str(tmp_path))
    p = store.add_person("Alice")
    day = facemod.jpeg(np.full((40, 40, 3), (30, 120, 200), np.uint8))    # colourful: daytime
    store.add_face(p["id"], axis(0), day, look={"angle": "front"})
    c = store.coverage(p)
    assert c["day"] == 1 and c["night"] == 0 and set(c["missing"]) == {"more", "night", "side"}
    assert "at night" in c["tip"] and "side" in c["tip"]
    assert store.lacks(p, {"night": True, "angle": "front"})
    assert not store.lacks(p, {"night": False, "angle": "front"})
    store.add_face(p["id"], axis(1), facemod.jpeg(np.full((40, 40, 3), 60, np.uint8)), look={"angle": "left"})
    store.add_face(p["id"], axis(2), day, look={"angle": "right"})
    c = store.coverage(p)
    assert c["night"] == 1 and c["side"] == 2 and c["missing"] == []
    pub = store.public()["people"][0]
    assert pub["coverage"]["tip"] == "Good set of photos." and pub["faces"][1]["night"] is True


def test_add_a_face_from_the_live_camera(tmp_path):
    hub, w, q, engine, path = make(tmp_path)
    p = hub.smart.store.add_person("Bob")
    cam = hub.cameras["front"]
    cam.hires_frame = lambda sharpest=False: np.full((360, 640, 3), 90, np.uint8)
    f = face(axis(7), size=80)
    f["yaw"] = 0.5
    engine.next = [[f]]
    hub.smart.add_face_from_live(p["id"], "front")
    saved = hub.smart.store.find_person(p["id"])["faces"][0]
    assert saved["angle"] == "right" and saved["night"] is True
    engine.next = [[face(axis(8), size=12)]]
    try:
        hub.smart.add_face_from_live(p["id"], "front")
        raise AssertionError("a tiny face should be refused")
    except ValueError as e:
        assert "closer" in str(e)


# ---- tuning ----------------------------------------------------------------------------

def test_best_level_moves_towards_your_answers():
    base = 0.40
    # Family faces at 0.38-0.45 that were right, strangers at 0.30-0.34: relax a little.
    rows = [(0.38, True), (0.39, True), (0.42, True), (0.45, True), (0.30, False), (0.32, False), (0.34, False)]
    t = tuning.best_level(rows, base, -0.06, 0.08)
    assert 0.34 < t <= 0.38
    # Strangers taken for family at 0.41-0.44: stricter.
    rows = [(0.41, False), (0.43, False), (0.44, False), (0.5, True), (0.55, True), (0.6, True)]
    t = tuning.best_level(rows, base, -0.06, 0.08)
    assert 0.44 < t <= 0.48
    # Too few answers: leave it alone.
    assert tuning.best_level(rows[:3], base, -0.06, 0.08) is None


def test_person_level_and_spots_with_nobody_there(tmp_path):
    t = tuning.Tuning(str(tmp_path))
    hedge = (0.1, 0.2, 0.2, 0.6)
    assert t.person_level("front", 0.5) == 0.5
    for c in (0.55, 0.58, 0.6):
        t.record("person", False, camera="front", conf=c, box=hedge)
    assert t.person_level("front", 0.5) == 0.62
    assert t.person_level("back", 0.5) == 0.5
    t.record("person", True, camera="front", conf=0.6, box=(0.6, 0.2, 0.7, 0.8))
    assert t.person_level("front", 0.5) == 0.59           # never so high a real person is missed
    assert t.in_false_spot("front", (0.1, 0.21, 0.2, 0.6), 0.6, 0.59)
    assert not t.in_false_spot("front", (0.1, 0.21, 0.2, 0.6), 0.95, 0.59)    # very sure: still counts
    assert not t.in_false_spot("front", (0.6, 0.2, 0.7, 0.8), 0.6, 0.59)
    # Kept over a restart; "start again" forgets it.
    t2 = tuning.Tuning(str(tmp_path))
    assert t2.person_level("front", 0.5) == 0.59
    t2.forget()
    assert t2.person_level("front", 0.5) == 0.5


def test_tuned_face_level_is_used_and_can_be_switched_off(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    smart = hub.smart
    assert smart.face_threshold() == facemod.FACE_MATCH["normal"]
    for s, ok in [(0.36, True), (0.37, True), (0.38, True), (0.39, True), (0.25, False), (0.28, False)]:
        smart.tuning.record("face", ok, score=s)
    assert smart.face_threshold() < 0.37
    # Now a 0.37 face is known.
    engine.next = [[face(like(axis(0), axis(5), 0.37), size=90)]]
    w.on_frame(FRAME, 100, True, [person(0.5, 0.9)], False)
    look(hub, w)
    assert "known_person" in kinds(q)
    smart.update_settings({"faces": {"tuned": False}})
    assert smart.face_threshold() == facemod.FACE_MATCH["normal"]
    st = smart.state()["tuning"]
    assert st["answers"]["face"] == 6 and st["on"] is False


def test_camera_ignores_a_person_shape_where_you_said_nobody_was(tmp_path):
    from tests.test_detection import FRAME as DFRAME, make_cam
    hedge = (0.1, 0.2, 0.2, 0.6)
    cam = make_cam(tmp_path, [("person", 0.85, hedge)], person_confidence=0.5)
    levels = []
    real = cam.detector.detect_objects
    cam.detector.detect_objects = lambda frame, pc, vc, focus=None: levels.append(pc) or real(frame, pc, vc, focus)
    assert len(cam._detect(DFRAME)) == 1
    t = tuning.Tuning(str(tmp_path / "smart"))
    for c in (0.6, 0.62, 0.64):
        t.record("person", False, camera="drive", conf=c, box=hedge)
    cam.tuning = t
    assert cam._detect(DFRAME) == []                       # the hedge again: ignored
    assert levels[-1] == 0.65                              # and the detector must be a bit surer
    cam.detector.found = [("person", 0.85, (0.6, 0.2, 0.7, 0.8))]
    assert len(cam._detect(DFRAME)) == 1                   # somewhere else: still a person


def test_question_answers_tune_too(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    visit_unsure = like(axis(0), axis(5), 0.36)
    engine.next = [[face(visit_unsure)]]
    w.on_frame(FRAME, 100, True, [person(0.5, 0.9)], False)
    look(hub, w)
    w.on_frame(FRAME, 115, False, [], False)
    qs = hub.smart.questions.public()
    assert len(qs) == 1
    hub.smart.questions.answer(qs[0]["id"], "yes")
    a = hub.smart.tuning.data["answers"][-1]
    assert a["kind"] == "face" and a["ok"] is True and abs(a["score"] - 0.36) < 0.01 and a["source"] == "question"


# ---- "Was it right?" -------------------------------------------------------------------

def logged(hub, **kw):
    s = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "camera": "front", "camera_name": "Front",
         "clip": None, "visit": "v1", "face": None, "face_crop": facemod.jpeg(np.zeros((20, 20, 3), np.uint8)),
         "face_size": 60, "box": (0.4, 0.3, 0.5, 0.9), "conf": 0.7}
    s.update(kw)
    return hub.smart.log.add_person(s)


def test_review_right_wrong_and_not_a_person(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    smart = hub.smart
    bob = smart.store.add_person("Bob")
    a_face = like(axis(0), axis(6), 0.6)
    right = logged(hub, face=a_face, person_id=alice["id"], person_name="Alice", by="face")
    wrong = logged(hub, face=axis(9), person_id=alice["id"], person_name="Alice", by="face")
    stranger = logged(hub, face=axis(11))
    ghost = logged(hub, face=None, face_crop=None, head_crop=facemod.jpeg(np.zeros((9, 9, 3), np.uint8)),
                   box=(0.1, 0.2, 0.2, 0.6), conf=0.56)
    r = smart.review()
    assert r["waiting"] == 4 and {p["name"] for p in r["people"]} == {"Alice", "Bob"}

    said = smart.review_answer(right, "right")
    assert "Alice" in said
    faces_now = [f for f in smart.store.find_person(alice["id"])["faces"]]
    assert len(faces_now) == 2          # 0.6 alike: a new look worth keeping

    said = smart.review_answer(wrong, "wrong", target_id=bob["id"])
    assert "Bob" in said
    assert smart.store.match_face(axis(9), 0.4)[0]["name"] == "Bob"
    assert smart.store.find_person(alice["id"])["not_faces"]
    assert smart.log.get(wrong)["name"] == "Bob"

    smart.review_answer(stranger, "right")
    said = smart.review_answer(ghost, "not_person")
    assert "won't count" in said and smart.log.get(ghost) is None
    assert smart.review()["waiting"] == 0

    t = smart.tuning.data["answers"]
    faces_ = [a for a in t if a["kind"] == "face"]
    # Alice right; not Alice; right not to take the stranger for family. (Bob had no faces yet
    # to compare with, so that one only teaches his face.)
    assert [a["ok"] for a in faces_] == [True, False, False]
    people = [a for a in t if a["kind"] == "person"]
    assert [a["ok"] for a in people] == [True, True, True, False] and people[-1]["conf"] == 0.56
    assert smart.tuning.in_false_spot("front", (0.1, 0.2, 0.2, 0.6), 0.6, 0.5)

    try:
        smart.review_answer("nope", "right")
        raise AssertionError
    except KeyError:
        pass


def test_review_api(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from camhub.smart_api import add_smart_routes
    hub, w, q, engine, alice = with_alice(tmp_path)
    hub.smart.update_settings({"log": {"people": True}})
    sid = logged(hub, face=like(axis(0), axis(6), 0.7), person_id=alice["id"], person_name="Alice", by="face")
    app = FastAPI()
    add_smart_routes(app, hub)
    c = TestClient(app)
    r = c.get("/api/smart/review").json()
    assert r["waiting"] == 1 and r["items"][0]["id"] == sid
    r = c.post(f"/api/smart/review/{sid}", json={"answer": "right"}).json()
    assert "Alice" in r["said"] and r["waiting"] == 0
    assert c.post(f"/api/smart/review/{sid}", json={"answer": "maybe"}).status_code == 400
    assert c.get("/api/smart").json()["review_waiting"] == 0
    assert c.delete("/api/smart/tuning").json()["answers"]["face"] == 0


# ---- light at night --------------------------------------------------------------------

class FakeRelayPtz:
    def __init__(self):
        self.calls = []

    def set_relay(self, on, token=None):
        self.calls.append((on, token))
        return "RELAY_OUTPUT_000"


def test_spotlight_lights_unknown_people_who_come_close_at_night(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    smart = hub.smart
    cam = hub.cameras["front"]
    cam.ptz = FakeRelayPtz()
    smart.update_settings({"spotlight": {"enabled": True, "how": "camera", "seconds": 5}})
    night = np.full((360, 640, 3), 70, np.uint8)          # grey: the camera's infrared picture
    day = FRAME.copy()
    day[:, :, 2] = 200                                    # colour: daytime
    # Daytime: no light.
    w.on_frame(day, 100, True, [person(0.5, 0.9, h=0.5)], False)
    assert cam.ptz.calls == [] and not hub.smart._jobs.empty()
    look(hub, w)
    w.on_frame(day, 140, False, [], False)
    # Far off at night: no light either.
    w.on_frame(night, 200, True, [person(0.5, 0.5, h=0.15)], False)
    assert cam.ptz.calls == []
    look(hub, w)
    w.on_frame(night, 240, False, [], False)
    # Close at night: light on, and the face check waits for it.
    w.on_frame(night, 300, True, [person(0.5, 0.95, h=0.5)], False)
    for _ in range(50):
        if cam.ptz.calls:
            break
        time.sleep(0.02)
    assert cam.ptz.calls == [(True, None)]
    assert hub.smart._jobs.empty()
    w.on_frame(night, 300 + spotlight.SETTLE + 0.1, True, [person(0.5, 0.95, h=0.5)], False)
    assert not hub.smart._jobs.empty()                    # now it looks, in the light
    # Once per visit, and not again straight away.
    assert not smart.spotlight.wanted("front", (0.4, 0.4, 0.6, 0.95), True)
    smart.spotlight.stop()


def test_spotlight_with_a_smart_home_light_and_try_it(tmp_path):
    hub, w, q, engine, alice = with_alice(tmp_path)
    ran = []

    class Links:
        data = {"devices": [{"id": "garden", "name": "Garden light", "kind": "sonoff"}]}

        def device(self, dev_id):
            return next((d for d in self.data["devices"] if d["id"] == dev_id), None)

        def run_rule(self, rule, e):
            ran.append(rule)
            return [{"ok": True}]

    hub.home_links = Links()
    hub.smart.update_settings({"spotlight": {"enabled": True, "how": "link", "device": "garden", "seconds": 30}})
    st = hub.smart.state()
    assert st["light_devices"] == [{"id": "garden", "name": "Garden light", "kind": "sonoff"}]
    r = hub.smart.test_spotlight("front")
    assert r["ok"] and "Garden light" in r["said"]
    a = ran[0]["actions"][0]
    assert a["device"] == "garden" and a["do"] == "on" and abs(a["for_minutes"] - 0.5) < 1e-9
    hub.smart.update_settings({"spotlight": {"device": ""}})
    try:
        hub.smart.test_spotlight("front")
        raise AssertionError
    except ValueError as e:
        assert "Pick the light" in str(e)


# ---- AI second opinion -----------------------------------------------------------------

class FakeRunner:
    section = {"sources": [{"id": "local", "name": "Local"}]}

    def source(self, source_id=""):
        return {"id": "local", "kind": "ollama"}


def test_second_opinion_on_questions_and_strangers(tmp_path, monkeypatch):
    hub, w, q, engine, alice = with_alice(tmp_path)
    hub.agents = FakeRunner()
    smart = hub.smart
    smart.second._threaded = False
    sent = []

    def chat(src, system, prompt, images=(), **kw):
        sent.append((prompt, len(images)))
        if "Is the close-up Alice" in prompt:
            return '{"same": "yes", "sure": 0.8, "description": "Woman in a red coat walking to the door"}'
        return '{"same": "yes", "sure": 0.9, "description": "Man in a dark hood carrying a parcel"}'

    monkeypatch.setattr(ai, "chat", chat)
    # Off: nothing asked.
    engine.next = [[face(like(axis(0), axis(5), 0.36))]]
    w.on_frame(FRAME, 100, True, [person(0.5, 0.9)], False)
    look(hub, w)
    w.on_frame(FRAME, 115, False, [], False)
    assert sent == []
    for qq in smart.questions.public():
        smart.questions.forget(qq["id"])
    kinds(q)

    smart.update_settings({"second_opinion": {"enabled": True}})
    engine.next = [[face(like(axis(0), axis(6), 0.35))]]
    w.on_frame(FRAME, 200, True, [person(0.5, 0.9)], False)
    look(hub, w)
    w.on_frame(FRAME, 215, False, [], False)
    qs = smart.questions.public()
    assert qs[0]["ai"]["same"] == "yes" and "red coat" in qs[0]["ai"]["description"]
    assert sent[-1][1] == 3      # close-up, whole picture, one of Alice's photos

    # A stranger: no family photos, so "same" is never claimed; the alert gets a description.
    for t in (300, 302):
        engine.next = [[face(axis(3), size=90)]]
        w.on_frame(FRAME, t, True, [person(0.5, 0.9)], False)
        look(hub, w)
    got = kinds(q)
    assert "stranger" in got
    d = got["person_described"][0]
    assert d["alert"] is False and "dark hood" in d["description"] and d["about"] == got["stranger"][0]["title"]
    rec = next(a for a in smart.activity if a["type"] == "stranger")
    assert "dark hood" in rec["ai"]


# ---- the weekly accuracy score ---------------------------------------------------------

def test_weekly_accuracy_score_and_report_line(tmp_path):
    now = [datetime.datetime(2026, 12, 17, 12).timestamp()]
    t = tuning.Tuning(str(tmp_path), clock=lambda: now[0])
    for ok in (True, True, True, False):
        t.record("face", ok, score=0.5)
    t.record("person", False, camera="front", conf=0.5)
    now[0] -= 7 * 86400
    t.record("face", True, score=0.5)
    t.record("face", False, score=0.5)
    votes = [{"at": datetime.datetime(2026, 12, 16, 9).timestamp(), "vote": "up"}]
    w = t.weekly(votes, today=datetime.date(2026, 12, 17))
    this = w["this"]
    assert this["people"] == {"right": 3, "wrong": 1, "percent": 75}
    assert this["detection"]["right"] == 4 and this["detection"]["wrong"] == 1
    assert this["alerts"]["right"] == 1 and this["checked"] == 10 and this["score"] == 80
    assert w["before"]["score"] == 75 and len(w["days"]) == 7 and w["days"][-1]["checked"] == 9
    line = stats.accuracy_line({"this": this, "before": w["before"]})
    assert line == "Accuracy: 80% right (10 checked), up 5 points."
    assert stats.accuracy_line({"this": {"checked": 0}, "before": {}}) is None
