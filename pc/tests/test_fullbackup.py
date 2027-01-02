"""Checks for the full backup and restore.  Run:  python -m pytest tests/test_fullbackup.py"""
import base64
import json
import os
import re
import sqlite3
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import fullbackup as fb  # noqa: E402
from camhub import mailorders, platforms, ring  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402

PW = "correct horse"


@pytest.fixture(autouse=True)
def quick_scrypt(monkeypatch):
    monkeypatch.setitem(fb.SCRYPT, "n", 1 << 10)
    monkeypatch.setattr(fb, "derive_key", lambda pw, salt, n=1 << 10, r=8, p=1, _f=fb.derive_key: _f(pw, salt, n, r, p))


def machine(tmp_path, name, temps=(), **config):
    """A pretend computer: its settings folder and a hub with just what's needed."""
    data = tmp_path / name / "HomeCamera"
    (data / "stats").mkdir(parents=True)
    cfg = {"server": {"password_hash": "hash-" + name, "secret": "s-" + name}, "storage": {"path": str(tmp_path / name / "rec")}}
    cfg.update(config)
    (data / "config.json").write_text(json.dumps(cfg))
    db = sqlite3.connect(data / "stats" / "climate.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE climate (t INTEGER, device TEXT, temperature REAL, humidity REAL, x REAL)")
    db.executemany("INSERT INTO climate VALUES (?,?,?,?,?)", [(1767000000 + i, "garden", t, 50, None) for i, t in enumerate(temps)])
    db.commit()
    conf = Config(str(data / "config.json"))
    hub = types.SimpleNamespace(config=conf, events=EventBus(), storage=types.SimpleNamespace(root=conf.storage["path"]),
                                open_db=db)      # left open, as it is while the recorder runs
    os.makedirs(hub.storage.root, exist_ok=True)
    hub.full_backup = fb.FullBackup(hub, cloud=lambda: [], restarter=lambda h: None)
    return data, hub


def temps_of(data):
    db = sqlite3.connect(data / "stats" / "climate.db")
    try:
        return [r[0] for r in db.execute("SELECT temperature FROM climate ORDER BY t")]
    finally:
        db.close()


def move(old, new, pw=PW):
    old.full_backup.update({"password": PW})
    path = old.full_backup.make()
    os.makedirs(new.full_backup._here(), exist_ok=True)
    os.replace(path, os.path.join(new.full_backup._here(), os.path.basename(path)))
    m = new.full_backup.check(new.full_backup.files()[0]["id"], pw)
    new.full_backup.go()
    return m


def test_moves_everything_to_another_computer(tmp_path):
    a, old = machine(tmp_path, "old", [1.5, 2.5, 3.5], cameras=[{"id": "garden", "name": "Garden"}], area={"postcode": "X"})
    (a / "smart" / "pics").mkdir(parents=True)
    (a / "smart" / "pics" / "me.jpg").write_bytes(b"jpeg")
    (a / "smart" / "clip.mp4").write_bytes(b"video")
    (a / "logs").mkdir()
    (a / "logs" / "camhub.log").write_text("old log")
    (a / "future-feature.json").write_text("{}")
    b, new = machine(tmp_path, "new", [99])
    (b / "logs").mkdir()
    (b / "logs" / "camhub.log").write_text("new log")
    (b / "guard").mkdir()
    (b / "guard" / "home.json").write_text("{}")
    (tmp_path / "new" / "rec" / "x.mp4").write_bytes(b"v")
    before = (a / "config.json").read_bytes()
    m = move(old, new)
    assert m["cameras"] == ["Garden"] and m["history"][0]["count"] == 3 and not m["left_out"]
    assert temps_of(b) == [99] and temps_of(a) == [1.5, 2.5, 3.5]      # nothing touched until the restart
    new.open_db.close()
    r = fb.apply_pending(str(b / "config.json"))
    assert r["ok"] and not r["notes"]
    cfg = json.loads((b / "config.json").read_text())
    assert cfg["server"]["password_hash"] == "hash-old" and cfg["area"] == {"postcode": "X"}
    assert temps_of(b) == [1.5, 2.5, 3.5]
    assert (b / "smart" / "pics" / "me.jpg").read_bytes() == b"jpeg" and (b / "future-feature.json").exists()
    assert not (b / "smart" / "clip.mp4").exists() and not (b / "guard").exists()
    assert (b / "logs" / "camhub.log").read_text() == "new log"
    assert (tmp_path / "new" / "rec" / "x.mp4").exists()
    assert fb.apply_pending(str(b / "config.json")) is None            # only once
    # The old computer is as it was, apart from the backup password.
    now, was = json.loads((a / "config.json").read_text()), json.loads(before)
    now.pop("full_backup"), was.pop("full_backup", None)
    assert now["server"] | was["server"] == now["server"] and now["storage"]["path"] == was["storage"]["path"]
    assert now["area"] == was["area"] and [c["id"] for c in now["cameras"]] == ["garden"]
    # And back again.
    again = fb.FullBackup(types.SimpleNamespace(**{**vars(new), "config": Config(str(b / "config.json"))}),
                          cloud=lambda: [], restarter=lambda h: None)
    assert again.status()["restored"]["ok"] and again.status()["can_undo"]
    again.go(undo=True)
    assert fb.apply_pending(str(b / "config.json"))["undo"]
    assert temps_of(b) == [99] and (b / "guard" / "home.json").exists()
    assert json.loads((b / "config.json").read_text())["server"]["password_hash"] == "hash-new"


