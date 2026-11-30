"""What's normal, thumbs up/down and the automatic response.  Run:  python -m pytest tests"""
import datetime
import os
import queue
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import autoresponse, feedback, routine  # noqa: E402
from camhub.autoresponse import AutoResponse  # noqa: E402
from camhub.feedback import Feedback, key_of  # noqa: E402
from camhub.homelinks import event_keys  # noqa: E402
from camhub.routine import Routine  # noqa: E402
from test_alerts import MON, Clock, FakeHub, make_config  # noqa: E402


class Now:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class Presence:
    def __init__(self, where="away"):
        self.where = where

    def state(self):
        return {"where": self.where}


class Links:
    def __init__(self, devices):
        self.data = {"devices": devices}
        self._jobs = queue.Queue()
        self.ran = []

    def run_rule(self, rule, e):
        self.ran.append(rule)

    def drain(self):
        while not self._jobs.empty():
            self._jobs.get_nowait()()


def events_of(hub):
    q = hub.events.subscribe()
    return q


def drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def make(tmp_path, now, **extra):
    tmp_path.mkdir(parents=True, exist_ok=True)
    config, path = make_config(tmp_path, extra or None)
    hub = FakeHub(config)
    hub.smart = None
    return hub


# ---------- what's normal ----------

def learn_week(r, now, hours=(8, 17), cam="front"):
    for d in range(1, 9):
        day = now - datetime.timedelta(days=d)
        for h in hours:
            r.note(cam, "person", day.replace(hour=h, minute=10))
    r.data["first_day"] = (now - datetime.timedelta(days=8)).date().isoformat()


def test_learning_then_unusual_time(tmp_path):
    now = Now(MON.replace(hour=3, minute=5))
    hub = make(tmp_path, now)
    r = Routine(hub, local_now=now)
    q = events_of(hub)
    # Still learning: nothing is flagged.
    assert r.learning()
    assert r.on_event({"type": "stranger", "camera": "front", "camera_name": "Front"}) is None
    learn_week(r, now.t)
    assert not r.learning()
    assert r.usual_share("front", "person", 8, now.t) == 1.0
    assert r.usual_share("front", "person", 3, now.t) == 0.0
    ev = r.on_event({"type": "stranger", "camera": "front", "camera_name": "Front", "clip": "c1"})
    assert ev["type"] == "unusual" and ev["hour"] == 3 and ev["clip"] == "c1"
    assert "last 8 days" in ev["message"]
    assert [e["type"] for e in drain(q)] == ["unusual"]
    # Only once in a while per camera.
    assert r.on_event({"type": "stranger", "camera": "front"}) is None
    # Normal hours aren't flagged; nor is family.
    now.t = MON.replace(hour=8, minute=30)
    r._last_unusual.clear()
    assert r.on_event({"type": "stranger", "camera": "front"}) is None
    now.t = MON.replace(hour=13)
    assert r.on_event({"type": "known_person", "camera": "front"}) is None


def test_this_is_normal_and_saved(tmp_path):
    now = Now(MON.replace(hour=3))
    hub = make(tmp_path, now)
    r = Routine(hub, local_now=now)
    learn_week(r, now.t)
    assert r.unusual("front", "person")
    r.mark_normal("front", "person", 3)
    assert not r.unusual("front", "person")
    # Kept after a restart.
    r2 = Routine(hub, local_now=now)
    assert r2.is_normal_hour("front", "person", 3)
    assert r2.learned_days() == 8
    r2.forget_normal("front", "person", 3)
    assert r2.unusual("front", "person")


def test_settings_are_checked(tmp_path):
    hub = make(tmp_path, None)
    r = Routine(hub)
    s = r.update({"linger_minutes": 500, "unusual_alerts": False})
    assert s["linger_minutes"] == 60 and s["unusual_alerts"] is False
    try:
        r.update({"learn_days": "lots"})
        assert False
    except ValueError:
        pass


class Cam:
    def __init__(self, cam_id):
        self.id = cam_id
        self.cfg = {"name": "Front"}
        self.last_person = None
        self.clip = None


