"""Ring doorbell: doorbell presses and movement from a Ring account, as alerts, Who's been
entries and recordings.

Ring doorbells have no local video (no RTSP or ONVIF), so this goes through Ring's own servers
with the same unofficial web API the Ring phone app uses. It is OFF until you sign in under
Settings > Ring doorbell, and nothing else in A.S.D Home Security needs it: if Ring changes its
API or its servers are down, only the Ring alerts stop.

- Signing in: your Ring email and password (and the code Ring texts or emails you, or the one
  from your authenticator app) are sent to Ring once, straight from this PC. The password is
  never saved. Ring gives back a "refresh token", which is kept in ring/token.bin next to
  config.json, encrypted with Windows (DPAPI) so it can only be read on this PC by the
  recorder. Sign out (or remove "A.S.D Home Security" under Authorized Client Devices in the
  Ring app) to stop it.
- Events: the doorbell's history is checked every few seconds (Ring has no local push), so an
  alert comes a few seconds after the press. Each press or movement gets a picture from the
  doorbell, goes to the phone as an alert (movement follows home/away), can switch on smart
  home links, and adds the person to Who's been when the Who's been log is on. Someone at the
  door who isn't family is matched with visitors seen by the other cameras and on other days
  (smart.ring_look), and the alert says so: "Seen 3 times this week, also on Drive 2 min ago."
- Recordings: with a Ring Protect plan, Ring's video of each event is downloaded into the
  Recordings list (as the camera "ring-<id>") a minute or two after it ends.
- Live view: Ring's live video needs WebRTC through Ring's servers, which isn't built in.
  Instead a fresh picture can be taken at any time.

config.json, "ring":
  {"enabled": false, "email": "", "hardware_id": "...", "poll_seconds": 8,
   "ding_alerts": true, "motion_alerts": "away" | "always" | "never",
   "record": true, "log_people": true, "devices": {"<id>": {"use": true}}}
"""
import base64
import collections
import datetime
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

log = logging.getLogger("camhub.ring")

OAUTH_URL = "https://oauth.ring.com/oauth/token"
API_URL = "https://api.ring.com"
CLIENT_ID = "ring_official_android"
USER_AGENT = "android:com.ringapp"
API_VERSION = "11"
DEVICE_MODEL = "A.S.D Home Security"
TIMEOUT = 15

DEFAULT_RING = {
    "enabled": False,
    "email": "",
    "hardware_id": "",
    "poll_seconds": 8,
    "ding_alerts": True,
    "motion_alerts": "away",
    "record": True,
    "log_people": True,
    "devices": {},
}
MOTION_CHOICES = ("away", "always", "never")
DEVICE_LISTS = ("doorbots", "authorized_doorbots", "stickup_cams")
RECENT_KEEP = 40
PICS_KEEP = 300
# How long to keep trying to get an event's recording from Ring (it is ready after it ends).
RECORDING_WAIT = 15 * 60
RECORDING_RETRY = 45
DEVICES_EVERY = 1800


class RingError(Exception):
    """Ring answered with a problem (or couldn't be reached)."""


class RingAuthError(RingError):
    """Signing in failed, or the saved sign-in no longer works."""


class NeedCode(RingError):
    """Ring wants the two-step verification code. str() says where it was sent."""


def cam_id_of(device_id):
    return f"ring-{int(device_id)}"


def device_id_of(cam_id):
    m = re.match(r"^ring-(\d+)$", str(cam_id or ""))
    return int(m.group(1)) if m else None


def local_time(created_at):
    """Ring's UTC time ("2026-11-29T17:52:10.000Z") as this PC's local time, without a zone."""
    try:
        t = datetime.datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return datetime.datetime.now().replace(microsecond=0)
    if t.tzinfo is not None:
        t = t.astimezone().replace(tzinfo=None)
    return t.replace(microsecond=0)


# ---------- keeping the sign-in safe ---------------------------------------------------