def test_passwords_locked_to_windows_open_elsewhere(tmp_path, monkeypatch):
    locked = "dpapi:" + base64.b64encode(b"LOCKED" + b"mail secret").decode()
    monkeypatch.setattr(mailorders, "_dpapi", lambda data, protect: data[6:])
    monkeypatch.setattr(ring, "_dpapi", lambda data, protect: data[6:])
    # The old computer is a Windows one, where its own folders are left as they are.
    monkeypatch.setattr(platforms, "fix_paths", lambda data: [])
    a, old = machine(tmp_path, "old", mail_orders={"password": locked}, storage={"path": "C:/CameraRecordings"},
                     doors={"enabled": True, "port": "COM3"}, ffmpeg_path="C:/x/ffmpeg.exe",
                     backup={"enabled": True, "folder": "C:/Users/me/OneDrive"}, other=[locked])
    (a / "ring").mkdir()
    (a / "ring" / "token.bin").write_bytes(b"DPAPI1:" + base64.b64encode(b"LOCKED" + b'{"refresh_token": "ring secret"}'))
    old.storage.root = str(tmp_path / "old" / "rec")
    b, new = machine(tmp_path, "new")
    assert not move(old, new)["left_out"]
    assert json.loads((a / "config.json").read_text())["mail_orders"]["password"] == locked      # Windows keeps its own
    r = fb.apply_pending(str(b / "config.json"))
    assert r["ok"] and len(r["notes"]) == 2
    cfg = json.loads((b / "config.json").read_text())
    assert mailorders.reveal(cfg["mail_orders"]["password"]) == "mail secret" == mailorders.reveal(cfg["other"][0])
    assert ring.TokenStore(str(b / "ring" / "token.bin")).load()["refresh_token"] == "ring secret"
    assert cfg["storage"]["path"] == str(tmp_path / "new" / "rec")
    assert cfg["doors"]["port"] == "auto" and cfg["ffmpeg_path"] == "" and not cfg["backup"]["enabled"]
    Config(str(b / "config.json"))


def test_nothing_readable_without_the_password(tmp_path):
    a, old = machine(tmp_path, "old", cameras=[{"id": "garden", "main_url": "rtsp://admin:hunter22@1.2.3.4"}])
    old.full_backup.update({"password": PW})
    path = old.full_backup.make()
    raw = open(path, "rb").read()
    assert b"hunter22" not in raw and b"PK" != raw[:2]
    with pytest.raises(fb.BackupError, match="password"):
        fb.stage(str(a), path, "wrong password")
    assert not os.path.exists(a / fb.WORK / "restore") and not os.path.exists(a / fb.WORK / "making")


def test_damaged_or_cut_short_files_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(fb, "CHUNK", 1000)
    a, old = machine(tmp_path, "old")
    (a / "smart").mkdir()
    (a / "smart" / "x.jpg").write_bytes(os.urandom(5000))
    old.full_backup.update({"password": PW})
    path = old.full_backup.make()
    raw = open(path, "rb").read()
    fb.stage(str(a), path, PW)
    head = raw.index(b"\n", len(fb.MAGIC)) + 1
    flipped = bytearray(raw)
    flipped[head + 3000] ^= 1
    for bad in (raw[:head + 1016 * 3], raw[:-10], bytes(flipped), b"hello", raw[:20]):
        open(path, "wb").write(bad)
        with pytest.raises(fb.BackupError):
            fb.stage(str(a), path, PW)


@pytest.mark.parametrize("name", ["data/../../evil", "data//x", "evil", "data/C:/x", "data/a\\b", "data/logs/x", "data/", "/etc/x"])
def test_unsafe_names(name):
    assert not fb._safe_name(name)


@pytest.mark.parametrize("fail_on", range(1, 6))
def test_a_failed_restore_puts_everything_back(tmp_path, monkeypatch, fail_on):
    a, old = machine(tmp_path, "old", [1])
    b, new = machine(tmp_path, "new", [99])
    (b / "guard").mkdir()
    move(old, new)
    real, n = fb._move, []

    def shaky(src, dest):
        n.append(1)
        if len(n) == fail_on:
            raise OSError("disk trouble")
        real(src, dest)

    monkeypatch.setattr(fb, "_move", shaky)
    r = fb.apply_pending(str(b / "config.json"))
    assert r["ok"] is False and "disk trouble" in r["error"]
    assert temps_of(b) == [99] and (b / "guard").is_dir()
    assert json.loads((b / "config.json").read_text())["server"]["password_hash"] == "hash-new"


