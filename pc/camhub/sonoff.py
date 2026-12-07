"""Sonoff switches, controlled on the home network only (no eWeLink cloud).

Three ways a Sonoff can be talked to, all local:
  lan      Normal eWeLink firmware with "LAN control" on. Commands go to port 8081, encrypted with
           the switch's own device key (AES-128-CBC, key = MD5 of the device key). The switch
           announces its state (on/off, temperature, humidity) over mDNS (_ewelink._tcp).
  diy      Sonoff DIY mode: the same port 8081 API without encryption.
  tasmota  Switches re-flashed with Tasmota: http://<ip>/cm?cmnd=Power%20On

Finding switches uses mDNS on the local network; nothing leaves the house.
"""
import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 6
SERVICE = "_ewelink._tcp.local"


class SonoffError(Exception):
    pass


class Unreachable(SonoffError):
    """Nothing answered at the switch's address (it may have been given a new one)."""


moved_hook = None      # called with (device, new host) when a switch is found at a new address


# ---------- encryption (eWeLink LAN mode) ---------------------------------------------------

def _cipher(device_key, iv):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = hashlib.md5(str(device_key).encode()).digest()
    return Cipher(algorithms.AES(key), modes.CBC(iv))


def encrypt(device_key, payload, iv=None):
    """Returns (data, iv), both base64 text, as the switch expects them."""
    from cryptography.hazmat.primitives import padding

    iv = iv or os.urandom(16)
    raw = json.dumps(payload, separators=(",", ":")).encode()
    p = padding.PKCS7(128).padder()
    raw = p.update(raw) + p.finalize()
    enc = _cipher(device_key, iv).encryptor()
    data = enc.update(raw) + enc.finalize()
    return base64.b64encode(data).decode(), base64.b64encode(iv).decode()


def decrypt(device_key, data, iv):
    from cryptography.hazmat.primitives import padding

    try:
        dec = _cipher(device_key, base64.b64decode(iv)).decryptor()
        raw = dec.update(base64.b64decode(data)) + dec.finalize()
        u = padding.PKCS7(128).unpadder()
        return json.loads((u.update(raw) + u.finalize()).decode())
    except Exception:
        raise SonoffError("Couldn't read the switch's message. Check the device key.")


# ---------- mDNS (finding switches and reading their state) ---------------------------------

def _name(buf, i):
    parts, jumped, end = [], False, None
    for _ in range(64):
        n = buf[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 == 0xC0:
            if not jumped:
                end = i + 2
            i = ((n & 0x3F) << 8) | buf[i + 1]
            jumped = True
            continue
        parts.append(buf[i + 1:i + 1 + n].decode(errors="replace"))
        i += 1 + n
    return ".".join(parts), (end if jumped else i)


def parse_mdns(buf):
    """Returns the records in an mDNS answer: [(name, type, value)]."""
    out = []
    try:
        _, _, qd, an, ns, ar = struct.unpack("!6H", buf[:12])
        i = 12
        for _ in range(qd):
            _, i = _name(buf, i)
            i += 4
        for _ in range(an + ns + ar):
            name, i = _name(buf, i)
            rtype, _, _, rdlen = struct.unpack("!HHIH", buf[i:i + 10])
            i += 10
            rd = buf[i:i + rdlen]
            if rtype == 12:                      # PTR
                val = _name(buf, i)[0]
            elif rtype == 33:                    # SRV
                val = (struct.unpack("!H", rd[4:6])[0], _name(buf, i + 6)[0])
            elif rtype == 16:                    # TXT
                val, j = {}, 0
                while j < len(rd):
                    n = rd[j]
                    k, _, v = rd[j + 1:j + 1 + n].decode(errors="replace").partition("=")
                    if k:
                        val[k] = v
                    j += 1 + n
            elif rtype == 1 and rdlen == 4:      # A
                val = socket.inet_ntoa(rd)
            else:
                val = None
            out.append((name, rtype, val))
            i += rdlen
    except (struct.error, IndexError):
        pass
    return out


def _query(name):
    q = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    return struct.pack("!6H", 0, 0, 1, 0, 0, 0) + q + struct.pack("!HH", 12, 1)


FRESH_SECONDS = 120    # an answer older than this: ask again
_heard = {}            # device id -> {host, port, txt, time}: announcements picked up by listen()
_sent = {}             # device id -> (on, time): the last command sent, while no announcement is newer
_listening = threading.Lock()
_sock = None           # the listener's socket (port 5353), also used to ask switches for their state
_joined = set()        # local addresses the listener has joined the mDNS group on


def _remember(buf, sender):
    for rec in _devices_in(parse_mdns(buf), sender):
        rec["time"] = time.time()
        _heard[rec["id"]] = rec


def local_ip(towards=None):
    """This PC's address on the network that reaches `towards` (a switch's address), or on the
    network with the internet if none is given. Windows otherwise sends mDNS out of whichever
    adapter it likes best, which can be an unplugged one, and the switch never hears us."""
    for target in ([towards] if towards else []) + ["192.168.0.1", "8.8.8.8"]:
        try:
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                u.connect((str(target), 5353))
                ip = u.getsockname()[0]
            finally:
                u.close()
            if ip and not ip.startswith(("0.", "127.")):
                return ip
        except (OSError, ValueError):
            continue
    return None


def _join(s, ip):
    """Hear mDNS on the adapter with address `ip`, and send from it."""
    if not ip or ip in _joined:
        return
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                     socket.inet_aton("224.0.0.251") + socket.inet_aton(ip))
    except OSError:
        pass
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
    except OSError:
        pass
    _joined.add(ip)


