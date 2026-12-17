"""Ask Alexa: spoken answers, the key, and the links Voice Monkey opens."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from camhub import alexa  # noqa: E402
from camhub.config import Config  # noqa: E402


class FakeClimate:
    def current(self):
        return [{"id": "g", "name": "Garden", "temperature": -1.5, "humidity": 88, "low": -2.25, "high": 4.0,
                 "frosty": True, "age": 60}]


class FakePresence:
    def state(self):
        return {"where": "away", "reason": "Everyone is out", "alerts": "all"}


class FakeDoors:
    def __init__(self, opened):
        self.opened = opened

    def summary(self):
        return {"sensors": [{"name": "Back door"}, {"name": "Kitchen window"}], "open": list(self.opened)}


class FakeExtras:
    def summary(self):
        return [{"name": "Beer fridge", "unit": "°C", "now": 4.2}, {"name": "Garage", "unit": "°C", "now": 9.0}]


class FakeHome:
    def state(self):
        return {"state": "check", "headline": "2 things to check", "detail": "",
                "checks": [{"title": "Parcel waiting at Front"}, {"title": "Stranger at 14:02"}]}


class FakeCam:
    def __init__(self, name, online):
        self.n, self.o = name, online

    def status(self):
        return {"name": self.n, "online": self.o}


def make_hub(tmp_path, **kw):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"server": {"port": 8080}, "cameras": []}))

    class Hub:
        pass

    hub = Hub()
    hub.config = Config(str(p))
    hub.climate = FakeClimate()
    hub.presence = FakePresence()
    hub.doors = FakeDoors(kw.get("opened", []))
    hub.extras = FakeExtras()
    hub.home = FakeHome()
    hub.cameras = {"a": FakeCam("Garden", True), "b": FakeCam("Drive", False)}
    return hub


def test_topics():
    t = alexa.topic_of
    assert t("") == "briefing"
    assert t("give me an update") == "briefing"
    assert t("how cold is the garden") == "temperature"
    assert t("is there frost") == "temperature"
    assert t("what's the weather doing") == "weather"
    assert t("how cold is the beer fridge") == "fridge"
    assert t("is the house on away") == "away"
    assert t("are the doors shut") == "doors"
    assert t("was the back door opened today") == "assistant"
    assert t("who came today") == "assistant"
    assert t("any parcels today") == "parcels"
    assert t("are the cameras working") == "cameras"


def test_speechify():
    s = alexa.speechify("It's -2.5°C · gusts 30 mph & 80% humid **now**")
    assert "minus 2.5 degrees" in s and "miles an hour" in s and "80 percent" in s and " and " in s
    assert "*" not in s and "°" not in s
    long = "One sentence here. " * 60
    out = alexa.speechify(long)
    assert len(out) <= alexa.MAX_CHARS and out.endswith(".")


def test_answers(tmp_path):
    hub = make_hub(tmp_path, opened=["Back door"])
    t = alexa.answer(hub, "how cold is the garden")["speech"]
    assert "minus 1.5 degrees in the garden" in t and "88 percent" in t and "Today's low was minus 2." in t
    assert "frost" in t.lower()
    assert alexa.answer(hub, "is the house on away")["speech"].startswith("The house is set to Away: everyone is out.")
    assert alexa.answer(hub, "are the doors shut")["speech"] == "The back door is open."
    assert "4.2 degrees" in alexa.answer(hub, "how cold is the beer")["speech"]
    assert "9 degrees" in alexa.answer(hub, "how cold is the garage")["speech"]
    assert "1 of 2 cameras are offline: Drive" in alexa.answer(hub, "are the cameras working")["speech"]
    b = alexa.answer(hub, "")["speech"]
    assert b.startswith("2 things to check: Parcel waiting at Front; Stranger at 14:02.")
    assert "back door is open" in b and "set to Away" in b
    hub.doors.opened = []
    assert alexa.answer(hub, "are the windows closed")["speech"] == "All the doors and windows are shut."


def test_announce_link():
    u = alexa.announce_link("curl 'https://api-v3.voicemonkey.io/announce?token=T&speaker=echo&text=old'", "Hi there")
    assert u == "https://api-v3.voicemonkey.io/announce?token=T&speaker=echo&text=Hi+there"
    try:
        alexa.announce_link("https://api-v3.voicemonkey.io/trigger?token=T&device=x", "Hi")
        assert False
    except ValueError:
        pass


def test_link_and_key(tmp_path):
    hub = make_hub(tmp_path)
    app = FastAPI()
    alexa.add_routes(app, hub)
    c = TestClient(app)
    assert c.get("/alexa/anything/ask?q=hi").status_code == 403          # off
    s = c.put("/api/alexa", json={"enabled": True}).json()
    assert s["enabled"] and s["has_key"] and s["path"].startswith("/alexa/")
    key = hub.config.data["alexa"]["key"]
    r = c.get(f"/alexa/{key}/ask", params={"q": "is the house on away"})
    assert r.status_code == 200 and r.json()["speech"].startswith("The house is set to Away")
    assert r.headers["cache-control"] == "no-store"
    r = c.get(f"/alexa/{key}/ask", params={"q": "is the house on away", "format": "text"})
    assert r.text.startswith("The house is set to Away")
    r = c.post(f"/alexa/{key}/ask", json={"q": "how cold is the beer"})
    assert "4.2 degrees" in r.json()["speech"]
    assert c.get("/alexa/wrong/ask?q=x").status_code == 403
    # Too many wrong keys from one address, and even the right one waits.
    for _ in range(25):
        c.get("/alexa/wrong/ask?q=x")
    assert c.get(f"/alexa/{key}/ask?q=x").status_code == 403
    hub.alexa._bad.clear()
    s = c.post("/api/alexa/new-key").json()
    assert c.get(f"/alexa/{key}/ask?q=x").status_code == 403
    key2 = hub.config.data["alexa"]["key"]
    assert key2 != key and c.get(f"/alexa/{key2}/ask?q=away").status_code == 200
    assert [r["via"] for r in c.get("/api/alexa").json()["recent"]][:1] == ["home"]
    r = c.post("/api/alexa/try", json={"q": "are the doors shut"}).json()
    assert r["speech"] == "All the doors and windows are shut."


def test_website_needs_permission(tmp_path):
    hub = make_hub(tmp_path)
    hub.alexa = alexa.AskAlexa(hub)
    hub.alexa.update({"enabled": True, "website": False})
    app = FastAPI()
    alexa.add_public_route(app, hub, "website")
    key = hub.config.data["alexa"]["key"]
    c = TestClient(app)
    assert c.get(f"/alexa/{key}/ask?q=away").status_code == 404
    hub.alexa.update({"website": True})
    assert c.get(f"/alexa/{key}/ask?q=away").status_code == 200


def test_slow_answer_still_replies(tmp_path, monkeypatch):
    hub = make_hub(tmp_path)
    al = alexa.AskAlexa(hub)
    import time as _t
    monkeypatch.setattr(alexa, "answer", lambda h, q: _t.sleep(2) or {"speech": "late", "topic": "x"})
    r = al.ask("who came", timeout=0.2)
    assert r["topic"] == "slow" and "too long" in r["speech"]


def test_assistant_questions(tmp_path):
    """Anything else goes to the Ask assistant, and comes back as plain words."""
    from tests.test_assistant import make_hub as assistant_hub
    hub = assistant_hub(tmp_path)
    r = alexa.answer(hub, "who came today")
    assert r["topic"] == "assistant" and r["speech"].startswith("Nobody came by today")
    assert alexa.answer(hub, "what happened last night")["speech"].startswith("Nothing much last night")


# ---- security questions --------------------------------------------------------------------

class FakeWatcher:
    def __init__(self, name, seen=None, parcel=None):
        self.name, self.seen, self.parcel = name, seen, parcel

    def people_now(self, now=None):
        return self.seen

    def parcel_status(self):
        return {"state": "parcel", "since": self.parcel, "picture": None} if self.parcel else {"state": "clear"}


class FakeSmart:
    def __init__(self, *watchers):
        self.watchers = {w.name: w for w in watchers}
        self.activity = []


def test_security_topics():
    t = alexa.topic_of
    assert t("is anyone in the garden") == "outside"
    assert t("is there someone outside") == "outside"
    assert t("who's at the door") == "outside"
    assert t("is anybody out the front right now") == "outside"
    assert t("is the back garden clear") == "outside"
    assert t("who came to the door today") == "assistant"
    assert t("who was at the door last") == "assistant"
    assert t("has anyone been in the garden today") == "assistant"
    assert t("is anyone home") == "away"
    assert t("is the house armed") == "away"
    assert t("is the parcel still there") == "parcels"
    assert t("any deliveries today") == "parcels"
    assert t("is the house secure") == "secure"
    assert t("is everything ok") == "secure"
    assert t("anything happen while i was out") == "while_out"
    assert t("anything since i left") == "while_out"
    assert t("anything suspicious today") == "assistant"
    assert t("did anyone ring the doorbell") == "assistant"


def test_outside_now(tmp_path):
    hub = make_hub(tmp_path)
    hub.smart = FakeSmart(FakeWatcher("Garden", {"seconds": 3, "names": ["Sarah"]}), FakeWatcher("Drive"))
    t = alexa.answer(hub, "is anyone in the garden")["speech"]
    assert t.startswith("Yes. Sarah is on the Garden camera right now.") and "Away" in t
    hub.smart = FakeSmart(FakeWatcher("Garden", {"seconds": 3, "names": []}))
    assert "Someone I don't recognise yet" in alexa.answer(hub, "is someone outside")["speech"]
    hub.smart = FakeSmart(FakeWatcher("Garden"), FakeWatcher("Drive", {"seconds": 1, "names": []}))
    t = alexa.answer(hub, "anyone in the garden")["speech"]
    assert t.startswith("There's nobody on the Garden camera at the moment.")
    assert "Nobody has been by today." in t


def test_parcel_still_there(tmp_path):
    import datetime as dt
    hub = make_hub(tmp_path)
    since = dt.datetime(2026, 12, 17, 11, 20).timestamp()
    hub.smart = FakeSmart(FakeWatcher("Front door", parcel=since))
    t = alexa.answer(hub, "is the parcel still there")["speech"]
    assert t == "Yes, a parcel is still on the doorstep at the Front door, since 11:20."
    hub.smart = FakeSmart(FakeWatcher("Front door"))
    assert alexa.answer(hub, "is the parcel still on the doorstep")["speech"].startswith("No, there's no parcel")


def test_secure(tmp_path):
    hub = make_hub(tmp_path, opened=["Back door"])
    hub.smart = FakeSmart(FakeWatcher("Garden", {"seconds": 3, "names": []}))
    t = alexa.answer(hub, "is the house secure")["speech"]
    assert t.startswith("The house is set to Away and all alerts are on. The back door is open.")
    assert "Drive" in t and "Someone is on the Garden camera right now." in t
    assert "Worth a look:" in t


def test_while_out(tmp_path):
    import time as _t
    hub = make_hub(tmp_path)

    class Away:
        def state(self):
            return {"where": "away", "phones": [{"home": False, "changed": _t.time() - 3600}]}
    hub.presence = Away()
    hub.smart = FakeSmart()
    t = alexa.answer(hub, "anything while i was out")["speech"]
    assert t.startswith("All quiet since you left at") and "Nobody came by" in t


def test_watcher_people_now():
    import threading
    from camhub import smart

    class W:
        _lock = threading.RLock()
        last_counted = 100.0
        visit = {"last": 100.0, "known": {"Tom": 0.8}}
    assert smart.CameraWatcher.people_now(W(), 110.0) == {"seconds": 10.0, "names": ["Tom"]}
    assert smart.CameraWatcher.people_now(W(), 100.0 + smart.PEOPLE_NOW_SECONDS + 1) is None
    W.last_counted = 0.0
    assert smart.CameraWatcher.people_now(W(), 5.0) is None
