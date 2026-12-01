"""The same stranger matched across cameras (the drive camera and the Ring doorbell) and across
days, by face or, with no face, by build and clothes.  Run:  python -m pytest tests"""
import datetime
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import bodies as bodymod, smart as smartmod, visitors as visitmod  # noqa: E402
from camhub.sightings import SightingLog  # noqa: E402
from test_bodies import setup, visit  # noqa: E402
from test_smart import drain, face  # noqa: E402

T0 = (datetime.datetime.now() - datetime.timedelta(days=2)).replace(microsecond=0)


def at(minutes):
    return (T0 + datetime.timedelta(minutes=minutes)).isoformat(timespec="seconds")


def alike(cos, n=768, i=0, j=1):
    """A body feature exactly `cos` alike to the unit vector along axis i."""
    v = np.zeros(n, np.float32)
    v[i], v[j] = cos, np.sqrt(1 - cos * cos)
    return v


def axis(i, n=768):
    v = np.zeros(n, np.float32)
    v[i] = 1
    return v


class Pics:
    def put_pic(self, data, prefix):
        return None

    def _drop_pic(self, name):
        pass


def sighting(cam, when, body, key=None):
    return {"faces": [], "bodies": [{"feature": body, "clothes": None, "night": False}],
            "camera": cam, "camera_name": {"front": "Drive", "ring-1": "Front Door"}.get(cam, cam),
            "time": when, "clip": None, "key": key}


# ---- the same walk past two cameras ------------------------------------------------------

def test_handover_needs_another_camera_and_a_few_minutes():
    assert bodymod.handover(at(0), "front", at(2), "ring-1")
    assert not bodymod.handover(at(0), "front", at(2), "front")          # the same camera
    assert not bodymod.handover(at(0), "front", at(30), "ring-1")        # half an hour later
    assert not bodymod.handover("rubbish", "front", at(1), "ring-1")


def test_a_stranger_walking_from_the_drive_to_the_door_is_one_visit(tmp_path):
    store = visitmod.VisitorStore(str(tmp_path), Pics())
    # Seen on the drive camera...
    v1, new = store.record(sighting("front", at(0), axis(0)), "normal", "front:1", at(0))
    assert new
    # ... then two minutes later on the doorbell, from another angle: less alike than a
    # returning visitor needs, but close enough for someone just seen on the other camera.
    near = alike(bodymod.VISITOR_BODY["normal"] - bodymod.HANDOVER_EASE / 2)
    v2, new = store.record(sighting("ring-1", at(2), near), "normal", "ring-77", at(2))
    assert not new and v2["id"] == v1["id"]
    assert len(v2["visits"]) == 1                       # one visit, seen on both cameras
    assert v2["visits"][0]["cameras"] == ["ring-1"]
    assert store.cameras(v2) == ["Drive", "Front Door"]
    assert store.seen_elsewhere(v2, "ring-1", at(3)) == ("Drive", 1)
    assert store.seen_elsewhere(v2, "front", at(3)) == ("Front Door", 1)
    pub = store.public(7)[0]
    assert pub["visits"][0]["also"] == ["Front Door"] and pub["week"] == 1

    # The same likeness half an hour later is not enough: that's somebody else.
    other = alike(bodymod.VISITOR_BODY["normal"] - bodymod.HANDOVER_EASE / 2, j=2)
    v3, new = store.record(sighting("ring-1", at(40), other), "normal", "ring-78", at(40))
    assert new and v3["id"] != v1["id"]


def test_doorbell_movement_then_press_is_one_visit(tmp_path):
    store = visitmod.VisitorStore(str(tmp_path), Pics())
    store.record(sighting("ring-1", at(0), axis(0)), "normal", "ring-1", at(0))
    v, new = store.record(sighting("ring-1", at(1), axis(0)), "normal", "ring-2", at(1))
    assert not new and len(v["visits"]) == 1
    # The recording comes later, and is added to the right visit.
    assert store.set_clip("ring-2", "ring-1_20261201_100100")
    assert v["visits"][0]["clips"] == ["ring-1_20261201_100100"]
    # Back the next day: a new visit.
    v, _ = store.record(sighting("ring-1", at(24 * 60), axis(0)), "normal", "ring-3", at(24 * 60))
    assert len(v["visits"]) == 2


# ---- the Who's been log, with visitor memory off --------------------------------------------