def listen(towards=None):
    """Keeps listening for switches announcing themselves, and answering when asked. Listens on the
    adapter that reaches the switch (`towards`), not just Windows' favourite."""
    global _sock
    if _sock is not None:
        _join(_sock, local_ip(towards))
        return
    if not _listening.acquire(blocking=False):
        return
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", 5353))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                         socket.inet_aton("224.0.0.251") + socket.inet_aton("0.0.0.0"))
        except OSError:
            pass
        _join(s, local_ip(towards))
    except OSError:
        _listening.release()
        return
    _sock = s

    def run():
        while True:
            try:
                buf, addr = s.recvfrom(9000)
                _remember(buf, addr[0])
            except OSError:
                time.sleep(5)
            except Exception:
                pass

    threading.Thread(target=run, name="sonoff-mdns", daemon=True).start()


def ask(host=None, wait=2.5, since=None, device=None):
    """Asks switches for their state from port 5353 on the right adapter (some, like the TH16,
    only answer a question sent that way), to the group and straight to `host`. Waits up to `wait`
    seconds for a new answer. Returns True if one came."""
    listen(host)
    s = _sock
    if s is None:
        return False
    since = time.time() if since is None else since
    q = _query(SERVICE)
    for target in [("224.0.0.251", 5353)] + ([(str(host), 5353)] if host else []):
        try:
            s.sendto(q, target)
        except OSError:
            pass
    end = time.monotonic() + wait
    while time.monotonic() < end:
        recs = [_heard.get(device, {})] if device else list(_heard.values())
        if any(r.get("time", 0) >= since for r in recs):
            return True
        time.sleep(0.1)
    return False


def browse(wait=2.5, sock_factory=None):
    """Asks the network for eWeLink switches. Returns {device id: {host, port, txt}}."""
    if sock_factory is None:
        ask(wait=0)        # also ask from port 5353 on the right adapter; answers land in _heard
    s = (sock_factory or (lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM)))()
    found = dict(_heard)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.settimeout(0.3)
        s.bind(("", 0))
        if sock_factory is None:
            ip = local_ip()
            if ip:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
        for _ in range(2):
            s.sendto(_query(SERVICE), ("224.0.0.251", 5353))
        end = time.monotonic() + wait
        while time.monotonic() < end:
            try:
                buf, addr = s.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            for rec in _devices_in(parse_mdns(buf), addr[0]):
                rec["time"] = time.time()
                found[rec["id"]] = rec
    except OSError:
        pass
    finally:
        s.close()
    for k, rec in _heard.items():
        if k not in found or rec.get("time", 0) > found[k].get("time", 0):
            found[k] = rec
    return found


def _devices_in(records, sender):
    txts = {n: v for n, t, v in records if t == 16 and isinstance(v, dict)}
    srvs = {n: v for n, t, v in records if t == 33 and v}
    addrs = {n: v for n, t, v in records if t == 1 and v}
    for inst, txt in txts.items():
        if SERVICE not in inst:
            continue
        dev_id = txt.get("id") or inst.split(".")[0].replace("eWeLink_", "")
        port, target = srvs.get(inst, (8081, None))
        yield {"id": dev_id, "host": addrs.get(target) or sender, "port": port or 8081, "txt": txt}


def txt_state(txt, device_key=""):
    """The switch's state from its mDNS announcement: {"switch": "on", ...}."""
    data = "".join(txt.get(f"data{n}", "") for n in range(1, 5))
    if not data:
        return {}
    if str(txt.get("encrypt", "")).lower() == "true":
        if not device_key:
            raise SonoffError("This switch needs its device key before it can be read.")
        return decrypt(device_key, data, txt.get("iv", ""))
    try:
        return json.loads(data)
    except ValueError:
        return {}


