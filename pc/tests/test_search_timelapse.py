"""Checks for search by description (search.py) and day timelapses (timelapse.py)."""
import datetime
import json
import os
import shutil
import subprocess
import sys
import threading

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import auth, search, timelapse  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402
from camhub.storage import Storage  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")
REAL_MODEL = all(os.path.isfile(p) for p in (search.VISION, search.TEXT, search.TOKENIZER))


class FakeCam:
    def __init__(self, cfg, colour=(90, 90, 90)):
        self.cfg = cfg
        self.id = cfg["id"]
        self._frame_cond = threading.Condition()
        self._frame = np.full((360, 640, 3), colour, np.uint8)
        self.recording = False

    def status(self):
        return {"online": True, "recording": self.recording}

    def hires_frame(self, timeout=8):
        return np.full((720, 1280, 3), self._frame[0, 0], np.uint8)


def make_hub(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "server": {"password_hash": auth.hash_password("pw123456")},
        "storage": {"path": str(tmp_path / "rec")},
        "cameras": [{"id": "front", "name": "Front"}, {"id": "back", "name": "Back"}]}))
    config = Config(str(cfg_path))

    class Hub:
        pass

    hub = Hub()
    hub.config = config
    hub.storage = Storage(config)
    hub.events = EventBus()
    hub.cameras = {c["id"]: FakeCam(c) for c in config.cameras}
    hub.detector = None
    return hub


def add_clip(hub, cam, when, colour="red", seconds=2):
    clip_id, base = hub.storage.new_clip_paths(cam, when)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:size=320x180:rate=10",
                    "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", base + ".mp4"], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:size=320x180",
                    "-frames:v", "1", base + ".jpg"], check=True)
    with open(base + ".json", "w") as f:
        json.dump({"start": when.isoformat(timespec="seconds"), "duration": seconds}, f)
    return clip_id


class ColourModel:
    """Stands in for CLIP: a picture's numbers are its average colour, and words name a colour."""
    available = True
    error = ""
    WORDS = {"red": (0, 0, 255), "green": (0, 128, 0), "blue": (255, 0, 0)}

    def images(self, imgs):
        rows = []
        for img in imgs:
            v = np.zeros(512, np.float32)
            v[:3] = img.reshape(-1, 3).mean(axis=0)
            v[3] = 20
            rows.append(v)
        return search._unit(np.stack(rows))

    def text(self, words):
        v = np.zeros(512, np.float32)
        v[:3] = next((c for w, c in self.WORDS.items() if w in words), (1, 1, 1))
        return search._unit(v)


# ---- search -------------------------------------------------------------------------------------

def test_tokenizer_bpe(tmp_path):
    # A tiny vocabulary in the tokenizer.json layout CLIP uses.
    vocab = {"<|startoftext|>": 0, "<|endoftext|>": 1, "r": 2, "e": 3, "d": 4, "d</w>": 5, "re": 6,
             "red</w>": 7, "c": 8, "o": 9, "a": 10, "t</w>": 11, "co": 12, "coa": 13, "coat</w>": 14}
    merges = ["r e", "re d</w>", "c o", "co a", "coa t</w>"]
    p = tmp_path / "tokenizer.json"
    p.write_text(json.dumps({"model": {"type": "BPE", "vocab": vocab, "merges": merges}}))
    tok = search.ClipTokenizer(str(p))
    assert tok.encode("Red  COAT") == [0, 7, 14, 1]
    # Newer files list each merge as a pair.
    p.write_text(json.dumps({"model": {"vocab": vocab, "merges": [m.split(" ") for m in merges]}}))
    assert search.ClipTokenizer(str(p)).encode("red") == [0, 7, 1]


def test_square_keeps_the_whole_picture():
    img = np.zeros((90, 160, 3), np.uint8)
    img[:, :8] = 255   # something at the very edge
    sq = search.square(img)
    assert sq.shape == (224, 224, 3) and sq[112, 0].mean() > 200
    px = search.to_pixels([img, img])
    assert px.shape == (2, 3, 224, 224) and px.dtype == np.float32
    assert search.crop_box(img, (0, 0, 0.05, 0.05)) is None
    assert search.crop_box(img, (0.2, 0.2, 0.8, 0.8)).shape[0] > 50