def test_log_groups_the_same_walk_across_cameras_and_counts_it_once(tmp_path):
    log = SightingLog(str(tmp_path), Pics(), threaded=False)
    near = alike(bodymod.VISITOR_BODY["strict"] - bodymod.HANDOVER_EASE / 2)
    now = datetime.datetime.now().replace(microsecond=0)
    t = [(now - datetime.timedelta(minutes=m)).isoformat() for m in (60 * 30, 62, 60)]
    a = log.add_person({"time": t[1], "camera": "front", "camera_name": "Drive", "body": axis(0)})
    b = log.add_person({"time": t[2], "camera": "ring-1", "camera_name": "Front Door", "body": near})
    ga, gb = log.get(a)["group"], log.get(b)["group"]
    assert ga == gb                                       # the same person on both cameras
    # Not as alike, and an hour apart: kept apart.
    other = alike(bodymod.VISITOR_BODY["strict"] - bodymod.HANDOVER_EASE / 2, j=2)
    c = log.add_person({"time": (now - datetime.timedelta(minutes=5)).isoformat(), "camera": "ring-1",
                        "camera_name": "Front Door", "body": other})
    assert log.get(c)["group"] != ga
    # A visit 30 hours ago by the same person (just as alike as on the drive): grouped, and
    # counted as a second time this week. The drive and the door 2 minutes apart count once.
    d = log.add_person({"time": t[0], "camera": "front", "camera_name": "Drive", "body": axis(0)})
    assert log.get(d)["group"] == ga
    who = {g["group"]: g for g in log.who("person")}
    assert who[ga]["count"] == 3 and who[ga]["week"] == 2
    assert set(who[ga]["cameras"]) == {"Drive", "Front Door"}
    assert log.seen_lately(ga, 7)[0] == 2
    assert log.find_person(body=axis(0)) == ga


# ---- what the alert says ------------------------------------------------------------------

def test_seen_text():
    assert smartmod.seen_text({"times": 1, "cameras": ["Drive"]}) == ""
    assert smartmod.seen_text({"times": 3, "cameras": ["Drive"], "here": "Drive"}) == "Seen 3 times this week."
    assert smartmod.seen_text({"times": 2, "cameras": ["Drive", "Front Door"], "here": "Drive"}) == \
        "Seen twice this week, also seen on Front Door."
    assert smartmod.seen_text({"times": 1, "cameras": ["Drive"], "elsewhere": ("Drive", 2)}) == \
        "Also on Drive 2 min ago."
    assert smartmod.seen_text({"times": 4, "label": "Leaflet man", "cameras": []}) == \
        "Leaflet man has been 4 times this week."


def test_unknown_visitor_alert_says_how_often_they_have_been(tmp_path):
    hub, w, q, engine, body, _ = setup(tmp_path, visitors={"enabled": True, "visits": 5, "days": 7})
    bob = np.zeros(128, np.float32)
    bob[2] = 1
    visit(hub, w, engine, body, 100, faces=[[face(bob)], [face(bob)]])
    first = drain(q, "stranger")
    assert len(first) == 1 and "this week" not in first[0]["message"]
    visit(hub, w, engine, body, 1000, faces=[[face(bob)], [face(bob)]])
    second = drain(q, "stranger")
    assert len(second) == 1 and "Seen twice this week" in second[0]["message"]
    assert second[0]["seen_times"] == 2 and second[0]["visitor"]
    assert second[0]["message"].endswith("Tap to watch.")


def test_ring_picture_is_matched_with_the_drive_camera(tmp_path):
    """A stranger seen by the drive camera, then at the doorbell: the doorbell alert says so,
    and the doorbell visit joins the same remembered visitor."""
    hub, w, q, engine, body, _ = setup(tmp_path, visitors={"enabled": True, "visits": 5, "days": 7})
    sm = hub.smart
    bob = np.zeros(128, np.float32)
    bob[2] = 1
    visit(hub, w, engine, body, 100, faces=[[face(bob)], [face(bob)]])
    drain(q)
    assert len(sm.visitors.visitors) == 1

    class Det:
        available = True

        def detect_objects(self, img, a, b):
            return []

    hub.detector = Det()
    import cv2
    ok, jpg = cv2.imencode(".jpg", np.zeros((120, 160, 3), np.uint8))
    engine.next = [[face(bob)]]
    sm.engine.largest_face = lambda img: (lambda f: dict(f, size=200, crop=f.get("crop") or b"x"))(engine.next.pop(0)[0])
    look = sm.ring_look(jpg.tobytes(), "ring-1", "Front Door", datetime.datetime.now(), "ring-55")
    assert look and look["visitor"]["id"] == sm.visitors.visitors[0]["id"]
    seen = look["seen"]
    assert seen["elsewhere"][0] == w.name
    assert "Also on" in smartmod.seen_text(seen)
    assert len(sm.visitors.visitors[0]["visits"]) == 1      # the same walk: one visit
