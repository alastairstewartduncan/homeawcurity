"""Tapo cameras' spotlight, siren, privacy mode and the rest (tapo.py), against a stand-in camera
spoken to with the real pytapo library.  Run:  python -m pytest tests/test_tapo.py"""
import functools
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import tapo  # noqa: E402
from camhub.health import HealthMonitor  # noqa: E402
from camhub.homelinks import HomeLinks  # noqa: E402
from camhub.spotlight import Spotlight  # noqa: E402
from camhub.talk import Talker  # noqa: E402
from fake_tapo import FakeTapo  # noqa: E402
from test_alerts import Clock, FakeHub, health_events, make_config  # noqa: E402


@pytest.fixture
def cam():
    f = FakeTapo()
    yield f
    f.close()


def cfg_for(password="campass"):
    return {"id": "drive", "name": "Drive", "main_url": "rtsp://cam:x@127.0.0.1:554/stream1",
            "onvif": {"host": "127.0.0.1", "port": 2020, "username": "cam", "password": password}}


def control(fake, cfg=None, **kw):
    kw.setdefault("sleep", lambda s: None)
    return tapo.TapoControl("drive", cfg or cfg_for(), connect=functools.partial(tapo.sign_in, port=fake.port), **kw)


class FakeTalk:
    def __init__(self, api):
        self.sound, self.closed, self.last_put, self.play_end = b"", False, 0, 0

    def put(self, b):
        self.sound += b

    def close(self):
        self.closed = True


def test_which_cameras_are_tapos():
    assert tapo.is_tapo(cfg_for())
    assert tapo.is_tapo({"main_url": "rtsp://u:p%40@192.168.0.9/stream1"})
    assert tapo.is_tapo({"main_url": "rtsp://x/h264", "onvif": {"port": 2020}})
    assert not tapo.is_tapo({"main_url": "rtsp://u:p@192.168.0.18/ch0_0.264", "onvif": {"port": 8888}})
    assert not tapo.is_tapo({})


def test_connects_and_finds_features(cam):
    c = control(cam)
    assert c.brief() == {"ready": False}
    c.connect()
    st = c.status()
    assert st["ready"] and st["info"] == {"model": "C320WS", "hardware": "2.0", "firmware": "1.3.1"}
    v = st["values"]
    assert v["light"] == {"on": False, "left": 0, "brightness": 5, "minutes": 5}
    assert v["privacy"] is False and v["led"] is True and v["volume"] == 80
    assert v["night"] == {"kind": "style", "mode": "inf_night_vision"}
    assert v["alarm"] == {"on": False, "sound": True, "light": True, "volume": "high"}
    assert v["card"] == {"status": "normal", "total": "119.1GB", "free": "20.3GB"}
    assert not st["can_talk"]      # that needs the TP-Link password


def test_spotlight(cam):
    c = control(cam)
    with pytest.raises(tapo.TapoError):
        c.light(True)              # not connected yet
    c.connect()
    jumps = []
    c.on_change = lambda: jumps.append(1)
    c.light(True)
    assert cam.light_until > time.time() and c.brief()["light"] and 290 <= c.light_left() <= 300
    was = cam.light_until
    c.light(True)                  # already on: the camera's only switch is "the other way", so leave it
    assert cam.light_until == was and len(jumps) == 1
    c.set_light(brightness=2)
    c.set_light(minutes=15)
    assert cam.switch["wtl_intensity_level"] == "2" and cam.switch["wtl_force_time"] == "900"
    assert c.values["light"]["minutes"] == 15
    with pytest.raises(tapo.TapoError):
        c.set_light(brightness=9)
    c.light(False)
    assert not cam.light_until and c.light_left() is None
    cam.stuck_light = True
    with pytest.raises(tapo.TapoError, match="didn't switch"):
        c.light(True)


def test_light_for_automations(cam):
    c = control(cam)
    c.connect()
    c.light_for(0.3)
    assert cam.light_until
    time.sleep(0.8)
    assert not cam.light_until     # off again by itself
    c.light(True)                  # switched on by hand: an automation doesn't switch that off
    assert "already on" in c.light_for(0.2)
    time.sleep(0.5)
    assert cam.light_until

    # Kept on past the camera's own timer, but not if someone switches it off.
    c.light(False)
    c.light_hold(30)
    cam.light_until = time.time() + 15.5
    c.refresh(), c._keep_light()
    cam.light_until = 0
    c.refresh(), c._keep_light()
    assert cam.light_until         # its timer ran out: on again
    c.refresh(), c._keep_light()
    cam.light_until = 0            # plenty of time left, so that was a person
    c.refresh(), c._keep_light()
    assert not cam.light_until and not c._hold_until