def test_settings():
    assert search.clean_settings({}) == search.DEFAULTS
    assert search.clean_settings({"enabled": False, "backfill_days": "x"})["backfill_days"] == 30
    assert search.clean_settings({"backfill_days": 9999})["backfill_days"] == 365


@needs_ffmpeg
def test_search_finds_the_right_recordings(tmp_path):
    hub = make_hub(tmp_path)
    cs = search.ClipSearch(hub, model=ColourModel())
    now = datetime.datetime.now().replace(microsecond=0)
    red = add_clip(hub, "front", now - datetime.timedelta(hours=2), "red")
    green = add_clip(hub, "back", now - datetime.timedelta(hours=1), "green")
    old_red = add_clip(hub, "front", now - datetime.timedelta(days=40), "red")
    assert cs.backfill() == 2            # the 40-day-old one is past backfill_days
    assert cs.pending == 2
    for cid in (red, green, old_red):
        assert cs.index_clip(cid) >= 1
    assert cs.is_indexed(red) and cs.counts()["indexed"] == 3

    found = cs.search("man in red coat", days=30)
    assert [r["id"] for r in found] == [red]
    assert found[0]["match"] and cs.crop(found[0]["item"])[:2] == b"\xff\xd8"
    assert [r["id"] for r in cs.search("red", days=0)] == [red, old_red] or \
        [r["id"] for r in cs.search("red", days=0)] == [old_red, red]
    assert [r["id"] for r in cs.search("green van")] == [green]
    assert cs.search("red", camera="back") == []
    assert cs.search("   ") == []

    # A deleted recording leaves the index.
    hub.storage.delete_clip(red)
    assert cs.search("red", days=30) == []
    assert cs.tidy() == 1 and not cs.is_indexed(red)
    # Saved recordings are picked up from the event stream.
    cs._events = hub.events.subscribe()
    hub.events.publish({"type": "clip_saved", "clip": "front_20260101_000000"})
    cs._drain_events()
    assert cs.pending == 1


