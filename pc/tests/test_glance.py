"""Today at a glance, and the Cars and Parcels filters on recordings."""
import collections
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import auth, glance  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402
from camhub.storage import Storage  # noqa: E402


class FakeStore:
    known = {"people": [], "cars": [{"id": "c1", "name": "Blue Golf"}]}


class FakeSmart:
    def __init__(self, vehicles=True, parcel=True):
        self.store = FakeStore()
        self.activity = collections.deque()
        self.settings = {"vehicles": {"enabled": vehicles},
                         "cameras": {"front": {"parcel": {"enabled": parcel, "area": [[0, 0], [1, 0], [1, 1]]}}}}

    def log_plates_on(self):
        return False

    def add(self, kind, camera, when, clip=None):
        # The newest first, as SmartHub keeps them.
        self.activity.appendleft({"type": kind, "camera": camera, "time": when.isoformat(timespec="seconds"),
                                  "clip": clip})


def make_hub(tmp_path, smart=True):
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
    hub.smart = FakeSmart() if smart else None
    return hub


def clip(hub, when, cam="front", duration=20, person=False, seen=None, trigger="motion"):
    clip_id, base = hub.storage.new_clip_paths(cam, when)
    with open(base + ".mp4", "wb") as f:
        f.write(b"\0" * 10)
    meta = {"start": when.isoformat(timespec="seconds"), "duration": duration, "person": person, "trigger": trigger}
    if seen:
        meta["seen"] = seen
    with open(base + ".json", "w") as f:
        json.dump(meta, f)
    return clip_id


def test_counts_and_flags(tmp_path):
    hub = make_hub(tmp_path)
    day = datetime.datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    a = clip(hub, day, person=True, seen=["Stranger"])
    b = clip(hub, day + datetime.timedelta(minutes=10), seen=["Unknown vehicle"])
    c = clip(hub, day + datetime.timedelta(minutes=20), seen=["blue golf"])        # one of your cars
    d = clip(hub, day + datetime.timedelta(minutes=30), person=True, seen=["Parcel"])
    # A long visit carried on in a second recording: shown under People, but counted once.
    e = clip(hub, day + datetime.timedelta(minutes=30, seconds=20), person=True, trigger="continued")
    # The courier leaves, then the parcel is noticed after the recording ended: it still belongs to it.
    f = clip(hub, day + datetime.timedelta(hours=1), person=True, duration=30)
    hub.smart.add("parcel_arrived", "front", day + datetime.timedelta(hours=1, seconds=90))
    # A car alert that names its recording.
    g = clip(hub, day + datetime.timedelta(hours=2))
    hub.smart.add("vehicle", "front", day + datetime.timedelta(hours=2, seconds=5), clip=g)
    # A parcel with no recording near it at all still counts today.
    hub.smart.add("parcel_arrived", "front", day + datetime.timedelta(hours=5))
    # Yesterday's doesn't.
    hub.smart.add("parcel_arrived", "front", day - datetime.timedelta(days=1))

    t = glance.today(hub, day.date().isoformat())
    assert t["people"] == 3          # a, d, f (e is d carrying on)
    assert t["vehicles"] == 3        # b, c, g
    assert t["parcels"] == 3         # d, f, and the one without a recording
    assert t["on"] == {"vehicle": True, "parcel": True}

    clips = {x["id"]: x for x in hub.storage.clips(day.date().isoformat())}
    glance.annotate(hub, day.date().isoformat(), list(clips.values()))
    assert [k for k, x in clips.items() if x["vehicle"]] == sorted([b, c, g], reverse=True)
    assert sorted(k for k, x in clips.items() if x["parcel"]) == sorted([d, f])
    assert not clips[a]["vehicle"] and not clips[e]["parcel"]


def test_without_smart_features(tmp_path):
    hub = make_hub(tmp_path, smart=False)
    now = datetime.datetime.now().replace(microsecond=0)
    clip(hub, now, person=True)
    t = glance.today(hub)
    assert (t["people"], t["vehicles"], t["parcels"]) == (1, 0, 0)
    assert t["on"] == {"vehicle": False, "parcel": False}


def test_api(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    hub = make_hub(tmp_path, smart=False)
    now = datetime.datetime.now().replace(microsecond=0)
    cid = clip(hub, now, seen=["Parcel"])
    client = TestClient(create_app(hub))
    assert client.get("/api/today").status_code == 401
    client.post("/api/login", json={"password": "pw123456"})
    t = client.get("/api/today").json()
    assert t["date"] == now.date().isoformat() and t["parcels"] == 1 and t["people"] == 0
    listed = client.get("/api/clips", params={"date": now.date().isoformat()}).json()
    assert listed[0]["id"] == cid and listed[0]["parcel"] is True and listed[0]["vehicle"] is False