@pytest.mark.parametrize("way", ["alarm", "switch"])
def test_siren_stops_by_itself(cam, way, monkeypatch):
    cam.siren_way = way
    c = control(cam)
    c.connect()
    c.siren(True)
    assert cam.siren and c.brief()["siren"] and c._siren_how == way
    c.siren(False)
    assert not cam.siren and not c.brief()["siren"]
    later = c._later
    monkeypatch.setattr(c, "_later", lambda name, s, fn: later(name, 0.3, fn))
    c.siren(True)
    assert cam.siren
    time.sleep(0.8)
    assert not cam.siren
    c.siren(True)
    c.stop()                       # the app closing doesn't leave it sounding
    assert not cam.siren


def test_siren_through_the_speaker(cam):
    cam.siren_way = None
    c = control(cam, talk=FakeTalk)
    c.connect()
    with pytest.raises(tapo.TapoError, match="TP-Link account password"):
        c.siren(True)
    assert not c._timers and not c.brief()["siren"]
    c.settings["password"] = "cloudpass"
    c.siren(True, seconds=5)
    t = c._siren_talk
    assert len(t.sound) == 5 * 16000
    c.siren(False)
    assert t.closed and not c.brief()["siren"]


def test_privacy_mode(cam, tmp_path):
    c = control(cam)
    c.connect()
    c.set_privacy(True)
    assert cam.privacy == "on" and c.privacy
    assert "light" in c.values     # it doesn't answer about the light meanwhile, which isn't "has none"
    with pytest.raises(tapo.TapoError, match="privacy mode is on"):
        c.light(True)

    # No picture is what was asked for, so no "camera offline" alert; it comes back with privacy off.
    config, _ = make_config(tmp_path)
    hub = FakeHub(config)
    clock = Clock()
    h = HealthMonitor(hub, clock=clock)
    q = hub.events.subscribe()
    hub.cameras["front"].tapo = c
    hub.cameras["front"].online = False
    h.check_cameras(), clock.__setattr__("t", clock.t + 3600), h.check_cameras()
    assert not health_events(q)
    c.set_privacy(False)
    h.check_cameras(), clock.__setattr__("t", clock.t + 3600), h.check_cameras()
    assert [e["kind"] for e in health_events(q)] == ["camera_offline"]

    # Switched on with the camera in privacy mode at start: the rest is found once it's off.
    cam.privacy = "on"
    c2 = control(cam)
    c2.connect()
    assert c2.privacy and "light" not in c2.values
    cam.privacy = "off"
    c2.refresh()
    assert not c2.privacy and "light" in c2.values


def test_other_settings(cam):
    c = control(cam)
    c.connect()
    c.set_night("md_night_vision")
    assert cam.switch["night_vision_mode"] == "md_night_vision" == c.values["night"]["mode"]
    with pytest.raises(tapo.TapoError):
        c.set_night("auto")
    c.set_led(False), c.set_volume(35)
    assert cam.led == "off" and cam.volume == "35" and c.values["volume"] == 35
    c.set_alarm({"on": True, "light": False, "volume": "low"})
    assert cam.alarm["enabled"] == "on" and cam.alarm["alarm_mode"] == ["sound"] and cam.alarm["alarm_volume"] == "low"
    with pytest.raises(tapo.TapoError):
        c.set_alarm({"sound": False})


def test_refused_login_is_not_repeated(cam):
    saved = []
    cfg = cfg_for("wrong")
    c = control(cam, cfg, save=lambda: saved.append(1))
    with pytest.raises(tapo.TapoError, match="needs your TP-Link account password"):
        c.connect()
    assert cfg["tapo"]["blocked"] and saved and c.error["kind"] == "login"
    # The background check leaves it alone, now and after a restart.
    tries = cam.login_tries
    c2 = control(cam, cfg)
    c2._wake.set(), c2.start()
    time.sleep(0.5)
    c2.stop()
    assert cam.login_tries == tries
    # With the TP-Link password it signs in as admin.
    cam.logins["admin"] = "cloudpass"
    c.update({"password": "cloudpass"})
    assert c.ready and not cfg["tapo"]["blocked"] and c.can_talk
    assert "cloudpass" not in str(c.status())