def test_lingering_at_night(tmp_path):
    now = Now(MON.replace(hour=2))
    mono = Clock(1000.0)
    hub = make(tmp_path, now)
    cam = Cam("front")
    hub.cameras = {"front": cam}
    r = Routine(hub, local_now=now, mono=mono)
    q = events_of(hub)
    # Learning: overnight counts as unusual. Someone seen for 3 minutes.
    for _ in range(0, 181, 2):
        cam.last_person = (mono.t, [])
        r.check_lingering()
        mono.t += 2
    evs = [e for e in drain(q) if e["type"] == "lingering"]
    assert len(evs) == 1 and evs[0]["minutes"] == 2
    # Not again for the same visit.
    cam.last_person = (mono.t, [])
    assert r.check_lingering() == []
    # Family seen during a visit: no alert.
    mono.t += 100
    r._episodes.clear()
    cam.last_person = (mono.t, [])
    r.check_lingering()
    r.on_event({"type": "known_person", "camera": "front"})
    for _ in range(100):
        mono.t += 2
        cam.last_person = (mono.t, [])
        assert r.check_lingering() == []
    # In the day nobody lingers (while learning).
    now.t = MON.replace(hour=14)
    r._episodes.clear()
    for _ in range(100):
        mono.t += 2
        cam.last_person = (mono.t, [])
        assert r.check_lingering() == []


class Watcher:
    id = "front"
    name = "Front"


def sig(hue):
    c = [0.0] * 26
    c[hue] = 1.0
    return {"c": c, "v": [0.0] * 7 + [1.0], "night": False}


def test_same_vehicle_passing(tmp_path):
    clock = Clock(10_000.0)
    hub = make(tmp_path, None)
    r = Routine(hub, clock=clock, local_now=lambda: MON.replace(hour=11))
    red, blue = sig(0), sig(9)
    assert r.vehicle_passed(Watcher, red) is None
    clock.t += 30
    assert r.vehicle_passed(Watcher, red) is None      # same drive-by
    clock.t += 300
    assert r.vehicle_passed(Watcher, blue) is None     # another car
    assert r.vehicle_passed(Watcher, red, known=True) is None   # your own car
    clock.t += 300
    assert r.vehicle_passed(Watcher, red) is None      # 2nd pass
    clock.t += 300
    ev = r.vehicle_passed(Watcher, red)                # 3rd pass
    assert ev["type"] == "repeat_vehicle" and ev["passes"] == 3 and ev["minutes"] == 16
    # "This is normal": that vehicle is ignored from now on.
    assert r.ignore_vehicle(ev["vehicle_ref"])
    for _ in range(4):
        clock.t += 300
        assert r.vehicle_passed(Watcher, red) is None
    # Too far apart: not counted together.
    for _ in range(4):
        clock.t += 3600
        assert r.vehicle_passed(Watcher, blue) is None


# ---------- thumbs up and down ----------

def test_votes_hold_back_alerts(tmp_path):
    clock = Clock(1_000_000.0)
    hub = make(tmp_path, None)
    fb = Feedback(hub, clock=clock)
    alert = {"type": "line_crossed", "camera": "front", "camera_name": "Front", "rule": "Gate",
             "time": "2026-11-23T14:05:00", "person": True}
    key, words = key_of(alert)
    assert key == "front|line_crossed|afternoon|Gate"
    assert "Gate" in words and "afternoon" in words
    assert "2 more" in fb.vote(alert, "down")["said"]
    fb.vote(alert, "down")
    res = fb.vote(alert, "down")
    assert res["muted"] and "won't alert" in res["said"]
    # Held back now, but only that line, camera and time of day.
    assert fb.tag_event(dict(alert))["alert"] is False
    assert "alert" not in fb.tag_event(dict(alert, time="2026-11-23T22:00:00"))
    assert "alert" not in fb.tag_event(dict(alert, rule="Drive"))
    # Kept after a restart.
    assert Feedback(hub, clock=clock).tag_event(dict(alert))["alert"] is False
    # "Useful" brings them back.
    res = fb.vote(alert, "up")
    assert not res["muted"] and "back on" in res["said"]
    assert "alert" not in fb.tag_event(dict(alert))


def test_votes_with_ups_and_undo(tmp_path):
    clock = Clock(1_000_000.0)
    hub = make(tmp_path, None)
    fb = Feedback(hub, clock=clock)
    motion = {"type": "clip_started", "camera": "front", "person": False, "time": "2026-11-23T03:00:00"}
    assert key_of(motion)[0] == "front|motion|night"
    fb.vote(motion, "up")
    for _ in range(4):
        assert not fb.vote(motion, "down")["muted"]   # it was useful once
    fb.data["votes"] = []
    for _ in range(3):
        fb.vote(motion, "down")
    assert [m["key"] for m in fb.public()["muted"]] == ["front|motion|night"]
    assert fb.unmute("front|motion|night")
    assert fb.public()["muted"] == []
    assert not fb.vote(motion, "down")["muted"]       # counting starts again


