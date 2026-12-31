"""The three Samsung TV apps: Home Security, Weather and the Beer Fridge, made for a TV remote.

- The apps themselves (static/tvapp.js, with tvweather.js and tvfridge.js) live on this PC. A Samsung app file (.wgt) holds
  only a small start page that loads it from here, so the TV apps update along with the PC and the
  file only needs installing once. Any TV's web browser can use the same thing at /tv/home,
  /tv/weather and /tv/fridge.
- Linking a TV: the TV shows a six-figure code, and someone signed in types it into Settings >
  Away from home and TV. The TV then gets a key of its own, which can be taken away again there. Only a
  fingerprint of the key is kept (guard/tvs.json), tied to the sign-in secret, so changing the
  password unlinks every TV, as it signs out everything else.
- With its key a TV can look, not change: /tv/app/<key>/<path> is answered as /api/<path>, but only
  for the reads listed in ALLOWED (and asking the bartender a question).
- The .wgt files are made on request, with this PC's address already in them (package()). Samsung
  TVs only install apps signed for that TV, which the install tool does on the user's PC.
"""
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import threading
import time
import zipfile
from xml.sax.saxutils import escape

log = logging.getLogger("camhub.tvapps")

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PREFIX = "/tv/app/"
CODE_LIFE = 15 * 60          # seconds a code on the TV works for
MAX_WAITING = 20             # TVs waiting to be linked at once
MAX_WAITING_PER_IP = 4
MAX_TVS = 20
SEEN_EVERY = 300             # seconds between saving when a TV was last used

APPS = {
    # The package ids are ten letters, as Samsung wants, and must never change: a TV sees another id
    # as another app.
    "home": {"name": "A.S.D Home Security", "file": "HomeSecurityTV.wgt", "package": "AsdHomeSec",
             "title": "HomeSecurity", "icon": "tv-icon-home.png",
             "text": "Your cameras, recordings and alerts on the TV."},
    "weather": {"name": "A.S.D Weather", "file": "WeatherTV.wgt", "package": "AsdWeather",
                "title": "Weather", "icon": "tv-icon-weather.png",
                "text": "The garden's own weather station on the TV."},
    "fridge": {"name": "A.S.D Beer Fridge", "file": "BeerFridgeTV.wgt", "package": "AsdBeerFrg",
               "title": "BeerFridge", "icon": "tv-icon-fridge.png",
               "text": "The most sophisticated fridge in Lancashire. Ask him."},
}
WGT_VERSION = "1.0.1"        # raise when the start page or config.xml below changes

_ID = r"[A-Za-z0-9_\-]+"
_PIC = r"[A-Za-z0-9_\-]+(\.[A-Za-z0-9]+)?"
ALLOWED = [(m, re.compile(p)) for m, p in [
    ("GET", r"status"), ("GET", r"home"), ("GET", r"days"), ("GET", r"clips"),
    ("GET", rf"cameras/{_ID}/(live\.mjpg|snapshot\.jpg)"),
    ("GET", rf"clips/{_ID}/(video|thumb)"),
    ("GET", rf"(smart|ring|doors|wildlife)/pics/{_PIC}"),
    ("GET", r"weather/full"), ("GET", r"skylapse/\d{4}-\d\d-\d\d/(video|picture\.jpg)"),
    ("GET", r"fridgeapp"), ("GET", r"fridgeapp/history"), ("GET", r"fridgeapp/ask"),
    ("POST", r"fridgeapp/ask"), ("GET", rf"fridgeapp/ask/{_ID}"),
]]


def allowed(method, path):
    """Whether a linked TV may ask for this (path is what follows /api/)."""
    method = "GET" if method == "HEAD" else method
    return any(m == method and p.fullmatch(path) for m, p in ALLOWED)


