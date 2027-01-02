"""The Linux package.  Run:  python -m pytest tests/test_linux.py"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from fastapi.testclient import TestClient  # noqa: E402

from camhub import firstrun, platforms, updater  # noqa: E402
from camhub.auth import check_password  # noqa: E402
from camhub.config import Config  # noqa: E402

LINUX = os.path.join(os.path.dirname(HERE), "installer", "linux")


def config(tmp_path, **data):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data))
    return Config(str(path))


# ---- settings brought over from Windows -----------------------------------------------------

def windows_settings():
    return {"storage": {"path": "D:\\Cameras", "retention_days": 14}, "ffmpeg_path": "C:/x/ffmpeg.exe",
            "backup": {"enabled": True, "folder": "C:\\Users\\a\\OneDrive", "keep_days": 9},
            "server": {"https_cert": "C:/c.pem", "https_key": "C:/k.pem"}, "doors": {"enabled": True, "port": "COM4"}}


def test_windows_folders_become_linux_ones():
    d = windows_settings()
    assert len(platforms.fix_paths(d, windows=False)) == 5
    assert d["storage"] == {"path": platforms.LINUX_RECORDINGS, "retention_days": 14}
    assert d["backup"] == {"enabled": False, "folder": "", "keep_days": 9}
    assert d["ffmpeg_path"] == "" and d["server"] == {"https_cert": "", "https_key": ""}
    assert d["doors"] == {"enabled": True, "port": "auto"}
    assert platforms.fix_paths(d, windows=False) == []


def test_own_folders_are_left_alone():
    d = windows_settings()
    assert platforms.fix_paths(d, windows=True) == [] and d == windows_settings()
    here = {"storage": {"path": "/mnt/disk/cams"}, "doors": {"port": "/dev/ttyACM0"}, "backup": {"folder": "/mnt/b"}}
    assert platforms.fix_paths(json.loads(json.dumps(here)), windows=False) == []
    assert platforms.fix_paths(here, windows=True) == ["storage.path", "backup.folder", "doors.port"]
    assert not platforms.foreign("\\\\nas\\cams", windows=True) and not platforms.foreign("//nas/cams", windows=True)


@pytest.mark.skipif(os.name == "nt", reason="Linux folders")
def test_config_fixes_and_saves_them(tmp_path):
    c = config(tmp_path, **windows_settings())
    assert c.storage["path"] == platforms.LINUX_RECORDINGS
    assert json.load(open(c.path))["storage"]["path"] == platforms.LINUX_RECORDINGS


def test_ffmpeg_gets_the_systems_libraries():
    env = {"LD_LIBRARY_PATH": "/opt/a/_internal:", "LD_LIBRARY_PATH_ORIG": "/opt/a/_internal/cv2/../../lib64:"}
    platforms.use_system_libraries(env, own="/opt/a")
    assert env == {}
    env = {"LD_LIBRARY_PATH": "/opt/a/_internal:/usr/x", "LD_LIBRARY_PATH_ORIG": "/usr/x"}
    platforms.use_system_libraries(env, own="/opt/a")
    assert env == {"LD_LIBRARY_PATH": "/usr/x"}


# ---- choosing the first password ------------------------------------------------------------

def client(app, ip="127.0.0.1", host="localhost:8080"):
    return TestClient(app, base_url="http://" + host, client=(ip, 5000))


def test_password_is_only_chosen_on_the_computer_itself(tmp_path):
    c = config(tmp_path)
    done = []
    app = firstrun.create_app(c, lambda: done.append(1))
    good = {"password": "long enough"}
    assert client(app, ip="192.168.0.50", host="192.168.0.9:8080").post("/api/first-run", json=good).status_code == 403
    # Another website open in this computer's browser, by its own name or ours.
    assert client(app, host="evil.example").post("/api/first-run", json=good).status_code == 403
    assert client(app).post("/api/first-run", json=good, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client(app).post("/api/first-run", json={"password": "short"}).status_code == 400
    assert client(app).post("/api/first-run", content=b"nonsense").status_code == 400
    assert not done and not c.server["password_hash"]

    r = client(app).post("/api/first-run", json=good, headers={"Origin": "http://localhost:8080"})
    assert r.status_code == 200 and done == [1]
    assert check_password("long enough", Config(c.path).server["password_hash"])
    assert client(app).post("/api/first-run", json={"password": "another one"}).status_code == 409


def test_every_page_leads_to_the_password_page(tmp_path):
    web = client(firstrun.create_app(config(tmp_path), lambda: None))
    assert "Choose a password" in web.get("/").text and "Choose a password" in web.get("/fridge").text
    assert web.get("/api/status").status_code == 503
    assert web.get("/static/style.css").status_code == 200 and web.get("/favicon.svg").status_code == 200


# ---- updates --------------------------------------------------------------------------------

def test_linux_updates_use_the_linux_package(tmp_path):
    deb = b"package" * 50
    files = {"linux.json": json.dumps({"version": "1.0.50", "sha256": hashlib.sha256(deb).hexdigest()}).encode(),
             "windows.json": json.dumps({"version": "1.0.99", "sha256": "0"}).encode(), "HomeSecurity-Linux.deb": deb}

    def get(url, token="", accept="", to_file=None, timeout=60):
        if url.endswith("/latest"):
            return json.dumps({"assets": [{"name": n, "url": "asset://" + n} for n in files]}).encode()
        data = files[url[8:]]
        if to_file:
            open(to_file, "wb").write(data)
            return hashlib.sha256(data).hexdigest()
        return data

    up = updater.Updater(config(tmp_path), str(tmp_path), current="1.0.40", get=get, can_install=True, system="linux")
    assert up.check()["pc_ready"] == "1.0.50"
    up.install()
    assert (tmp_path / "updates" / updater.REQUEST).read_text() == "HomeSecurity-Linux.deb"
    unit = open(os.path.join(LINUX, "asd-home-security-update.path")).read()
    assert f"PathExists={platforms.LINUX_DATA}/updates/{updater.REQUEST}\n" in unit


def helper():
    loader = importlib.machinery.SourceFileLoader("update_helper", os.path.join(LINUX, "update-helper"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("update_helper", loader))
    loader.exec_module(mod)
    return mod


@pytest.mark.skipif(os.name == "nt", reason="Linux only")
@pytest.mark.parametrize("installed, tampered, installs", [("1.0.9", False, True), ("1.0.10", False, False),
                                                           ("1.0.9", True, False)])
def test_update_helper_only_installs_the_published_package(tmp_path, monkeypatch, installed, tampered, installs):
    h = helper()
    (tmp_path / "updates").mkdir()
    (tmp_path / "updates" / "install-now").write_text("x")
    (tmp_path / "updates" / "HomeSecurity-Linux.deb").write_bytes(b"swapped" if tampered else b"real")
    ran = []

    def run(cmd, **kw):
        ran.append(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, installed if cmd[0] == "dpkg-query" else h.PACKAGE + "\n", "")

    monkeypatch.setattr(h, "UPDATES", str(tmp_path / "updates"))
    monkeypatch.setattr(h, "newest", lambda base: ("1.0.10", hashlib.sha256(b"real").hexdigest()))
    monkeypatch.setattr(h.subprocess, "run", run)
    monkeypatch.setattr(h.tempfile, "mkdtemp", lambda **kw: str((tmp_path / "work").mkdir() or tmp_path / "work"))
    if tampered:
        with pytest.raises(ValueError, match="isn't the one on GitHub"):
            h.main()
    else:
        h.main()
    assert ("apt-get" in ran) is installs
    assert not (tmp_path / "updates" / "install-now").exists() and not (tmp_path / "work").exists()


@pytest.mark.skipif(os.name == "nt", reason="Linux only")
def test_scripts_are_valid_shell():
    for name in ("asd-home-security", "preinst", "postinst", "prerm", "postrm", "build-deb.sh"):
        subprocess.run(["sh", "-n", os.path.join(LINUX, name)], check=True)
