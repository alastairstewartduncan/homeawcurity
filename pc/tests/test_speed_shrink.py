"""Checks for the quicker viewer (fastweb.py) and shrinking older recordings (shrink.py).
Run:  python -m pytest tests"""
import datetime
import gzip
import json
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import auth, fastweb, shrink  # noqa: E402
from camhub.backup import SUBFOLDER, Backup  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.storage import Storage  # noqa: E402

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def make_config(tmp_path, **storage):
    cfg_path = tmp_path / "config.json"
    st = {"path": str(tmp_path / "rec"), "retention_days": 0, "min_free_gb": 0}
    st.update(storage)
    cfg_path.write_text(json.dumps({
        "server": {"password_hash": auth.hash_password("pw123456")},
        "storage": st, "cameras": [{"id": "front", "name": "Front"}]}))
    return Config(str(cfg_path))


def day_ago(n):
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()


def fake_clip(storage, day, stem, meta=None, size=1000, cam="front"):
    folder = os.path.join(storage.root, cam, day)
    os.makedirs(folder, exist_ok=True)
    base = os.path.join(folder, stem)
    with open(base + ".mp4", "wb") as f:
        f.write(b"v" * size)
    with open(base + ".jpg", "wb") as f:
        f.write(b"j" * 10)
    with open(base + ".json", "w") as f:
        json.dump(meta or {}, f)
    return base


def real_clip(storage, day, stem, meta=None, cam="front", seconds=3):
    """A short, needlessly big video (as a camera's real-time encoder makes)."""
    folder = os.path.join(storage.root, cam, day)
    os.makedirs(folder, exist_ok=True)
    base = os.path.join(folder, stem)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size=640x480:rate=15:duration={seconds}", "-c:v", "libx264",
                    "-qp", "4", "-g", "15", "-pix_fmt", "yuv420p", base + ".mp4"], check=True)
    with open(base + ".json", "w") as f:
        json.dump(meta or {}, f)
    return base


# ---- the viewer loads quickly -------------------------------------------------------------

class FakeHub:
    pass


