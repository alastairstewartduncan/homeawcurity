"""Door and window sensors (doors.py) with pretend sensors, and the Zigbee message decoding
(zigbee.py).  Run:  python -m pytest tests"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

from camhub import zigbee  # noqa: E402
from camhub.doors import Doors, clean_sensor, clean_settings  # noqa: E402
from camhub.homelinks import event_keys  # noqa: E402
from test_alerts import Clock, FakeHub, make_config  # noqa: E402

FRONT = "00:12:4b:00:aa:00:00:01"
BACK = "00:12:4b:00:aa:00:00:02"
POST = "00:12:4b:00:aa:00:00:03"
PATH = "00:17:88:01:aa:00:00:04"


class Presence:
    def __init__(self, alerts="all", where="away"):
        self.alerts, self.where = alerts, where

    def state(self):
        return {"alerts": self.alerts, "where": self.where}


class Health:
    def __init__(self):
        self.problems = {}
        self.calls = []

    def _raise(self, key, kind, cam, title, msg, extra=None):
        self.problems[key] = title
        self.calls.append(("raise", key, title))

    def _clear(self, key, title=None, message=None, quiet=False):
        self.problems.pop(key, None)
        self.calls.append(("clear", key, title))


class Cam:
    def __init__(self, cfg):
        self.cfg, self.id = cfg, cfg["id"]
        self.recordings = []
        self.ptz = None

    def photo_jpeg(self, quality=None):
        return b"\xff\xd8fake\xff\xd9"

    def record_for(self, seconds, trigger):
        self.recordings.append((seconds, trigger))
        return "front-clip-1"


def make(tmp_path, alerts="all", sensors=None, **settings):
    config, _ = make_config(tmp_path, {"doors": {"enabled": True, "port": "demo", **settings,
                                                 "sensors": sensors or {}}})
    hub = FakeHub(config)
    hub.cameras = {"front": Cam({"id": "front", "name": "Front"})}
    hub.presence = Presence(alerts)
    hub.health = Health()
    sent = []
    hub.events.publish = lambda e: sent.append(e)
    clock = Clock(1_800_000_000.0)
    d = Doors(hub, folder=str(tmp_path / "stats"), clock=clock)
    return d, hub, sent, clock


def setup_kit(tmp_path, **kw):
    sensors = {FRONT: {"name": "Front door", "role": "door", "camera": "front"},
               BACK: {"name": "Back door", "role": "door", "camera": "", "record": False},
               POST: {"name": "Letterbox", "role": "letterbox", "camera": "front"},
               PATH: {"name": "Garden path", "role": "path", "camera": "front"}}
    return make(tmp_path, sensors=sensors, **kw)


def alerts(sent):
    return [e for e in sent if e.get("smart")]


def test_settings_are_checked():
    s = clean_settings({"port": "COM4", "left_open_minutes": "5"}, {"sensors": {"bad": {}, FRONT: {"role": "door"}}})
    assert s["port"] == "COM4" and s["left_open_minutes"] == 5 and list(s["sensors"]) == [FRONT]
    with pytest.raises(ValueError):
        clean_settings({"port": "rm -rf"})
    with pytest.raises(ValueError):
        clean_sensor({"role": "teapot"})
    assert clean_sensor({"name": " Kitchen window ", "role": "window"})["name"] == "Kitchen window"


def test_pairing_adds_sensors_with_names(tmp_path):
    d, hub, sent, _ = make(tmp_path)
    d.radio = d._make_radio()
    d.radio.start()
    d.radio.permit(60)
    s = d.summary()
    assert len(s["sensors"]) == 4
    kinds = {x["ieee"]: x["role"] for x in s["sensors"]}
    assert kinds[PATH] == "path" and kinds[FRONT] == "door"
    assert all(x["battery"] for x in s["sensors"])
    assert s["radio"]["state"] == "running" and s["radio"]["pairing_seconds"] > 0
    assert any(e["type"] == "door_state" and e["paired"] for e in sent)
    d.update_sensor(FRONT, {"name": "Front door", "camera": "front"})
    assert d.summary()["sensors"][0]["name"] in ("Front door", "Door 2")


def test_door_opened_while_away_alerts_with_photo_and_recording(tmp_path):
    d, hub, sent, clock = setup_kit(tmp_path)
    d.on_report(FRONT, "contact", False)
    d.run_jobs()
    d.on_report(FRONT, "contact", True)
    d.run_jobs()
    a = alerts(sent)
    assert len(a) == 1 and a[0]["type"] == "door_opened" and a[0]["alert"] is True
    assert a[0]["title"] == "Front door opened"
    assert a[0]["picture"].startswith("/api/doors/pics/") and a[0]["clip"] == "front-clip-1"
    assert hub.cameras["front"].recordings == [(30, "door")]
    assert d.summary()["open"] == ["Front door"]
    log = d.history()
    assert log[0]["what"] == "opened" and log[0]["name"] == "Front door"
    # The same "open" again (sensors repeat themselves) is not a second alert.
    d.on_report(FRONT, "contact", True)
    d.run_jobs()
    assert len(alerts(sent)) == 1
    d.on_report(FRONT, "contact", False)
    d.run_jobs()
    assert d.history()[0]["what"] == "closed" and d.summary()["open"] == []


def test_door_opened_while_home_is_logged_but_quiet(tmp_path):
    d, hub, sent, _ = setup_kit(tmp_path, alerts="none")
    d.on_report(BACK, "contact", True)
    d.run_jobs()
    a = alerts(sent)
    assert len(a) == 1 and a[0]["alert"] is False and a[0]["picture"] is None
    d.update_sensor(BACK, {"alert": "always"})
    d.on_report(BACK, "contact", False)
    d.on_report(BACK, "contact", True)
    d.run_jobs()
    assert alerts(sent)[-1]["alert"] is True


def test_post_arrived_once_per_few_minutes(tmp_path):
    d, hub, sent, clock = setup_kit(tmp_path, alerts="none")
    for _ in range(3):
        d.on_report(POST, "contact", True)
        d.on_report(POST, "contact", False)
        clock.t += 20
    d.run_jobs()
    a = alerts(sent)
    assert [e["type"] for e in a] == ["post_arrived"] and a[0]["alert"] is True   # even when home
    assert a[0]["title"] == "Post's arrived"
    clock.t += 600
    d.on_report(POST, "contact", True)
    d.run_jobs()
    assert len(alerts(sent)) == 2


def test_path_motion_needs_the_camera_to_see_someone(tmp_path):
    d, hub, sent, clock = setup_kit(tmp_path)
    # A cat: the sensor goes off but the camera sees no one.
    d.on_report(PATH, "motion", True)
    d.run_jobs()
    clock.t += 31
    d.check()
    assert alerts(sent) == []
    assert d.history()[0]["detail"] == "camera saw no one"
    # A person: the camera sees them a few seconds later.
    d.on_report(PATH, "motion", False)
    d.on_report(PATH, "motion", True)
    d.run_jobs()
    clock.t += 4
    d.on_event({"type": "clip_started", "camera": "front", "person": True, "clip": "c9"})
    clock.t += 7
    d.check()
    a = alerts(sent)
    assert len(a) == 1 and a[0]["type"] == "path_person" and a[0]["alert"] is True
    assert a[0]["title"] == "Garden path: someone coming" and a[0]["clip"] == "c9"


def test_path_motion_family_is_quiet_and_strangers_say_so(tmp_path):
    d, hub, sent, clock = setup_kit(tmp_path)
    d.on_report(PATH, "motion", True)
    d.run_jobs()
    d.on_event({"type": "known_person", "camera": "front", "name": "Sarah"})
    d.check()
    assert alerts(sent) == [] and d.history()[0]["detail"] == "Sarah"
    clock.t += 60
    d.on_report(PATH, "motion", False)
    d.on_report(PATH, "motion", True)
    d.run_jobs()
    d.on_event({"type": "stranger", "camera": "front"})
    d.check()
    assert alerts(sent)[-1]["title"] == "Garden path: stranger coming"


def test_left_open_and_still_open_when_going_out(tmp_path):
    d, hub, sent, clock = setup_kit(tmp_path, alerts="none", left_open_minutes=10)
    hub.presence.where = "home"
    d.check()
    d.on_report(BACK, "contact", True)
    d.run_jobs()
    clock.t += 9 * 60
    d.check()
    assert [e["type"] for e in alerts(sent)] == ["door_opened"]
    clock.t += 2 * 60
    d.check()
    d.check()
    assert [e["type"] for e in alerts(sent)] == ["door_opened", "door_left_open"]
    hub.presence.where = "away"
    d.check()
    last = alerts(sent)[-1]
    assert last["type"] == "door_open_away" and last["title"] == "Back door still open"


def test_battery_quiet_and_tamper_health(tmp_path):
    d, hub, sent, clock = setup_kit(tmp_path)
    d.on_report(FRONT, "battery", 9)
    d.run_jobs()
    assert hub.health.problems[f"door_battery:{FRONT}"] == "Front door: battery low"
    d.on_report(FRONT, "battery", 100)
    d.run_jobs()
    assert f"door_battery:{FRONT}" not in hub.health.problems
    clock.t += 27 * 3600
    d.check()
    assert hub.health.problems[f"door_quiet:{FRONT}"] == "Front door: no signal"
    d.on_report(FRONT, "contact", False)
    d.run_jobs()
    assert f"door_quiet:{FRONT}" not in hub.health.problems
    d.on_report(BACK, "tamper", True)
    d.run_jobs()
    assert hub.health.problems[f"door_tamper:{BACK}"] == "Back door: sensor opened"


def test_remove_sensor(tmp_path):
    d, hub, sent, _ = setup_kit(tmp_path)
    d.remove_sensor(BACK)
    assert BACK not in d.settings["sensors"]
    assert all(s["ieee"] != BACK for s in d.summary()["sensors"])


def test_rules_can_use_door_events():
    assert event_keys({"type": "door_opened"}) == {"door_opened"}
    assert event_keys({"type": "post_arrived"}) == {"post_arrived"}
    assert event_keys({"type": "door_open_away"}) == {"door_left_open"}


def test_routes(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    d, hub, sent, _ = setup_kit(tmp_path)
    hub.doors = d
    d.restart_radio()
    client = TestClient(create_app(hub))
    assert client.post("/api/login", json={"password": "pw123456"}).status_code == 200
    s = client.get("/api/doors").json()
    assert s["radio"]["state"] == "running" and len(s["sensors"]) == 4
    assert client.put(f"/api/doors/sensors/{FRONT}", json={"role": "window"}).json()["role"] == "window"
    assert client.put(f"/api/doors/sensors/{FRONT}", json={"role": "x"}).status_code == 400
    assert client.put("/api/doors/settings", json={"left_open_minutes": 3}).json()["left_open_minutes"] == 3
    assert client.post("/api/doors/demo", json={"sensor": FRONT, "what": "contact", "value": True}).json()["ok"]
    d.run_jobs()
    log = client.get("/api/doors/log").json()["log"]
    assert log[0]["what"] == "opened"
    pic = log[0]["picture"]
    assert client.get(pic).content.startswith(b"\xff\xd8")
    assert client.get("/api/doors/pics/..%2Fdoors.db").status_code == 404


# ---- zigbee.py: what the sensors' messages mean ----

class FakeCluster:
    def __init__(self, cid):
        self.cluster_id = cid


class FakeDev:
    ieee = "00:12:4B:00:AA:00:00:01"
    name = "fake"
    nwk = 0x1234


class FakeRadio:
    def __init__(self):
        self.got = []
        self._kind = {}
        self.on_report = lambda ieee, what, v: self.got.append((ieee, what, v))

    def _seen(self, dev):
        pass


def listener(cid, motion=False):
    r = FakeRadio()
    return r, zigbee._ClusterListener(r, FakeDev(), FakeCluster(cid), motion)


def test_contact_sensor_messages():
    r, l = listener(zigbee.IAS_ZONE)
    l.cluster_command(1, 0x00, [0x0001, 0, 1, 0])   # alarm 1: open
    l.cluster_command(2, 0x00, [0x0000, 0, 1, 0])   # shut
    l.attribute_updated(0x0002, 0x0005)              # open and tamper
    assert r.got == [(FakeDev.ieee.lower(), "contact", True), (FakeDev.ieee.lower(), "tamper", False),
                     (FakeDev.ieee.lower(), "contact", False), (FakeDev.ieee.lower(), "tamper", False),
                     (FakeDev.ieee.lower(), "contact", True), (FakeDev.ieee.lower(), "tamper", True)]


def test_motion_and_battery_messages():
    r, l = listener(zigbee.OCCUPANCY)
    l.attribute_updated(0x0000, 1)
    r2, b = listener(zigbee.POWER)
    b.attribute_updated(0x0021, 174)       # half percents
    b.attribute_updated(0x0021, 0xFF)      # unknown: ignored
    r3, z = listener(zigbee.IAS_ZONE, motion=True)
    z.cluster_command(1, 0x00, [0x0001, 0])
    assert r.got[0][1:] == ("motion", True)
    assert r2.got == [(FakeDev.ieee.lower(), "battery", 87)]
    assert r3.got[0][1:] == ("motion", True)


def test_real_zigpy_messages_reach_doors():
    """With the real zigpy library: raw Zigbee messages as the sensors send them come out as
    reports (contact open, battery, motion)."""
    pytest.importorskip("zigpy.zcl")
    import asyncio
    import warnings
    from unittest import mock

    import zigpy.device
    import zigpy.types as zt

    got = []

    class Radio(FakeRadio):
        def _spawn(self, coro):
            coro.close()

    async def run():
        dev = zigpy.device.Device(mock.AsyncMock(), zt.EUI64.convert(FakeDev.ieee), 0x1234)
        ep = dev.add_endpoint(1)
        ep.profile_id = 260
        r = Radio()
        r.on_report = lambda ieee, what, v: got.append((what, v))
        frames = {
            zigbee.IAS_ZONE: bytes([0x09, 0x05, 0x00, 0x01, 0x00, 0x00, 0x01, 0x00, 0x00]),  # zone status: open
            zigbee.POWER: bytes([0x18, 0x06, 0x0A, 0x21, 0x00, 0x20, 0xAE]),               # battery 174/2 %
            zigbee.OCCUPANCY: bytes([0x18, 0x07, 0x0A, 0x00, 0x00, 0x18, 0x01]),           # occupied
        }
        for cid, frame in frames.items():
            cl = ep.add_input_cluster(cid)
            zigbee._ClusterListener.attach(r, dev, cl)
            hdr, args = cl.deserialize(frame)
            cl.handle_message(hdr, args)
        await asyncio.sleep(0.05)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        asyncio.run(run())
    assert ("contact", True) in got and ("battery", 87) in got and ("motion", True) in got
    assert got.count(("battery", 87)) == 1