def _dpapi(data, protect):
    """Windows' own encryption for this PC and account (the recorder runs as SYSTEM)."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    inp = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    desc = ctypes.c_wchar_p("A.S.D Home Security Ring sign-in") if protect else None
    # 1 = CRYPTPROTECT_UI_FORBIDDEN: never show anything on screen.
    if not fn(ctypes.byref(inp), desc, None, None, None, 1, ctypes.byref(out)):
        raise OSError("Windows couldn't " + ("protect" if protect else "read") + " the Ring sign-in")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


class TokenStore:
    """The Ring refresh token, encrypted with DPAPI on Windows. Elsewhere (development and
    tests) the file is only readable by the account running the recorder."""

    def __init__(self, path, windows=None):
        self.path = path
        self.windows = (sys.platform == "win32") if windows is None else windows
        self._lock = threading.Lock()

    def load(self):
        try:
            with open(self.path, "rb") as f:
                raw = f.read()
        except OSError:
            return None
        try:
            if raw.startswith(b"DPAPI1:"):
                raw = _dpapi(base64.b64decode(raw[7:]), protect=False)
            elif raw.startswith(b"PLAIN1:"):
                raw = base64.b64decode(raw[7:])
            else:
                return None
            token = json.loads(raw.decode("utf-8"))
            return token if isinstance(token, dict) and token.get("refresh_token") else None
        except (OSError, ValueError):
            log.warning("The saved Ring sign-in couldn't be read; sign in again under Settings > Ring doorbell")
            return None

    def save(self, token):
        data = json.dumps({k: token.get(k) for k in ("access_token", "refresh_token", "expires_at")}).encode()
        if self.windows:
            out = b"DPAPI1:" + base64.b64encode(_dpapi(data, protect=True))
        else:
            out = b"PLAIN1:" + base64.b64encode(data)
        with self._lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(out)
            os.replace(tmp, self.path)

    def clear(self):
        with self._lock:
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass


# ---------- talking to Ring ------------------------------------------------------------

class RingClient:
    """A small client for Ring's (unofficial) API, using only the standard library.

    token: {"access_token", "refresh_token", "expires_at"}. on_token is called with each new
    one: Ring gives a new refresh token every time, and the old one stops working."""

    def __init__(self, hardware_id, token=None, on_token=None, oauth_url=OAUTH_URL, api_url=API_URL,
                 opener=None):
        self.hardware_id = hardware_id
        self.token = dict(token or {})
        self.on_token = on_token
        self.oauth_url = oauth_url
        self.api_url = api_url.rstrip("/")
        self.opener = opener or urllib.request.build_opener()
        self.session_made = False
        self._lock = threading.RLock()

    # ---- signing in ----

    def _oauth(self, form, extra_headers=None):
        headers = {"User-Agent": USER_AGENT, "hardware_id": self.hardware_id, "2fa-support": "true",
                   "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
                   "Authorization": "Basic " + base64.b64encode(f"{CLIENT_ID}:".encode()).decode()}
        headers.update(extra_headers or {})
        req = urllib.request.Request(self.oauth_url, data=urllib.parse.urlencode(form).encode(),
                                     headers=headers, method="POST")
        try:
            with self.opener.open(req, timeout=TIMEOUT) as r:
                body = json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read().decode("utf-8") or "{}")
            except ValueError:
                body = {}
            if e.code == 412:
                state, where = body.get("tsv_state") or "", body.get("phone") or ""
                if state == "totp":
                    raise NeedCode("Enter the code from your authenticator app.")
                if where:
                    raise NeedCode(f"Ring has sent a code to {where}. Enter it here.")
                raise NeedCode("Ring has sent you a code by text or email. Enter it here.")
            if e.code == 429:
                raise RingAuthError("Ring says there have been too many tries. Wait a few minutes and try again.")
            if e.code == 400 and form.get("grant_type") == "password" and "2fa-code" in (extra_headers or {}):
                raise RingAuthError("That code wasn't right, or it's too old. Ask for a new one by signing in again.")
            if e.code in (400, 401):
                if form.get("grant_type") == "refresh_token":
                    raise RingAuthError("Ring has signed this PC out. Sign in again under Settings > Ring doorbell.")
                raise RingAuthError("Ring didn't accept that email and password.")
            raise RingError(f"Ring's sign-in answered {e.code}")
        except (urllib.error.URLError, OSError) as e:
            raise RingError(f"Couldn't reach Ring: {getattr(e, 'reason', e)}")
        if not body.get("access_token") or not body.get("refresh_token"):
            raise RingAuthError("Ring didn't sign in (no token came back).")
        token = {"access_token": body["access_token"], "refresh_token": body["refresh_token"],
                 "expires_at": time.time() + float(body.get("expires_in") or 3600) - 60}
        with self._lock:
            self.token = token
            self.session_made = False
        if self.on_token:
            self.on_token(token)
        return token

    def sign_in(self, email, password, code=None):
        """Raises NeedCode when Ring wants the verification code: call again with it."""
        form = {"grant_type": "password", "username": email, "password": password,
                "client_id": CLIENT_ID, "scope": "client"}
        extra = {"2fa-code": str(code).strip()} if code else None
        return self._oauth(form, extra)

    def refresh(self):
        rt = self.token.get("refresh_token")
        if not rt:
            raise RingAuthError("Not signed in to Ring.")
        return self._oauth({"grant_type": "refresh_token", "refresh_token": rt,
                            "client_id": CLIENT_ID, "scope": "client"})

    @property
    def signed_in(self):
        return bool(self.token.get("refresh_token"))

    # ---- the API ----

    def _send(self, method, path, params=None, body=None, raw=False, timeout=TIMEOUT):
        url = self.api_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"User-Agent": USER_AGENT, "hardware_id": self.hardware_id, "Accept": "*/*",
                   "Authorization": "Bearer " + str(self.token.get("access_token") or "")}
        data = None
        if body is not None or method in ("PUT", "POST"):
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with self.opener.open(req, timeout=timeout) as r:
            content = r.read()
        if raw:
            return content
        return json.loads(content.decode("utf-8")) if content.strip() else None

    def request(self, method, path, params=None, body=None, raw=False, timeout=TIMEOUT):
        with self._lock:
            if not self.signed_in:
                raise RingAuthError("Not signed in to Ring.")
            if time.time() >= float(self.token.get("expires_at") or 0):
                self.refresh()
        try:
            return self._send(method, path, params, body, raw, timeout)
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise RingError(f"Ring answered {e.code} for {path}") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise RingError(f"Couldn't reach Ring: {getattr(e, 'reason', e)}") from None
        # The access token was turned down: get a new one, and try once more.
        with self._lock:
            self.refresh()
        try:
            return self._send(method, path, params, body, raw, timeout)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RingAuthError("Ring has signed this PC out. Sign in again under Settings > Ring doorbell.")
            raise RingError(f"Ring answered {e.code} for {path}") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise RingError(f"Couldn't reach Ring: {getattr(e, 'reason', e)}") from None

    def make_session(self):
        """Tells Ring about this PC, which then shows in the Ring app's Authorized Client Devices."""
        self.request("POST", "/clients_api/session", body={"device": {
            "hardware_id": self.hardware_id, "os": "android",
            "metadata": {"api_version": API_VERSION, "device_model": DEVICE_MODEL}}})
        self.session_made = True

    def devices(self):
        """Doorbells and Ring cameras on the account: [{"id", "name", "kind", "battery", "shared"}]."""
        if not self.session_made:
            try:
                self.make_session()
            except RingAuthError:
                raise
            except RingError as e:
                log.info("Ring session: %s", e)
        data = self.request("GET", "/clients_api/ring_devices") or {}
        out = []
        for key in DEVICE_LISTS:
            for d in data.get(key) or []:
                if not isinstance(d, dict) or d.get("id") is None:
                    continue
                out.append({"id": int(d["id"]), "name": str(d.get("description") or "Ring doorbell")[:60],
                            "kind": str(d.get("kind") or ""), "doorbell": key != "stickup_cams",
                            "battery": d.get("battery_life"), "shared": key == "authorized_doorbots"})
        return out

    def history(self, device_id, limit=10):
        rows = self.request("GET", f"/clients_api/doorbots/{int(device_id)}/history", params={"limit": limit})
        return [r for r in rows or [] if isinstance(r, dict) and r.get("id") is not None]

    def snapshot(self, device_id, fresh=True, wait=3.0):
        """The doorbell's latest picture (JPEG bytes), asking for a new one first when fresh."""
        did = int(device_id)
        if fresh:
            asked = time.time()
            try:
                self.request("POST", "/clients_api/snapshots/timestamps", body={"doorbot_ids": [did]})
                deadline = asked + wait
                while time.time() < deadline:
                    time.sleep(1.0)
                    r = self.request("POST", "/clients_api/snapshots/timestamps", body={"doorbot_ids": [did]})
                    stamps = (r or {}).get("timestamps") or []
                    if stamps and float(stamps[0].get("timestamp") or 0) / 1000 >= asked - 1:
                        break
            except RingAuthError:
                raise
            except RingError as e:
                log.info("Ring snapshot request: %s", e)
        try:
            data = self.request("GET", f"/clients_api/snapshots/image/{did}", raw=True)
        except RingAuthError:
            raise
        except RingError as e:
            log.info("Ring snapshot: %s", e)
            return None
        return data if data and data[:2] == b"\xff\xd8" else None

    def recording_url(self, ding_id):
        """Where to download an event's video, or None while Ring is still making it (or without
        a Ring Protect plan)."""
        for path, params in ((f"/clients_api/dings/{int(ding_id)}/share/play", None),
                             (f"/clients_api/dings/{int(ding_id)}/recording", {"disable_redirect": "true"})):
            try:
                r = self.request("GET", path, params=params)
            except RingAuthError:
                raise
            except RingError:
                continue
            url = (r or {}).get("url") if isinstance(r, dict) else None
            if url and str(url).startswith("https://"):
                return url
        return None

    def download(self, url, timeout=180):
        """The video itself, from Ring's file store (a signed link, so no sign-in is sent)."""
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with self.opener.open(req, timeout=timeout) as r:
                return r.read()
        except (urllib.error.URLError, OSError) as e:
            raise RingError(f"Couldn't download the Ring video: {getattr(e, 'reason', e)}") from None


