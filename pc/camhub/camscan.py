"""Settings > Cameras > Scan my network: looks round the home network for cameras to add.

Two ways at once, both only on the home network:
- a question to every device at once (WS-Discovery), which ONVIF cameras answer with their name;
- a knock on the ports cameras use for video, at each address next to this PC's own.

Only something that then answers like a camera (RTSP video, or ONVIF) is listed. No user names or
passwords are tried: the person types the login when adding a camera from the list.
"""
import logging
import re
import socket
import threading
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor

from .ptz import COMMON_PORTS, OnvifPtz
from .remote import is_private
from .upnp import local_ip_towards

log = logging.getLogger("camhub.camscan")

RTSP_PORTS = (554, 8554)
# Ports worth a knock because little else uses them. ONVIF on the common web ports (80, 8000...)
# is only looked for on devices already found another way.
ONVIF_PORTS = (8888, 8899, 2020)
WS_DISCOVERY = ("239.255.255.250", 3702)
MAX_NETWORKS = 3
WORKERS = 128


def _usable(ip):
    return bool(re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip or "")) and is_private(ip) \
        and not ip.startswith(("127.", "169.254."))


def hosts_in(config):
    """{address: camera name} for the cameras already set up."""
    out = {}
    for c in config.cameras:
        name = c.get("name") or c["id"]
        try:
            video = urllib.parse.urlparse(c.get("main_url") or "").hostname
        except ValueError:
            video = None
        for host in ((c.get("onvif") or {}).get("host"), video):
            if host:
                out[host] = name
    return out