def find(near=""):
    """Switches on the network, for the settings screen."""
    out = []
    for dev_id, rec in browse().items():
        txt = rec["txt"]
        enc = str(txt.get("encrypt", "")).lower() == "true"
        out.append({"deviceid": dev_id, "host": rec["host"], "port": rec["port"],
                    "type": txt.get("type") or "", "mode": "lan" if enc else "diy"})
    if not out:
        # Normal eWeLink switches often don't answer the search, so look for their port instead.
        for ip in scan(near or _own_address()):
            out.append({"deviceid": "", "host": ip, "port": 8081, "type": "", "mode": "lan"})
    return sorted(out, key=lambda d: d["host"])


def _own_address():
    """This PC's address on the home network (no traffic is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.0.1", 9))
            return s.getsockname()[0]
    except OSError:
        return ""


# ---------- commands --------------------------------------------------------------------------

def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read().decode() or "{}"
    except urllib.error.HTTPError as err:
        raise SonoffError(f"The switch answered with an error ({err.code}).")
    except (urllib.error.URLError, socket.timeout, OSError) as err:
        raise Unreachable(f"Couldn't reach the switch ({getattr(err, 'reason', err)}). "
                          "Check its address and that it's powered.")
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as err:
        if err.code == 401:
            raise SonoffError("Tasmota refused the password.")
        raise SonoffError(f"The switch answered with an error ({err.code}).")
    except (urllib.error.URLError, socket.timeout, OSError) as err:
        raise SonoffError(f"Couldn't reach the switch ({getattr(err, 'reason', err)}).")
    except ValueError:
        return {}


ERRORS = {400: "The switch didn't understand the command. Check the device key.",
          401: "The switch refused the command. Check the device key.",
          403: "The switch refused the command (it may be busy). Try again.",
          404: "The switch says that isn't its device ID.",
          422: "The switch didn't accept that command."}


class Rejected(SonoffError):
    """The switch answered, but wouldn't take that command (error 400)."""


_th_style = set()      # switches that only take the TH-style command (see switch())


def _check(res):
    err = res.get("error", 0) if isinstance(res, dict) else 0
    if err == 400:
        raise Rejected(ERRORS[400])
    if err:
        raise SonoffError(ERRORS.get(err, f"The switch reported error {err}."))
    return res


def _base(dev):
    host = str(dev.get("host") or "").strip()
    if not host:
        raise SonoffError("Add the switch's address first (press Find).")
    return host


def _zeroconf(dev, path, data):
    host = _base(dev)
    port = int(dev.get("port") or 8081)
    body = {"sequence": str(int(time.time() * 1000)), "deviceid": str(dev.get("deviceid") or ""),
            "selfApikey": "123", "data": data}
    if dev.get("mode", "lan") == "lan":
        if not dev.get("device_key"):
            raise SonoffError("Add the switch's device key first.")
        body["data"], body["iv"] = encrypt(dev["device_key"], data)
        body["encrypt"] = True
    return _check(_post(f"http://{host}:{port}/zeroconf/{path}", body))


def _tasmota(dev, cmd):
    host = _base(dev)
    q = {"cmnd": cmd}
    if dev.get("username"):
        q["user"] = dev["username"]
        q["password"] = dev.get("device_key") or ""
    return _get(f"http://{host}/cm?" + urllib.parse.urlencode(q))


def scan(host, port=8081, timeout=0.5):
    """Addresses on the same network as `host` (x.y.z.1 to .254) with the switch port open."""
    from concurrent.futures import ThreadPoolExecutor

    parts = str(host or "").split(":")[0].split(".")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return []
    base = ".".join(parts[:3])

    def try_one(n):
        ip = f"{base}.{n}"
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                return ip
        except OSError:
            return None

    with ThreadPoolExecutor(64) as pool:
        return [ip for ip in pool.map(try_one, range(1, 255)) if ip]


def relocate(dev, scan_fn=None, browse_fn=None):
    """Where the switch is now, if it has moved and can be told apart. Else None."""
    old = str(dev.get("host") or "")
    rec = (browse_fn or (lambda: dict(_heard)))().get(str(dev.get("deviceid") or ""))
    if rec and rec.get("host") and rec["host"] != old:
        return rec["host"]
    port = int(dev.get("port") or 8081) if dev.get("mode", "lan") != "tasmota" else 80
    found = [ip for ip in (scan_fn or scan)(old, port) if ip != old]
    # Only follow it when there's no doubt: one other switch-like address on the network.
    return found[0] if len(found) == 1 else None


SEARCH_EVERY = 600     # look for a missing switch at most every 10 minutes
_last_search = {}


def following(fn):
    """Runs fn(dev, ...). If the switch can't be reached, looks for it at a new address
    (routers hand out new ones now and then), remembers it and tries again."""
    def run(dev, *a, **kw):
        try:
            return fn(dev, *a, **kw)
        except Unreachable:
            key = str(dev.get("deviceid") or dev.get("host"))
            if time.monotonic() - _last_search.get(key, -1e9) < SEARCH_EVERY:
                raise
            _last_search[key] = time.monotonic()
            new = relocate(dev)
            if not new:
                raise
            dev["host"] = new
            if moved_hook:
                try:
                    moved_hook(dev, new)
                except Exception:
                    pass
            return fn(dev, *a, **kw)
    run.__wrapped__ = fn
    return run


