"""Sharper night pictures and the new PC health alerts.  Run:  python -m pytest tests"""
import datetime
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import nightmode, pcstats  # noqa: E402
from camhub.health import HealthMonitor, restart_notice  # noqa: E402
from camhub.ptz import parse_exposure  # noqa: E402
from test_alerts import Clock, FakeCam, FakeHub, health_events, make_config  # noqa: E402


# ---------------------------------------------------------------- PC health

def test_restart_notices():
    now = 1_800_000_000.0
    # First ever run: nothing to say.
    assert restart_notice(None, now - 600, now, "1.0.2", False) is None
    # Recorder crashed and the scheduled task started it again; the PC stayed on.
    t, m = restart_notice({"t": now - 300, "clean": False, "version": "1.0.2"}, now - 86400, now, "1.0.2", False)
    assert t == "The recorder restarted" and "5 minutes" in m
    # A restart we asked for, or an update to a new version, says nothing.
    assert restart_notice({"t": now - 60, "clean": False, "version": "1.0.2"}, now - 86400, now, "1.0.2", True) is None
    assert restart_notice({"t": now - 60, "clean": False, "version": "1.0.1"}, now - 86400, now, "1.0.2", False) is None
    assert restart_notice({"t": now - 60, "clean": True, "version": "1.0.2"}, now - 86400, now, "1.0.2", False) is None
    # Power cut: the PC came back on after the last heartbeat.
    t, m = restart_notice({"t": now - 3 * 3600, "clean": False, "version": "1.0.2"}, now - 120, now, "1.0.2", False)
    assert t == "The PC restarted" and "power cut" in m and "2 hours" in m


def test_restart_alert_from_heartbeat(tmp_path):
    config, _ = make_config(tmp_path)
    hub = FakeHub(config)
    h = HealthMonitor(hub, clock=Clock(0))
    q = hub.events.subscribe()
    now = time.time()
    assert h.check_restart(now=now, boot=now - 86400) is None   # first run writes the heartbeat
    beat = json.loads((tmp_path / "health" / "heartbeat.json").read_text())
    assert beat["clean"] is False and beat["t"] > 0
    health_events(q)

    # Next start, 10 minutes later, without a clean stop: the recorder crashed.
    h2 = HealthMonitor(hub, clock=Clock(0))
    assert h2.check_restart(now=now + 600, boot=now - 86400)
    ev = health_events(q)
    assert ev and ev[0]["kind"] == "restarted" and ev[0]["state"] == "problem"
    assert h2.status()[0]["key"] == "restart"
    # The notice drops off the list after a while, quietly.
    h2._expire(now + 600 + 13 * 3600)
    assert h2.status() == []

    # The Restart shortcut leaves a note first: no alert.
    (tmp_path / "health" / "planned-restart").write_text("planned")
    h3 = HealthMonitor(hub, clock=Clock(0))
    assert h3.check_restart(now=time.time() + 5, boot=now - 86400) is None
    assert not (tmp_path / "health" / "planned-restart").exists()

    # A clean stop is never reported.
    h3.stop()
    assert json.loads((tmp_path / "health" / "heartbeat.json").read_text())["clean"] is True


class StallCam(FakeCam):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.age = 1.0
        self.kicks = 0

    def video_age(self):
        return self.age

    def kick_stream(self):
        self.kicks += 1
        return True


def test_recording_stopped_alert(tmp_path):
    config, _ = make_config(tmp_path)
    hub = FakeHub(config)
    cam = hub.cameras["front"] = StallCam(config.cameras[0])
    clock = Clock(0)
    h = HealthMonitor(hub, clock=clock)
    q = hub.events.subscribe()
    h.check_cameras()
    assert not health_events(q)
    cam.age = 200
    h.check_cameras()
    ev = health_events(q)
    assert ev[0]["kind"] == "recording_stopped" and "Front" in ev[0]["title"]
    assert cam.kicks == 1
    clock.t += 60
    h.check_cameras()
    assert cam.kicks == 1, "reconnects at most every 5 minutes"
    assert not health_events(q)
    cam.age = 0.5
    h.check_cameras()
    ev = health_events(q)
    assert ev[0]["state"] == "ok" and "recording again" in ev[0]["title"]
    # Turned off: still reconnects, but no alert.
    h.update({"stall_alerts": False})
    cam.age = 500
    clock.t += 600
    h.check_cameras()
    assert cam.kicks == 2 and not health_events(q)