def test_never_muted_and_teaches_normal(tmp_path):
    clock = Clock(1_000_000.0)
    now = Now(MON.replace(hour=3))
    hub = make(tmp_path, now)
    hub.routine = Routine(hub, local_now=now)
    fb = Feedback(hub, clock=clock)
    odd = {"type": "unusual", "camera": "front", "camera_name": "Front", "time": "2026-11-23T03:00:00",
           "hour": 3, "kind": "person"}
    for _ in range(5):
        res = fb.vote(odd, "down")
    assert not res["muted"] and "normal now" in res["said"]
    assert hub.routine.is_normal_hour("front", "person", 3)
    assert "alert" not in fb.tag_event(dict(odd))
    try:
        fb.vote(odd, "sideways")
        assert False
    except ValueError:
        pass


# ---------- automatic response ----------

def responder(tmp_path, where="away", hour=23, devices=None, **settings):
    now = Now(MON.replace(hour=hour))
    hub = make(tmp_path, now)
    hub.presence = Presence(where)
    hub.home_links = Links(devices if devices is not None else [
        {"id": "g", "kind": "sonoff", "name": "Garden"},
        {"id": "a", "kind": "alexa", "name": "Echo warning"}])
    clock = Clock(5000.0)
    ar = AutoResponse(hub, clock=clock, local_now=now)
    if settings:
        ar.update(settings)
    return ar, hub, clock, now


def test_response_when_sure_and_away(tmp_path):
    ar, hub, clock, now = responder(tmp_path)
    q = events_of(hub)
    # A person alone isn't enough, even at night.
    assert ar.on_event({"type": "person", "camera": "front", "person": True}) is None
    clock.t += 10
    ev = ar.on_event({"type": "stranger", "camera": "front", "camera_name": "Front", "clip": "c1",
                      "picture": "/api/smart/pics/e_1.jpg"})
    assert ev is not None and ev["type"] == "auto_response"
    assert "Garden on for 10 min" in ev["message"] and "Alexa warning" in ev["message"]
    assert "unknown visitor" in ev["message"] and ev["picture"].endswith("e_1.jpg")
    hub.home_links.drain()
    acts = hub.home_links.ran[0]["actions"]
    assert [(a["device"], a["do"]) for a in acts] == [("g", "on"), ("a", "run")]
    assert acts[0]["for_minutes"] == 10
    assert [e["type"] for e in drain(q)] == ["auto_response"]
    # Waits before running again.
    clock.t += 60
    assert ar.on_event({"type": "loitering", "camera": "front", "person": True, "clip": "c2"}) is None
    assert ar._waiting[0]["clips"] == ["c1", "c2"]


def test_response_not_when_home_family_or_day(tmp_path):
    ar, hub, clock, _ = responder(tmp_path, where="home")
    assert ar.on_event({"type": "returning_stranger", "camera": "front"}) is None
    ar2, _, clock2, _ = responder(tmp_path / "b")
    ar2.on_event({"type": "known_person", "camera": "front"})
    assert ar2.on_event({"type": "loitering", "camera": "front", "person": True}) is None
    # Daytime: a stranger alone isn't enough, a stranger who hangs around is.
    ar3, hub3, clock3, _ = responder(tmp_path / "c", hour=13)
    assert ar3.on_event({"type": "stranger", "camera": "front"}) is None
    ev = ar3.on_event({"type": "loitering", "camera": "front", "person": True, "rule": "Gate"})
    assert ev is not None
    # In daylight the light stays off (after dark only).
    assert "Garden" not in ev["message"] and "Alexa warning" in ev["message"]
    # A delivery counts for less.
    ar4, _, _, _ = responder(tmp_path / "d", hour=13)
    ar4.on_event({"type": "parcel_arrived", "camera": "front"})
    ar4.on_event({"type": "stranger", "camera": "front"})
    assert ar4.on_event({"type": "loitering", "camera": "front", "person": True}) is None


def test_response_switched_off_and_cautious(tmp_path):
    ar, _, _, _ = responder(tmp_path, enabled=False)
    assert ar.on_event({"type": "lingering", "camera": "front"}) is None
    ar2, _, _, _ = responder(tmp_path / "b", sureness="cautious")
    assert ar2.on_event({"type": "stranger", "camera": "front"}) is None
    assert ar2.on_event({"type": "loitering", "camera": "front", "person": True}) is not None
    try:
        ar2.update({"sureness": "very"})
        assert False
    except ValueError:
        pass


