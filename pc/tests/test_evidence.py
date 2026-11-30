"""Evidence export: a recording, its photos, the people and plates seen and a summary, as a zip.
Run:  python -m pytest tests"""
import collections
import hashlib
import io
import json
import os
import sys
import threading
import zipfile

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import auth  # noqa: E402
from camhub import faces as facemod  # noqa: E402
from camhub import sightings as logmod  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.storage import Storage  # noqa: E402

CLIP = "front_20261129_201502"


def jpeg(shade, w=640, h=360):
    return cv2.imencode(".jpg", np.full((h, w, 3), shade, np.uint8))[1].tobytes()


def make_hub(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "server": {"password_hash": auth.hash_password("pw123456")},
        "storage": {"path": str(tmp_path / "rec")},
        "cameras": [{"id": "front", "name": "Front door"}]}))
    config = Config(str(cfg_path))

    class FakeSmart:
        pass

    class FakeHub:
        pass

    hub = FakeHub()
    hub.config = config
    hub.storage = Storage(config)
    hub.cameras = {}
    smart = FakeSmart()
    smart._lock = threading.RLock()
    smart.store = facemod.KnownStore(str(tmp_path / "smart"))
    smart.log = logmod.SightingLog(str(tmp_path / "smart"), smart.store, threaded=False)
    smart.activity = collections.deque()
    hub.smart = smart

    day = tmp_path / "rec" / "front" / "2026-11-29"
    day.mkdir(parents=True)
    (day / "201502.mp4").write_bytes(b"video bytes " * 1000)
    (day / "201502.jpg").write_bytes(jpeg(90, 2880, 1620))
    (day / "201502.json").write_text(json.dumps({
        "id": CLIP, "camera": "front", "start": "2026-11-29T20:15:02", "duration": 42.5,
        "person": True, "trigger": "motion", "seen": ["Stranger", "Car"]}))

    # A stranger and a car with a plate seen in that recording, and an alert about it.
    sid = smart.log.add_person({"time": "2026-11-29T20:15:10", "camera": "front", "camera_name": "Front door",
                                "clip": CLIP, "face_crop": jpeg(150, 200, 200), "face_size": 80})
    vid = smart.log.add_vehicle({"time": "2026-11-29T20:15:20", "camera": "front", "camera_name": "Front door",
                                 "clip": CLIP, "crop": jpeg(60)})
    smart.log.set_plate(vid, "AB12CDE", 0.93, jpeg(200, 240, 60))
    pic = smart.store.put_pic(jpeg(120), "e")
    smart.activity.appendleft({"type": "stranger", "camera": "front", "camera_name": "Front door",
                               "time": "2026-11-29T20:15:12", "title": "Someone at Front door",
                               "message": "Someone you don't know", "picture": f"/api/smart/pics/{pic}",
                               "clip": CLIP})
    smart.activity.appendleft({"type": "stranger", "time": "2026-11-29T21:00:00", "title": "Another",
                               "picture": None, "clip": "front_20261129_210000"})

    client = TestClient(create_app(hub))
    assert client.post("/api/login", json={"password": "pw123456"}).status_code == 200
    return hub, client, sid


def open_zip(r):
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    assert hashlib.sha256(r.content).hexdigest() == r.headers["x-evidence-sha256"]
    return zipfile.ZipFile(io.BytesIO(r.content))


def check_sums(z):
    sums = z.read("SHA256SUMS.txt").decode().splitlines()
    listed = {}
    for ln in sums:
        h, name = ln.split(" *", 1)
        listed[name] = h
        assert hashlib.sha256(z.read(name)).hexdigest() == h, name
    return listed


def test_clip_export_has_video_photos_people_plates_and_fingerprints(tmp_path):
    hub, client, _ = make_hub(tmp_path)
    r = client.get(f"/api/evidence/clip/{CLIP}")
    z = open_zip(r)
    assert 'filename="Evidence-Front-door-2026-11-29-2015.zip"' in r.headers["content-disposition"]
    names = z.namelist()
    video = "recordings/Front door 2026-11-29 201502.mp4"
    assert video in names
    # The video is exactly the file on disk, not re-encoded.
    assert z.read(video) == (tmp_path / "rec" / "front" / "2026-11-29" / "201502.mp4").read_bytes()
    assert "photos/Front door 2026-11-29 201502 - recording photo.jpg" in names
    assert any(n.startswith("photos/") and "alert" in n for n in names)
    assert any(n.startswith("people/") for n in names)
    assert any(n.startswith("vehicles/") and n.endswith("- plate.jpg") for n in names)
    # Only this recording's alert.
    info = json.loads(z.read("details.json"))
    assert [a["title"] for a in info["alerts"]] == ["Someone at Front door"]
    assert info["vehicles"][0]["plate"] == "AB12 CDE"
    assert info["recordings"][0]["seen"] == ["Stranger", "Car"]
    # Every file is fingerprinted, and the fingerprints match.
    listed = check_sums(z)
    assert set(listed) == set(names) - {"SHA256SUMS.txt", "HOW TO CHECK.txt"}
    page = z.read("summary.html").decode()
    assert "Front door" in page and "AB12 CDE" in page and "42" in page
    assert hashlib.sha256(z.read(video)).hexdigest() in page
    assert "data:image/jpeg;base64," in page     # pictures inside, so it opens on its own
    # The export is noted with the zip's fingerprint, and the temporary zip is gone.
    ex = client.get("/api/evidence/exports").json()["exports"]
    assert ex[0]["sha256"] == r.headers["x-evidence-sha256"] and ex[0]["recordings"] == [CLIP]
    assert not [n for n in os.listdir(tmp_path / "evidence") if n.endswith(".zip")]


def test_sighting_and_person_exports(tmp_path):
    hub, client, sid = make_hub(tmp_path)
    z = open_zip(client.get(f"/api/evidence/sighting/{sid}"))
    info = json.loads(z.read("details.json"))
    assert len(info["recordings"]) == 1 and info["people"][0]["focus"]
    check_sums(z)

    grp = hub.smart.log.get(sid)["group"]
    z = open_zip(client.get(f"/api/evidence/group/{grp}"))
    info = json.loads(z.read("details.json"))
    assert len(info["people"]) == 1 and len(info["recordings"]) == 1
    assert info["vehicles"] == []

    # The recording deleted: the pictures can still be exported.
    hub.storage.delete_clip(CLIP)
    z = open_zip(client.get(f"/api/evidence/sighting/{sid}"))
    info = json.loads(z.read("details.json"))
    assert info["recordings"] == [] and info["people"]
    assert "has been deleted" in z.read("summary.html").decode()
    check_sums(z)


def test_missing_and_bad_ids(tmp_path):
    _, client, _ = make_hub(tmp_path)
    assert client.get("/api/evidence/clip/front_20261129_999999").status_code == 404
    assert client.get("/api/evidence/clip/..%2F..%2Fconfig").status_code == 404
    assert client.get("/api/evidence/sighting/nope").status_code == 404
    assert client.get("/api/evidence/group/nope").status_code == 404