def test_pc_busy_hot_and_memory(tmp_path, monkeypatch):
    config, _ = make_config(tmp_path)
    hub = FakeHub(config)
    clock = Clock(0)
    h = HealthMonitor(hub, clock=clock)
    q = hub.events.subscribe()
    load = {"cpu": 50.0, "temp": 60.0, "mem": 50.0}

    class Meter:
        def read(self):
            return load["cpu"]

    h._cpu = Meter()
    monkeypatch.setattr(pcstats, "temperature", lambda: load["temp"])
    monkeypatch.setattr(pcstats, "memory", lambda: {"total_gb": 8, "free_gb": 1, "used_percent": load["mem"]})

    def run(minutes):
        for _ in range(int(minutes * 2)):
            clock.t += 30
            h.check_pc()

    run(15)
    assert not health_events(q)
    load["cpu"] = 99
    run(5)
    assert not health_events(q), "a short burst doesn't count"
    run(8)
    ev = health_events(q)
    assert [e["kind"] for e in ev] == ["pc_busy"] and "overloaded" in ev[0]["title"]
    load["cpu"] = 20
    run(11)
    assert health_events(q)[0]["state"] == "ok"

    load["temp"] = 92
    run(11)
    ev = health_events(q)
    assert ev and ev[0]["kind"] == "pc_hot" and "92" in ev[0]["message"]
    load["temp"] = 50
    run(6)
    assert health_events(q)[0]["state"] == "ok"

    load["mem"] = 97
    run(11)
    assert health_events(q)[0]["kind"] == "pc_memory"
    # Turning the PC alerts off clears what's showing.
    h.update({"pc_alerts": False, "cpu_busy_percent": "80"})
    assert h.settings["cpu_busy_percent"] == 80
    assert not [p for p in h.status() if p["key"].startswith("pc:")]
    st = h.pc_status()
    assert "cpu_percent" in st and "up_since" in st


def test_pcstats_readers():
    m = pcstats.CpuMeter(times=iter([(100, 1000), (150, 1100)]).__next__)
    assert m.read() == 50.0
    assert abs(pcstats.parse_kelvin_tenths("[3232, 3132]") - 50.0) < 0.2
    assert pcstats.parse_kelvin_tenths("2732") is None      # 0 °C: a dummy sensor
    assert pcstats.parse_kelvin_tenths("") is None
    # On this machine (Linux in CI) these work or say None, but never fail.
    pcstats.memory(), pcstats.temperature(), pcstats.boot_time()


# ---------------------------------------------------------------- night pictures

DAY = {"Mode": "AUTO", "Priority": "LowNoise", "MinExposureTime": 10.0, "MaxExposureTime": 40000.0,
       "MinGain": 0.0, "MaxGain": 100.0, "ExposureTime": 4000.0, "Gain": 100.0}
LIMITS = {"MaxExposureTime": (10.0, 320000.0), "MaxGain": (0.0, 100.0), "Priority": ["LowNoise", "FrameRate"]}


def test_parse_exposure_from_whc905_reply():
    xml = ("<tt:Mode>AUTO</tt:Mode><tt:Priority>LowNoise</tt:Priority><tt:Window bottom=\"1.0\"></tt:Window>"
           "<tt:MinExposureTime>10.0</tt:MinExposureTime><tt:MaxExposureTime>40000.0</tt:MaxExposureTime>"
           "<tt:MinGain>0.0</tt:MinGain><tt:MaxGain>100.0</tt:MaxGain><tt:ExposureTime>4000.0</tt:ExposureTime>")
    e = parse_exposure(xml)
    assert e["Mode"] == "AUTO" and e["Priority"] == "LowNoise"
    assert e["MaxExposureTime"] == 40000.0 and e["MinExposureTime"] == 10.0 and e["ExposureTime"] == 4000.0


