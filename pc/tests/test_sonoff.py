"""Sonoff switches on the home network, and rules that run at set times.  Run:  python -m pytest tests"""
import datetime
import http.server
import json
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import homelinks, sonoff  # noqa: E402
from camhub.homelinks import ActionError, run_action  # noqa: E402
from test_homelinks import drain, rule, setup  # noqa: E402

KEY = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"


class FakeSonoff(http.server.BaseHTTPRequestHandler):
    seen = []
    answer = {"seq": 1, "error": 0}

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        FakeSonoff.seen.append((self.path, json.loads(self.rfile.read(n))))
        self._send(FakeSonoff.answer)

    def do_GET(self):
        FakeSonoff.seen.append((self.path, None))
        if "Status" in self.path:
            self._send({"StatusSTS": {"POWER": "ON", "AM2301": {"Temperature": 9.5, "Humidity": 80}}})
        else:
            self._send({"POWER": "OFF"})

    def _send(self, obj):
        out = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def fake():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeSonoff)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeSonoff.seen = []
    FakeSonoff.answer = {"seq": 1, "error": 0}
    return srv, srv.server_address[1]


def test_encrypt_round_trip():
    data, iv = sonoff.encrypt(KEY, {"switch": "on"})
    assert sonoff.decrypt(KEY, data, iv) == {"switch": "on"}
    try:
        sonoff.decrypt("wrong key", data, iv)
        assert False
    except sonoff.SonoffError:
        pass


def test_lan_mode_sends_encrypted_commands():
    srv, port = fake()
    try:
        dev = {"kind": "sonoff", "name": "Garden", "host": "127.0.0.1", "port": port,
               "deviceid": "100114a46d", "mode": "lan", "device_key": KEY}
        assert run_action(dev, "on", "", {}) == "Garden: on"
        path, body = FakeSonoff.seen[0]
        assert path == "/zeroconf/switch" and body["encrypt"] is True and body["deviceid"] == "100114a46d"
        assert sonoff.decrypt(KEY, body["data"], body["iv"]) == {"switch": "on"}
        run_action(dev, "off", "1", {})
        path, body = FakeSonoff.seen[1]
        assert path == "/zeroconf/switches"
        assert sonoff.decrypt(KEY, body["data"], body["iv"]) == {"switches": [{"switch": "off", "outlet": 1}]}
        FakeSonoff.answer = {"seq": 2, "error": 401}
        try:
            run_action(dev, "on", "", {})
            assert False
        except ActionError as e:
            assert "device key" in str(e)
        try:
            run_action(dict(dev, device_key=""), "on", "", {})
            assert False
        except ActionError as e:
            assert "device key" in str(e)
    finally:
        srv.shutdown()


def test_diy_and_tasmota():
    srv, port = fake()
    try:
        diy = {"kind": "sonoff", "host": "127.0.0.1", "port": port, "deviceid": "x", "mode": "diy"}
        run_action(diy, "on", "", {})
        assert FakeSonoff.seen[0][1]["data"] == {"switch": "on"} and "encrypt" not in FakeSonoff.seen[0][1]
        FakeSonoff.answer = {"seq": 3, "error": 0, "data": json.dumps({"switch": "off"})}
        assert sonoff.state(diy) == {"on": False}

        tas = {"kind": "sonoff", "host": f"127.0.0.1:{port}", "mode": "tasmota"}
        run_action(tas, "on", "", {})
        assert FakeSonoff.seen[-1][0] == "/cm?cmnd=Power+ON"
        st = sonoff.state(tas)
        assert st["on"] is True and st["temperature"] == 9.5 and st["humidity"] == 80
    finally:
        srv.shutdown()


def test_flash_goes_on_off_on(monkeypatch):
    calls = []
    monkeypatch.setattr(sonoff, "switch", lambda dev, on, outlet="": calls.append(on))
    monkeypatch.setattr(homelinks.time, "sleep", lambda s: None)
    homelinks.sonoff_call({"kind": "sonoff"}, "flash", "")
    assert calls == [True, False, True]


