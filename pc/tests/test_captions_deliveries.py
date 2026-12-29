"""Captions on recordings (captions.py) and when parcels usually come (deliveries.py)."""
import collections
import datetime
import json
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import assistant, auth, captions, deliveries, search  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402
from camhub.storage import Storage  # noqa: E402

REAL_MODEL = all(os.path.isfile(p) for p in (search.VISION, search.TEXT, search.TOKENIZER))


class FakeStore:
    known = {"people": [{"name": "Sarah"}], "cars": [{"id": "c1", "name": "Blue Golf"}]}


class FakeWatcher:
    def __init__(self, cam_id="front", name="Front"):
        self.id = cam_id
        self.name = name
        self.status = {"state": "empty", "since": None, "picture": None}

        class Cam:
            def latest_jpeg(self):
                return b"\xff\xd8jpeg", 1
        self.cam = Cam()

    def parcel_status(self):
        return dict(self.status)


class FakeSmart:
    def __init__(self):
        self.store = FakeStore()
        self.activity = collections.deque()
        self.settings = {"vehicles": {"enabled": True, "watch": []}, "cameras": {}}
        self.watchers = {"front": FakeWatcher()}
        self.published = []
        self.home = True

    def someone_home(self):
        return self.home

    def publish(self, watcher, kind, title, message, picture, extra):
        self.published.append({"type": kind, "title": title, "message": message, "picture": picture, **extra})

    def log_plates_on(self):
        return False

    def add(self, kind, when, camera="front", **extra):
        self.activity.appendleft({"type": kind, "camera": camera, "camera_name": "Front",
                                  "time": when.isoformat(timespec="seconds"), **extra})


def make_hub(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "server": {"password_hash": auth.hash_password("pw123456")},
        "storage": {"path": str(tmp_path / "rec")},
        "cameras": [{"id": "front", "name": "Front"}]}))
    config = Config(str(cfg_path))

    class Hub:
        pass

    hub = Hub()
    hub.config = config
    hub.storage = Storage(config)
    hub.events = EventBus()
    hub.cameras = {}
    hub.smart = FakeSmart()
    return hub


def add_clip(hub, when, person=True, seen=None, duration=20):
    clip_id, base = hub.storage.new_clip_paths("front", when)
    with open(base + ".mp4", "wb") as f:
        f.write(b"\0" * 10)
    meta = {"start": when.isoformat(timespec="seconds"), "duration": duration, "person": person}
    if seen:
        meta["seen"] = seen
    with open(base + ".json", "w") as f:
        json.dump(meta, f)
    return clip_id


# ---- captions -----------------------------------------------------------------------------------

def test_compose_sentences():
    f = captions.read_seen(["Stranger", "Parcel"])
    f["wear"] = "a red coat"
    f["move"] = "towards"
    assert captions.compose(f) == "A courier in a red coat walked up to the house and left a parcel"
    f = captions.read_seen(["Sarah", "Parcel taken by Sarah"])
    assert captions.compose(f) == "Sarah took the parcel in"
    f = captions.read_seen(["Unknown vehicle", "Parked vehicle"])
    f["vehicles"][0]["desc"] = "white van"
    assert captions.compose(f) == "A white van parked outside"
    f = captions.read_seen(["Blue Golf"], car_names={"blue golf"})
    assert captions.compose(f) == "Blue Golf arrived"
    f = captions.read_seen(["Person", "Loitering by the car"])
    f["people"] = 2
    assert captions.compose(f) == "Two people hung around by the car"
    assert captions.compose(captions.blank_facts()) == "Movement, but nobody was seen"
    night = captions.blank_facts()
    night["night"] = True
    assert "dark" in captions.compose(night)
    # A guess still being asked about ("Sarah?") isn't used as a name.
    assert captions.read_seen(["Sarah?"])["names"] == []


