"""Event stories, the security assistant and the evening summary."""
import collections
import datetime
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import assistant, auth, stories  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402
from camhub.storage import Storage  # noqa: E402


class FakeStore:
    known = {"people": [{"id": "p1", "name": "Sarah"}], "cars": [{"id": "c1", "name": "Blue Golf"}]}


class FakeSmart:
    def __init__(self):
        self.store = FakeStore()
        self.activity = collections.deque()
        self.settings = {"vehicles": {"enabled": True, "watch": []}, "cameras": {}}
        self.watchers = {}

    def log_plates_on(self):
        return False


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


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
    hub.clock = Clock()
    hub.stories = stories.StoryTeller(hub, clock=hub.clock, start_thread=False)
    hub.events.enrich = hub.stories.tag
    hub.evening = assistant.EveningSummary(hub)
    return hub


def ev(kind, when, **extra):
    e = {"type": kind, "smart": True, "camera": "front", "camera_name": "Front",
         "time": when.isoformat(timespec="seconds"), "title": f"Front: {kind}", "message": ""}
    e.update(extra)
    return e


def wait_for(fn, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return False


def courier_visit(hub, when):
    """An unknown van, a person, a parcel left: one story."""
    hub.events.publish(ev("vehicle", when, known=False, alert=False))
    hub.clock.t += 5
    hub.events.publish(ev("clip_started", when, person=True, clip="front_1", alert=True))
    hub.clock.t += 10
    hub.events.publish(ev("stranger", when + datetime.timedelta(seconds=15), stranger=True, person=True,
                          picture="/api/smart/pics/e_1.jpg", alert=True, clip="front_1"))
    hub.clock.t += 20
    hub.events.publish(ev("parcel_arrived", when + datetime.timedelta(seconds=40), picture="/api/smart/pics/e_2.jpg",
                          clip="front_1"))


def test_story_merges_alerts(tmp_path):
    hub = make_hub(tmp_path)
    q = hub.events.subscribe()
    when = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(minutes=5)
    courier_visit(hub, when)
    got = [q.get_nowait() for _ in range(4)]
    assert len({e["story"] for e in got}) == 1
    # The first alert goes out as it was; later ones carry the story so far, quietly.
    assert "story_title" not in got[0]
    assert got[2]["story_quiet"] is True and got[3]["story_quiet"] is True
    assert "story_quiet" not in got[1]
    assert got[3]["story_title"].startswith("A courier left a parcel")
    # Quiet for longer than the gap: the story ends and goes out whole.
    hub.clock.t += 500
    rec = hub.stories.tick()
    assert rec["text"] == "A courier left a parcel and drove off."
    assert rec["picture"] == "/api/smart/pics/e_2.jpg" and rec["clip"] == "front_1"
    assert wait_for(lambda: any(e.get("type") == "story" for e in hub.events.recent))
    final = next(e for e in hub.events.recent if e.get("type") == "story")
    assert final["story"] == got[0]["story"] and final["story_quiet"] and final["alert"] is True
    saved = hub.stories.stories()
    assert len(saved) == 1 and saved[0]["facts"]["parcel"] is True


def test_loud_parts_and_new_story(tmp_path):
    hub = make_hub(tmp_path)
    q = hub.events.subscribe()
    now = datetime.datetime.now().replace(microsecond=0)
    hub.events.publish(ev("stranger", now, alert=True, stranger=True))
    hub.clock.t += 30
    hub.events.publish(ev("loitering", now, alert=True, rule="The car", person=True))
    a, b = q.get_nowait(), q.get_nowait()
    assert a["story"] == b["story"] and "story_quiet" not in b      # loitering still buzzes
    assert b["story_title"] == "Someone you don't know hung around by the car"
    hub.clock.t += 1000
    hub.events.publish(ev("known_person", now + datetime.timedelta(minutes=20), person_name="Sarah", alert=False))
    assert wait_for(lambda: any(e.get("type") == "known_person" for e in hub.events.recent))
    c = next(e for e in hub.events.recent if e.get("type") == "known_person")
    assert c["story"] != a["story"]
    # Plain movement on its own isn't saved as a story.
    hub.clock.t += 1000
    hub.events.publish({"type": "clip_started", "camera": "front", "person": False})
    hub.clock.t += 1000
    assert hub.stories.tick() is None
    assert [s["title"] for s in hub.stories.stories()] == ["Sarah came by",
                                                           "Someone you don't know hung around by the car and left"]


def test_stories_off(tmp_path):
    hub = make_hub(tmp_path)
    hub.config.data["assistant"]["stories"]["enabled"] = False
    q = hub.events.subscribe()
    hub.events.publish(ev("stranger", datetime.datetime.now(), alert=True))
    assert "story" not in q.get_nowait()


def test_narrate():
    P = dict
    assert stories.narrate([P(type="known_person", person_name="Sarah"),
                            P(type="door_opened", sensor_name="Front door")], True)[1] == "Sarah opened the front door."
    assert stories.narrate([P(type="stranger"), P(type="doorbell")], True)[1] == \
        "Someone you don't know rang the doorbell and left."
    assert stories.narrate([P(type="vehicle", known=True, vehicle="Blue Golf")], True)[0] == "Blue Golf arrived"
    assert stories.narrate([P(type="known_person", person_name="Sarah"), P(type="vehicle", known=True,
                                                                            vehicle="Blue Golf")], True)[0] == \
        "Sarah arrived in Blue Golf"
    assert stories.narrate([P(type="known_person", person_name="Sarah"), P(type="vehicle", known=False)], True)[0] \
        == "Sarah pulled up in a vehicle"
    assert stories.narrate([P(type="parcel_taken", taken_by=None, person=True)], True)[0] == "Someone took the parcel"


def test_parse_when():
    now = datetime.datetime(2026, 11, 30, 18, 30)     # a Monday
    w = assistant.parse_when
    assert w("who came today", now)[2] == "today"
    s, e, label = w("show me the van from tuesday", now)
    assert s == datetime.datetime(2026, 11, 24) and e == datetime.datetime(2026, 11, 25)
    assert w("what happened last night", now)[:2] == (datetime.datetime(2026, 11, 29, 18),
                                                      datetime.datetime(2026, 11, 30, 7))
    assert w("between 2 and 4pm yesterday", now)[:2] == (datetime.datetime(2026, 11, 29, 14),
                                                         datetime.datetime(2026, 11, 29, 16))
    assert w("on 28 nov", now)[0] == datetime.datetime(2026, 11, 28)
    assert w("28/11", now)[0] == datetime.datetime(2026, 11, 28)
    assert w("in the last 3 days", now)[0] == now - datetime.timedelta(days=3)
    assert w("in the last hour", now)[0] == now - datetime.timedelta(hours=1)
    assert w("this morning", now)[:2] == (datetime.datetime(2026, 11, 30, 6), datetime.datetime(2026, 11, 30, 12))
    assert w("who came", now) is None


def test_answers(tmp_path):
    hub = make_hub(tmp_path)
    now = datetime.datetime.now().replace(microsecond=0)
    start = now - datetime.timedelta(minutes=30) if now.hour else now
    courier_visit(hub, start)
    hub.clock.t += 500
    hub.stories.tick()
    # Sarah, from the smart alerts kept before stories existed.
    hub.smart.activity.appendleft({"type": "known_person", "camera": "front", "camera_name": "Front",
                                   "time": now.isoformat(timespec="seconds"), "title": "Front: Sarah",
                                   "message": "Sarah was recognised.", "picture": None, "clip": "front_2",
                                   "alert": False})
    r = assistant.answer(hub, "Who came to the door today?", now)
    assert r["answer"].startswith("2 visits today")
    assert "Sarah" in r["answer"] and "you don't know" in r["answer"]
    assert {i["clip"] for i in r["items"]} == {"front_1", "front_2"}
    r = assistant.answer(hub, "Any parcels today?", now)
    assert r["answer"].startswith("1 parcel delivery today") and r["items"][0]["clip"] == "front_1"
    r = assistant.answer(hub, "When did Sarah last come?", now)
    assert r["answer"].startswith("Sarah was last seen") and len(r["items"]) == 1
    r = assistant.answer(hub, "How many strangers today?", now)
    assert r["answer"] == "1 visit by people you don't know today."
    r = assistant.answer(hub, "Any cars yesterday?", now)
    assert r["answer"] == "No vehicles yesterday." and r["items"] == []
    r = assistant.answer(hub, "What happened today?", now)
    assert r["answer"].startswith("Today: People: 2 visits") and "1 parcel delivered" in r["answer"]
    assert assistant.answer(hub, "help", now)["answer"] == assistant.HELP


def test_describe_search(tmp_path):
    hub = make_hub(tmp_path)
    now = datetime.datetime(2026, 11, 30, 18, 30)
    asked = []

    class Search:
        available = True

        def search(self, words, days=30, limit=40, today=None, camera=None):
            asked.append((words, days))
            return [{"id": "front_tue", "camera": "front", "start": "2026-11-24T10:00:00", "match": "Good match",
                     "item": 7},
                    {"id": "front_wed", "camera": "front", "start": "2026-11-25T10:00:00", "match": "Good match",
                     "item": 8}]

    hub.search = Search()
    r = assistant.answer(hub, "Show me the van from Tuesday", now)
    assert asked[0][0] == "van"
    assert [i["clip"] for i in r["items"]] == ["front_tue"]
    assert r["items"][0]["picture"] == "/api/search/items/7.jpg"
    assert "look like" in r["answer"]


def test_evening_summary(tmp_path):
    hub = make_hub(tmp_path)
    now = datetime.datetime.now().replace(microsecond=0)
    if now.hour == 0:
        now = now.replace(hour=1)
    courier_visit(hub, now.replace(hour=0, minute=30))
    hub.clock.t += 500
    hub.stories.tick()
    q = hub.events.subscribe()
    early = now.replace(hour=20, minute=0)
    assert hub.evening.tick(early) is None
    later = now.replace(hour=21, minute=5)
    rec = hub.evening.tick(later)
    assert rec["title"].startswith("Your day: 1 visitor, 1 parcel")
    e = q.get_nowait()
    assert e["type"] == "evening_summary" and e["smart"] and e["open"] == "ask=evening" and e["alert"] is True
    assert "People: 1 visit" in e["message"]
    assert hub.evening.tick(later) is None        # once a day
    assert hub.evening.latest()["date"] == now.date().isoformat()


def test_quiet_day_and_worth_a_look(tmp_path):
    hub = make_hub(tmp_path)
    now = datetime.datetime(2026, 11, 30, 21, 0)
    s = assistant.summarise(hub, datetime.datetime(2026, 11, 30), now, now)
    assert s["title"] == "A quiet day: nothing came by" and s["look"] == []
    hub.smart.activity.appendleft({"type": "stranger", "camera": "front", "camera_name": "Front",
                                   "time": "2026-11-30T02:10:00", "title": "Front: unknown visitor",
                                   "message": "", "picture": None, "clip": "front_n", "alert": True})
    s = assistant.summarise(hub, datetime.datetime(2026, 11, 30), now, now)
    assert s["look"][0]["why"] == "a stranger at night" and s["title"].endswith("1 worth a look")
    r = assistant.answer(hub, "Anything worth a look today?", now)
    assert r["answer"].startswith("1 thing worth a look today") and r["items"][0]["clip"] == "front_n"


def test_api(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    hub = make_hub(tmp_path)
    hub.smart = None
    client = TestClient(create_app(hub))
    assert client.post("/api/assistant/ask", json={"q": "hi"}).status_code == 401
    client.post("/api/login", json={"password": "pw123456"})
    r = client.post("/api/assistant/ask", json={"q": "Who came today?"}).json()
    assert r["answer"] == "Nobody came by today."
    st = client.get("/api/assistant").json()
    assert st["settings"]["evening"] == {"enabled": True, "time": "21:00"}
    s = client.put("/api/assistant/settings", json={"evening": {"time": "20:30"},
                                                   "stories": {"gap_seconds": 5}}).json()
    assert s["evening"]["time"] == "20:30" and s["stories"]["gap_seconds"] == 30
    assert json.load(open(tmp_path / "config.json"))["assistant"]["evening"]["time"] == "20:30"
    made = client.post("/api/assistant/evening/now").json()
    assert made["title"].startswith("A quiet day")
    assert client.get("/api/assistant/evening").json()["items"] == []     # a preview isn't saved
    assert client.get("/api/assistant/stories").json()["stories"] == []