# ---------- the doorbell watcher -------------------------------------------------------

def clean_settings(body, current):
    out = dict(DEFAULT_RING)
    out.update(current or {})
    body = body if isinstance(body, dict) else {}
    for k in ("enabled", "ding_alerts", "record", "log_people"):
        if k in body:
            out[k] = bool(body[k])
    if body.get("motion_alerts") in MOTION_CHOICES:
        out["motion_alerts"] = body["motion_alerts"]
    if "poll_seconds" in body:
        try:
            out["poll_seconds"] = max(4, min(60, int(body["poll_seconds"])))
        except (TypeError, ValueError):
            pass
    if isinstance(body.get("devices"), dict):
        devs = dict(out.get("devices") or {})
        for k, v in body["devices"].items():
            if re.match(r"^\d{1,20}$", str(k)) and isinstance(v, dict):
                devs[str(k)] = {"use": bool(v.get("use", True))}
        out["devices"] = devs
    return out


class RingDoorbell:
    """Signs in, watches the doorbells for presses and movement, and turns each into an alert,
    a Who's been entry and a recording. Runs in its own threads; nothing waits on Ring."""

    def __init__(self, hub, client_factory=None, start_threads=True, clock=time.time):
        self.hub = hub
        self.config = hub.config
        self.events = hub.events
        self.folder = os.path.join(os.path.dirname(self.config.path), "ring")
        self.pics = os.path.join(self.folder, "pics")
        self.tokens = TokenStore(os.path.join(self.folder, "token.bin"))
        self.clock = clock
        self._threads = start_threads
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._jobs = queue.Queue(maxsize=50)
        self._pending = []          # recordings still being made by Ring: [next try, first try, job]
        self.devices = []
        self._devices_at = 0.0
        self.last_seen = {}         # device id -> newest event id handled
        self.recent = collections.deque(maxlen=RECENT_KEEP)
        self.state = {"state": "off", "message": "Not signed in.", "checked": None}
        self._problem = False
        self._started = False
        s = self.config.data.get("ring")
        s = clean_settings({}, s if isinstance(s, dict) else {})
        if not s.get("hardware_id"):
            # Stays the same for this PC, so Ring lists it once under Authorized Client Devices.
            s["hardware_id"] = str(uuid.uuid4())
        self.config.data["ring"] = s
        factory = client_factory or (lambda **kw: RingClient(**kw))
        self.client = factory(hardware_id=s["hardware_id"], token=self.tokens.load(), on_token=self._token_changed)
        self._load_recent()

    # ---- settings ----

    @property
    def settings(self):
        return self.config.data["ring"]

    def _token_changed(self, token):
        try:
            self.tokens.save(token)
        except OSError:
            log.exception("Couldn't save the Ring sign-in")

    def update_settings(self, body):
        with self._lock:
            self.config.data["ring"] = clean_settings(body, self.settings)
            self.config.save()
        self._wake.set()
        return self.public()

    def device_on(self, device_id):
        return bool((self.settings.get("devices") or {}).get(str(device_id), {}).get("use", True))

    def camera_list(self):
        """Ring doorbells as cameras, for names in the Recordings list and filters."""
        return [{"id": cam_id_of(d["id"]), "name": d["name"], "ring": True}
                for d in self.devices if self.device_on(d["id"])]

    def public(self):
        s = self.settings
        with self._lock:
            return {"settings": {k: s.get(k) for k in ("enabled", "email", "poll_seconds", "ding_alerts",
                                                      "motion_alerts", "record", "log_people", "devices")},
                    "signed_in": self.client.signed_in, "status": dict(self.state),
                    "devices": [dict(d, use=self.device_on(d["id"]), camera=cam_id_of(d["id"]))
                                for d in self.devices],
                    "recent": list(self.recent)}

    # ---- signing in and out ----

    def sign_in(self, email, password, code=None):
        email = str(email or "").strip()[:200]
        if not email or not password:
            raise RingAuthError("Enter the email and password you use for the Ring app.")
        self.client.sign_in(email, str(password), code or None)
        with self._lock:
            self.config.data["ring"]["email"] = email
            self.config.data["ring"]["enabled"] = True
            self.config.save()
        self._devices_at = 0.0
        self.last_seen = {}
        self._clear_problem()
        try:
            self.refresh_devices()
            n = sum(1 for d in self.devices if self.device_on(d["id"]))
            self._set_state("ok", f"Signed in. Watching {n} Ring device{'s' if n != 1 else ''}." if n else
                            "Signed in, but no Ring doorbells were found on the account.")
        except RingError as e:
            self._set_state("error", f"Signed in, but the doorbells couldn't be listed yet: {e}")
        log.info("Signed in to Ring (%d device(s))", len(self.devices))
        self._wake.set()
        return self.public()

    def sign_out(self):
        self.tokens.clear()
        self.client.token = {}
        self.client.session_made = False
        with self._lock:
            self.devices = []
            self.config.data["ring"]["enabled"] = False
            self.config.save()
        self._clear_problem()
        self._set_state("off", "Not signed in.")
        log.info("Signed out of Ring")
        return self.public()

    # ---- running ----

    def start(self):
        if self._started or not self._threads:
            return
        self._started = True
        threading.Thread(target=self._poll_loop, name="ring-poll", daemon=True).start()
        threading.Thread(target=self._job_loop, name="ring-events", daemon=True).start()
        threading.Thread(target=self._recording_loop, name="ring-recordings", daemon=True).start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def active(self):
        return bool(self.settings.get("enabled")) and self.client.signed_in

    def _set_state(self, state, message):
        with self._lock:
            self.state = {"state": state, "message": message,
                          "checked": datetime.datetime.now().isoformat(timespec="seconds")}

    def _raise_problem(self, message):
        self._set_state("signed_out", message)
        if self._problem:
            return
        self._problem = True
        self.events.publish({"type": "health", "state": "problem", "key": "ring", "kind": "ring_signin",
                             "title": "Ring doorbell alerts have stopped", "message": message})

    def _clear_problem(self):
        if not self._problem:
            return
        self._problem = False
        self.events.publish({"type": "health", "state": "cleared", "key": "ring", "kind": "ring_signin",
                             "title": "Ring doorbell alerts are back", "message": "Signed in to Ring again."})

    def _poll_loop(self):
        while not self._stop.is_set():
            wait = max(4, int(self.settings.get("poll_seconds") or 8))
            try:
                if self.active():
                    self.poll_once()
                elif self.client.signed_in:
                    self._set_state("paused", "Signed in, but switched off.")
                else:
                    self._set_state("off", "Not signed in.")
            except RingAuthError as e:
                self._raise_problem(str(e))
                wait = 300
            except RingError as e:
                # Ring's servers or the internet: keep trying, a little less often.
                self._set_state("error", str(e))
                wait = 30
            except Exception:
                log.exception("Ring check failed")
                wait = 30
            self._wake.wait(wait)
            self._wake.clear()

    def refresh_devices(self):
        devs = self.client.devices()
        with self._lock:
            self.devices = devs
            self._devices_at = self.clock()

    def poll_once(self):
        """Checks each doorbell's history for new presses and movement."""
        if not self.devices or self.clock() - self._devices_at > DEVICES_EVERY:
            self.refresh_devices()
        found = 0
        for d in list(self.devices):
            if not self.device_on(d["id"]):
                continue
            rows = self.client.history(d["id"], limit=8)
            newest = max((int(r["id"]) for r in rows), default=0)
            last = self.last_seen.get(d["id"])
            self.last_seen[d["id"]] = max(newest, last or 0)
            if last is None:
                continue        # first look after starting: only what happens from now on
            for r in sorted(rows, key=lambda r: int(r["id"])):
                if int(r["id"]) <= last or r.get("kind") not in ("ding", "motion"):
                    continue
                when = local_time(r.get("created_at"))
                if (datetime.datetime.now() - when).total_seconds() > 600:
                    continue    # an old one Ring has only just shown
                found += 1
                self._queue(self.handle_event, d, r)
        self._clear_problem()
        n = sum(1 for d in self.devices if self.device_on(d["id"]))
        self._set_state("ok", f"Watching {n} Ring device{'s' if n != 1 else ''}." if n else
                        "Signed in, but no Ring doorbells were found on the account.")
        return found

    def _queue(self, fn, *args):
        if not self._threads:
            fn(*args)
            return
        try:
            self._jobs.put_nowait((fn, args))
        except queue.Full:
            log.warning("Ring events are backing up; skipped one")

    def _job_loop(self):
        while not self._stop.is_set():
            try:
                fn, args = self._jobs.get(timeout=5)
            except queue.Empty:
                continue
            try:
                fn(*args)
            except Exception:
                log.exception("Ring event failed")

    # ---- one press or movement ----

    def _save_pic(self, jpeg):
        if not jpeg:
            return None
        os.makedirs(self.pics, exist_ok=True)
        name = f"r{int(time.time() * 1000)}{os.urandom(3).hex()}.jpg"
        with open(os.path.join(self.pics, name), "wb") as f:
            f.write(jpeg)
        try:
            files = sorted(os.listdir(self.pics))
            for old in files[:-PICS_KEEP]:
                os.remove(os.path.join(self.pics, old))
        except OSError:
            pass
        return name

    def pic_path(self, name):
        if not re.match(r"^r[0-9a-f]+\.jpg$", str(name or "")):
            return None
        p = os.path.join(self.pics, name)
        return p if os.path.isfile(p) else None

    def handle_event(self, dev, r):
        kind = r.get("kind")
        ding = kind == "ding"
        cv = r.get("cv_properties") or {}
        person = ding or bool(cv.get("person_detected")) or r.get("detection_type") == "human"
        when = local_time(r.get("created_at"))
        name = dev["name"]
        cam = cam_id_of(dev["id"])
        try:
            jpeg = self.client.snapshot(dev["id"], fresh=True)
        except RingError:
            jpeg = None
        pic = self._save_pic(jpeg)
        s = self.settings
        if ding:
            title, message = f"{name}: someone's at the door", f"The doorbell was pressed at {when:%H:%M}."
            alert = bool(s.get("ding_alerts", True))
        else:
            title = f"{name}: {'person' if person else 'movement'}"
            message = f"{'Someone' if person else 'Movement'} at the door at {when:%H:%M}."
            mode = s.get("motion_alerts") or "away"
            if mode == "never":
                alert = False
            elif mode == "always":
                alert = True
            else:
                presence = getattr(self.hub, "presence", None)
                alert = presence.should_alert({"type": "clip_started", "person": person}) \
                    if presence is not None else True
        family = None
        if not ding and person:
            # Family at the door stays quiet when "only alert for people it doesn't recognise" is on.
            smart = getattr(self.hub, "smart", None)
            try:
                family = smart.family_in_picture(jpeg) if smart is not None else None
            except Exception:
                log.exception("Couldn't check the doorbell picture for family")
            if family:
                title, message, alert = f"{name}: {family}", f"{family} at the door at {when:%H:%M}.", False
        look, seen_extra = None, {}
        if person and not family:
            # The same stranger on the doorbell and the other cameras, and on other days.
            smart = getattr(self.hub, "smart", None)
            try:
                look = smart.ring_look(jpeg, cam, name, when, f"ring-{r['id']}") if smart is not None else None
            except Exception:
                log.exception("Couldn't match the doorbell visitor with earlier visits")
            seen = (look or {}).get("seen")
            if seen:
                from .smart import seen_text
                message = f"{message} {seen_text(seen)}".strip()
                seen_extra = {"seen_times": seen["times"], "seen_cameras": seen["cameras"],
                              **({"visitor": seen["visitor"]} if seen.get("visitor") else {}),
                              **({"log_group": seen["group"]} if seen.get("group") else {})}
                vs = smart.settings.get("visitors") or {}
                vis = look.get("visitor")
                if not ding and vis and not vis.get("regular") and smart.visitors_on() and \
                        smart.visitors.visits_within(vis, vs.get("days", 7)) >= vs.get("visits", 3):
                    title = f"{name}: returning stranger"
                    seen_extra.update(returning=True, visits=smart.visitors.visits_within(vis, vs.get("days", 7)))
        event = {"type": "doorbell" if ding else "doorbell_motion", "smart": True, "ring": True,
                 "camera": cam, "camera_name": name, "time": when.isoformat(), "title": title,
                 "message": message, "person": person, "alert": alert, "ring_event": str(r["id"]),
                 **({"family": True, "known_people": [family]} if family else {}), **seen_extra,
                 "picture": f"/api/ring/pics/{pic}" if pic else None}
        log.info("[%s] %s", cam, title)
        self.events.publish(event)
        rec = {k: event.get(k) for k in ("type", "camera", "camera_name", "time", "title", "message",
                                          "picture", "alert", "ring_event")}
        rec["clip"] = None
        with self._lock:
            self.recent.appendleft(rec)
        self._save_recent()
        want_clip = bool(s.get("record", True)) and (r.get("recording") or {}).get("status") != "deleted"
        job = {"dev": dev, "row": r, "when": when, "person": person, "jpeg": jpeg, "rec": rec,
               "visitor": (look or {}).get("visitor")}
        if want_clip:
            with self._lock:
                first = self.clock() + 40
                self._pending.append([first, first, job])
        else:
            self._log_person(job, None)
        return event

    # ---- Who's been ----

    def _log_person(self, job, clip_id):
        smart = getattr(self.hub, "smart", None)
        if smart is None or not self.settings.get("log_people", True) or not job.get("jpeg"):
            return
        try:
            if not smart.log_people_on():
                return
            import cv2
            import numpy as np
            img = cv2.imdecode(np.frombuffer(job["jpeg"], np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                return
            key = f"ring-{job['row']['id']}"
            vis = job.get("visitor")
            if vis is not None and clip_id:
                smart.visitors.set_clip(key, clip_id)
            entry = {"time": job["when"].isoformat(), "camera": cam_id_of(job["dev"]["id"]),
                     "camera_name": job["dev"]["name"], "clip": clip_id, "visit": key,
                     "visitor_id": vis["id"] if vis else None,
                     "visitor_label": (vis.get("label") or None) if vis else None}
            from . import faces as facemod
            face = smart.engine.largest_face(img) if smart.engine.available else None
            if face is not None and face["size"] >= facemod.MIN_FACE_PX * 0.8:
                entry.update(face=face["feature"], face_crop=face["crop"], face_size=face["size"])
                strict = ((smart.settings.get("faces") or {}).get("strictness")) or "normal"
                who, _ = smart.store.match_face(face["feature"], facemod.FACE_MATCH.get(strict, facemod.FACE_MATCH["normal"]))
                if who is not None:
                    entry.update(person_id=who["id"], person_name=who.get("name"), by="face")
            detector = getattr(self.hub, "detector", None)
            if getattr(detector, "available", False):
                people = [o for o in detector.detect_objects(img, 0.5, 0.35) if o[0] == "person"]
                if people:
                    _, _, box = max(people, key=lambda o: (o[2][2] - o[2][0]) * (o[2][3] - o[2][1]))
                    h, w = img.shape[:2]
                    x1, y1 = int(box[0] * w), int(box[1] * h)
                    x2, y2 = int(box[2] * w), int(box[3] * h)
                    crop = img[max(0, y1):y2, max(0, x1):x2]
                    if crop.size:
                        ok, enc = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 88])
                        if ok:
                            entry["body_crop"] = enc.tobytes()
                    if smart.body_engine.available:
                        obs = smart.body_engine.describe(img, box)
                        if obs is not None:
                            entry.update(body=obs["feature"], clothes=obs.get("clothes"), night=obs.get("night"))
            if entry.get("face") is None and entry.get("body_crop") is None:
                return          # nobody to be seen in the picture
            smart.log.submit(smart.log.add_person, entry)
        except Exception:
            log.exception("Couldn't add the Ring visitor to Who's been")

    # ---- recordings ----

    def _recording_loop(self):
        while not self._stop.is_set():
            self.recordings_once()
            self._stop.wait(5)

    def recordings_once(self):
        """Tries the events whose recording should be ready by now. Ring makes the video after the
        event ends, so each is tried every RECORDING_RETRY seconds for up to RECORDING_WAIT."""
        now = self.clock()
        with self._lock:
            due = [p for p in self._pending if p[0] <= now]
        for p in due:
            job = p[2]
            try:
                clip = self.fetch_recording(job)
            except RingAuthError:
                return
            except RingError as e:
                log.info("Ring recording %s: %s", job["row"]["id"], e)
                clip = None
            if clip or now - p[1] >= RECORDING_WAIT:
                with self._lock:
                    if p in self._pending:
                        self._pending.remove(p)
                if not clip:
                    log.info("No recording from Ring for event %s (a Ring Protect plan is needed)", job["row"]["id"])
                self._log_person(job, clip)
            else:
                p[0] = now + RECORDING_RETRY

    def fetch_recording(self, job):
        url = self.client.recording_url(job["row"]["id"])
        if not url:
            return None
        data = self.client.download(url)
        if not data or len(data) < 1000:
            return None
        storage = self.hub.storage
        cam = cam_id_of(job["dev"]["id"])
        clip_id, base = storage.new_clip_paths(cam, job["when"])
        with open(base + ".mp4.part", "wb") as f:
            f.write(data)
        os.replace(base + ".mp4.part", base + ".mp4")
        if job.get("jpeg"):
            with open(base + ".jpg", "wb") as f:
                f.write(job["jpeg"])
        meta = {"id": clip_id, "camera": cam, "start": job["when"].isoformat(timespec="seconds"),
                "duration": job["row"].get("duration"), "person": bool(job["person"]),
                "trigger": "doorbell" if job["row"].get("kind") == "ding" else "motion",
                "source": "ring", "ring_event": str(job["row"]["id"])}
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(meta, f)
        log.info("Saved Ring recording %s", clip_id)
        with self._lock:
            job["rec"]["clip"] = clip_id
        self._save_recent()
        self.events.publish({"type": "clip_saved", "camera": cam, "clip": clip_id, "meta": meta})
        return clip_id

    # ---- pictures on demand ----

    def take_picture(self, device_id):
        if not any(d["id"] == int(device_id) for d in self.devices):
            raise RingError("No such Ring device")
        jpeg = self.client.snapshot(device_id, fresh=True, wait=6.0)
        if not jpeg:
            raise RingError("The doorbell didn't send a picture. Battery doorbells only take one every few "
                            "minutes unless they're wired.")
        return self._save_pic(jpeg)

    # ---- remembering recent events across restarts ----

    def _recent_path(self):
        return os.path.join(self.folder, "recent.json")

    def _load_recent(self):
        try:
            with open(self._recent_path(), encoding="utf-8") as f:
                items = json.load(f)
            if isinstance(items, list):
                self.recent.extend(i for i in items[:RECENT_KEEP] if isinstance(i, dict))
        except (OSError, ValueError):
            pass

    def _save_recent(self):
        try:
            os.makedirs(self.folder, exist_ok=True)
            with self._lock:
                data = json.dumps(list(self.recent))
            tmp = self._recent_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, self._recent_path())
        except OSError:
            pass