def own_addresses():
    """This PC's addresses on home networks, the one it reaches the router with first."""
    ips = [local_ip_towards()]
    try:
        ips += [a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return list(dict.fromkeys(ip for ip in ips if _usable(ip)))


def networks(own, known=()):
    """The networks to look on, as "192.168.0": this PC's main one, any with a camera, then others."""
    order = own[:1] + [h for h in known if _usable(h)] + own[1:]
    return list(dict.fromkeys(ip.rsplit(".", 1)[0] for ip in order))[:MAX_NETWORKS]


def is_open(ip, port, timeout=1.0):
    try:
        socket.create_connection((ip, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def speaks_rtsp(ip, port, timeout=3.0):
    """Whether the port really is a video server, asked without any login."""
    try:
        with socket.create_connection((ip, port), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(f"OPTIONS rtsp://{ip}:{port}/ RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
            return s.recv(64).startswith(b"RTSP/")
    except OSError:
        return False


def onvif_port(ip, ports):
    """The first port that answers ONVIF's "what time is it", which needs no login. Else None."""
    for port in ports:
        if not is_open(ip, port):
            continue
        cam = OnvifPtz(ip, port, "", "")
        try:
            answer = cam._call(cam.device_url, "<tds:GetSystemDateAndTime/>", auth=False, timeout=3)
        except Exception:      # refused, or something else entirely lives on this port
            continue
        if "Envelope" in answer and "SystemDateAndTime" in answer:
            return port
    return None


def parse_answer(data, sender):
    """{"name", "model", "onvif_port"} from a WS-Discovery answer, or None if it isn't a camera
    (printers and PCs answer the same question)."""
    text = data.decode("utf-8", "replace")
    if "onvif" not in text.lower() or "ProbeMatch" not in text:
        return None

    def scope(kind):
        m = re.search(r"onvif://www\.onvif\.org/" + kind + r"/([^\s<]+)", text, re.I)
        return " ".join(urllib.parse.unquote(m.group(1)).split())[:40] if m else ""

    port = None
    for url in re.findall(r"http://[^\s<]+", text):
        try:
            u = urllib.parse.urlparse(url)
            if u.hostname == sender and "onvif" in u.path.lower():
                port = u.port or 80
                break
        except ValueError:
            continue
    return {"name": scope("name"), "model": scope("hardware"), "onvif_port": port}


def ask_everyone(own, wait=4.0):
    """{address: details} of the cameras that answer WS-Discovery on any of this PC's networks."""
    found = {}
    socks = []
    for ip in own:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            s.bind((ip, 0))
            s.settimeout(0.2)
            socks.append(s)
        except OSError:
            s.close()
    try:
        end = time.monotonic() + wait
        again = 0.0
        while socks and time.monotonic() < end:
            if time.monotonic() >= again:      # asked more than once, as Wi-Fi drops these easily
                again = time.monotonic() + 1.5
                for s in socks:
                    try:
                        s.sendto(_probe(), WS_DISCOVERY)
                    except OSError:
                        pass
            for s in socks:
                try:
                    data, (sender, _) = s.recvfrom(65535)
                except OSError:
                    continue
                got = parse_answer(data, sender) if _usable(sender) else None
                if got:
                    found[sender] = got
    finally:
        for s in socks:
            s.close()
    return found


def _probe():
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
            'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
            'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
            'xmlns:dn="http://www.onvif.org/ver10/network/wsdl"><e:Header>'
            f"<w:MessageID>uuid:{uuid.uuid4()}</w:MessageID>"
            "<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>"
            "<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>"
            "<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body>"
            "</e:Envelope>").encode()


class Scanner:
    """Runs one scan at a time in the background and remembers what the last one found."""

    def __init__(self, config):
        self.config = config
        self._lock = threading.Lock()
        self._state = {"running": False, "progress": 0, "found": [], "networks": [],
                       "finished": None, "error": None}

    def start(self):
        """Starts a scan, unless one is already going."""
        with self._lock:
            if self._state["running"]:
                return
            self._state = {"running": True, "progress": 0, "found": [], "networks": [],
                           "finished": None, "error": None}
        threading.Thread(target=self._run, name="camera-scan", daemon=True).start()

    def state(self):
        with self._lock:
            out = dict(self._state, found=[dict(f) for f in self._state["found"]])
        known = hosts_in(self.config)
        for f in out["found"]:
            f["added"] = known.get(f["ip"])
        out["found"].sort(key=lambda f: (bool(f["added"]), socket.inet_aton(f["ip"])))
        return out

    def _set(self, **values):
        with self._lock:
            self._state.update(values)

    def _run(self):
        error = None
        try:
            self._scan()
        except Exception:
            log.exception("The network scan stopped early")
            error = "The scan stopped early. Try again."
        self._set(running=False, progress=100, finished=time.time(), error=error)

    def _scan(self):
        known = hosts_in(self.config)
        own = own_addresses()
        nets = networks(own, known)
        self._set(networks=[f"{n}.1 to {n}.254" for n in nets])
        if not nets:
            raise RuntimeError("no home network")
        jobs = [(f"{n}.{i}", port) for n in nets for i in range(1, 255) for port in RTSP_PORTS + ONVIF_PORTS]
        done = 0
        ports = {}
        with ThreadPoolExecutor(1) as asker, ThreadPoolExecutor(WORKERS) as pool:
            asked = asker.submit(ask_everyone, own)
            for (ip, port), opened in zip(jobs, pool.map(lambda j: is_open(*j), jobs)):
                done += 1
                if done % 64 == 0:
                    self._set(progress=int(85 * done / len(jobs)))
                if opened:
                    ports.setdefault(ip, []).append(port)
            answered = asked.result()
            hosts = sorted(set(ports) | set(answered), key=socket.inet_aton)
            for n, _ in enumerate(pool.map(
                    lambda ip: self._look(ip, ports.get(ip, []), answered.get(ip), ip in known), hosts), 1):
                self._set(progress=85 + int(14 * n / len(hosts)))
        log.info("Looked on %s: %d camera(s) found", ", ".join(nets), len(self._state["found"]))

    def _look(self, ip, opened, answer, known):
        """Adds the device to the list if it answers like a camera."""
        details = answer or {}
        if known:
            # In use already, and many cameras allow only a few connections: leave it alone.
            rtsp, onvif = None, details.get("onvif_port")
        else:
            rtsp = next((p for p in RTSP_PORTS if p in opened and speaks_rtsp(ip, p)), None)
            onvif = details.get("onvif_port")
            if not onvif:
                onvif = onvif_port(ip, COMMON_PORTS if rtsp or answer else
                                   [p for p in ONVIF_PORTS if p in opened])
            if not (rtsp or onvif or answer):
                return
        found = {"ip": ip, "name": details.get("name", ""), "model": details.get("model", ""),
                 "rtsp_port": rtsp, "onvif_port": onvif}
        with self._lock:
            self._state["found"].append(found)


def add_routes(app, hub):
    scanner = Scanner(hub.config)

    @app.post("/api/cameras/scan")
    def start_scan():
        scanner.start()
        return scanner.state()

    @app.get("/api/cameras/scan")
    def scan_state():
        return scanner.state()