def _label(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"


def _rr(name, rtype, rdata):
    return _label(name) + struct.pack("!HHIH", rtype, 0x8001, 120, len(rdata)) + rdata


def test_mdns_answer_gives_state():
    inst = "eWeLink_100114a46d._ewelink._tcp.local"
    data, iv = sonoff.encrypt(KEY, {"switch": "on", "currentTemperature": "7.2", "currentHumidity": "88"})
    txt = {"id": "100114a46d", "type": "th", "encrypt": "true", "iv": iv, "data1": data[:249],
           "data2": data[249:]}
    txt_raw = b"".join(bytes([len(f"{k}={v}")]) + f"{k}={v}".encode() for k, v in txt.items() if v)
    host = "eWeLink_100114a46d.local"
    pkt = (struct.pack("!6H", 0, 0x8400, 0, 3, 0, 1)
           + _rr("_ewelink._tcp.local", 12, _label(inst))
           + _rr(inst, 16, txt_raw)
           + _rr(inst, 33, struct.pack("!HHH", 0, 0, 8081) + _label(host))
           + _rr(host, 1, socket.inet_aton("192.168.0.77")))
    recs = list(sonoff._devices_in(sonoff.parse_mdns(pkt), "192.168.0.1"))
    assert len(recs) == 1 and recs[0]["host"] == "192.168.0.77" and recs[0]["id"] == "100114a46d"
    dev = {"mode": "lan", "deviceid": "100114a46d", "device_key": KEY}
    st = sonoff.state(dev, browse_fn=lambda: {r["id"]: r for r in recs})
    assert st == {"on": True, "temperature": 7.2, "humidity": 88.0}
    try:
        sonoff.state(dict(dev, deviceid="other"), browse_fn=lambda: {})
        assert False
    except sonoff.SonoffError:
        pass


def test_clock_rules_run_once_at_their_time(tmp_path):
    mon18 = datetime.datetime(2026, 11, 30, 18, 0, 5)   # a Monday
    r = rule(events=["clock"], at=[{"days": [0], "time": "18:00"}],
             actions=[{"device": "d1", "do": "run", "target": "", "for_minutes": 0}])
    links, calls, _, _ = setup(tmp_path, [r])
    assert links.data["rules"][0]["at"] == [{"days": [0], "time": "18:00"}]
    assert links.tick(mon18.replace(minute=59, hour=17)) == []
    assert links.tick(mon18) == ["r1"]
    assert links.tick(mon18.replace(second=40)) == []        # same minute: not again
    drain(links)
    assert calls == [("d1", "run", "", "clock")]
    assert links.tick(mon18 + datetime.timedelta(days=1)) == []   # Tuesday isn't chosen
    # Clock rules aren't set off by camera events.
    assert links.on_event({"type": "stranger"}) == []


def test_clock_rule_settings_are_checked(tmp_path):
    links, _, _, _ = setup(tmp_path)
    out = links.update({"devices": [{"id": "s1", "kind": "sonoff", "name": "Garden", "host": "192.168.0.5",
                                     "mode": "nonsense", "device_key": "K"}],
                        "rules": [rule(events=["clock"], at=[{"days": [0, 9], "time": "7:5"},
                                                             {"days": [], "time": "08:00"}, {"time": "25:00"}],
                                       actions=[{"device": "s1", "do": "on", "for_minutes": 30}])]})
    assert out["rules"][0]["at"] == [{"days": [0], "time": "07:05"}]
    dev = out["devices"][0]
    assert dev["mode"] == "lan" and dev["port"] == 8081 and dev["device_key"] == "" and dev["has_device_key"]


def test_switch_goes_off_after_set_time(tmp_path):
    dev = {"id": "s1", "kind": "sonoff", "name": "Garden", "host": "x", "mode": "lan", "device_key": "K"}
    r = rule(events=["clock"], at=[{"days": list(range(7)), "time": "18:00"}],
             actions=[{"device": "s1", "do": "on", "target": "", "for_minutes": 0.002}])
    links, calls, _, _ = setup(tmp_path, [r], [dev])
    links.tick(datetime.datetime(2026, 11, 30, 18, 0))
    drain(links)
    time.sleep(0.4)
    drain(links)
    assert calls == [("s1", "on", "", "clock"), ("s1", "off", "", "timer")]


# ---------- one-off eWeLink sign-in for the device key ----------

from camhub import ewelink  # noqa: E402


def test_ewelink_login_url_is_signed():
    url = ewelink.login_url("APPID", "SECRET", "http://127.0.0.1:8080/ewelink/callback", "st")
    q = dict(__import__("urllib.parse").parse.parse_qsl(url.split("?", 1)[1]))
    assert url.startswith("https://c2ccdn.coolkit.cc/oauth/index.html?")
    assert q["clientId"] == "APPID" and q["state"] == "st" and q["grantType"] == "authorization_code"
    assert q["authorization"] == ewelink.sign("SECRET", f"APPID_{q['seq']}")


def test_ewelink_fetch_reads_keys_and_forgets_secret():
    calls = []

    def call(method, url, app_id, body=None, auth=None, app_secret=None):
        calls.append((method, url, auth, body))
        if url.endswith("/oauth/token"):
            assert app_secret == "SECRET" and body["code"] == "CODE"
            return {"accessToken": "AT", "region": "eu"}
        return {"thingList": [{"itemType": 1, "index": 0, "itemData": {
            "deviceid": "100114a46d", "name": "Garden", "devicekey": "KEY1", "productModel": "TH16"}},
            {"itemType": 3, "itemData": {"id": "group"}}], "total": 2}

    keys = ewelink.fetch_keys("APPID", "SECRET", "http://x/cb", "CODE", "eu", call=call)
    assert keys == [{"deviceid": "100114a46d", "name": "Garden", "devicekey": "KEY1", "model": "TH16"}]
    assert calls[0][1] == "https://eu-apia.coolkit.cc/v2/user/oauth/token"
    assert calls[1][2] == "AT" and "/v2/device/thing" in calls[1][1]

    f = ewelink.KeyFetcher(fetch=lambda *a: keys)
    state, _ = f.start("APPID", "SECRET", "http://x/cb")
    assert f.result(state) == {"done": False}
    assert f.finish("wrong", "CODE", "eu")[0] is False
    ok, msg = f.finish(state, "CODE", "eu")
    assert ok and "Found 1 switch" in msg
    assert "app_secret" not in f._pending[state]
    assert f.finish(state, "CODE", "eu")[0] is False          # can't be used twice
    assert f.result(state)["switches"] == keys
    assert f.result(state)["done"] and not f.result(state)["ok"]   # handed over once only
    try:
        f.start("", "", "http://x")
        assert False
    except ewelink.EwelinkError:
        pass


def test_quiet_switch_that_answers_counts_as_connected(monkeypatch):
    lsock = socket.socket()
    lsock.bind(("127.0.0.1", 0))
    lsock.listen(1)
    try:
        dev = {"mode": "lan", "deviceid": "quiet", "device_key": KEY, "host": "127.0.0.1",
               "port": lsock.getsockname()[1]}
        assert sonoff.state(dev, browse_fn=lambda: {}) == {"on": None, "unknown": True}
    finally:
        lsock.close()
    monkeypatch.setattr(sonoff, "scan", lambda host, port=8081, timeout=0.5: [])
    try:
        sonoff.state(dev, browse_fn=lambda: {})
        assert False
    except sonoff.SonoffError as e:
        assert "Couldn't reach" in str(e)


def test_switch_that_moved_is_followed_and_remembered(tmp_path, monkeypatch):
    srv, port = fake()
    moved = []
    try:
        dev = {"id": "s1", "kind": "sonoff", "name": "Garden", "host": "10.9.9.9", "port": port,
               "deviceid": "100114a46d", "mode": "lan", "device_key": KEY}
        # The old address refuses; the scan finds one switch-like address: the fake switch.
        monkeypatch.setattr(sonoff, "scan", lambda host, port=8081, timeout=0.5: ["127.0.0.1"])
        monkeypatch.setattr(sonoff, "moved_hook", lambda d, h: moved.append(h))
        monkeypatch.setattr(sonoff, "TIMEOUT", 1)
        sonoff._last_search.clear()
        assert run_action(dev, "on", "", {}) == "Garden: on"
        assert dev["host"] == "127.0.0.1" and moved == ["127.0.0.1"]
        assert FakeSonoff.seen[-1][0] == "/zeroconf/switch"
        # Two possible switches: it doesn't guess.
        dev["host"] = "10.9.9.9"
        sonoff._last_search.clear()
        monkeypatch.setattr(sonoff, "scan", lambda host, port=8081, timeout=0.5: ["127.0.0.1", "127.0.0.2"])
        try:
            run_action(dev, "on", "", {})
            assert False
        except ActionError as e:
            assert "Couldn't reach" in str(e)
    finally:
        srv.shutdown()


def test_homelinks_saves_new_address(tmp_path):
    dev = {"id": "s1", "kind": "sonoff", "name": "Garden", "host": "192.168.0.7", "mode": "lan",
           "deviceid": "100114a46d", "device_key": "K"}
    links, _, _, path = setup(tmp_path, [], [dev])
    links.sonoff_moved(dict(dev), "192.168.0.10")
    saved = json.loads(path.read_text())["home_links"]["devices"][0]
    assert saved["host"] == "192.168.0.10" and saved["device_key"] == "K"


class FakeTH(FakeSonoff):
    """Like a TH16: refuses {"switch"} alone (error 400), takes it with mainSwitch + deviceType."""

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n))
        data = sonoff.decrypt(KEY, body["data"], body["iv"])
        FakeSonoff.seen.append((self.path, data))
        ok = "mainSwitch" in data and data.get("deviceType") == "normal"
        self._send({"seq": 1, "error": 0 if ok else 400})