def test_movement():
    assert captions.movement([(0, (0.4, 0.4, 0.5, 0.6)), (5, (0.3, 0.2, 0.6, 0.9))]) == "towards"
    assert captions.movement([(0, (0.3, 0.2, 0.6, 0.9)), (5, (0.4, 0.4, 0.5, 0.6))]) == "away"
    assert captions.movement([(0, (0.0, 0.4, 0.1, 0.6)), (5, (0.6, 0.4, 0.7, 0.6))]) == "past"
    assert captions.movement([(0, (0.0, 0.4, 0.1, 0.6))]) is None


def test_caption_written_and_found(tmp_path):
    hub = make_hub(tmp_path)
    hub.search = None
    cap = captions.Captioner(hub)
    hub.captions = cap
    t = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(hours=1)
    cid = add_clip(hub, t, seen=["Stranger"])
    other = add_clip(hub, t - datetime.timedelta(minutes=30), person=False)
    # The parcel was spotted just after the recording ended.
    hub.smart.add("parcel_arrived", t + datetime.timedelta(seconds=60))
    q = hub.events.subscribe(bookkeeping=True)
    assert cap.caption_clip(cid) == "A courier left a parcel"
    assert cap.caption_clip(other) == "Movement, but nobody was seen"
    meta = hub.storage.clip_meta(cid)
    assert meta["caption"] == "A courier left a parcel" and "parcel" in meta["caption_words"]
    assert q.get_nowait()["type"] == "clip_captioned"
    listed = hub.storage.clips(t.date().isoformat())
    assert {c["id"]: c["caption"] for c in listed}[cid] == "A courier left a parcel"
    # Found by other words for the same thing.
    for words in ("package delivered", "delivery driver", "stranger", "someone with a parcel"):
        found = captions.find(hub, words)
        assert found and found[0]["id"] == cid, words
    assert captions.find(hub, "white van") == []
    results, notes = captions.find_all(hub, "parcel")
    assert results[0]["id"] == cid and notes == {"captions": True, "pictures": False}
    # Backfill only picks recordings without a caption.
    assert cap.backfill() == 0
    hub.storage.update_meta(cid, {"caption_v": 0})
    assert cap.backfill() == 1