# ---------- web routes ------------------------------------------------------------------

def add_ring_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse

    ring = hub.ring
    tries = {"n": 0, "since": 0.0}

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    @app.get("/api/ring")
    def get_ring():
        return ring.public()

    @app.put("/api/ring")
    async def put_ring(request: Request):
        return ring.update_settings(await body_of(request))

    @app.post("/api/ring/signin")
    async def sign_in(request: Request):
        """Body: {"email", "password", "code" (when Ring asked for one)}. The password is passed
        to Ring and forgotten."""
        body = await body_of(request)
        now = time.time()
        if now - tries["since"] > 900:
            tries.update(n=0, since=now)
        tries["n"] += 1
        if tries["n"] > 10:
            return {"ok": False, "message": "Too many tries. Wait 15 minutes, then try again."}
        try:
            res = await asyncio.to_thread(ring.sign_in, body.get("email"), body.get("password"), body.get("code"))
            return dict(res, ok=True)
        except NeedCode as e:
            return {"ok": False, "need_code": True, "message": str(e)}
        except RingError as e:
            return {"ok": False, "message": str(e)}

    @app.post("/api/ring/signout")
    def sign_out():
        return ring.sign_out()

    @app.post("/api/ring/devices/{device_id}/picture")
    async def picture(device_id: int):
        try:
            name = await asyncio.to_thread(ring.take_picture, device_id)
            return {"ok": True, "picture": f"/api/ring/pics/{name}"}
        except RingError as e:
            return {"ok": False, "message": str(e)}

    @app.get("/api/ring/pics/{name}")
    def pic(name: str):
        p = ring.pic_path(name)
        if not p:
            raise HTTPException(404, "Not found")
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