def test_night_and_day_exposure():
    n = nightmode.night_exposure(DAY, 10000, LIMITS)
    assert n == {"Mode": "AUTO", "MaxExposureTime": 10000.0, "Priority": "FrameRate", "MinExposureTime": 10.0,
                 "MaxGain": 100.0, "MinGain": 0.0}
    assert nightmode.looks_like_ours(n, {"shutter": 10000})
    assert not nightmode.looks_like_ours(DAY, {"shutter": 10000})
    d = nightmode.day_exposure(DAY)
    assert "ExposureTime" not in d and d["MaxExposureTime"] == 40000.0 and d["Priority"] == "LowNoise"


def test_black_and_white_and_times():
    colour = np.zeros((90, 160, 3), np.uint8)
    colour[:, :, 2] = 200
    grey = np.full((90, 160, 3), 77, np.uint8)
    assert nightmode.is_black_and_white(grey) is True
    assert nightmode.is_black_and_white(colour) is False
    assert nightmode.is_black_and_white(None) is None
    t = datetime.datetime(2026, 11, 30, 23, 30)
    assert nightmode.in_window(t, "20:00", "07:00")
    assert not nightmode.in_window(t.replace(hour=12), "20:00", "07:00")
    assert nightmode.in_window(t.replace(hour=12), "09:00", "17:00")


class FakeImaging:
    def __init__(self):
        self.exp = dict(DAY)
        self.sent = []
        self.imaging = True

    def get_exposure(self):
        return dict(self.exp)

    def exposure_limits(self):
        return LIMITS

    def set_exposure(self, exp):
        self.sent.append(dict(exp))
        self.exp.update(exp)


class NightCam(FakeCam):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.ptz = FakeImaging()
        self._raw = np.zeros((90, 160, 3), np.uint8)
        self._raw[:, :, 1] = 150   # colour: daytime


def test_night_mode_switches_and_puts_back(tmp_path):
    config, path = make_config(tmp_path)
    hub = FakeHub(config)
    cam = hub.cameras["front"] = NightCam(config.cameras[0])
    clock = Clock(0)
    night = nightmode.NightPictures(hub, clock=clock)
    q = hub.events.subscribe()

    night.check("front")
    assert cam.ptz.sent == [], "off by default"
    night.update("front", {"enabled": True, "shutter": 10000})
    night.check("front")
    assert cam.ptz.sent == [], "daytime"

    cam._raw = np.full((90, 160, 3), 60, np.uint8)  # night vision on
    night.check("front")
    clock.t += 60
    night.check("front")
    assert cam.ptz.sent == [], "waits a few minutes before switching"
    clock.t += 200
    night.check("front")
    assert cam.ptz.sent[-1]["MaxExposureTime"] == 10000.0 and cam.ptz.sent[-1]["Priority"] == "FrameRate"
    saved = json.loads(path.read_text())["cameras"][0]["night"]
    assert saved["applied"] is True and saved["day"]["MaxExposureTime"] == 40000.0
    assert any(e["type"] == "night_pictures" and e["on"] for e in list(q.queue))

    # A new speed while it's on goes straight to the camera, and the day settings are kept.
    night.update("front", {"shutter": 5000})
    assert cam.ptz.exp["MaxExposureTime"] == 5000.0
    assert config.cameras[0]["night"]["day"]["MaxExposureTime"] == 40000.0

    # Morning: colour comes back, and after a few minutes the camera's own settings return.
    cam._raw = np.zeros((90, 160, 3), np.uint8)
    cam._raw[:, :, 0] = 180
    night.check("front")
    clock.t += 200
    night.check("front")
    assert cam.ptz.exp["MaxExposureTime"] == 40000.0 and cam.ptz.exp["Priority"] == "LowNoise"
    assert config.cameras[0]["night"]["applied"] is False

    # Try it now, then put back by hand.
    st = night.try_now("front")
    assert st["applied"] and st["trying"] > 0 and cam.ptz.exp["MaxExposureTime"] == 5000.0
    st = night.revert("front")
    assert not st["applied"] and cam.ptz.exp["MaxExposureTime"] == 40000.0

    # Turning it off while on puts the camera back at once.
    night.try_now("front")
    night.update("front", {"enabled": False})
    assert cam.ptz.exp["MaxExposureTime"] == 40000.0


