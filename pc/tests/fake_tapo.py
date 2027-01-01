"""A stand-in Tapo camera: answers the real pytapo library over HTTPS like a C320WS (version 2)
does, with the shapes and error numbers seen in pytapo and its issue tracker."""
import datetime
import hashlib
import ipaddress
import json
import ssl
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def _cert():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TPRI-DEVICE")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .sign(key, hashes.SHA256()))
    f = tempfile.NamedTemporaryFile(suffix=".pem", delete=False)
    f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM))
    f.close()
    return f.name


class FakeTapo:
    def __init__(self, user="cam", password="campass", siren="alarm"):
        self.logins = {user: password}
        self.siren_way = siren        # "alarm", "switch" or None: how its siren can be sounded
        self.siren = False
        self.light_until = 0
        self.stuck_light = False
        self.switch = {"wtl_force_time": "300", "wtl_intensity_level": "5", "night_vision_mode": "inf_night_vision"}
        self.privacy = "off"
        self.led = "on"
        self.alarm = {"enabled": "off", "alarm_mode": ["sound", "light"], "alarm_type": "0", "light_type": "0",
                      "alarm_volume": "high"}
        self.volume = "80"
        self.login_tries = 0
        self.locked = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                out = json.dumps(fake.answer(self.path, body)).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(_cert())
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def answer(self, path, body):
        if body.get("method") == "login":
            p = body["params"]
            if "password" not in p:
                return {"error_code": -40209}        # asked which ways in there are: only the old one
            self.login_tries += 1
            if self.locked:
                return {"error_code": -40404, "data": {"code": -40404, "sec_left": self.locked}}
            want = self.logins.get(p["username"])
            if want is None or hashlib.md5(want.encode()).hexdigest().upper() != p["password"]:
                return {"error_code": -40401}
            return {"error_code": 0, "result": {"stok": "abc"}}
        if body["method"] == "multipleRequest":
            return {"error_code": 0, "result": {"responses": [
                dict(self.one(r["method"], r.get("params") or {}), method=r["method"])
                for r in body["params"]["requests"]]}}
        if body["method"] == "do" and "msg_alarm" in body:
            if self.siren_way != "alarm":
                return {"error_code": -40106}        # a C320WS version 2 says this
            self.siren = body["msg_alarm"]["manual_msg_alarm"]["action"] == "start"
            return {"error_code": 0}
        if body["method"] == "set" and "msg_alarm" in body:
            self.alarm.update(body["msg_alarm"]["chn1_msg_alarm_info"])
            return {"error_code": 0}
        return {"error_code": -40106}

    def one(self, m, p):
        ok = lambda r=None: {"error_code": 0, "result": r or {}}  # noqa: E731
        left = max(0, int(self.light_until - time.time()))
        if m == "getDeviceInfo":
            return ok({"device_info": {"basic_info": {"device_model": "C320WS", "device_type": "SMART.IPCAMERA",
                                                      "hw_version": "2.0", "sw_version": "1.3.1"}}})
        if m == "getLensMaskConfig":
            return ok({"lens_mask": {"lens_mask_info": {"enabled": self.privacy}}})
        if m == "setLensMaskConfig":
            self.privacy = p["lens_mask"]["lens_mask_info"]["enabled"]
            return ok()
        if m in ("getWhitelampStatus", "reverseWhitelampStatus") and self.privacy == "on":
            return {"error_code": -64324}
        if m == "getWhitelampStatus":
            return ok({"status": 1 if left else 0, "rest_time": left})
        if m == "reverseWhitelampStatus":
            if not self.stuck_light:
                self.light_until = 0 if left else time.time() + int(self.switch["wtl_force_time"]) + 0.9
            return ok()
        if m in ("getWhitelampConfig", "getNightVisionModeConfig"):
            return ok({"image": {"switch": dict(self.switch)}})
        if m in ("setWhitelampConfig", "setNightVisionModeConfig"):
            assert all(isinstance(v, str) for v in p["image"]["switch"].values())     # numbers are ignored by the real one
            self.switch.update(p["image"]["switch"])
            return ok()
        if m == "getLedStatus":
            return ok({"led": {"config": {"enabled": self.led}}})
        if m == "setLedStatus":
            self.led = p["led"]["config"]["enabled"]
            return ok()
        if m == "getLastAlarmInfo":
            return ok({"msg_alarm": {"chn1_msg_alarm_info": dict(self.alarm)}})
        if m == "getAudioConfig":
            return ok({"audio_config": {"speaker": {"volume": self.volume}}})
        if m == "setSpeakerVolume":
            self.volume = str(p["audio_config"]["speaker"]["volume"])
            return ok()
        if m == "setSirenStatus" and self.siren_way == "switch":
            self.siren = p["msg_alarm"]["status"] == "on"
            return ok()
        if m == "getSdCardStatus":
            return ok({"harddisk_manage": {"hd_info": [{"hd_info_1": {"status": "normal", "total_space": "119.1GB",
                                                                      "free_space": "20.3GB"}}]}})
        return {"error_code": -40106}
