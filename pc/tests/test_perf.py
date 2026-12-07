"""Server performance tab: readings, minute and hour history, verdict, busiest programs.
Run:  python -m pytest tests"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import perf  # noqa: E402


class Cfg:
    def __init__(self, path):
        self.path = path
        self.data = {}


class Cam:
    def __init__(self, cam_id, fps=10):
        self.id = cam_id
        self.cfg = {"id": cam_id, "name": cam_id.title()}
        self._frame_id = 0
        self.fps = fps
        self.online = True

    def status(self):
        return {"id": self.id, "name": self.cfg["name"], "online": self.online, "recording": False}


class Storage:
    def __init__(self, root):
        self.root = root


class Hub:
    def __init__(self, tmp):
        self.config = Cfg(str(tmp / "config.json"))
        self.storage = Storage(str(tmp))
        self.cameras = {"front": Cam("front")}


def counts(video=0, written=0, detects=(), reqs=()):
    return {"video": {"front": video}, "written": written, "detect_n": len(detects),
            "detect_s": sum(detects), "detect_max": max(detects, default=0), "req_n": len(reqs),
            "req_s": sum(reqs), "req_max": max(reqs, default=0), "slow": {"/api/clips": sum(reqs)},
            "slow_n": {"/api/clips": len(reqs)}}


def test_counters_and_page_names():
    perf.COUNTERS.take()
    perf.note_video("front", 1000, recording=True)
    perf.note_video("front", 500)
    perf.note_detect(0.05)
    perf.note_detect(0.15)
    perf.note_request("/api/clips/2026-12-07/a.jpg", 0.2)
    perf.note_request("/api/cameras/front/stream", 30)     # live video: not a slow answer
    perf.note_request("/static/app.js", 0.01)
    c = perf.COUNTERS.take()
    assert c["video"] == {"front": 1500} and c["written"] == 1000
    assert c["detect_n"] == 2 and abs(c["detect_s"] - 0.2) < 1e-9
    assert c["req_n"] == 1 and c["slow"] == {"/api/clips/…": 0.2}
    assert perf.COUNTERS.take()["req_n"] == 0


def test_ticks_make_minutes_hours_and_history(tmp_path):
    hub = Hub(tmp_path)
    pf = perf.Performance(hub, threaded=False)
    start = (int(time.time()) // 3600 - 3) * 3600       # three hours ago, on the hour
    t = start
    while t < start + 2 * 3600 + 120:
        hub.cameras["front"]._frame_id += 50                    # 10 a second over 5 seconds
        pf._last_tick = time.monotonic() - 5
        pf._frames["front"] = (pf._frames.get("front", (0, 0))[0], time.monotonic() - 5)
        r = pf.tick(now=t, counts=counts(video=2_500_000, written=0, detects=[0.08, 0.12], reqs=[0.3]))
        t += 5
    assert r["video_in"] == 4.0                                   # 2.5 MB in 5 s = 4 Mbit/s
    assert r["detect_ms"] == 100 and r["resp_ms"] == 300
    assert r["cameras"][0]["fps"] == 10
    assert r["cpu"] is None or 0 <= r["cpu"] <= 100
    n_min = pf.db.execute("SELECT COUNT(*) FROM minutes").fetchone()[0]
    n_hr = pf.db.execute("SELECT COUNT(*) FROM hours").fetchone()[0]
    assert n_min == 121 and n_hr == 2
    row = pf.db.execute("SELECT * FROM minutes ORDER BY t LIMIT 1").fetchone()
    assert row["video_in"] == 4.0 and row["detect_ms"] == 100
    assert json.loads(row["cams"])["front"] == [10.0, 4.0]

    h = pf.history("24h", now=t)
    assert h["points"] and h["bucket"] == 300
    assert h["summary"]["video_in"]["avg"] == 4.0
    h30 = pf.history("30d", now=t)
    assert len(h30["points"]) >= 2 and h30["points"][0]["video_in"] == 4.0
    try:
        pf.history("2h")
        assert False
    except ValueError:
        pass
    assert pf.slowest_pages()[0]["page"] == "/api/clips"


def test_now_and_verdict(tmp_path):
    hub = Hub(tmp_path)
    pf = perf.Performance(hub, threaded=False)
    out = pf.now()
    assert out["headline"] == "Starting up"
    pf.tick(counts=counts())
    out = pf.now()
    assert out["now"] and out["level"] in ("good", "busy", "bad")
    assert "cameras" not in out["live"][0]

    now = {"temp": 88, "disk_free": 1.0,
           "cameras": [{"id": "front", "name": "Front", "online": True, "fps": 3},
                       {"id": "back", "name": "Back", "online": False, "fps": None}]}
    recent = [{"cpu": 95, "mem": 50, "detect_ms": 1200, "resp_ms": 100}]
    level, head, reasons = perf.verdict(now, recent, {"front": 10}, {"cpu_busy_percent": 90, "cpu_hot_c": 85})
    assert level == "bad" and head == "Struggling"
    text = " ".join(reasons)
    for bit in ("95% busy", "hot (88°C)", "1200 ms", "3 pictures a second", "Back is offline", "1.0 GB free"):
        assert bit in text
    level, head, reasons = perf.verdict({"cameras": []}, [{"cpu": 20, "mem": 40}], {}, {})
    assert (level, head, reasons) == ("good", "Running smoothly", [])


def test_busiest_programs_grouped():
    win = json.dumps([
        {"pid": 0, "name": "Idle", "cpu": 900, "before": 899, "mem": 8},
        {"pid": 10, "name": "chrome", "cpu": 10.5, "before": 10.0, "mem": 200 * 1048576},
        {"pid": 11, "name": "chrome", "cpu": 3.5, "before": 3.0, "mem": 100 * 1048576},
        {"pid": 12, "name": "camhub", "cpu": 50.25, "before": 50.0, "mem": 400 * 1048576},
        {"pid": 13, "name": "notepad", "cpu": None, "before": None, "mem": 5 * 1048576},
    ])
    rows = perf.parse_windows_procs(win)
    g = perf.group_procs(rows, cpus=4)
    assert [x["name"] for x in g["cpu"]][:2] == ["chrome", "camhub"]
    chrome = g["cpu"][0]
    assert chrome["count"] == 2 and chrome["cpu"] == 25.0 and chrome["mem_mb"] == 300
    assert g["memory"][0]["name"] == "camhub" and g["memory"][0]["ours"]
    assert all(x["name"] != "Idle" for x in g["cpu"])
    assert perf.parse_windows_procs("not json") == []


def test_processes_runs_here():
    out = perf.processes()
    assert "error" in out or (out["cpu"] and out["memory"])


def test_routes(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    hub = Hub(tmp_path)
    hub.perf = perf.Performance(hub, threaded=False)
    hub.perf.tick(counts=counts())
    app = FastAPI()
    perf.add_routes(app, hub)
    c = TestClient(app)
    assert c.get("/api/perf").json()["now"]["threads"] >= 1
    assert c.get("/api/perf/history?range=1h").json()["range"] == "1h"
    assert c.get("/api/perf/history?range=nope").status_code == 400