class TvApps:
    def __init__(self, hub, clock=time.time):
        self.hub = hub
        self.clock = clock
        self._path = os.path.join(os.path.dirname(os.path.abspath(hub.config.path)), "guard", "tvs.json")
        self._lock = threading.RLock()
        self._saved_seen = {}
        self.waiting = {}         # request id -> {"code", "app", "ip", "at", "key"}
        self.tvs = self._load()   # [{"id", "app", "mark", "added", "seen"}]

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                d = json.load(f)
            return [t for t in d.get("tvs", []) if isinstance(t, dict) and t.get("id") and t.get("mark")]
        except (OSError, ValueError, AttributeError):
            return []

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"tvs": self.tvs}, f)
            os.replace(tmp, self._path)
        except OSError as e:
            log.warning("Couldn't save the linked TVs: %s", e)

    def _mark(self, key):
        return hmac.new(self.hub.config.server["secret"].encode(), key.encode(), hashlib.sha256).hexdigest()

    # ---- linking ----

    def _tidy(self):
        now = self.clock()
        for rid in [r for r, w in self.waiting.items() if now - w["at"] > CODE_LIFE]:
            del self.waiting[rid]

    def ask_to_link(self, app, ip):
        """A TV asks to be linked: a request id only it knows, and the code it shows."""
        with self._lock:
            self._tidy()
            mine = [r for r, w in self.waiting.items() if w["ip"] == ip]      # oldest first
            for r in mine[:max(0, len(mine) - MAX_WAITING_PER_IP + 1)]:
                del self.waiting[r]
            if len(self.waiting) >= MAX_WAITING:
                return None
            used = {w["code"] for w in self.waiting.values()}
            while True:
                code = f"{secrets.randbelow(10 ** 6):06d}"
                if code not in used:
                    break
            rid = secrets.token_urlsafe(24)
            self.waiting[rid] = {"code": code, "app": app if app in APPS else "home", "ip": ip,
                                 "at": self.clock(), "key": None}
            return {"id": rid, "code": code, "seconds": CODE_LIFE}

    def link_state(self, rid):
        with self._lock:
            self._tidy()
            w = self.waiting.get(rid)
            if w is None:
                return {"state": "gone"}
            if w["key"] is None:
                return {"state": "waiting"}
            del self.waiting[rid]         # the key is handed over once
            return {"state": "linked", "key": w["key"]}

    def approve(self, code):
        """Someone signed in typed the code. Returns the TV, or None for a wrong or old code."""
        code = re.sub(r"\D", "", str(code or ""))
        with self._lock:
            self._tidy()
            w = next((w for w in self.waiting.values() if w["code"] == code and w["key"] is None), None)
            if w is None:
                return None
            if len(self.tvs) >= MAX_TVS:
                raise ValueError(f"{MAX_TVS} TVs are linked already. Remove one first.")
            key = secrets.token_urlsafe(32)
            now = int(self.clock())
            tv = {"id": secrets.token_hex(6), "app": w["app"], "mark": self._mark(key), "added": now, "seen": now}
            self.tvs.append(tv)
            self._save()
            w["key"] = key
            log.info("A TV was linked (%s)", APPS[w["app"]]["name"])
            return self._public(tv)

    def check(self, key):
        mark = self._mark(key)
        with self._lock:
            tv = next((t for t in self.tvs if hmac.compare_digest(t["mark"], mark)), None)
            if tv is None:
                return False
            now = int(self.clock())
            if now - int(tv.get("seen") or 0) > SEEN_EVERY:
                tv["seen"] = now
                self._save()
            return True

    def remove(self, tv_id):
        with self._lock:
            left = [t for t in self.tvs if t["id"] != tv_id]
            if len(left) == len(self.tvs):
                return False
            self.tvs = left
            self._save()
            return True

    @staticmethod
    def _public(tv):
        return {"id": tv["id"], "app": tv.get("app"), "name": APPS.get(tv.get("app"), APPS["home"])["name"],
                "added": tv.get("added"), "seen": tv.get("seen")}

    def listing(self):
        with self._lock:
            return [self._public(t) for t in self.tvs]

    # ---- where a TV's request really goes ----

    def resolve(self, method, path):
        """/tv/app/<key>/<path> as (status, the /api/ path): 200, 401 (not linked) or 403 (not for TVs)."""
        key, _, rest = path[len(PREFIX):].partition("/")
        if not key or not self.check(key):
            return 401, None
        if not allowed(method, rest):
            return 403, None
        return 200, "/api/" + rest

    # ---- the Samsung app files ----

    def address(self):
        """This PC's address on the home network, as the TV will use it."""
        from .tv import lan_ip
        s = self.hub.config.server
        ip = lan_ip()
        if not ip:
            return ""
        scheme = "https" if s.get("https_cert") and s.get("https_key") else "http"
        port = int(s.get("port") or 8080)
        return f"{scheme}://{ip}" + ("" if port == (443 if scheme == "https" else 80) else f":{port}")