@pytest.mark.parametrize("cut_after", range(0, 6))
def test_a_power_cut_half_way_carries_on(tmp_path, monkeypatch, cut_after):
    a, old = machine(tmp_path, "old", [1])
    b, new = machine(tmp_path, "new", [99])
    (b / "guard").mkdir()
    move(old, new)
    real, n = fb._move, []

    class PowerCut(BaseException):
        pass

    def cut(src, dest):
        if len(n) == cut_after:
            raise PowerCut
        n.append(1)
        real(src, dest)

    monkeypatch.setattr(fb, "_move", cut)
    try:
        fb.apply_pending(str(b / "config.json"))
    except PowerCut:
        monkeypatch.setattr(fb, "_move", real)
        assert fb.apply_pending(str(b / "config.json"))["ok"]
    assert temps_of(b) == [1]
    assert sorted(os.listdir(b / fb.WORK / "before-restore")) == ["config.json", "guard", "stats"]


def test_running_from_source_only_touches_its_own_files(tmp_path):
    for n in ("camhub", "stats", "installer", "logs"):
        (tmp_path / n).mkdir()
    (tmp_path / "config.json").write_text("{}")
    (tmp_path / "requirements.txt").write_text("")
    assert fb.entries(str(tmp_path)) == ["config.json", "stats"]
    assert fb.entries(str(tmp_path), str(tmp_path / "stats" / "rec")) == ["config.json"]


def test_every_file_the_recorder_keeps_is_backed_up_or_skipped_on_purpose():
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "camhub")
    found = set()
    for n in os.listdir(here):
        if n.endswith(".py") and n != "fullbackup.py":
            text = open(os.path.join(here, n), encoding="utf-8").read()
            found |= set(re.findall(r"config\.path\)\)?, \"([^\"]+)\"", text))
    assert {"stats", "smart", "ring"} <= found
    assert found <= fb.KNOWN | fb.SKIP, "add the new ones to KNOWN or SKIP in fullbackup.py"


def test_automatic_backups_and_what_gets_tidied_away(tmp_path):
    a, hub = machine(tmp_path, "old")
    usb = tmp_path / "usb"
    (usb / fb.SUBFOLDER).mkdir(parents=True)
    other = usb / fb.SUBFOLDER / ("Home Security 2020-01-01 030000" + fb.EXT)
    other.write_bytes(b"from the old computer")
    t = [time.mktime((2027, 1, 2, 2, 0, 0, 0, 0, -1))]
    b = fb.FullBackup(hub, clock=lambda: t[0], cloud=lambda: [], restarter=None)
    b.tick()
    assert not b.state.get("last")                   # no password yet
    b.update({"password": PW, "folder": str(usb), "keep": 2, "auto": "daily"})
    for _ in range(4 * 24):                          # four days, looking every hour
        b.tick()
        t[0] += 3600
    names = sorted(os.listdir(usb / fb.SUBFOLDER))
    assert len(names) == 3 and names[0] == other.name and all(" 03" in n for n in names[1:])
    assert b.files()[0]["created"].startswith("2027-01-05T03")
    # The drive is unplugged: a copy is still made, here, and the page says so.
    os.rename(usb, tmp_path / "gone")
    t[0] += 86400 + 3600
    b.tick()
    assert "couldn't be found" in b.state["last"]["warning"] and b.files()[0]["where"] == "This computer"
    for bad in ({"password": "short"}, {"folder": str(a)}, {"folder": hub.storage.root}, {"folder": "nope"}, {"keep": "x"}, {"auto": "hourly"}):
        with pytest.raises(fb.BackupError):
            b.update(bad)


def test_over_the_web(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    a, old = machine(tmp_path, "old", [1, 2])
    b, new = machine(tmp_path, "new")
    went = []
    new.full_backup.restarter = lambda h: went.append(1)
    apps = []
    for hub in (old, new):
        app = FastAPI()
        fb.add_routes(app, hub)
        apps.append(TestClient(app))
    one, two = apps

    def settle(c):
        for _ in range(200):
            d = c.get("/api/fullbackup").json()
            if not d["busy"]:
                return d
            time.sleep(0.05)

    assert one.post("/api/fullbackup/run").status_code == 400
    d = one.put("/api/fullbackup", json={"password": PW}).json()
    assert d["has_password"] and "key" not in d and "salt" not in d
    one.post("/api/fullbackup/run")
    d = settle(one)
    assert not d["error"] and len(d["files"]) == 1
    data = one.get("/api/fullbackup/files/" + d["files"][0]["id"]).content
    assert two.post("/api/fullbackup/upload", content=b"a photo").status_code == 400
    assert two.post("/api/fullbackup/upload", content=data).json() == {"id": "upload"}
    two.post("/api/fullbackup/check", json={"id": "upload", "password": "not this one"})
    assert "password" in settle(two)["error"]
    assert two.post("/api/fullbackup/restore", json={}).status_code == 400
    two.post("/api/fullbackup/check", json={"id": "upload", "password": PW})
    assert settle(two)["staged"]["history"][0]["count"] == 2
    assert two.post("/api/fullbackup/restore", json={}).json() == {"restarting": True} and went
    assert one.get("/api/fullbackup/files/..%2Fconfig.json").status_code == 404
    assert one.delete("/api/fullbackup/files/" + d["files"][0]["id"]).status_code == 200
    assert settle(one)["files"] == []
