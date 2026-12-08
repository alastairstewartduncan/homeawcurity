"""Alert photos and recording pictures come from the camera's full quality main stream."""
import json
import shutil
import subprocess
import threading
import time

import cv2
import numpy as np
import pytest

from camhub import auth
from camhub.config import DEFAULT_MOTION, Config
from camhub.events import EventBus
from camhub.storage import Storage


class NoPeople:
    available = False


def make_cam(tmp_path, main_url="", sub_url=""):
    from camhub import camera as cam_mod

    (tmp_path / "config.json").write_text(json.dumps({"storage": {"path": str(tmp_path / "rec")},
                                                       "cameras": []}))
    cfg = Config(str(tmp_path / "config.json"))
    c = {"id": "garden", "name": "Garden", "main_url": main_url, "sub_url": sub_url,
         "motion": dict(DEFAULT_MOTION)}
    return cam_mod.Camera(c, Storage(cfg), EventBus(), NoPeople())


def test_alert_waits_for_full_quality_photo_and_keeps_order(tmp_path):
    cam = make_cam(tmp_path)
    big = np.full((1620, 2880, 3), 120, np.uint8)
    calls = []

    def hires(timeout=10, sharpest=False):
        calls.append(sharpest)
        time.sleep(0.2)
        return big

    cam.hires_frame = hires
    path = tmp_path / "clip.jpg"
    small = cv2.imencode(".jpg", np.zeros((448, 800, 3), np.uint8))[1].tobytes()
    path.write_bytes(small)
    q = cam.events.subscribe()
    cam._queue_photo(str(path), [(0.9, (0.1, 0.1, 0.5, 0.9))], {"type": "clip_started", "clip": "c1"})
    cam._queue_photo(str(path), [(0.9, (0.2, 0.1, 0.6, 0.9))], {"type": "person", "clip": "c1"})
    first = q.get(timeout=10)
    # By the time the alert goes out, the recording's picture is the full quality one.
    img = cv2.imread(str(path))
    assert img.shape[:2] == (1620, 2880)
    assert img[int(0.5 * 1620), int(0.1 * 2880) + 1].tolist() != [120, 120, 120]  # the box is marked
    second = q.get(timeout=10)
    assert [first["type"], second["type"]] == ["clip_started", "person"]
    assert calls == [True, True]


def test_alert_still_sent_without_main_stream(tmp_path):
    cam = make_cam(tmp_path)
    path = tmp_path / "clip.jpg"
    path.write_bytes(b"small")
    q = cam.events.subscribe()
    cam._queue_photo(str(path), [], {"type": "clip_started", "clip": "c1"})
    assert q.get(timeout=10)["type"] == "clip_started"
    assert path.read_bytes() == b"small"   # nothing better to put there


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_photo_is_main_stream_size(tmp_path):
    main = tmp_path / "main.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=15",
                    "-t", "8", "-c:v", "libx264", "-g", "15", str(main)], check=True)
    cam = make_cam(tmp_path, main_url=str(main))
    threading.Thread(target=cam._stream_loop, daemon=True).start()
    t0 = time.monotonic()
    while (not cam.stream_online or len(cam.preroll.gops) < 2) and time.monotonic() - t0 < 30:
        time.sleep(0.2)
    try:
        data = cam.photo_jpeg()
        assert data is not None
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        assert img.shape[:2] == (720, 1280)
        # Asked again straight away, the same picture is reused rather than decoded again.
        assert cam.hires_frame(sharpest=True) is cam.hires_frame()
        # The quick picture (timelapse): the latest keyframe, full size, and not kept for reuse.
        quick = cam.hires_frame(quick=True)
        assert quick is not None and quick.shape[:2] == (720, 1280)
        assert cam.hires_frame() is not quick
    finally:
        cam.stop()


def test_recording_picture_sizes(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "server": {"password_hash": auth.hash_password("pw123456")},
        "storage": {"path": str(tmp_path / "rec")},
        "cameras": [{"id": "front", "name": "Front"}]}))
    config = Config(str(cfg_path))

    class FakeHub:
        pass

    hub = FakeHub()
    hub.config = config
    hub.storage = Storage(config)
    hub.cameras = {}
    day = tmp_path / "rec" / "front" / "2026-11-29"
    day.mkdir(parents=True)
    (day / "080000.mp4").write_bytes(b"x")
    (day / "080000.json").write_text("{}")
    cv2.imwrite(str(day / "080000.jpg"), np.full((1620, 2880, 3), 90, np.uint8))
    client = TestClient(create_app(hub))
    assert client.post("/api/login", json={"password": "pw123456"}).status_code == 200

    def size(url):
        r = client.get(url)
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        return cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR).shape[:2]

    assert size("/api/clips/front_20261129_080000/thumb") == (720, 1280)    # alerts, old phone apps
    assert size("/api/clips/front_20261129_080000/thumb?w=480") == (270, 480)  # the clip list
    assert size("/api/clips/front_20261129_080000/thumb?w=0") == (1620, 2880)  # Photo button


def test_face_photo_keeps_detail():
    from camhub import faces

    img = np.random.default_rng(1).integers(0, 255, (1620, 2880, 3), np.uint8)
    big = cv2.imdecode(np.frombuffer(faces.face_crop(img, (1000, 500, 200, 200)), np.uint8), cv2.IMREAD_COLOR)
    assert big.shape[:2] == (300, 300)
    small = cv2.imdecode(np.frombuffer(faces.face_crop(img, (1000, 500, 40, 40)), np.uint8), cv2.IMREAD_COLOR)
    assert small.shape[:2] == (160, 160)
