"""The monthly security report (PDF). Run:  python -m pytest tests"""
import datetime
import json
import os
import sqlite3
import sys
import threading

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import auth, monthly, pdfdoc  # noqa: E402
from camhub import stats as statsmod  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.events import EventBus  # noqa: E402
from camhub.storage import Storage  # noqa: E402


def make_config(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"server": {"password_hash": auth.hash_password("pw123456")},
                             "storage": {"path": str(tmp_path / "rec"), "retention_days": 30, "min_free_gb": 0},
                             "cameras": [{"id": "front", "name": "Front"}, {"id": "drive", "name": "Driveway"}]}))
    return Config(str(p)), p


def jpeg(colour=(60, 120, 200), w=320, h=240):
    img = np.full((h, w, 3), colour, np.uint8)
    cv2.circle(img, (w // 2, h // 3), h // 5, (180, 200, 230), -1)
    return cv2.imencode(".jpg", img)[1].tobytes()


class FakeCam:
    def __init__(self, cfg):
        self.cfg = cfg
        self.id = cfg["id"]
        self._frame_id = 0
        self.ptz = None

    def status(self):
        return {"online": True}

    def latest_jpeg(self, quality=75):
        return jpeg((90, 110, 80), 640, 360), 1


class FakeStore:
    def __init__(self, folder):
        self.folder = folder

    def pic_path(self, name):
        p = os.path.join(self.folder, name or "")
        return p if name and os.path.isfile(p) else None


class FakeVisitors:
    def __init__(self, visitors):
        self._lock = threading.RLock()
        self.visitors = visitors


class FakeLog:
    def __init__(self):
        from camhub.sightings import SCHEMA, SightingLog
        self._lock = threading.RLock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self._group_info = lambda: SightingLog._group_info(self)
        self._name = SightingLog._name


class FakeClimate:
    def __init__(self, rows):
        self._lock = threading.RLock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("CREATE TABLE climate (t INTEGER, device TEXT, temperature REAL, humidity REAL, switch INTEGER)")
        self.db.executemany("INSERT INTO climate VALUES (?,?,?,?,?)", rows)
        self.settings = {"frost_below": 2.0}

    def sensors(self):
        return [{"id": "garden", "name": "Garden"}]


class FakeSmart:
    pass


class FakeHub:
    def __init__(self, config, tmp_path):
        self.config = config
        self.storage = Storage(config)
        self.events = EventBus()
        self.cameras = {c["id"]: FakeCam(c) for c in config.cameras}
        self.stats = statsmod.Stats(self, threaded=False)


def fill(hub, tmp_path, month_first):
    """A month of made-up activity."""
    st = hub.stats
    rng = np.random.default_rng(1)
    last = (month_first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
    d = month_first
    while d <= last:
        for _ in range(int(rng.integers(1, 9))):
            at = datetime.datetime.combine(d, datetime.time(int(rng.integers(7, 22)), int(rng.integers(0, 59))))
            st.on_event({"type": "clip_started", "camera": "front", "person": True, "time": at.isoformat()})
            st.on_event({"type": "stranger", "smart": True, "camera": "front", "camera_name": "Front",
                         "time": at.isoformat(), "title": "Front: someone you don't know"} if rng.random() < .2 else
                        {"type": "known_person", "smart": True, "camera": "front", "camera_name": "Front",
                         "time": at.isoformat(), "title": "Alex is home", "alert": False})
        if d.day % 3 == 0:
            at = datetime.datetime.combine(d, datetime.time(11, 5)).isoformat()
            st.on_event({"type": "vehicle", "smart": True, "camera": "drive", "camera_name": "Driveway", "time": at,
                         "title": "Driveway: a car stopped"})
        if d.day % 7 == 2:
            at = datetime.datetime.combine(d, datetime.time(13, 30)).isoformat()
            st.on_event({"type": "parcel_arrived", "smart": True, "camera": "front", "camera_name": "Front", "time": at,
                         "title": "Front: a parcel was left"})
        d += datetime.timedelta(days=1)
    off = datetime.datetime.combine(month_first + datetime.timedelta(days=9), datetime.time(3, 0))
    st.on_event({"type": "health", "state": "problem", "kind": "camera_offline", "camera": "drive",
                 "title": "Driveway is offline", "time": off.isoformat()})
    st.on_event({"type": "who_is_this", "smart": True, "camera": "front", "time": off.isoformat()})
    t0 = int(datetime.datetime.combine(month_first, datetime.time()).timestamp())
    rows = []
    for i in range(0, (last - month_first).days * 288 + 288, 6):
        t = t0 + i * 300
        rows.append((t, "front", 1, 12.0, 8.0, None))
        rows.append((t, "drive", 0 if 2600 <= i <= 2640 else 1, 10.0, 15.0, None))
    st.db.executemany("INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?)", rows)
    st.db.commit()
    # Visitors with pictures, the Who's been log and the garden sensor.
    pics = tmp_path / "pics"
    pics.mkdir()
    (pics / "v_1.jpg").write_bytes(jpeg((40, 60, 160)))
    (pics / "v_2.jpg").write_bytes(jpeg((160, 60, 40), 200, 400))
    when = lambda day, h=18: datetime.datetime.combine(month_first.replace(day=day), datetime.time(h, 12)).isoformat()  # noqa: E731
    smart = FakeSmart()
    smart.store = FakeStore(str(pics))
    smart.visitors = FakeVisitors([
        {"number": 4, "label": "", "regular": False, "first": when(2), "face_pic": "v_1.jpg", "faces": [1],
         "visits": [{"time": when(2), "camera_name": "Front"}, {"time": when(9), "camera_name": "Front"},
                    {"time": when(20), "camera_name": "Front"}]},
        {"number": 5, "label": "Window cleaner", "regular": True, "first": when(5), "pic": "v_2.jpg",
         "visits": [{"time": when(5, 10), "camera_name": "Front"}]},
        {"number": 6, "label": "", "first": "2020-01-01T00:00:00", "visits": [{"time": "2020-01-01T00:00:00"}]},
    ])
    smart.log = FakeLog()
    smart.log.db.executemany("INSERT INTO sightings (id, kind, time, camera, grp, known, plate, plate_sure) "
                             "VALUES (?, ?, ?, 'front', ?, ?, ?, ?)", [
                                 ("a", "person", when(3), "p:alex", 1, None, None),
                                 ("b", "person", when(4), "p:alex", 1, None, None),
                                 ("c", "vehicle", when(6, 11), "plate:AB12CDE", 0, "AB12CDE", 0.9),
                                 ("d", "person", "2020-01-01T00:00:00", "u:1", 0, None, None)])
    smart.log.db.execute("INSERT INTO groups VALUES ('p:alex', 'person', 'Alex', 1)")
    hub.smart = smart
    hub.climate = FakeClimate([(t0 + i * 1800, "garden", 6 + 5 * np.sin(i / 8) - (i % 48 == 10) * 9, 80, None)
                               for i in range(0, (last - month_first).days * 48 + 48)])
    st.heat_for("front").add(np.pad(np.ones((40, 60), np.uint8), ((100, 220), (300, 280))))
    return last


def test_report_pdf(tmp_path):
    config, _ = make_config(tmp_path)
    hub = FakeHub(config, tmp_path)
    first = datetime.date(2026, 11, 1)
    last = fill(hub, tmp_path, first)
    mr = hub.stats.monthly
    data, f = mr.build("2026-11", today=datetime.date(2026, 12, 1))
    assert data.startswith(b"%PDF-1.4") and data.rstrip().endswith(b"%%EOF")
    assert not f["partial"] and f["days"] == 30
    assert f["totals"]["people"] > 30 and f["totals"]["parcel"] == 5
    assert [v["name"] for v in f["visitors"]] == ["Visitor 4", "Window cleaner"], "most visits first, only this month"
    assert f["visitors"][0]["visits"] == 3 and f["visitors"][0]["pic_data"]
    assert [p["name"] for p in f["log"]["people"]] == ["Alex"] and f["log"]["vehicles"][0]["plate"]
    assert not any(a["type"] == "who_is_this" for a in f["alerts"])
    assert any(a["type"] == "problem:camera_offline" for a in f["alerts"])
    drive = next(c for c in f["cameras"] if c["id"] == "drive")
    assert drive["outages"] == 1 and drive["uptime"] < 100 and drive["longest"] > 0
    assert f["climate"][0]["frosty_days"] > 0 and f["climate"][0]["low"] < 0
    assert f["hotspots"] and f["hotspots"][0]["picture"]
    title, text = monthly.headline(f)
    assert title.startswith("November: ") and "visitors" in title and "PDF" in text
    try:
        import pypdf
    except ImportError:
        return
    import io
    r = pypdf.PdfReader(io.BytesIO(data))
    words = " ".join(p.extract_text() for p in r.pages)
    assert len(r.pages) >= 2
    for want in ("Monthly security report", "November 2026", "Unknown visitors", "Visitor 4", "Alex",
                 "Driveway", "Garden", "°C", f"Page 1 of {len(r.pages)}"):
        assert want in words, want


def test_made_on_the_first_once(tmp_path):
    config, _ = make_config(tmp_path)
    hub = FakeHub(config, tmp_path)
    mr = hub.stats.monthly
    q = hub.events.subscribe()
    assert mr.tick(datetime.datetime(2026, 12, 1, 7, 59)) is None, "before 08:00"
    r = mr.tick(datetime.datetime(2026, 12, 1, 8, 0))
    assert r["month"] == "2026-11" and not r["partial"]
    e = q.get_nowait()
    assert e["type"] == "monthly_report" and e["url"] == "/api/stats/monthly/2026-11.pdf" and not e["test"]
    assert os.path.isfile(mr.path("2026-11"))
    assert mr.tick(datetime.datetime(2026, 12, 1, 9)) is None, "only once"
    assert mr.made()[0]["month"] == "2026-11" and mr.made()[0]["ready"]
    # The PC was off on the 1st: made later that week, but not after.
    assert mr.tick(datetime.datetime(2027, 1, 3, 12))["month"] == "2026-12"
    assert mr.tick(datetime.datetime(2027, 2, 9, 12)) is None
    config.data["stats"]["monthly_report"] = False
    assert mr.tick(datetime.datetime(2027, 3, 1, 12)) is None


def test_text_and_layout_helpers():
    assert pdfdoc.width("Hello", 10) > pdfdoc.width("Hi", 10)
    lines = pdfdoc.wrap("one two three four five six seven", pdfdoc.width("one two three", 10) + 1, 10)
    assert lines[0] == "one two three" and len(lines) == 3
    assert pdfdoc.fit("A very long camera name indeed", 50, 9).endswith("...")
    assert monthly.month_before("2026-01") == "2025-12"
    assert monthly.month_range("2024-02")[1] == datetime.date(2024, 2, 29)
    assert monthly.change(110, 100, "October") == "10% more than October"
    assert monthly.change(102, 100, "October") == "about the same as October"


def test_api(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    config, _ = make_config(tmp_path)
    hub = FakeHub(config, tmp_path)

    class Det:
        available = False

    hub.detector = Det()
    client = TestClient(create_app(hub))
    assert client.get("/api/stats/monthly/2026-11.pdf").status_code == 401
    assert client.post("/api/login", json={"password": "pw123456"}).status_code == 200
    today = datetime.date.today()
    this = today.strftime("%Y-%m")
    r = client.get("/api/stats/monthly").json()
    assert r["months"][0]["month"] == this and r["months"][0]["partial"] and len(r["months"]) == 13
    pdf = client.get(f"/api/stats/monthly/{this}.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert "attachment" in pdf.headers["content-disposition"] and pdf.content.startswith(b"%PDF")
    assert not os.path.isfile(hub.stats.monthly.path(this)), "a month so far isn't kept"
    assert client.get("/api/stats/monthly/2026-13.pdf").status_code == 400
    assert client.get("/api/stats/monthly/2999-01.pdf").status_code == 400
    q = hub.events.subscribe()
    r = client.post(f"/api/stats/monthly/{this}/send").json()
    assert r["partial"] and q.get_nowait()["test"] is True
    assert hub.stats.monthly.made() == [], "a test send doesn't stop the one on the 1st"
    r = client.put("/api/stats/settings", json={"monthly_report": False, "monthly_time": "07:30"}).json()
    assert r["monthly_report"] is False and r["monthly_time"] == "07:30"
