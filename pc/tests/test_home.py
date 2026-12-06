"""The home screen: one clear status ("All quiet" / "2 things to check") and today's events,
and the animal flag on recordings for the timeline colours."""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_glance import clip, make_hub  # noqa: E402

from camhub import glance, home  # noqa: E402


class FakeHealth:
    def __init__(self, problems=None):
        self.problems = problems or []

    def status(self):
        return self.problems


class FakePresence:
    def __init__(self, where="home"):
        self.where = where

    def state(self):
        return {"where": self.where}


class FakeDoors:
    def __init__(self, sensors):
        self.sensors = sensors
        self.rows = []

    def summary(self):
        return {"sensors": self.sensors}

    def history(self, limit=100):
        return self.rows


class FakeWildlife:
    def __init__(self, entries):
        self.entries = entries


def at(hour, minute=0):
    return datetime.datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)


def test_all_quiet_then_things_to_check(tmp_path):
    hub = make_hub(tmp_path)
    now = at(12).timestamp()
    h = home.Home(hub, clock=lambda: now)
    clip(hub, at(9), person=False)
    st = h.state()
    assert st["state"] == "quiet" and st["headline"] == "All quiet"
    assert "1 recording today" in st["detail"]

    # A stranger alert and a camera problem: two things to check.
    hub.smart.activity.appendleft({"type": "stranger", "camera": "front", "time": at(10).isoformat(),
                                   "title": "Front: stranger", "message": "Someone you don't know",
                                   "alert": True, "clip": None, "picture": None})
    hub.health = FakeHealth([{"key": "offline:back", "kind": "offline", "camera": "back",
                              "title": "Back is offline", "message": "For 5 minutes", "since": now - 300}])
    st = h.state()
    assert st["state"] == "check" and st["headline"] == "2 things to check"
    assert [c["kind"] for c in st["checks"]] == ["health", "person"]
    # Family coming home, and alerts held back, are not things to check.
    hub.smart.activity.appendleft({"type": "known_person", "camera": "front", "time": at(11).isoformat(),
                                   "title": "Front: Sam is home", "alert": None})
    hub.smart.activity.appendleft({"type": "vehicle", "camera": "front", "time": at(11).isoformat(),
                                   "title": "Front: Blue Golf is here", "alert": False})
    assert len(h.checks()) == 2

    # Marking the alert as seen leaves the problem, which only goes when it's fixed.
    key = [c for c in h.checks() if c["kind"] == "person"][0]["key"]
    h.dismiss(key)
    assert [c["kind"] for c in h.checks()] == ["health"]
    hub.health.problems = []
    assert h.state()["headline"] == "All quiet"

    # A newer alert counts again; "mark all as seen" clears it, and it stays cleared after a restart.
    hub.smart.activity.appendleft({"type": "loitering", "camera": "front", "time": at(11, 30).isoformat(),
                                   "title": "Front: loitering", "alert": True})
    assert h.state()["headline"] == "1 thing to check"
    h.dismiss()
    assert home.Home(hub, clock=lambda: now).state()["state"] == "quiet"


def test_doors_count_when_away_or_at_night(tmp_path):
    hub = make_hub(tmp_path)
    hub.presence = FakePresence("home")
    hub.doors = FakeDoors([{"ieee": "a1", "name": "Back door", "role": "door", "open": True, "since": at(9).timestamp()},
                           {"ieee": "a2", "name": "Letterbox", "role": "letterbox", "open": True}])
    day = home.Home(hub, clock=lambda: at(12).timestamp())
    assert day.checks() == []                       # open in the day while someone's home is normal
    night = home.Home(hub, clock=lambda: at(23).timestamp())
    assert [c["title"] for c in night.checks()] == ["Back door is open"]
    hub.presence.where = "away"
    c = day.checks()
    assert [x["title"] for x in c] == ["Back door is open"] and "out" in c[0]["message"]
    assert c[0]["dismiss"] is False


def test_events_and_kinds(tmp_path):
    hub = make_hub(tmp_path)
    day = at(8).date().isoformat()
    a = clip(hub, at(8), person=True, seen=["Stranger"])
    b = clip(hub, at(9), seen=["Fox"])
    c = clip(hub, at(10), trigger="animal")
    d = clip(hub, at(11))
    e = clip(hub, at(12))
    hub.wildlife = FakeWildlife([{"id": "w1", "clip": d, "time": at(11).isoformat()}])
    hub.smart.add("parcel_arrived", "front", at(12, 0) + datetime.timedelta(seconds=5), clip=e)
    hub.doors = FakeDoors([])
    hub.doors.rows = [{"t": at(13).timestamp(), "name": "Back door", "what": "opened", "clip": None},
                      {"t": at(13).timestamp(), "name": "Back door", "what": "closed", "clip": None}]

    clips = {x["id"]: x for x in hub.storage.clips(day)}
    glance.annotate(hub, day, list(clips.values()))
    assert [k for k, x in clips.items() if x["animal"]] == sorted([b, c, d], reverse=True)
    assert home.kind_of_clip(clips[a]) == "person" and home.kind_of_clip(clips[e]) == "parcel"
    assert glance.today(hub, day)["animals"] == 3

    ev = home.Home(hub, clock=lambda: at(14).timestamp()).events(day)
    assert [x["kind"] for x in ev] == ["door", "parcel", "animal", "animal", "animal", "person"]
    assert ev[0]["title"] == "Back door opened"


def test_api(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    from test_glance import FakeSmart

    hub = make_hub(tmp_path, smart=False)
    client = TestClient(create_app(hub))
    hub.smart = FakeSmart()     # after the app is made, so the full smart routes aren't needed
    hub.smart.activity.appendleft({"type": "stranger", "camera": "front",
                                   "time": datetime.datetime.now().isoformat(timespec="seconds"),
                                   "title": "Front: stranger", "alert": True})
    assert client.get("/api/home").status_code == 401
    client.post("/api/login", json={"password": "pw123456"})
    st = client.get("/api/home").json()
    assert st["state"] == "check" and st["checks"][0]["title"] == "Front: stranger"
    st = client.post("/api/home/seen", json={"key": st["checks"][0]["key"]}).json()
    assert st["state"] == "quiet"


def test_garden_temperature_on_status(tmp_path):
    hub = make_hub(tmp_path)
    h = home.Home(hub, clock=lambda: at(12).timestamp())
    assert h.state()["climate"] == []

    class FakeClimate:
        def current(self):
            return [{"id": "s1", "name": "Garden", "temperature": 5.2}]
    hub.climate = FakeClimate()
    assert h.state()["climate"][0]["temperature"] == 5.2
