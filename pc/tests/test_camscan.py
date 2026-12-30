"""Settings > Cameras > Scan my network (camscan.py)."""
import json
import socket
import threading
import time

from camhub import auth, camscan
from camhub.config import Config

ANSWER = """<e:Envelope><e:Body><d:ProbeMatches><d:ProbeMatch><d:Types>dn:NetworkVideoTransmitter</d:Types>
<d:Scopes>onvif://www.onvif.org/name/IPC%20_7607 onvif://www.onvif.org/hardware/5523-W6-Q</d:Scopes>
<d:XAddrs>http://10.9.9.9/onvif/device_service http://192.168.0.18:8888/onvif/device_service</d:XAddrs>
</d:ProbeMatch></d:ProbeMatches></e:Body></e:Envelope>"""


def make_config(tmp_path, cameras=()):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"server": {"password_hash": auth.hash_password("pw123456")},
                             "storage": {"path": str(tmp_path / "rec")}, "cameras": list(cameras)}))
    return Config(str(p))


def finish(scanner):
    end = time.time() + 20
    while scanner.state()["running"] and time.time() < end:
        time.sleep(0.02)
    return scanner.state()


def test_discovery_answers():
    got = camscan.parse_answer(ANSWER.encode(), "192.168.0.18")
    # The address is the one that answered, never another one named in the message.
    assert got == {"name": "IPC _7607", "model": "5523-W6-Q", "onvif_port": 8888}
    printer = ANSWER.replace("onvif", "print").replace("dn:NetworkVideoTransmitter", "wsdp:Device")
    assert camscan.parse_answer(printer.encode(), "192.168.0.30") is None


def test_only_home_networks():
    assert camscan.networks(["192.168.0.5", "172.20.1.1"], ["10.0.0.7", "8.8.8.8", "cam.local"]) == \
        ["192.168.0", "10.0.0", "172.20.1"]
    assert camscan.networks([], ["8.8.8.8", "127.0.0.1"]) == []


def test_rtsp_check():
    srv = socket.create_server(("127.0.0.1", 0))
    replies = [b"RTSP/1.0 200 OK\r\n\r\n", b"HTTP/1.1 400 Bad Request\r\n\r\n"]

    def serve():
        for r in replies:
            c, _ = srv.accept()
            c.recv(200)
            c.sendall(r)
            c.close()

    threading.Thread(target=serve, daemon=True).start()
    port = srv.getsockname()[1]
    assert camscan.speaks_rtsp("127.0.0.1", port) is True
    assert camscan.speaks_rtsp("127.0.0.1", port) is False
    srv.close()
    assert camscan.speaks_rtsp("127.0.0.1", port, timeout=0.5) is False


def test_scan_lists_cameras_only(tmp_path, monkeypatch):
    config = make_config(tmp_path, [{"id": "garden", "name": "Garden", "main_url": "rtsp://192.168.0.18:554/x",
                                     "onvif": {"host": "192.168.0.18"}}])
    opened = {("192.168.0.18", 554), ("192.168.0.18", 8888), ("192.168.0.40", 8554), ("192.168.0.41", 554),
              ("192.168.0.50", 8888)}
    asked = []
    monkeypatch.setattr(camscan, "own_addresses", lambda: ["192.168.0.5"])
    monkeypatch.setattr(camscan, "is_open", lambda ip, port, timeout=1: (ip, port) in opened)
    monkeypatch.setattr(camscan, "speaks_rtsp", lambda ip, port: asked.append(ip) or ip == "192.168.0.40")
    monkeypatch.setattr(camscan, "onvif_port", lambda ip, ports: asked.append(ip))
    monkeypatch.setattr(camscan, "ask_everyone", lambda own: {
        "192.168.0.60": {"name": "Tapo", "model": "C320WS", "onvif_port": 2020}})
    s = camscan.Scanner(config)
    s.start()
    got = finish(s)
    assert got["error"] is None and got["progress"] == 100
    # New ones first, then the one already in use. .41 and .50 have the ports open but aren't cameras.
    assert [(f["ip"], f["rtsp_port"], f["added"]) for f in got["found"]] == [
        ("192.168.0.40", 8554, None), ("192.168.0.60", None, None), ("192.168.0.18", None, "Garden")]
    assert "192.168.0.18" not in asked      # a camera in use isn't disturbed


def test_scan_failure_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(camscan, "own_addresses", lambda: [])
    s = camscan.Scanner(make_config(tmp_path))
    s.start()
    got = finish(s)
    assert got["error"] and not got["running"]


def test_api_and_video_port(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import camhub.discovery as discovery
    from camhub.__main__ import Hub
    from camhub.server import create_app

    monkeypatch.setattr(camscan.Scanner, "_scan", lambda self: None)
    tried = []

    def fake_find(ip, user, password, port=554, report=print):
        tried.append(port)
        return (f"rtsp://{ip}:{port}/main", "") if port == 8554 else (None, None)

    monkeypatch.setattr(discovery, "find_streams", fake_find)
    client = TestClient(create_app(Hub(make_config(tmp_path))))
    assert client.post("/api/cameras/scan").status_code == 401
    client.post("/api/login", json={"password": "pw123456"})
    assert client.post("/api/cameras/scan").json()["found"] == []
    assert client.get("/api/cameras/scan").status_code == 200

    r = client.post("/api/cameras/setup", json={"name": "Side", "ip": "10.0.0.5", "password": "x", "rtsp_port": 8554})
    assert r.json()["ok"] and tried == [8554]
    # Changing it later remembers the port.
    r = client.post("/api/cameras/setup", json={"id": "side", "name": "Side gate", "ip": "10.0.0.5"})
    assert r.json()["ok"] and tried == [8554, 8554]
    assert client.post("/api/cameras/setup", json={"ip": "10.0.0.5", "rtsp_port": "abc"}).status_code == 400