def test_response_test_stop_and_devices(tmp_path):
    ar, hub, _, _ = responder(tmp_path, hour=13, devices=[{"id": "h", "kind": "hue", "name": "Porch"}])
    assert ar.light_device()["id"] == "h" and ar.alexa_device() is None
    ev = ar.test()
    assert ev["test"] and "Porch on" in ev["message"]
    assert ar.cancel() == ["light off"]
    hub.home_links.drain()
    assert hub.home_links.ran[-1]["actions"][0]["do"] == "off"
    ar.update({"light_device": "", "alexa": False, "evidence": False})
    assert "Nothing to switch on" in ar.test()["message"]
    pub = ar.public()
    assert pub["lights"] == [{"id": "h", "name": "Porch", "kind": "hue"}] and pub["history"]


def test_response_evidence_pack(tmp_path):
    ar, hub, clock, _ = responder(tmp_path)
    built = []

    class Ev:
        def _clip_exists(self, c):
            return True

        def _sightings(self, clips):
            return []

        def build(self, clips, sightings, title=None):
            p = tmp_path / "export-1.zip"
            p.write_bytes(b"zip")
            built.append((clips, title))
            return str(p), "Evidence-Front.zip", "abc"
    hub.evidence = Ev()
    ar.on_event({"type": "lingering", "camera": "front", "camera_name": "Front", "clip": "c1"})
    assert ar.check_evidence() == []          # recording still going
    ar.on_event({"type": "clip_saved", "camera": "front", "clip": "c1"})
    clock.t += 130
    assert len(ar.check_evidence()) == 1
    assert built == [(["c1"], "Front automatic response")]
    assert [p["file"] for p in ar.packs()] == ["Evidence-Front.zip"]
    assert ar.pack_path("Evidence-Front.zip") and ar.pack_path("../config.json") is None


def test_follow_boost(tmp_path):
    from camhub.follow import Follower

    class Ptz:
        available = True

    class Smart:
        rules = {"property": [[0, 0], [1, 0], [1, 1]]}

        class hub:
            settings = {"tracking": {"follow": False, "zoom": False, "max_seconds": 120}}

    class C:
        id = "front"
        ptz = Ptz()
        smart = Smart()

    f = Follower(C())
    assert not f.settings["follow"]
    assert f.boost(60)
    assert f.settings["follow"] and f.enabled()
    C.smart.rules = {"property": []}
    f2 = Follower(C())
    assert not f2.boost(60)


def test_event_words():
    assert "unusual" in event_keys({"type": "lingering"})
    assert event_keys({"type": "repeat_vehicle"}) == {"unusual"}
    assert autoresponse.weight_of({"type": "stranger", "unconfirmed": True})[0] == 0.3
    assert autoresponse.weight_of({"type": "known_person"})[0] == 0
    assert routine.kind_of({"type": "clip_started", "person": False}) is None
    assert feedback.kind_of({"type": "clip_started", "person": True}) == "person"


def test_routes(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from camhub.guard_api import add_guard_routes

    ar, hub, _, now = responder(tmp_path)
    hub.routine = Routine(hub, local_now=now)
    hub.feedback = Feedback(hub)
    hub.response = ar
    app = FastAPI()
    add_guard_routes(app, hub)
    c = TestClient(app)
    g = c.get("/api/guard").json()
    assert g["response"]["light_now"] == "Garden" and g["routine"]["learning"]
    assert c.put("/api/guard/response", json={"light_minutes": 5}).json()["response"]["settings"]["light_minutes"] == 5
    assert c.put("/api/guard/response", json={"sureness": "x"}).status_code == 400
    assert c.put("/api/guard/nope", json={}).status_code == 404
    alert = {"type": "vehicle", "camera": "front", "time": "2026-11-23T10:00:00", "vote": "down"}
    for _ in range(3):
        r = c.post("/api/guard/vote", json=alert).json()
    assert r["muted"]
    assert c.post("/api/guard/unmute", json={"key": r["key"]}).json()["feedback"]["muted"] == []
    assert c.post("/api/guard/vote", json={"type": "", "vote": "up"}).status_code == 400
    assert "Alexa warning" in c.post("/api/guard/response/test", json={}).json()["message"]
    assert c.post("/api/guard/response/stop").json()["done"] == ["light off"]
    assert c.get("/api/guard/packs/nothing.zip").status_code == 404