def test_search_route_works_with_captions_only(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    hub = make_hub(tmp_path)
    hub.search = search.ClipSearch(hub, model=search.ClipModel(vision="/nope.onnx"))
    hub.captions = captions.Captioner(hub)
    t = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(minutes=20)
    cid = add_clip(hub, t, seen=["Sarah"])
    hub.captions.caption_clip(cid)
    app = FastAPI()
    search.add_routes(app, hub)
    captions.add_routes(app, hub)
    c = TestClient(app)
    r = c.get("/api/search", params={"q": "sarah"}).json()
    assert [x["id"] for x in r["results"]] == [cid]
    assert r["results"][0]["caption"] == "Sarah came by"
    assert c.get("/api/captions/status").json()["settings"]["enabled"] is True
    assert c.put("/api/captions/settings", json={"enabled": False}).json()["enabled"] is False
    assert c.get("/api/search", params={"q": "sarah"}).status_code == 503
    assert c.post(f"/api/clips/{cid}/caption").json()["caption"] == "Sarah came by"


def test_assistant_uses_captions(tmp_path):
    hub = make_hub(tmp_path)
    hub.search = None
    hub.captions = captions.Captioner(hub)
    now = datetime.datetime.now().replace(microsecond=0)
    cid = add_clip(hub, now - datetime.timedelta(minutes=30), seen=["Stranger"])
    hub.smart.add("parcel_arrived", now - datetime.timedelta(minutes=29))
    hub.captions.caption_clip(cid)
    items = assistant.happenings(hub, now - datetime.timedelta(hours=2), now)
    assert any(i.get("clip") == cid for i in items)
    found = assistant._describe_search(hub, "courier", now - datetime.timedelta(days=1), now, now)
    assert found and found[0]["clip"] == cid and found[0]["title"] == "A courier left a parcel"


class VoteModel:
    """Stands in for CLIP: every close-up "looks" exactly like the words given."""
    available = True
    error = ""

    def __init__(self):
        self.slots = {}

    def text(self, words):
        v = np.zeros(512, np.float32)
        v[self.slots.setdefault(words, len(self.slots))] = 1.0
        return v


def test_clothes_and_vehicle_answers_only_when_sure(tmp_path):
    hub = make_hub(tmp_path)

    class S:
        model = VoteModel()
    hub.search = S()
    cap = captions.Captioner(hub)
    red_coat = (S.model.text("a person wearing red clothes") + S.model.text(captions.CLOTHES_PROMPTS["coat"]))
    red_coat /= np.linalg.norm(red_coat)
    assert cap.describe_person([red_coat]) == "a red coat"
    assert cap.describe_person([red_coat], night=True) == "a coat"
    unsure = np.full(512, 1 / np.sqrt(512), np.float32)
    assert cap.describe_person([unsure]) is None
    van = S.model.text("a white vehicle") + S.model.text("a van")
    van /= np.linalg.norm(van)
    assert cap.describe_vehicle([van]) == "white van"
    assert cap.describe_vehicle([unsure]) == "vehicle"


@pytest.mark.skipif(not REAL_MODEL, reason="CLIP model files not downloaded (CI downloads them)")
def test_real_model_answers_questions(tmp_path):
    hub = make_hub(tmp_path)

    class S:
        model = search.ClipModel()
    hub.search = S()
    cap = captions.Captioner(hub)
    rows = cap._prompt_rows()
    assert rows["colour"].shape == (len(captions.COLOURS), 512)
    red = np.zeros((300, 200, 3), np.uint8)
    red[:] = (0, 0, 220)
    emb = S.model.images([red])
    v = cap._vote(emb, rows["colour"])
    assert captions.COLOURS[int(np.argmax(v))] == "red"


# ---- deliveries ---------------------------------------------------------------------------------

def fake_log(start, days, hour=11, every=2, wait=20):
    recs = []
    for i in range(days):
        d = start + datetime.timedelta(days=i)
        if i % every == 0 and d.weekday() < 5:
            t = d.replace(hour=hour, minute=(i * 7) % 60)
            recs.append({"camera": "front", "arrived": t.isoformat(timespec="seconds"),
                         "taken": (t + datetime.timedelta(minutes=wait)).isoformat(timespec="seconds")})
    return recs


def test_usual_window():
    assert deliveries.usual_window([600, 610, 640, 700, 1300], 0.6) == (600, 660)
    # Around midnight wraps round.
    start, end = deliveries.usual_window([1430, 1435, 5, 10], 1.0)
    assert start == 1410 and end == 30


def test_patterns():
    now = datetime.datetime(2026, 12, 1, 9, 0)   # a Tuesday morning
    p = deliveries.patterns([], now)
    assert p["learning"] and "no parcels" in p["text"]
    recs = fake_log(now - datetime.timedelta(days=60), 60, every=1)
    p = deliveries.patterns(recs, now)
    assert not p["learning"]
    assert p["window"]["start"] >= "11:00" and p["window"]["end"] <= "12:00"
    assert p["peak_hour"] == 11
    assert p["weekday_chance"][5] == 0 and p["weekday_chance"][1] > 0.8
    assert p["usual_wait"] == 20
    assert "usually taken in within 20 minutes" in p["text"]
    assert "likely today" in p["today"]["text"]
    later = deliveries.patterns(recs, now.replace(hour=15))
    assert "passed" in later["today"]["text"]
    assert deliveries.left_threshold(deliveries.DEFAULTS, p) == 40
    assert deliveries.left_threshold(dict(deliveries.DEFAULTS, left_minutes=90), p) == 90
    assert deliveries.left_threshold(deliveries.DEFAULTS, {"usual_wait": None}) == 60
    assert deliveries.left_threshold(deliveries.DEFAULTS, {"usual_wait": 2}) == 30


def test_log_seeded_and_noted(tmp_path):
    hub = make_hub(tmp_path)
    t = datetime.datetime(2026, 11, 28, 10, 30)
    hub.smart.add("parcel_arrived", t)
    hub.smart.add("parcel_taken", t + datetime.timedelta(minutes=15), taken_by="Sarah")
    d = deliveries.Deliveries(hub)
    assert len(d.records) == 1 and d.records[0]["taken"] == "2026-11-28T10:45:00"
    # Kept over a restart.
    assert len(deliveries.Deliveries(hub).records) == 1
    d.note({"type": "parcel_arrived", "camera": "front", "time": "2026-11-29T12:00:00"})
    d.note({"type": "parcel_arrived", "camera": "front", "time": "2026-11-29T12:01:00"})   # the same one
    assert len(d.records) == 2
    assert d.note({"type": "parcel_taken", "camera": "front", "time": "2026-11-29T13:00:00"})
    assert not d.note({"type": "parcel_taken", "camera": "front", "time": "2026-11-29T13:05:00"})


def test_left_out_and_evening_alerts(tmp_path):
    hub = make_hub(tmp_path)
    d = deliveries.Deliveries(hub)
    w = hub.smart.watchers["front"]
    arrived = datetime.datetime(2026, 12, 1, 14, 0)
    w.status = {"state": "parcel", "since": arrived.isoformat(timespec="seconds"), "picture": "p1.jpg"}
    d.note({"type": "parcel_arrived", "camera": "front", "time": arrived.isoformat()})
    assert d.check(arrived + datetime.timedelta(minutes=30)) == []
    sent = d.check(arrived + datetime.timedelta(minutes=61))
    assert len(sent) == 1 and sent[0]["why"] == "left"
    alert = hub.smart.published[-1]
    assert alert["type"] == "parcel_waiting" and alert["alert"] is True
    assert alert["title"] == "Front: parcel left out 1 hour 1 min" and "Bring it in" in alert["message"]
    assert alert["open"] == "smart=deliveries" and alert["picture"] == b"\xff\xd8jpeg"
    assert d.check(arrived + datetime.timedelta(minutes=90)) == []        # only once
    # Still there in the evening: one reminder, which also says nobody's home.
    hub.smart.home = False
    sent = d.check(arrived.replace(hour=20, minute=1))
    assert len(sent) == 1 and sent[0]["why"] == "evening" and "neighbour" in sent[0]["message"]
    assert d.check(arrived.replace(hour=20, minute=30)) == []
    # Remembered over a restart.
    d2 = deliveries.Deliveries(hub)
    assert d2.check(arrived.replace(hour=20, minute=40)) == []
    # Switched off: nothing.
    hub.config.data["deliveries"]["enabled"] = False
    assert d2.check(arrived + datetime.timedelta(days=1)) == []


def test_delivery_routes_and_assistant(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    hub = make_hub(tmp_path)
    hub.deliveries = deliveries.Deliveries(hub)
    now = datetime.datetime.now().replace(microsecond=0)
    hub.deliveries.records = fake_log(now - datetime.timedelta(days=40), 40, every=1, hour=10)
    app = FastAPI()
    deliveries.add_routes(app, hub)
    c = TestClient(app)
    r = c.get("/api/deliveries").json()
    assert r["patterns"]["peak_hour"] == 10 and r["left_minutes"] == 40 and r["waiting"] == []
    assert len(r["recent"]) == 10
    s = c.put("/api/deliveries/settings", json={"left_minutes": 45, "evening_time": "21:30", "bad": 1}).json()
    assert s["left_minutes"] == 45 and s["evening_time"] == "21:30" and "bad" not in s
    assert c.put("/api/deliveries/settings", json={"evening_time": "nope"}).json()["evening_time"] == "21:30"
    hub.search = None
    a = assistant.answer(hub, "When do parcels usually come?")
    assert a["answer"].startswith("Parcels usually come between 10:")
    # An ordinary parcel question still lists the parcels.
    assert not assistant.answer(hub, "Any parcels today?")["answer"].startswith("Parcels usually")