def test_th_switch_gets_the_command_it_understands():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeTH)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeSonoff.seen = []
    sonoff._th_style.clear()
    try:
        dev = {"kind": "sonoff", "name": "Garden", "host": "127.0.0.1", "port": srv.server_address[1],
               "deviceid": "th16", "mode": "lan", "device_key": KEY}
        assert run_action(dev, "on", "", {}) == "Garden: on"
        assert [d for _, d in FakeSonoff.seen] == [
            {"switch": "on"}, {"switch": "on", "mainSwitch": "on", "deviceType": "normal"}]
        # Remembered: next time it goes straight to the form that works.
        run_action(dev, "off", "", {})
        assert FakeSonoff.seen[-1][1] == {"switch": "off", "mainSwitch": "off", "deviceType": "normal"}
        assert len(FakeSonoff.seen) == 3
    finally:
        srv.shutdown()


def test_th16_is_asked_from_port_5353_on_the_right_adapter(monkeypatch):
    """The TH16 never announces its temperature by itself: it only answers a question sent from
    port 5353, out of the adapter on its network (Windows otherwise picks an unplugged one)."""
    data, iv = sonoff.encrypt(KEY, {"switch": "off", "currentTemperature": 7.9, "currentHumidity": "unavailable",
                                    "sensorType": "DS18B20"})
    txt = {"id": "100114a46d", "type": "th_plug", "encrypt": "true", "iv": iv, "data1": data}
    sent = []

    class Sock:
        def sendto(self, buf, target):
            sent.append(target)
            # The switch answers straight away.
            sonoff._heard["100114a46d"] = {"id": "100114a46d", "host": "192.168.0.10", "port": 8081,
                                           "txt": txt, "time": time.time()}

    monkeypatch.setattr(sonoff, "_sock", Sock())
    monkeypatch.setattr(sonoff, "_heard", {})
    monkeypatch.setattr(sonoff, "local_ip", lambda towards=None: "192.168.0.21")
    monkeypatch.setattr(sonoff, "_join", lambda s, ip: None)
    dev = {"mode": "lan", "deviceid": "100114a46d", "device_key": KEY, "host": "192.168.0.10"}
    st = sonoff.state(dev)
    assert st["temperature"] == 7.9 and st["on"] is False and "humidity" not in st
    assert ("224.0.0.251", 5353) in sent and ("192.168.0.10", 5353) in sent
    # A fresh answer isn't asked for again.
    sent.clear()
    sonoff.state(dev)
    assert sent == []


def test_local_ip_follows_the_route_to_the_switch():
    assert sonoff.local_ip("127.0.0.1") is None or not sonoff.local_ip("127.0.0.1").startswith("127.")
