"""Room temperatures (rooms.py), finding the Zigbee stick by itself, and looking up what a sensor
is as it joins (zigbee.py, doors.py).  Run:  python -m pytest tests"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

from camhub import alexa, zigbee  # noqa: E402
from camhub.doors import Doors  # noqa: E402
from camhub.rooms import clean_settings, feel  # noqa: E402
from test_doors import FRONT, make  # noqa: E402

LOUNGE = "00:12:4b:00:aa:00:00:05"
KITCHEN = "00:12:4b:00:aa:00:00:06"


def climate_info(ieee=LOUNGE, model="SNZB-02B", maker="SONOFF"):
    return {"ieee": ieee, "model": model, "manufacturer": maker, "kind": "climate", "label": zigbee.look_up(model, maker)[0]}


def two_rooms(tmp_path, **kw):
    return make(tmp_path, sensors={LOUNGE: {"name": "Living room", "role": "room"},
                                   KITCHEN: {"name": "Kitchen", "role": "room"}}, **kw)


# ---- looking up a new sensor -----------------------------------------------------------------

def test_joining_sensor_is_not_guessed_until_it_says_what_it_is(tmp_path):
    d, hub, sent, _ = make(tmp_path)
    d.on_device({"ieee": LOUNGE, "joining": True})
    assert d.settings["sensors"] == {} and d.summary()["joining"] == [{"ieee": LOUNGE, "failed": False}]
    d.on_device({"ieee": LOUNGE, "failed": True})
    assert d.summary()["joining"] == [{"ieee": LOUNGE, "failed": True}]
    d.on_device(climate_info())
    s = d.summary()
    assert s["joining"] == [] and s["sensors"][0]["role"] == "room"
    assert s["sensors"][0]["label"] == "Sonoff temperature and humidity sensor"
    assert [e for e in sent if e.get("paired")]
    with pytest.raises(ValueError):
        d.update_sensor(LOUNGE, {"role": "door"})
    assert d.update_sensor(LOUNGE, {"name": "Living room"})["role"] == "room"


def test_a_button_joins_but_is_not_a_door(tmp_path):
    d, hub, *_ = make(tmp_path)
    hub.cameras = {}
    d.on_device({"ieee": FRONT, "model": "SNZB-01P", "manufacturer": "SONOFF", "kind": "other", "label": "Sonoff button"})
    s = d.summary()
    assert d.settings["sensors"] == {} and s["sensors"][0]["role"] is None and s["sensors"][0]["name"] == "Sonoff button"
    d.remove_sensor(FRONT)
    assert d.summary()["sensors"] == []


def test_models():
    assert zigbee.look_up("SNZB-02B", "SONOFF") == ("Sonoff temperature and humidity sensor", "climate")
    assert zigbee.look_up("SNZB-04P", "eWeLink")[1] is None      # older ones mix their names up
    assert zigbee.look_up("lumi.weather", "LUMI") == ("LUMI lumi.weather", None)
    assert zigbee.look_up(None, None) == ("", None)


def test_unlisted_sensors_go_by_what_they_measure(tmp_path):
    r = zigbee.StickRadio(str(tmp_path), on_report=lambda *a: None)

    def dev(*ids, model="x", router=False):
        cl = {i: SimpleNamespace(cluster_id=i) for i in ids}
        return SimpleNamespace(ieee=LOUNGE, model=model, manufacturer="y", node_desc=SimpleNamespace(is_router=router),
                               endpoints={0: None, 1: SimpleNamespace(in_clusters=cl)})
    assert r._kind_of(dev(0x0001, 0x0402, 0x0405)) == "climate"
    assert r._kind_of(dev(0x0406, 0x0402)) == "motion"
    assert r._kind_of(dev(0x0500, 0x0402)) == "contact"
    assert r._kind_of(dev(0x0006, router=True)) == "plug"
    assert r._kind_of(dev(0x0201, 0x0402)) == "other"             # a radiator valve
    assert r._kind_of(dev(0x0001, model="SNZB-02P")) == "climate"


# ---- finding the stick -----------------------------------------------------------------------

def port(device, vid, pid, product=None):
    return SimpleNamespace(device=device, vid=vid, pid=pid, product=product, manufacturer=None, interface_description=None)


def test_scan_ports_puts_the_stick_first():
    ports = [port("COM9", 0x10C4, 0xEA60, "Silicon Labs CP210x"), port("COM4", 0x1A86, 0x55D4, "USB-Enhanced-SERIAL CH9102"),
             port("COM7", 0x10C4, 0xEA60, "Silicon Labs CP210x"), port("COM1", None, None), port("COM2", 0x2341, 0x43)]
    with mock.patch.dict(sys.modules, serialx=SimpleNamespace(list_serial_ports=lambda: ports)), \
            mock.patch.object(zigbee, "_bus_names", return_value={"COM7": "SONOFF Dongle Plus MG24"}):
        found = zigbee.scan_ports()
    assert [(f["port"], f["sure"]) for f in found] == [("COM7", "sure"), ("COM4", "likely"), ("COM9", "maybe")]
    assert found[0]["name"] == "SONOFF Dongle Plus MG24"


def test_windows_port_names():
    out = "Silicon Labs CP210x USB to UART Bridge (COM7)|Sonoff Zigbee 3.0 USB Dongle Plus\r\nCommunications Port (COM1)|\r\n"
    assert zigbee.parse_win_names(out) == {"COM7": "Sonoff Zigbee 3.0 USB Dongle Plus"}


def test_which_sort_of_stick():
    assert zigbee.radio_order("Sonoff Zigbee 3.0 USB Dongle Plus") == ["ezsp", "znp"]
    assert zigbee.radio_order("SONOFF Dongle Plus CC2674P10") == ["znp", "ezsp"]
    assert zigbee.radio_order("", "znp") == ["znp", "ezsp"]
    asked = []

    def app(kind):
        async def ask(cfg):
            asked.append((kind, cfg["path"]))
            return cfg if kind == "znp" else False
        return SimpleNamespace(probe=ask)
    pytest.importorskip("zigpy.config")
    with mock.patch.object(zigbee, "radio_app", app):
        kind, cfg = asyncio.run(zigbee.probe("COM7"))
    assert kind == "znp" and cfg["path"] == "COM7" and asked == [("ezsp", "COM7"), ("znp", "COM7")]


class PlainRadio(zigbee.BaseRadio):
    def start(self):
        self.state = "running"

    def permit(self, seconds=120):
        self.permit_until = zigbee.time.time() + seconds


def off(tmp_path):
    d, hub, sent, clock = make(tmp_path, enabled=False, port="auto")
    d.radio_factory = lambda s, **kw: PlainRadio(**kw)
    d._started = True
    return d, sent


def test_stick_plugged_in_sets_itself_up(tmp_path):
    d, sent = off(tmp_path)
    found = [{"port": "COM7", "name": "SONOFF Zigbee 3.0 USB Dongle Plus V2", "sure": "sure"}]
    with mock.patch.object(zigbee, "scan_ports", return_value=found), mock.patch.object(zigbee, "available", return_value=True):
        d.look_for_stick()
        assert d.settings["enabled"] and d.radio.state == "running"
        assert [e["title"] for e in sent if e["type"] == "zigbee_found"] == ["Sensor stick found"]
        # Turned off by hand: it stays off with the stick still in.
        d.update_settings({"enabled": False})
        d.look_for_stick()
        assert not d.settings["enabled"] and d.found == found


def test_unnamed_port_is_asked_once_and_others_are_left_alone(tmp_path):
    d, _ = off(tmp_path)
    ports = [{"port": "COM4", "name": "CH9102", "sure": "likely"}, {"port": "COM9", "name": "CP210x", "sure": "maybe"}]
    asked = []
    with mock.patch.object(zigbee, "scan_ports", return_value=ports), mock.patch.object(zigbee, "available", return_value=True), \
            mock.patch.object(zigbee, "is_stick", lambda p, n="": asked.append(p)), \
            mock.patch("camhub.doors.threading.Thread", lambda target, args, **k: SimpleNamespace(start=lambda: target(*args))):
        d.look_for_stick()
        d.look_for_stick()
    assert asked == ["COM4"] and not d.settings["enabled"]


def test_real_stick_replaces_the_pretend_sensors(tmp_path):
    d, hub, sent, _ = make(tmp_path)
    d.restart_radio()
    assert len(d.rooms.summary()["rooms"]) == 3
    d.radio_factory = lambda s, **kw: PlainRadio(**kw)
    d._started = True
    d.update_settings({"port": "auto"})
    assert d.settings["sensors"] == {} and d.summary()["sensors"] == [] and d.rooms.summary()["rooms"] == []


def test_pairing_stays_open_for_the_next_sensor(tmp_path):
    d, hub, sent, clock = make(tmp_path)
    d.radio = PlainRadio(d.on_report, d.on_device)
    d.radio.start()
    d.pair()
    d.radio.permit(20)
    d.on_device(climate_info())
    d.run_jobs()
    assert d.radio.status()["pairing_seconds"] > 100
    d.radio.permit(20)
    clock.t += 890                  # but not for ever
    d.on_device(climate_info(KITCHEN))
    d.run_jobs()
    assert d.radio.status()["pairing_seconds"] <= 20


# ---- readings, graphs and alerts -------------------------------------------------------------

def test_readings_are_shown_logged_and_survive_a_restart(tmp_path):
    d, hub, sent, clock = two_rooms(tmp_path)
    d.on_report(LOUNGE, "temperature", 20.4)
    d.on_report(LOUNGE, "humidity", 48.0)
    clock.t += 300
    d.rooms.tick()
    d.on_report(LOUNGE, "temperature", 21.0)
    clock.t += 300
    d.rooms.tick()
    r = d.rooms.summary()["rooms"]
    assert [x["name"] for x in r] == ["Kitchen", "Living room"] and r[0]["temperature"] is None
    assert (r[1]["temperature"], r[1]["humidity"], r[1]["feel"], r[1]["stale"]) == (21.0, 48.0, "comfortable", False)
    h = d.rooms.history(LOUNGE)
    assert [p["temperature"] for p in h["points"]] == [20.4, 21.0] and (h["min"], h["max"]) == (20.4, 21.0)
    d.rooms.stop()
    clock.t += 600
    again = Doors(hub, folder=d.folder, clock=clock)
    assert again.rooms.view(LOUNGE)["temperature"] == 21.0
    # Nothing heard for three hours: an old reading, and no more points on the graph.
    clock.t += 3 * 3600
    again.rooms.sample()
    assert again.rooms.view(LOUNGE)["stale"] and len(again.rooms.history(LOUNGE)["points"]) == 2
    with pytest.raises(KeyError):
        d.rooms.history(FRONT)


def test_cold_and_damp_alerts(tmp_path):
    d, hub, sent, clock = two_rooms(tmp_path)
    problems = hub.health.problems

    def report(what, v, ieee=LOUNGE):
        d.on_report(ieee, what, v)
        d.run_jobs()
    report("temperature", 9.4)
    assert problems == {f"room_cold:{LOUNGE}": "Living room is cold: 9.4°C"}
    report("temperature", 10.5)                # not warm enough yet to call it over
    assert problems
    report("temperature", 11.2)
    assert not problems
    report("humidity", 82)
    clock.t += 3600
    report("humidity", 60)                     # a shower
    report("humidity", 78)
    clock.t += 2 * 3600
    report("humidity", 78)
    assert not problems
    clock.t += 3600 + 1
    report("humidity", 77)
    assert problems == {f"room_damp:{LOUNGE}": "Living room is damp: 77% humidity"}
    d.update_sensor(LOUNGE, {"alert": "never"})
    d.rooms.check(LOUNGE)
    assert not problems
    report("temperature", 2.0, KITCHEN)
    assert problems
    d.rooms.update_settings({"cold_alert": False})
    assert not problems


def test_room_settings_and_words():
    s = clean_settings({"cold_below": "99", "damp_above": 65.0, "junk": 1})
    assert s["cold_below"] == 25 and s["damp_above"] == 65 and "junk" not in s
    with pytest.raises(ValueError):
        clean_settings({"cold_below": "warm"})
    assert [feel(9, 50), feel(16, 50), feel(20, 80), feel(20, 50), feel(None, 50)] == ["cold", "cool", "damp", "comfortable", ""]


def test_alexa_answers_about_rooms_and_does_not_invent_doors(tmp_path):
    d, hub, *_ = two_rooms(tmp_path)
    hub.doors, hub.rooms = d, d.rooms
    d.on_report(LOUNGE, "temperature", 20.4)
    d.on_report(LOUNGE, "humidity", 48.0)
    d.on_report(KITCHEN, "temperature", 18.0)
    assert alexa.answer_rooms(hub, "how warm is the living room") == "It's 20.4 degrees in the living room, with 48 percent humidity."
    assert alexa.answer_rooms(hub, "how warm is the house") == "The kitchen is 18 and the living room is 20.4 degrees."
    assert alexa.answer_rooms(hub, "how cold is the garden") is None
    assert "no door or window sensors" in alexa.answer_doors(hub)


def test_routes(tmp_path):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    d, hub, *_ = two_rooms(tmp_path)
    hub.doors = d
    d.on_report(LOUNGE, "temperature", 20.4)
    client = TestClient(create_app(hub))
    assert client.get("/api/rooms").status_code == 401
    client.post("/api/login", json={"password": "pw123456"})
    assert len(client.get("/api/rooms").json()["rooms"]) == 2
    assert client.get(f"/api/rooms/history?sensor={LOUNGE}&hours=24").json()["name"] == "Living room"
    assert client.get("/api/rooms/history?sensor=nope").status_code == 404
    assert client.put("/api/rooms/settings", json={"cold_below": 12}).json()["cold_below"] == 12
    assert client.put("/api/rooms/settings", json={"cold_below": "x"}).status_code == 400


# ---- with the real zigpy library -------------------------------------------------------------

def test_real_zigpy_room_sensor(tmp_path):
    """Raw messages as an SNZB-02B sends them come out as readings, impossible ones don't, and setting
    the sensor up asks it to report both."""
    pytest.importorskip("zigpy.zcl")
    import zigpy.device
    import zigpy.types as zt

    got = []

    async def run():
        r = zigbee.StickRadio(str(tmp_path), on_report=lambda ieee, what, v: got.append((what, v)))
        app = mock.AsyncMock()
        app.get_sequence = mock.Mock(return_value=1)
        dev = zigpy.device.Device(app, zt.EUI64.convert(LOUNGE), 0x1234)
        dev.manufacturer, dev.model = "SONOFF", "SNZB-02B"
        ep = dev.add_endpoint(1)
        ep.profile_id = 260
        for cid in (zigbee.POWER, zigbee.TEMPERATURE, zigbee.HUMIDITY):
            ep.add_input_cluster(cid)
        assert r._info(dev)["kind"] == "climate"
        r._listen(dev)

        def say(cid, type_, raw):
            cl = ep.in_clusters[cid]
            hdr, args = cl.deserialize(bytes([0x18, 0x07, 0x0A, 0x00, 0x00, type_]) + raw)
            cl.handle_message(hdr, args)
        say(zigbee.TEMPERATURE, 0x29, (2136).to_bytes(2, "little"))
        say(zigbee.HUMIDITY, 0x21, (4870).to_bytes(2, "little"))
        say(zigbee.TEMPERATURE, 0x29, (-150).to_bytes(2, "little", signed=True))
        say(zigbee.TEMPERATURE, 0x29, b"\x00\x80")
        say(zigbee.HUMIDITY, 0x21, b"\xff\xff")
        await asyncio.sleep(0.05)
        asked = []
        for cl in ep.in_clusters.values():
            cl.bind = mock.AsyncMock()
            cl.configure_reporting = mock.AsyncMock(side_effect=lambda *a, c=cl.cluster_id: asked.append(c))
            cl.read_attributes = mock.AsyncMock()
        await r._configure(dev)
        assert set(asked) == {zigbee.POWER, zigbee.TEMPERATURE, zigbee.HUMIDITY} and r._unset == {}
        # One that fell asleep part way is tried again when it next speaks.
        ep.in_clusters[zigbee.HUMIDITY].bind.side_effect = TimeoutError()
        await r._configure(dev)
        assert LOUNGE in r._unset
        ep.in_clusters[zigbee.HUMIDITY].bind.side_effect = None
        r.SETUP_AGAIN, r._spawn = 0, lambda coro: asyncio.ensure_future(coro)
        say(zigbee.TEMPERATURE, 0x29, (2200).to_bytes(2, "little"))
        await asyncio.sleep(0.05)
        assert r._unset == {}

    asyncio.run(run())
    assert got == [("temperature", 21.4), ("humidity", 48.7), ("temperature", -1.5), ("temperature", 22.0)]


def test_real_libraries_load():
    """Both drivers import, and take the settings they're given."""
    pytest.importorskip("zigpy_znp")
    pytest.importorskip("bellows")
    import zigpy.config as zc

    for kind in ("ezsp", "znp"):
        app = zigbee.radio_app(kind)
        cfg = app.SCHEMA({zc.CONF_DEVICE: zigbee._device_config("COM7", kind=kind)})
        assert cfg[zc.CONF_DEVICE][zc.CONF_DEVICE_PATH] == "COM7"