def test_locked_and_offline(cam):
    cam.locked = 1700
    c = control(cam)
    with pytest.raises(tapo.TapoError, match="28 minutes"):
        c.connect()
    assert not c.settings["blocked"]
    cam.locked = 0
    c.connect()
    c.api.performRequest = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("gone"))
    with pytest.raises(tapo.TapoError, match="didn't answer"):
        c.light(True)
    assert not c.ready and c.error["kind"] == "offline"


def test_talk_goes_the_tapo_way(cam):
    c = control(cam, talk=FakeTalk)
    t = Talker("drive", lambda: "rtsp://nowhere")
    t.supported, t.tapo = False, c
    assert not t.available
    c.connect()
    c.settings["password"] = "cloudpass"
    assert t.available
    t.put(b"\0" * 3200)
    assert t._session.sound == b"\0" * 3200


def test_talk_sends_sound_in_time(monkeypatch):
    """The sound is turned into G.711 in 40 ms pieces at the speed it plays."""
    import pytapo.media_stream.talk as real

    sent = []

    class Wire:
        def __init__(self, api):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            sent.append("closed")

        async def write(self, audio):
            sent.append((time.monotonic(), len(audio)))

    monkeypatch.setattr(real, "Talk", Wire)
    t = tapo.TapoTalk(None)
    t.put(b"\0" * 6400)            # 0.4 s
    time.sleep(0.8)
    t.close()
    time.sleep(0.2)
    assert sent[-1] == "closed" and [n for _, n in sent[:-1]] == [320] * 10
    assert 0.3 < sent[-2][0] - sent[0][0] < 0.6


def test_smart_home_and_night_light(cam, tmp_path):
    c = control(cam)
    c.connect()
    config, _ = make_config(tmp_path)
    hub = FakeHub(config)
    hub.cameras["front"].tapo = c
    links = HomeLinks(hub)
    links.update({"devices": [{"id": "d1", "kind": "tapo", "name": "Drive light", "camera": "front"}], "rules": []})
    from camhub.homelinks import list_targets
    dev = links.device("d1")
    assert dev["camera"] == "front" and [t["id"] for t in list_targets(dev)] == ["light", "siren"]
    rule = {"id": "r", "name": "R", "actions": [{"device": "d1", "do": "on", "target": "light", "for_minutes": 10},
                                                {"device": "d1", "do": "on", "target": "siren", "for_minutes": 0}]}
    assert all(r["ok"] for r in links.run_rule(rule, {"type": "person"}))
    assert cam.light_until and cam.siren and c._hold_until
    links.stop(), c.siren(False)
    assert links.try_device(dev, "off", "")["ok"] and not cam.light_until
    hub.cameras["front"].tapo = None
    assert "Choose which" in links.try_device(dev, "on", "")["message"]

    hub.cameras["front"].tapo = c
    sp = Spotlight(type("S", (), {"settings": {}, "hub": hub})())
    assert "30 seconds" in sp._camera(hub.cameras["front"], 30) and cam.light_until
    c.light(False)


def test_routes(cam, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from camhub.__main__ import Hub
    from camhub.server import create_app

    config, _ = make_config(tmp_path, {"cameras": [cfg_for()]})
    hub = Hub(config)
    hub.cameras["drive"].tapo._connect = functools.partial(tapo.sign_in, port=cam.port)
    client = TestClient(create_app(hub))
    assert client.get("/api/cameras/drive/tapo").status_code == 401
    client.headers["Authorization"] = "Bearer " + client.post("/api/login", json={"password": "pw123456"}).json()["token"]
    url = "/api/cameras/drive/tapo"
    assert client.get(url).json()["ready"] is False
    r = client.put(url, json={"password": "cloudpass"})
    assert r.status_code == 200 and r.json()["ready"] and r.json()["has_password"] and "cloudpass" not in r.text
    assert config.cameras[0]["tapo"]["password"] == "cloudpass"
    r = client.post(url, json={"do": "light", "on": True})
    assert r.json()["values"]["light"]["on"] and cam.light_until
    s = next(c for c in client.get("/api/status").json()["cameras"] if c["id"] == "drive")
    assert s["tapo"]["light"] and s["talk"]
    assert client.post(url, json={"do": "light"}).status_code == 400
    assert client.post(url, json={"do": "volume", "value": "loud"}).status_code == 400
    assert client.post(url, json={"do": "dance"}).status_code == 400
    assert client.post(url, json={"do": "night", "value": "x"}).status_code == 409
    assert client.get("/api/cameras/nope/tapo").status_code == 404