@needs_ffmpeg
def test_search_routes(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    hub = make_hub(tmp_path)
    hub.search = search.ClipSearch(hub, model=ColourModel())
    cid = add_clip(hub, "front", datetime.datetime.now().replace(microsecond=0), "blue")
    hub.search.index_clip(cid)
    app = FastAPI()
    search.add_routes(app, hub)
    c = TestClient(app)
    r = c.get("/api/search", params={"q": "blue car"}).json()
    assert r["results"][0]["id"] == cid and r["indexed"] == 1
    assert c.get(f"/api/search/items/{r['results'][0]['item']}.jpg").headers["content-type"] == "image/jpeg"
    assert c.get("/api/search/items/99999.jpg").status_code == 404
    assert c.get("/api/search/status").json()["available"] is True
    assert c.put("/api/search/settings", json={"enabled": False}).json()["enabled"] is False
    assert c.get("/api/search", params={"q": "blue"}).status_code == 409
    hub.search.model = search.ClipModel(vision="/nope.onnx")
    c.put("/api/search/settings", json={"enabled": True})
    assert c.get("/api/search", params={"q": "blue"}).status_code == 503


@pytest.mark.skipif(not REAL_MODEL, reason="CLIP model files not downloaded (CI downloads them)")
def test_real_clip_model_matches_colours():
    m = search.ClipModel()
    red = np.zeros((300, 400, 3), np.uint8); red[:] = (0, 0, 230)
    green = np.zeros((300, 400, 3), np.uint8); green[:] = (0, 200, 0)
    imgs = m.images([red, green])
    assert imgs.shape == (2, 512)
    t_red, t_green = m.text("something red"), m.text("something green")
    assert imgs[0] @ t_red > imgs[0] @ t_green
    assert imgs[1] @ t_green > imgs[1] @ t_red
    # The tokenizer gives what the CLIP tokenizer does for a plain phrase.
    assert m._tok.encode("a photo of a cat") == [49406, 320, 1125, 539, 320, 2368, 49407]


# ---- timelapse ----------------------------------------------------------------------------------

def test_timelapse_settings():
    s = timelapse.clean_settings({})
    assert s == timelapse.DEFAULTS and round(timelapse.every_seconds(s)) == 115
    assert timelapse.clean_settings({"seconds": 1, "ready": "99:00"}) == dict(timelapse.DEFAULTS, seconds=10)
    assert timelapse.every_seconds({"seconds": 300}) == timelapse.MIN_EVERY


@needs_ffmpeg
def test_timelapse_is_made(tmp_path, monkeypatch):
    monkeypatch.setattr("camhub.camera.FFMPEG", "ffmpeg", raising=False)
    hub = make_hub(tmp_path)
    tl = timelapse.Timelapses(hub)
    q = hub.events.subscribe()
    day = datetime.date(2026, 11, 29)
    # Pictures through the day; the back camera is recording for some of them.
    for i in range(40):
        t = datetime.datetime.combine(day, datetime.time(6, 0)) + datetime.timedelta(minutes=20 * i)
        hub.cameras["back"].recording = 10 <= i < 14
        assert tl.shoot(now=t, force=True) == 2
    assert tl.memory_status()["pictures"] == 80
    # A recording after the PC "restarted" (no pictures in memory then) fills that gap.
    add_clip(hub, "front", datetime.datetime.combine(day, datetime.time(22, 30)), "red")
    pics = tl.pictures_for(day.isoformat(), "front")
    assert len(pics) == 41 and pics[-1][2] is True

    assert tl.tick(datetime.datetime(2026, 11, 30, 0, 5)) is False      # before the ready time
    assert tl.tick(datetime.datetime(2026, 11, 30, 0, 15)) is True
    info = tl.get("2026-11-29", "back")
    assert info["video"] and 1 <= info["seconds"] <= 30 and info["marks"]
    assert info["from"] == "06:00" and info["picture"]
    assert os.path.getsize(tl.path("2026-11-29", "front", ".mp4")) > 1000
    assert {i["camera"] for i in tl.items()} == {"front", "back"}
    events = []
    while not q.empty():
        events.append(q.get())
    assert sum(1 for e in events if e["type"] == "timelapse") == 2
    # Yesterday's pictures are let go from memory once made, and it isn't made twice.
    assert tl.memory_status()["pictures"] == 0
    assert tl.tick(datetime.datetime(2026, 11, 30, 0, 20)) is False
    # Nothing on disk while the day goes on: only the finished videos.
    assert sorted(os.listdir(tl.folder)) == sorted(
        f"2026-11-29_{c}{e}" for c in ("front", "back") for e in (".mp4", ".jpg", ".json"))
    assert tl.delete("2026-11-29", "back") and not tl.get("2026-11-29", "back")
    tl.prune(datetime.date(2027, 1, 1))
    assert tl.items() == []


@needs_ffmpeg
def test_timelapse_routes(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr("camhub.camera.FFMPEG", "ffmpeg", raising=False)
    hub = make_hub(tmp_path)
    hub.timelapse = timelapse.Timelapses(hub)
    for i in range(5):
        hub.timelapse.shoot(now=datetime.datetime(2026, 11, 29, 8 + i), force=True)
    hub.timelapse.make("2026-11-29", "front", manual=True)
    app = FastAPI()
    timelapse.add_routes(app, hub)
    c = TestClient(app)
    r = c.get("/api/timelapses").json()
    assert r["items"][0]["camera"] == "front" and r["memory"]["pictures"] == 10
    v = c.get("/api/timelapses/2026-11-29/front/video?download=1")
    assert v.status_code == 200 and "timelapse-front-2026-11-29.mp4" in v.headers["content-disposition"]
    assert c.get("/api/timelapses/2026-11-29/front/picture.jpg").status_code == 200
    assert c.get("/api/timelapses/2026-11-29/..%2Fx/video").status_code == 404
    assert c.post("/api/timelapses/make", json={"date": "bad"}).status_code == 400
    assert c.put("/api/timelapses/settings", json={"seconds": 60}).json()["seconds"] == 60
    assert c.delete("/api/timelapses/2026-11-29/front").json()["ok"]