def test_night_mode_set_times_and_api(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.health import HealthMonitor as HM
    from camhub.presence import Presence
    from camhub.server import create_app

    config, _ = make_config(tmp_path)
    hub = FakeHub(config)
    cam = hub.cameras["front"] = NightCam(config.cameras[0])
    when = {"t": datetime.datetime(2026, 11, 30, 21, 0)}
    hub.night = nightmode.NightPictures(hub, clock=Clock(0), now=lambda: when["t"])
    hub.night.update("front", {"enabled": True, "when": "times", "from": "20:00", "to": "7:00"})
    hub.night.check("front")
    assert cam.ptz.exp["MaxExposureTime"] == 10000.0
    when["t"] = when["t"].replace(hour=8)
    hub.night.check("front")
    assert cam.ptz.exp["MaxExposureTime"] == 40000.0

    hub.presence = Presence(config, hub.events)
    hub.health = HM(hub)

    class Det:
        available = False

    hub.detector = Det()
    client = TestClient(create_app(hub))
    assert client.post("/api/login", json={"password": "pw123456"}).status_code == 200
    r = client.get("/api/cameras/front/night")
    assert r.status_code == 200 and r.json()["supported"] and r.json()["to"] == "07:00"
    assert r.json()["camera_now"]["MaxExposureTime"] == 40000.0
    assert client.put("/api/cameras/front/night", json={"shutter": 1234}).status_code == 400
    assert client.put("/api/cameras/front/night", json={"shutter": 20000}).json()["shutter"] == 20000
    assert client.post("/api/cameras/front/night/try").json()["applied"] is True
    assert cam.ptz.exp["MaxExposureTime"] == 20000.0
    assert client.post("/api/cameras/front/night/revert").json()["applied"] is False
    assert client.get("/api/cameras/nope/night").status_code == 404
    h = client.get("/api/health").json()
    assert "pc" in h and h["settings"]["restart_alerts"] is True


def test_night_contrast_and_clearer_picture(tmp_path):
    day = dict(DAY, Contrast=50.0)
    n = nightmode.night_exposure(day, 10000, LIMITS, contrast=75)
    assert n["Contrast"] == 75.0
    assert "Contrast" not in nightmode.night_exposure(day, 10000, LIMITS, contrast=0)
    assert nightmode.day_exposure(day)["Contrast"] == 50.0

    # A flat grey night picture gets its detail stretched; a colour one is left alone.
    grey = np.full((120, 160, 3), 120, np.uint8)
    grey[40:80, 40:80] = 128
    out = nightmode.clearer(grey)
    assert out.shape == grey.shape and int(out.max()) - int(out.min()) > 8
    colour = np.zeros((90, 160, 3), np.uint8)
    colour[:, :, 2] = 200
    assert nightmode.clearer(colour) is colour

    config, path = make_config(tmp_path)
    hub = FakeHub(config)
    cam = hub.cameras["front"] = NightCam(config.cameras[0])
    cam.ptz.exp["Contrast"] = 50.0
    cam.enhance = None
    night = nightmode.NightPictures(hub, clock=Clock(0))
    assert cam.enhance is not None
    assert cam.enhance(grey) is not grey
    night.update("front", {"clearer": False})
    assert cam.enhance(grey) is grey

    night.update("front", {"enabled": True, "contrast": 85})
    night.try_now("front")
    assert cam.ptz.exp["Contrast"] == 85.0
    night.revert("front")
    assert cam.ptz.exp["Contrast"] == 50.0
    try:
        night.update("front", {"contrast": 70})
        assert False, "only offered levels"
    except ValueError:
        pass


WHC905_REPLY = (
    '<env:Envelope xmlns:env="x"><env:Body><timg:GetImagingSettingsResponse><timg:ImagingSettings>'
    '<tt:Brightness>10.0</tt:Brightness><tt:ColorSaturation>0.0</tt:ColorSaturation><tt:Contrast>0.0</tt:Contrast>'
    '<tt:Exposure><tt:Mode>AUTO</tt:Mode><tt:Priority>LowNoise</tt:Priority><tt:Window bottom="1.0" top="0.0">'
    '</tt:Window><tt:MinExposureTime>10.0</tt:MinExposureTime><tt:MaxExposureTime>40000.0</tt:MaxExposureTime>'
    '<tt:MinGain>0.0</tt:MinGain><tt:MaxGain>100.0</tt:MaxGain></tt:Exposure><tt:IrCutFilter>AUTO</tt:IrCutFilter>'
    '<tt:Sharpness>0.0</tt:Sharpness><tt:WideDynamicRange><tt:Mode>OFF</tt:Mode><tt:Level>50.0</tt:Level>'
    '</tt:WideDynamicRange></timg:ImagingSettings></timg:GetImagingSettingsResponse></env:Body></env:Envelope>')


def test_set_exposure_sends_every_setting_back():
    """The WHC905 sets anything left out of a change to 0, so the whole settings go back each time."""
    from camhub.ptz import OnvifPtz
    p = OnvifPtz("cam", 8888, "admin", "x")
    p.imaging_url, p.video_source = "http://cam/onvif/image_service", "V_SRC_000"
    sent = []

    def call(url, body, auth=True, timeout=5):
        if "GetImagingSettings" in body:
            return WHC905_REPLY
        sent.append(body)
        return "<ok/>"

    p._call = call
    cur = p.get_exposure()
    assert cur["Contrast"] == 0.0 and cur["Brightness"] == 10.0 and cur["MaxExposureTime"] == 40000.0
    assert nightmode.picture_flattened(cur)
    p.set_exposure({"MaxExposureTime": 10000, "Priority": "FrameRate", "Contrast": 50})
    body = sent[0]
    for part in ("<tt:Brightness>10.0</tt:Brightness>", "<tt:Contrast>50</tt:Contrast>",
                 "<tt:Priority>FrameRate</tt:Priority>", "<tt:MaxExposureTime>10000</tt:MaxExposureTime>",
                 "<tt:IrCutFilter>AUTO</tt:IrCutFilter>", "<tt:Sharpness>0.0</tt:Sharpness>",
                 '<tt:Window bottom="1.0" top="0.0">', "<tt:Level>50.0</tt:Level>"):
        assert part in body, part
    assert body.index("<tt:Brightness>") < body.index("<tt:Exposure>") < body.index("<tt:Sharpness>")


def test_flat_grey_picture_is_put_back(tmp_path):
    config, _ = make_config(tmp_path)
    hub = FakeHub(config)
    cam = hub.cameras["front"] = NightCam(config.cameras[0])
    cam.ptz.exp.update(Brightness=10.0, ColorSaturation=0.0, Contrast=0.0, Sharpness=0.0)
    night = nightmode.NightPictures(hub, clock=Clock(0))
    assert night.status("front")["picture_flat"] is True
    night.check("front")
    assert cam.ptz.exp["Contrast"] == 50.0 and cam.ptz.exp["Sharpness"] == 50.0
    assert cam.ptz.exp["Brightness"] == 50.0 and cam.ptz.exp["ColorSaturation"] == 50.0
    # Only once, and never over settings someone chose on purpose.
    cam.ptz.exp["Contrast"] = 40.0
    night.check("front")
    assert cam.ptz.exp["Contrast"] == 40.0
    # The button resets whatever is there.
    assert night.reset("front")["picture_flat"] is False and cam.ptz.exp["Contrast"] == 50.0


def test_night_mode_dusk_to_dawn_from_postcode(tmp_path):
    config, _ = make_config(tmp_path)
    hub = FakeHub(config)
    cam = hub.cameras["front"] = NightCam(config.cameras[0])
    when = {"t": datetime.datetime(2026, 12, 1, 23, 0)}

    class Area:
        def __init__(self):
            self.dark = True

        def is_dark(self, now):
            return self.dark

        def sun(self):
            return {"dusk": "16:34", "dawn": "07:05"}

    hub.area = Area()
    hub.night = nightmode.NightPictures(hub, clock=Clock(0), now=lambda: when["t"])
    st = hub.night.update("front", {"enabled": True, "when": "sun"})
    assert st["when"] == "sun" and st["sun"]["dusk"] == "16:34"
    hub.night.check("front")
    assert cam.ptz.exp["MaxExposureTime"] == 10000.0
    hub.area.dark = False
    hub.night.check("front")
    assert cam.ptz.exp["MaxExposureTime"] == 40000.0