def switch(dev, on, outlet=""):
    """Turns the switch (or one channel of a multi-channel switch) on or off."""
    word = "on" if on else "off"
    mode = dev.get("mode", "lan")
    if mode == "tasmota":
        n = str(int(outlet) + 1) if str(outlet).isdigit() else ""
        _tasmota(dev, f"Power{n} {word.upper()}")
    elif str(outlet).isdigit():
        _zeroconf(dev, "switches", {"switches": [{"switch": word, "outlet": int(outlet)}]})
    else:
        key = str(dev.get("deviceid") or dev.get("host"))
        th = {"switch": word, "mainSwitch": word, "deviceType": "normal"}
        if key in _th_style:
            _zeroconf(dev, "switch", th)
        else:
            try:
                _zeroconf(dev, "switch", {"switch": word})
            except Rejected:
                # TH10/TH16 switches (temperature and humidity) refuse the plain command: they want
                # mainSwitch too, and deviceType "normal" (manual, not their own thermostat mode).
                _zeroconf(dev, "switch", th)
                _th_style.add(key)
    if not str(outlet).isdigit():
        _sent[str(dev.get("deviceid") or dev.get("host"))] = (on, time.time())
    return f"{dev.get('name') or 'Sonoff'}: {word}"


def state(dev, browse_fn=browse):
    """{"on": bool or None, "channels": [bool], "temperature": float, "humidity": float}."""
    mode = dev.get("mode", "lan")
    out = {"on": None}
    if mode == "tasmota":
        res = _tasmota(dev, "Status 11").get("StatusSTS") or {}
        powers = [k for k in sorted(res) if k.startswith("POWER")]
        out["channels"] = [res[k] == "ON" for k in powers]
        out["on"] = any(out["channels"]) if powers else None
        for k, v in res.items():
            if isinstance(v, dict):
                if "Temperature" in v:
                    out["temperature"] = v["Temperature"]
                if "Humidity" in v:
                    out["humidity"] = v["Humidity"]
        return out
    if mode == "diy":
        try:
            info = _zeroconf(dev, "info", {})
            data = info.get("data")
            data = json.loads(data) if isinstance(data, str) else (data or {})
            return _from_params(data)
        except SonoffError:
            pass
    dev_id = str(dev.get("deviceid") or "")
    if browse_fn is browse:
        host = dev.get("host")
        listen(host)        # a switch added since the recorder started: start hearing it now
        rec = _heard.get(dev_id)
        if rec is None or time.time() - rec.get("time", 0) > FRESH_SECONDS:
            # Ask it directly: the TH16 only says its temperature when asked (from port 5353).
            ask(host, since=time.time(), device=dev_id)
            rec = _heard.get(dev_id)
        if rec is None:
            rec = browse_fn().get(dev_id)
    else:
        rec = browse_fn().get(dev_id)
    sent = _sent.get(str(dev.get("deviceid") or dev.get("host")))
    if rec is not None:
        out = _from_params(txt_state(rec["txt"], dev.get("device_key")))
        if sent and sent[1] > rec.get("time", 0) + 1:
            out["on"] = sent[0]
        return out
    if sent:
        return {"on": sent[0], "guessed": True}
    if reachable(dev):
        # It's there, but it hasn't said whether it's on yet. It will when it's next switched.
        return {"on": None, "unknown": True}
    raise Unreachable("Couldn't reach the switch. Check its address and that it's powered.")


def reachable(dev, timeout=3):
    """True if the switch's local port answers."""
    try:
        with socket.create_connection((_base(dev), int(dev.get("port") or 8081)), timeout=timeout):
            return True
    except (OSError, SonoffError, ValueError):
        return False


def _from_params(p):
    out = {"on": None}
    if "switch" in p:
        out["on"] = p["switch"] == "on"
    if isinstance(p.get("switches"), list):
        chans = sorted(p["switches"], key=lambda s: s.get("outlet", 0))
        out["channels"] = [s.get("switch") == "on" for s in chans]
        if out["on"] is None:
            out["on"] = any(out["channels"])
    for k, name in (("currentTemperature", "temperature"), ("temperature", "temperature"),
                    ("currentHumidity", "humidity"), ("humidity", "humidity")):
        v = p.get(k)
        if v not in (None, "", "unavailable") and name not in out:
            try:
                out[name] = float(v)
            except (TypeError, ValueError):
                pass
    return out


switch = following(switch)
state = following(state)