def client_for(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app
    hub = FakeHub()
    hub.config = make_config(tmp_path)
    hub.storage = Storage(hub.config)
    hub.cameras = {}
    hub.shrinker = shrink.Shrinker(hub.config, hub.storage)
    c = TestClient(create_app(hub))
    assert c.post("/api/login", json={"password": "pw123456"}).status_code == 200
    return c, hub


def test_page_links_are_fingerprinted_and_kept(tmp_path):
    c, _ = client_for(tmp_path)
    r = c.get("/", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    assert "/static/app.js?v=" in r.text and "/static/style.css?v=" in r.text
    # Asked again with the same fingerprint: nothing to send.
    again = c.get("/", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304
    link = r.text.split('src="/static/app.js?v=')[1].split('"')[0]
    s = c.get("/static/app.js?v=" + link, headers={"Accept-Encoding": "gzip"})
    assert s.status_code == 200
    assert "immutable" in s.headers["cache-control"]
    assert s.headers.get("content-encoding") == "gzip"
    assert s.headers["content-type"].startswith("text/javascript")
    # A wrong or missing fingerprint isn't kept, so an update is never missed.
    assert c.get("/static/app.js?v=old").headers["cache-control"] == "no-cache"
    assert c.get("/static/app.js").headers["cache-control"] == "no-cache"
    # The login page needs no sign-in and is versioned too.
    c.cookies.clear()
    assert "/static/style.css?v=" in c.get("/login").text


def test_json_compressed_but_small_and_streamed_replies_left_alone():
    import asyncio

    sent = []

    def app_for(body, ctype=b"application/json", more=False):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", ctype), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body, "more_body": more})
            if more:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
        return app

    async def run(app, accept=b"gzip"):
        sent.clear()

        async def send(m):
            sent.append(m)
        await fastweb.GzipJson(app)({"type": "http", "headers": [(b"accept-encoding", accept)]}, None, send)
        return dict(sent[0]["headers"]), b"".join(m.get("body", b"") for m in sent[1:])

    big = json.dumps([{"n": i} for i in range(500)]).encode()
    h, body = asyncio.run(run(app_for(big)))
    assert h[b"content-encoding"] == b"gzip" and gzip.decompress(body) == big
    assert int(h[b"content-length"]) == len(body)
    h, body = asyncio.run(run(app_for(big), accept=b"identity"))
    assert b"content-encoding" not in h and body == big
    h, body = asyncio.run(run(app_for(b'{"ok":true}')))
    assert b"content-encoding" not in h
    h, body = asyncio.run(run(app_for(big, more=True)))       # streamed in pieces
    assert b"content-encoding" not in h and body == big
    h, body = asyncio.run(run(app_for(big, ctype=b"multipart/x-mixed-replace")))
    assert b"content-encoding" not in h


def test_disk_usage_reused_for_a_minute(tmp_path):
    st = Storage(make_config(tmp_path))
    fake_clip(st, day_ago(0), "100000", size=500)
    assert st.usage()["recordings_bytes"] == 500
    fake_clip(st, day_ago(0), "110000", size=500)
    assert st.usage()["recordings_bytes"] == 500      # the add-up from a moment ago
    st.forget_usage()
    assert st.usage()["recordings_bytes"] == 1000


# ---- Keep ---------------------------------------------------------------------------------

def test_kept_recordings_survive_cleanup(tmp_path):
    st = Storage(make_config(tmp_path, retention_days=3))
    old = day_ago(10)
    fake_clip(st, old, "080000", {"keep": True})
    fake_clip(st, old, "090000")
    fake_clip(st, day_ago(11), "090000")
    st.cleanup()
    folder = os.path.join(st.root, "front", old)
    assert sorted(os.listdir(folder)) == ["080000.jpg", "080000.json", "080000.mp4"]
    assert not os.path.exists(os.path.join(st.root, "front", day_ago(11)))
    assert [c["keep"] for c in st.clips(old)] == [True]


def test_kept_recordings_not_deleted_for_space(tmp_path, monkeypatch):
    st = Storage(make_config(tmp_path, min_free_gb=1))
    fake_clip(st, day_ago(5), "080000", {"keep": True})
    fake_clip(st, day_ago(5), "090000")
    fake_clip(st, day_ago(4), "090000")
    free = {"n": 0}
    real = shutil.disk_usage

    def usage(path):
        t = real(path)
        free["n"] += 1
        return type(t)(t.total, t.used, 0)     # always "full"
    monkeypatch.setattr("camhub.storage.shutil.disk_usage", usage)
    st.cleanup()
    assert os.path.exists(os.path.join(st.root, "front", day_ago(5), "080000.mp4"))
    assert not os.path.exists(os.path.join(st.root, "front", day_ago(5), "090000.mp4"))
    assert not os.path.exists(os.path.join(st.root, "front", day_ago(4)))


def test_keep_api_and_bulk_delete_skips_kept(tmp_path):
    c, hub = client_for(tmp_path)
    fake_clip(hub.storage, day_ago(1), "080000")
    fake_clip(hub.storage, day_ago(1), "090000")
    d = day_ago(1).replace("-", "")
    a, b = f"front_{d}_080000", f"front_{d}_090000"
    assert c.post(f"/api/clips/{a}/keep", json={"keep": True}).json() == {"ok": True, "keep": True}
    assert hub.storage.clip_meta(a)["keep"] is True
    r = c.post("/api/clips/delete", json={"ids": [a, b]}).json()
    assert r["deleted"] == [b] and r["kept"] == [a]
    assert c.post(f"/api/clips/{a}/keep", json={"keep": False}).json()["keep"] is False
    assert c.post("/api/clips/front_20200101_000000/keep", json={"keep": True}).status_code == 404


# ---- shrinking ----------------------------------------------------------------------------

def test_shrink_settings_api(tmp_path):
    c, hub = client_for(tmp_path)
    s = c.get("/api/shrink").json()
    assert s["enabled"] is True and s["after_days"] == 7 and s["size"] == "full"
    s = c.put("/api/shrink", json={"enabled": False, "after_days": 999, "size": "hd"}).json()
    assert s["enabled"] is False and s["after_days"] == 365 and s["size"] == "hd"
    assert json.loads(open(hub.config.path).read())["storage"]["shrink"]["size"] == "hd"
    assert c.put("/api/shrink", json={"size": "tiny"}).status_code == 400


def test_which_recordings_are_shrunk(tmp_path):
    st = Storage(make_config(tmp_path))
    sh = shrink.Shrinker(st.config, st)
    fake_clip(st, day_ago(2), "080000")                        # too new
    fake_clip(st, day_ago(9), "080000")                        # yes
    fake_clip(st, day_ago(9), "090000", {"keep": True})        # marked Keep
    fake_clip(st, day_ago(9), "100000", {"evidence": True})    # exported as evidence
    fake_clip(st, day_ago(9), "110000", {"shrunk": {"from": 1, "to": 1}})
    fake_clip(st, day_ago(9), "120000", {"shrink_tries": 2})   # failed twice
    base = fake_clip(st, day_ago(9), "130000")
    open(base + ".mp4.part", "wb").close()                     # still being saved
    d = day_ago(9).replace("-", "")
    assert [c for c, _ in sh.candidates()] == [f"front_{d}_080000"]


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_shrinks_a_recording_and_keeps_its_details(tmp_path):
    st = Storage(make_config(tmp_path))
    sh = shrink.Shrinker(st.config, st)
    base = real_clip(st, day_ago(9), "080000", {"person": True, "caption": "A person"})
    kept = real_clip(st, day_ago(9), "090000", {"keep": True})
    old_mtime = os.path.getmtime(base + ".mp4")
    before = os.path.getsize(base + ".mp4")
    kept_before = os.path.getsize(kept + ".mp4")
    assert sh.run_once() == 1
    after = os.path.getsize(base + ".mp4")
    assert after < before * 0.85
    assert abs(shrink.duration(base + ".mp4") - 3) < 0.5
    assert abs(os.path.getmtime(base + ".mp4") - old_mtime) < 2
    meta = json.load(open(base + ".json"))
    assert meta["caption"] == "A person" and meta["shrunk"]["from"] == before
    assert os.path.getsize(kept + ".mp4") == kept_before
    assert not os.path.exists(base + ".shrink.mp4")
    assert sh.status()["clips"] == 1 and sh.status()["saved_bytes"] == before - after
    # Saved across restarts.
    assert shrink.Shrinker(st.config, st).stats["clips"] == 1
    assert sh.run_once() == 0      # nothing left to do


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_small_or_broken_recordings_left_as_they_are(tmp_path):
    st = Storage(make_config(tmp_path))
    sh = shrink.Shrinker(st.config, st)
    small = os.path.join(st.root, "front", day_ago(9), "080000")
    os.makedirs(os.path.dirname(small))
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=c=gray:size=320x240:rate=5:duration=2", "-c:v", "libx264", "-crf", "40",
                    small + ".mp4"], check=True)
    json.dump({}, open(small + ".json", "w"))
    broken = fake_clip(st, day_ago(9), "090000")   # not a video at all
    size = os.path.getsize(small + ".mp4")
    assert sh.run_once() == 0
    assert os.path.getsize(small + ".mp4") == size
    assert json.load(open(small + ".json"))["shrink_skip"] == "already small"
    assert json.load(open(broken + ".json"))["shrink_skip"] == "unreadable"
    assert os.path.getsize(broken + ".mp4") == 1000


def test_backup_keeps_the_original_of_a_shrunk_recording(tmp_path):
    cloud = tmp_path / "OneDrive"
    cloud.mkdir()
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"storage": {"path": str(tmp_path / "rec")},
                                    "backup": {"enabled": True, "folder": str(cloud)}}))
    config = Config(str(cfg_path))
    st = Storage(config)
    bk = Backup(config, st)
    day = day_ago(1)
    base = fake_clip(st, day, "080000", size=5000)
    bk.run_once()
    dst = cloud / SUBFOLDER / "front" / day / "080000.mp4"
    assert dst.stat().st_size == 5000
    # Shrunk on the PC: the backup still has the original.
    with open(base + ".mp4", "wb") as f:
        f.write(b"s" * 1000)
    st.update_meta(f"front_{day.replace('-', '')}_080000", {"shrunk": {"from": 5000, "to": 1000}})
    bk.run_once()
    assert dst.stat().st_size == 5000
