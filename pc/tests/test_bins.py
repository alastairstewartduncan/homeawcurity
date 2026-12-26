"""Bin day reminders (bins.py)."""
import datetime
import json
import os
import sys
import types

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import alexa, assistant, auth, bins, homelinks, search  # noqa: E402
from camhub.config import Config  # noqa: E402

D = datetime.date
REAL_MODEL = all(os.path.isfile(p) for p in (search.VISION, search.TEXT, search.TOKENIZER))


def street(with_bins, light=1.0):
    """A pavement with (or without) two bins in the middle of it."""
    rng = np.random.default_rng(3)
    img = np.full((360, 640, 3), (120, 125, 120), np.uint8)
    img[:150] = (90, 120, 100)
    img[150:160] = (60, 60, 60)
    if with_bins:
        for x in (260, 330):
            cv2.rectangle(img, (x, 130), (x + 50, 250), (150, 70, 30), -1)
            cv2.rectangle(img, (x - 4, 118), (x + 54, 134), (90, 40, 15), -1)
    noisy = img.astype(np.float32) * light + rng.normal(0, 3, img.shape)
    return np.clip(noisy, 0, 255).astype(np.uint8)


class Cam:
    id, name = "front", "Front"

    def __init__(self):
        self.img = street(False)
        self.view = types.SimpleNamespace(active=False)

    def hires_frame(self, sharpest=False):
        return self.img

    def latest_jpeg(self):
        return None, 0


class Smart:
    def __init__(self):
        self.published = []

    def publish(self, w, kind, title, message, picture, extra):
        self.published.append({"type": kind, "title": title, "message": message, "picture": picture,
                               "camera": w.id, **extra})


@pytest.fixture
def hub(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"server": {"password_hash": auth.hash_password("pw123456")},
                             "storage": {"path": str(tmp_path / "rec")}, "cameras": [{"id": "front", "name": "Front"}]}))
    hub = types.SimpleNamespace(config=Config(str(p)), cameras={"front": Cam()}, smart=Smart())
    hub.clock = datetime.datetime(2026, 12, 28, 18, 0)      # a Monday
    hub.bins = bins.Bins(hub, now=lambda: hub.clock)
    hub.bins.update({"enabled": True, "bins": [
        {"name": "Blue bin", "colour": "blue", "next": "2026-12-29", "every": 2},
        {"name": "Black bin", "colour": "black", "next": "2027-01-05", "every": 2}]})
    return hub


def at(hub, text):
    hub.clock = datetime.datetime.fromisoformat(text)
    return hub.bins.check()


def taught(hub):
    b, cam = hub.bins, hub.cameras["front"]
    b.update({"camera": "front", "area": [0.35, 0.28, 0.65, 0.75]})
    for present in (True, False):
        hub.clock += datetime.timedelta(minutes=1)
        cam.img = street(present)
        b.look_now()
        b.teach(present)
    return b, cam


def test_calendar_repeats_moves_and_skips(hub):
    b = hub.bins
    days = [(c["date"], [x["name"] for x in c["bins"]]) for c in bins.collections(b.settings, D(2026, 12, 28), 21)]
    assert days == [(D(2026, 12, 29), ["Blue bin"]), (D(2027, 1, 5), ["Black bin"]), (D(2027, 1, 12), ["Blue bin"])]
    b.update({"moves": {"2026-12-29": "2026-12-31", "2027-01-05": ""}})
    got = bins.collections(b.settings, D(2026, 12, 28), 21)
    assert [(c["date"], c["usual"]) for c in got] == [(D(2026, 12, 31), D(2026, 12, 29)), (D(2027, 1, 12), D(2027, 1, 12))]
    # A year on, from the same starting day.
    assert bins.collections(b.settings, D(2027, 12, 28), 0)[0]["bins"][0]["name"] == "Blue bin"


def test_settings_are_cleaned():
    s = bins.clean_settings({"bins": [{"next": "nonsense"}, {"next": "2026-12-29", "colour": "tartan", "every": 9}],
                             "area": [0.9, 0.8, 0.1, 0.2], "evening_time": "25:00", "late_time": "9:30", "where": "moon",
                             "moves": {"x": "2026-01-01", "2026-12-25": "2026-12-27", "2026-12-26": "bad"}})
    assert len(s["bins"]) == 1 and s["bins"][0]["colour"] == "black" and s["bins"][0]["every"] == 4
    assert s["area"] == [0.1, 0.2, 0.9, 0.8]
    assert s["evening_time"] == "19:00" and s["late_time"] == "09:30" and s["where"] == "kerb"
    assert s["moves"] == {"2026-12-25": "2026-12-27"}


def test_plain_reminder_without_a_camera(hub):
    assert at(hub, "2026-12-28T18:59") == []
    sent = at(hub, "2026-12-28T19:00")
    assert len(sent) == 1 and sent[0]["title"] == "Bin day tomorrow: put the Blue bin out"
    assert "camera" not in sent[0]["message"]
    assert hub.smart.published[0]["alert"] is True and hub.smart.published[0]["open"] == "smart=bins"
    assert at(hub, "2026-12-28T19:01") == []
    assert len(at(hub, "2026-12-28T21:00")) == 1            # again, later on
    assert at(hub, "2026-12-29T07:00") == []                # morning reminder is off
    # Not lost over a restart.
    again = bins.Bins(hub, now=lambda: datetime.datetime(2026, 12, 28, 21, 1))
    assert again.check() == []