def config_xml(app):
    a = APPS[app]
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<widget xmlns="http://www.w3.org/ns/widgets" xmlns:tizen="http://tizen.org/ns/widgets" id="http://asdhomesecurity/{a['title']}" version="{WGT_VERSION}" viewmodes="maximized">
    <access origin="*" subdomains="true"></access>
    <tizen:application id="{a['package']}.{a['title']}" package="{a['package']}" required_version="3.0"/>
    <content src="index.html"/>
    <description>{escape(a['text'])}</description>
    <feature name="http://tizen.org/feature/screen.size.normal.1080.1920"/>
    <icon src="icon.png"/>
    <name>{escape(a['name'])}</name>
    <tizen:privilege name="http://tizen.org/privilege/internet"/>
    <tizen:privilege name="http://tizen.org/privilege/tv.inputdevice"/>
    <tizen:profile name="tv-samsung"/>
    <tizen:setting screen-orientation="landscape" context-menu="disable" background-support="disable" encryption="disable" install-location="auto" hwkey-event="enable"/>
</widget>
"""


def package(app, address):
    """The .wgt for one app: a zip of its settings, its icon and the start page."""
    with open(os.path.join(STATIC, "tvstart.html"), encoding="utf-8") as f:
        page = f.read()
    # "</" can't be allowed inside a script, even in this PC's own address.
    settings = json.dumps({"app": app, "name": APPS[app]["name"], "address": address}).replace("</", "<\\/")
    page = page.replace("/*SETTINGS*/{}", settings)
    with open(os.path.join(STATIC, APPS[app]["icon"]), "rb") as f:
        icon = f.read()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("config.xml", config_xml(app))
        z.writestr("index.html", page)
        z.writestr("icon.png", icon)
    return out.getvalue()


def add_routes(app, hub):
    from fastapi import HTTPException, Request
    from fastapi.responses import JSONResponse, Response

    from . import fastweb

    tvs = hub.tv_apps

    async def body_of(request):
        # Read as JSON whatever its type: the TV sends it as plain text, which browsers let a page
        # from another address do without asking first.
        try:
            body = json.loads((await request.body())[:4000] or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    # ---- for the TV (no sign-in; these say nothing about the home) ----

    @app.get("/tv/home")
    def tv_home(request: Request):
        return fastweb.page_response(request, os.path.join(STATIC, "tvhome.html"), STATIC)

    @app.get("/tv/weather")
    def tv_weather(request: Request):
        return fastweb.page_response(request, os.path.join(STATIC, "tvweather.html"), STATIC)

    @app.get("/tv/fridge")
    def tv_fridge(request: Request):
        return fastweb.page_response(request, os.path.join(STATIC, "tvfridge.html"), STATIC)

    @app.get("/tv/hello")
    def hello():
        """How the TV app finds this PC again if its address changes."""
        return {"asd": "home-security"}

    @app.post("/tv/link")
    async def ask_to_link(request: Request):
        body = await body_of(request)
        got = tvs.ask_to_link(str(body.get("app") or ""), request.client.host if request.client else "?")
        if got is None:
            return JSONResponse({"error": "Too many TVs are waiting to be linked. Try again in a few minutes."},
                                status_code=429)
        return got

    @app.get("/tv/link/{rid}")
    def link_state(rid: str):
        return tvs.link_state(rid)

    # ---- for Settings > Away from home and TV (signed in) ----

    @app.get("/api/tvapps")
    def listing():
        return {"tvs": tvs.listing(), "address": tvs.address(),
                "apps": [{"key": k, "name": a["name"], "file": a["file"]} for k, a in APPS.items()]}

    @app.post("/api/tvapps/link")
    async def approve(request: Request):
        try:
            tv = tvs.approve((await body_of(request)).get("code"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        if tv is None:
            raise HTTPException(404, "That code isn't on any TV now. Check the TV: it may be showing a new one.")
        return tv

    @app.delete("/api/tvapps/{tv_id}")
    def remove(tv_id: str):
        if not tvs.remove(tv_id):
            raise HTTPException(404, "That TV isn't linked")
        return {"ok": True}

    @app.get("/api/tvapps/{key}.wgt")
    def download(key: str):
        if key not in APPS:
            raise HTTPException(404, "No such app")
        return Response(package(key, tvs.address()), media_type="application/widget",
                        headers={"Content-Disposition": f'attachment; filename="{APPS[key]["file"]}"',
                                 "Cache-Control": "no-store"})