def test_marked_as_out_stops_reminders(hub):
    at(hub, "2026-12-28T19:00")
    assert hub.bins.waiting()["names"] == "Blue bin"
    hub.bins.mark(D(2026, 12, 29), True)
    assert hub.bins.waiting() is None and at(hub, "2026-12-28T21:00") == []


def test_missed_by_hours_or_switched_off_sends_nothing(hub):
    assert at(hub, "2026-12-28T23:30") == []
    hub.bins.update({"enabled": False})
    assert at(hub, "2026-12-28T19:00") == []


def test_camera_stays_quiet_when_bins_are_out(hub):
    b, cam = taught(hub)
    cam.img = street(True, light=0.8)
    assert at(hub, "2026-12-28T19:00") == [] and b.is_done(D(2026, 12, 29))
    assert b.state["done"]["2026-12-29"]["how"] == "camera"


def test_camera_nudges_then_clears_itself(hub):
    b, cam = taught(hub)
    cam.img = street(False, light=0.8)
    sent = at(hub, "2026-12-28T19:00")
    assert "can't see any bins out" in sent[0]["message"] and hub.smart.published[0]["picture"][:2] == b"\xff\xd8"
    cam.img = street(True)
    assert at(hub, "2026-12-28T19:05") == [] and b.waiting() is not None    # not looked again yet
    assert at(hub, "2026-12-28T19:11") == [] and b.waiting() is None


def test_usual_place_works_the_other_way_round(hub):
    b, cam = taught(hub)
    b.update({"where": "home"})
    cam.img = street(True)
    assert "usual place" in at(hub, "2026-12-28T19:00")[0]["message"]


def test_cant_tell_still_reminds(hub):
    b, cam = hub.bins, hub.cameras["front"]
    b.update({"camera": "front", "area": [0.35, 0.28, 0.65, 0.75]})
    assert "can't tell" in at(hub, "2026-12-28T19:00")[0]["message"]        # never taught, no model
    cam.view.active = True
    assert b.look_now()["out"] is None and "turned" in b.last["why"]
    with pytest.raises(ValueError):
        b.teach(True)


def test_a_new_spot_forgets_the_old_pictures(hub):
    b, _ = taught(hub)
    assert len(b.examples) == 2
    b.update({"area": [0.1, 0.1, 0.5, 0.5]})
    assert b.examples == [] and b.last is None


def test_yesterdays_bins_at_the_kerb_dont_count_early(hub):
    b, cam = taught(hub)
    cam.img = street(True)
    hub.clock = datetime.datetime(2026, 12, 28, 9, 0)
    b.look_now()
    assert not b.is_done(D(2026, 12, 29))


def test_asking_which_bin(hub):
    for q in ("which bin is it this week", "Alexa, when is bin day", "is it recycling tomorrow"):
        assert alexa.topic_of(q) == "bins"
        assert alexa.answer(hub, q)["speech"].startswith("The next bin day is tomorrow: Blue bin")
    assert alexa.topic_of("who was near the bins last night") != "bins"
    assert "Blue bin" in assistant._bin_day(hub, "What bin is it tomorrow?")["answer"]
    assert assistant._bin_day(hub, "show me the man by the bins") is None


def test_smart_home_rules_can_use_it():
    e = {"type": "bins_not_out", "title": "Bin day tomorrow: put the Blue bin out"}
    assert homelinks.event_keys(e) == {"bins"} and homelinks.describe(e) == e["title"]


def test_home_screen_and_routes(hub):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from camhub.home import Home
    b, cam = taught(hub)
    home = Home(hub, clock=lambda: hub.clock.timestamp())
    assert home._bin_hint() == "Bin day tomorrow: Blue bin." and home._bins() == []
    cam.img = street(False)
    at(hub, "2026-12-28T19:00")
    assert home._bins()[0]["title"] == "Put the Blue bin out"
    app = FastAPI()
    bins.add_routes(app, hub)
    c = TestClient(app)
    d = c.get("/api/bins").json()
    assert d["next"][0]["words"] == "tomorrow" and d["taught"] == {"bins": 1, "none": 1}
    assert c.post("/api/bins/look").json()["last"]["out"] is False
    assert c.get("/api/bins/last.jpg").content[:2] == b"\xff\xd8"
    assert c.post("/api/bins/teach", json={"present": "yes"}).status_code == 400
    assert c.post("/api/bins/done", json={"date": "2026-12-29"}).json()["next"][0]["done"]["how"] == "you"
    assert home._bins() == []
    assert c.post("/api/bins/say").status_code == 400


@pytest.mark.skipif(not REAL_MODEL, reason="needs the search model")
def test_with_the_real_model(hub):
    hub.search = types.SimpleNamespace(model=search.ClipModel())
    b, cam = taught(hub)
    assert b.examples[0]["emb"] and len(b.examples[0]["emb"]) == 512
    for present in (True, False):
        cam.img = street(present, light=0.75)
        assert b.look_now()["present"] is present
