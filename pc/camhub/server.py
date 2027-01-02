"""The web server behind the PC viewer and the Android app."""
import asyncio
import functools
import json
import logging
import os
import queue
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

from . import BUILT, COMMIT, __version__, auth, backup, fastweb, fullbackup, glance, perf

log = logging.getLogger("camhub.server")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
COOKIE = "camhub_token"

EDITABLE_MOTION = {
    "sensitivity": (int, 1, 10),
    "min_area_percent": (float, 0.05, 50),
    "person_only": (bool, None, None),
    "person_confidence": (float, 0.2, 0.95),
    "pre_seconds": (int, 0, 30),
    "post_seconds": (int, 3, 120),
    "max_clip_minutes": (int, 1, 60),
}


@functools.lru_cache(maxsize=48)
def sized_jpeg(path, mtime, width):
    """A recording's photo shrunk to width (kept in memory for a while). None: send the file
    as it is (asked for full size, or already that small). mtime is only part of the key."""
    if width <= 0:
        return None
    import cv2
    import numpy as np

    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.shape[1] <= width:
        return None
    h = max(1, round(img.shape[0] * width / img.shape[1]))
    small = cv2.resize(img, (width, h), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85 if width >= 800 else 80])
    return buf.tobytes() if ok else None


def create_app(hub):
    app = FastAPI(title="A.S.D Home Security", docs_url=None, redoc_url=None, openapi_url=None)
    # Compress JSON replies (the phone away from home gets them much quicker).
    app.add_middleware(fastweb.GzipJson)
    limiter = auth.LoginLimiter()
    config = hub.config

    def token_of(request):
        h = request.headers.get("authorization", "")
        if h.lower().startswith("bearer "):
            return h[7:].strip()
        return request.cookies.get(COOKIE)

    def authed(request):
        # A paired phone on the encrypted away-access port (checked by remote.Gate).
        if request.scope.get("camhub.device"):
            return True
        return auth.check_token(config.server["secret"], token_of(request) or "")

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        # The Samsung TV apps: a linked TV's key stands in for signing in, for what a TV may see (tvapps.py).
        from_tv = path.startswith("/tv/app/") and getattr(hub, "tv_apps", None) is not None
        if from_tv:
            code, inner = hub.tv_apps.resolve(request.method, path)
            if inner is None:
                return JSONResponse({"error": "This TV isn't linked" if code == 401 else "Not available on the TV"},
                                    status_code=code, headers={"Access-Control-Allow-Origin": "*"})
            path = inner
            request.scope["path"] = inner
            request.scope["raw_path"] = inner.encode()
        # /tv/<key>/... is for a Chromecast, which can't sign in: it checks its own key instead.
        public = (path in ("/login", "/api/login", "/favicon.svg", "/manifest.json", "/ewelink/callback",
                           "/fridge/manifest.json", "/fridge/sw.js", "/climate/manifest.json", "/climate/sw.js")
                  or path.startswith("/static/")
                  or path.startswith("/tv/")
                  # Ask Alexa links carry their own key (alexa.py).
                  or path.startswith("/alexa/"))
        if not public and not from_tv and not authed(request):
            if path.startswith("/api/"):
                return JSONResponse({"error": "login required"}, status_code=401)
            return RedirectResponse("/login?next=/tv" if path == "/tv" else
                                    "/login?next=" + path.rstrip("/") if path.rstrip("/") in ("/fridge", "/climate") else "/login")
        t0 = time.perf_counter()
        response = await call_next(request)
        perf.note_request(path, time.perf_counter() - t0)
        if from_tv or path.startswith("/tv/"):
            # The TV app's page is on the TV, not here. No cookies are involved: the key is in the link.
            response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    # ---- pages ---------------------------------------------------------------

    @app.get("/")
    def index(request: Request):
        return fastweb.page_response(request, os.path.join(STATIC, "index.html"), STATIC)

    # The Beer Fridge app: a page of its own that installs as its own app (fridgeapp.py).
    @app.get("/fridge")
    @app.get("/fridge/")
    def fridge_page(request: Request):
        return fastweb.page_response(request, os.path.join(STATIC, "fridge.html"), STATIC)

    @app.get("/fridge/manifest.json")
    def fridge_manifest():
        return JSONResponse({
            "name": "A.S.D Beer Fridge", "short_name": "Beer Fridge", "id": "/fridge/",
            "description": "The most sophisticated fridge in Lancashire", "start_url": "/fridge/",
            "scope": "/fridge/", "display": "standalone", "background_color": "#071019", "theme_color": "#071019",
            "icons": [{"src": "/static/fridge-icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
                      {"src": "/static/fridge-icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "maskable"}]},
            media_type="application/manifest+json")

    def app_sw(scope):
        # Only so phones and PCs offer to install the page as an app; it keeps nothing offline.
        return Response("self.addEventListener('install',e=>self.skipWaiting());"
                        "self.addEventListener('activate',e=>self.clients.claim());"
                        "self.addEventListener('fetch',()=>{});",
                        media_type="text/javascript", headers={"Cache-Control": "no-cache",
                                                               "Service-Worker-Allowed": scope})

    @app.get("/fridge/sw.js")
    def fridge_sw():
        return app_sw("/fridge/")

    # The Room Climate app: temperature and humidity around the house (climateapp.py).
    @app.get("/climate")
    @app.get("/climate/")
    def climate_page(request: Request):
        return fastweb.page_response(request, os.path.join(STATIC, "climate.html"), STATIC)

    @app.get("/climate/manifest.json")
    def climate_manifest():
        return JSONResponse({
            "name": "A.S.D Room Climate", "short_name": "Room Climate", "id": "/climate/",
            "description": "Temperature and humidity in every room", "start_url": "/climate/",
            "scope": "/climate/", "display": "standalone", "background_color": "#0b1514", "theme_color": "#0b1514",
            "icons": [{"src": "/static/climate-icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
                      {"src": "/static/climate-icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "maskable"}]},
            media_type="application/manifest+json")

    @app.get("/climate/sw.js")
    def climate_sw():
        return app_sw("/climate/")

    @app.get("/login")
    def login_page(request: Request):
        return fastweb.page_response(request, os.path.join(STATIC, "login.html"), STATIC)

    @app.get("/favicon.svg")
    def favicon():
        return FileResponse(os.path.join(STATIC, "favicon.svg"))

    @app.get("/static/{name}")
    def static(name: str, request: Request):
        p = os.path.join(STATIC, os.path.basename(name))
        if not os.path.isfile(p):
            raise HTTPException(404)
        return fastweb.static_response(request, p)

    # ---- login ---------------------------------------------------------------

    @app.post("/api/login")
    async def login(request: Request):
        ip = request.client.host if request.client else "?"
        if limiter.blocked(ip):
            return JSONResponse({"error": "Too many attempts. Try again in 15 minutes."}, status_code=429)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        password = str(body.get("password", ""))
        stored = config.server.get("password_hash")
        if not stored or not auth.check_password(password, stored):
            limiter.failed(ip)
            time.sleep(0.5)
            return JSONResponse({"error": "Wrong password"}, status_code=401)
        limiter.succeeded(ip)
        token = auth.make_token(config.server["secret"])
        resp = JSONResponse({"token": token})
        resp.set_cookie(COOKIE, token, max_age=365 * 86400, httponly=True, samesite="strict",
                        secure=bool(config.server.get("https_cert")))
        return resp

    @app.post("/api/logout")
    def logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE)
        return resp

    # ---- status and cameras --------------------------------------------------

    @app.get("/api/status")
    def status():
        return {
            "person_detection": hub.detector.available,
            "cameras": config.in_order([c.status() for c in hub.cameras.values()], lambda c: c["id"]),
            "version": {"version": __version__, "commit": COMMIT, "built": BUILT},
            "storage": hub.storage.usage(),
            "retention_days": config.storage.get("retention_days"),
            "min_free_gb": config.storage.get("min_free_gb"),
            "presence": hub.presence.state() if getattr(hub, "presence", None) else None,
            "health": hub.health.status() if getattr(hub, "health", None) else [],
            # Ring doorbells: not live cameras, but their recordings and alerts have names.
            "extra_cameras": hub.ring.camera_list() if getattr(hub, "ring", None) else [],
            # The order picked on the Live screen, doorbells included.
            "camera_order": config.data.get("camera_order") or [],
            # Garden temperature (Sonoff sensors), shown on the phone's home screen widget.
            "climate": _climate_now(),
        }

    def _climate_now():
        try:
            return hub.climate.current() if getattr(hub, "climate", None) else []
        except Exception:
            return []

    # Home/away mode and health alerts (alerts_api.py).
    if getattr(hub, "presence", None) and getattr(hub, "health", None):
        from .alerts_api import add_alert_routes
        add_alert_routes(app, hub)
    # Away-from-home access for paired phones (remote.py).
    if getattr(hub, "remote", None) is not None:
        from .remote import add_remote_routes
        add_remote_routes(app, hub)
    # Smart home links: lights, sirens and Alexa routines (homelinks.py).
    if getattr(hub, "home_links", None):
        from .homelinks import add_home_link_routes
        add_home_link_routes(app, hub)
    # What's normal, alert thumbs up/down and the automatic response (guard_api.py).
    if all(getattr(hub, n, None) is not None for n in ("routine", "feedback", "response")):
        from .guard_api import add_guard_routes
        add_guard_routes(app, hub)
    # Ring doorbell through Ring's servers (ring.py): off until signed in.
    if getattr(hub, "ring", None) is not None:
        from .ring import add_ring_routes
        add_ring_routes(app, hub)

    def cam_or_404(cam_id):
        cam = hub.cameras.get(cam_id)
        if not cam:
            raise HTTPException(404, "No such camera")
        return cam

    @app.get("/api/cameras/{cam_id}/snapshot.jpg")
    def snapshot(cam_id: str, hd: int = 0):
        cam = cam_or_404(cam_id)
        # hd=1: a full quality photo from the main stream (the Snapshot button). Otherwise the
        # quick small-stream picture (widget, zone editor).
        data = cam.photo_jpeg(quality=92) if hd and hasattr(cam, "photo_jpeg") else None
        if data is None:
            data, _ = cam.latest_jpeg(90)
        if data is None:
            raise HTTPException(503, "No picture yet")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/cameras/{cam_id}/live.mjpg")
    async def live(cam_id: str, request: Request):
        cam = cam_or_404(cam_id)

        async def frames():
            last = 0
            while not await request.is_disconnected():
                data, fid = await asyncio.to_thread(cam.latest_jpeg)
                if data is not None and fid != last:
                    last = fid
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                           + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                await asyncio.sleep(1.0 / cam.LIVE_FPS)

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.post("/api/cameras/{cam_id}/ptz")
    async def ptz(cam_id: str, request: Request):
        cam = cam_or_404(cam_id)
        if not cam.ptz or not cam.ptz.available:
            # Try once more, in case the camera was offline at start-up.
            if not cam.ptz or not await asyncio.to_thread(cam.ptz.connect):
                raise HTTPException(409, cam.ptz.error if cam.ptz else "Pan and tilt not set up")
        body = await request.json()
        cam.ptz_moved(manual=True)
        try:
            if body.get("action") == "stop":
                await asyncio.to_thread(cam.ptz.stop)
            elif body.get("action") == "home":
                await asyncio.to_thread(cam.ptz.home)
            elif body.get("action") == "set_home":
                await asyncio.to_thread(cam.ptz.set_home)
            else:
                await asyncio.to_thread(cam.ptz.move, body.get("pan", 0), body.get("tilt", 0), body.get("zoom", 0))
        except Exception as e:
            raise HTTPException(502, f"Camera refused: {e}")
        return {"ok": True}

    @app.get("/api/cameras/{cam_id}/listen")
    async def listen(cam_id: str, request: Request):
        """The camera's sound as raw 16-bit mono samples (rate in X-Sample-Rate)."""
        from .audio import RATE

        cam = cam_or_404(cam_id)
        q = cam.audio.subscribe()
        try:
            first = await asyncio.to_thread(q.get, True, 10)
        except queue.Empty:
            first = None
        if first is None:
            cam.audio.unsubscribe(q)
            raise HTTPException(409, cam.audio.problem or "No sound came from the camera.")

        async def sound():
            try:
                yield first
                while not await request.is_disconnected():
                    try:
                        data = await asyncio.to_thread(q.get, True, 2)
                    except queue.Empty:
                        continue
                    if data is None:
                        break
                    yield data
            finally:
                cam.audio.unsubscribe(q)

        return StreamingResponse(sound(), media_type="application/octet-stream",
                                 headers={"Cache-Control": "no-store", "X-Sample-Rate": str(RATE),
                                          "X-Accel-Buffering": "no"})

    def ptz_ready(cam):
        if not cam.ptz or not cam.ptz.available:
            raise HTTPException(409, (cam.ptz.error if cam.ptz else None) or "Turning isn't set up for this camera")

    @app.post("/api/cameras/{cam_id}/presets")
    async def save_preset(cam_id: str, request: Request):
        """Saves where the camera points now. Body: {"name"}."""
        cam = cam_or_404(cam_id)
        ptz_ready(cam)
        name = str((await request.json()).get("name") or "").strip()[:30]
        if not name:
            raise HTTPException(400, "Give the position a name, for example Gate")
        presets = cam.ptz_cfg.setdefault("presets", [])
        same = next((p for p in presets if p["name"].lower() == name.lower()), None)
        taken = {p["token"] for p in presets if p is not same}
        if cam.ptz_cfg.get("return_token"):
            taken.add(cam.ptz_cfg["return_token"])    # the slot following uses to come back
        try:
            token = await asyncio.to_thread(cam.ptz.save_preset, name, taken)
        except Exception as e:
            raise HTTPException(502, f"The camera didn't save it: {e}")
        if same:
            same["token"] = token
        else:
            if len(presets) >= 20:
                raise HTTPException(400, "Up to 20 positions can be saved")
            presets.append({"name": name, "token": token})
        config.save()
        return {"presets": presets}

    @app.post("/api/cameras/{cam_id}/presets/{token}/go")
    async def goto_preset(cam_id: str, token: str):
        cam = cam_or_404(cam_id)
        ptz_ready(cam)
        if not any(p["token"] == token for p in cam.ptz_cfg.get("presets", [])):
            raise HTTPException(404, "No such position")
        cam.ptz_moved(manual=True)
        try:
            await asyncio.to_thread(cam.ptz.goto_preset, token)
        except Exception as e:
            raise HTTPException(502, f"Camera refused: {e}")
        return {"ok": True}

    @app.delete("/api/cameras/{cam_id}/presets/{token}")
    async def delete_preset(cam_id: str, token: str):
        cam = cam_or_404(cam_id)
        presets = cam.ptz_cfg.get("presets", [])
        if not any(p["token"] == token for p in presets):
            raise HTTPException(404, "No such position")
        cam.ptz_cfg["presets"] = [p for p in presets if p["token"] != token]
        config.save()
        if cam.ptz and cam.ptz.available:
            try:
                await asyncio.to_thread(cam.ptz.remove_preset, token)
            except Exception:
                pass   # forgetting it here is what matters; some cameras won't clear fixed slots
        return {"presets": cam.ptz_cfg["presets"]}

    @app.put("/api/cameras/{cam_id}/patrol")
    async def put_patrol(cam_id: str, request: Request):
        """Body: {"enabled", "dwell_seconds", "follow_motion"}, all optional."""
        cam = cam_or_404(cam_id)
        body = await request.json()
        p = cam.ptz_cfg
        patrol = p.setdefault("patrol", {"enabled": False, "dwell_seconds": 30})
        if "enabled" in body:
            patrol["enabled"] = bool(body["enabled"])
            cam._patrol_pause_until = 0.0
        if "dwell_seconds" in body:
            try:
                patrol["dwell_seconds"] = max(10, min(3600, int(body["dwell_seconds"])))
            except (TypeError, ValueError):
                raise HTTPException(400, "Use a whole number of seconds")
        if "follow_motion" in body:
            p["follow_motion"] = bool(body["follow_motion"])
        config.save()
        return {"patrol": patrol, "follow_motion": p.get("follow_motion", False)}

    @app.post("/api/cameras/{cam_id}/talk")
    async def talk(cam_id: str, request: Request):
        """A short piece of 8 kHz 16-bit mono sound to play through the camera's speaker."""
        cam = cam_or_404(cam_id)
        data = await request.body()
        if len(data) > 64000:
            raise HTTPException(413, "Too much sound in one go")
        if cam.talker.supported is False and not cam.talker.available:
            raise HTTPException(409, cam.talker.problem or "This camera can't play sound from A.S.D Home Security.")
        try:
            await asyncio.to_thread(cam.talker.put, data)
        except Exception as e:
            raise HTTPException(409, f"Couldn't talk through the camera: {e}")
        return {"ok": True}

    @app.get("/api/cameras/{cam_id}/settings")
    def get_settings(cam_id: str):
        cam = cam_or_404(cam_id)
        return {"name": cam.cfg.get("name"), "motion": cam.motion}

    @app.put("/api/cameras/{cam_id}/settings")
    async def put_settings(cam_id: str, request: Request):
        cam = cam_or_404(cam_id)
        body = await request.json()
        motion = body.get("motion", {})
        new = dict(cam.motion)
        for k, (typ, lo, hi) in EDITABLE_MOTION.items():
            if k in motion:
                try:
                    v = typ(motion[k])
                except (TypeError, ValueError):
                    raise HTTPException(400, f"Bad value for {k}")
                if lo is not None:
                    v = max(lo, min(hi, v))
                new[k] = v
        if "ignore_zones" in motion:
            zones = []
            for z in motion["ignore_zones"][:20]:
                pts = [[max(0.0, min(1.0, float(x))), max(0.0, min(1.0, float(y)))]
                       for x, y in z.get("points", [])[:50]]
                if len(pts) >= 3:
                    zones.append({"name": str(z.get("name", "Zone"))[:40], "points": pts})
            new["ignore_zones"] = zones
        cam.cfg["motion"] = new
        config.save()
        return {"motion": new}

    # ---- adding and changing cameras -------------------------------------------

    def camera_summary(c):
        on = c.get("onvif") or {}
        return {
            "id": c["id"],
            "name": c.get("name") or c["id"],
            "ip": on.get("host", ""),
            "user": on.get("username", ""),
            "has_password": bool(on.get("password")),
            "onvif_port": on.get("port", 8888),
            "configured": bool(c.get("main_url")),
        }

    @app.get("/api/cameras")
    def list_cameras():
        return [camera_summary(c) for c in config.in_order(config.cameras, lambda c: c["id"])]

    @app.put("/api/cameras/order")
    async def put_camera_order(request: Request):
        """Body: {"order": [camera ids, first one first]}. Ring doorbells' ids can be in it too."""
        body = await request.json()
        order = body.get("order") if isinstance(body, dict) else None
        if not isinstance(order, list) or not all(isinstance(x, str) for x in order):
            raise HTTPException(400, "Send the cameras' ids in order")
        known = {c["id"] for c in config.cameras}
        if getattr(hub, "ring", None):
            known |= {c["id"] for c in hub.ring.camera_list()}
        config.data["camera_order"] = [x for x in dict.fromkeys(order) if x in known]
        config.save()
        return {"order": config.data["camera_order"]}

    @app.post("/api/cameras/setup")
    async def setup_camera(request: Request):
        """Finds a camera's video from its IP and login, then saves and starts it.

        Body: {"id": optional existing id, "name", "ip", "user", "password" (empty keeps the
        saved one), "onvif_port", "rtsp_port" (optional, from a network scan)}.
        Returns {"ok", "log": [...], "camera"}.
        """
        import copy
        import re as _re
        from urllib.parse import urlparse

        from .config import DEFAULT_CAMERA
        from .discovery import find_streams

        body = await request.json()
        ip = str(body.get("ip", "")).strip()
        if not _re.match(r"^[A-Za-z0-9.\-]{1,253}$", ip):
            raise HTTPException(400, "Enter the camera's IP address, for example 192.168.1.50")
        name = str(body.get("name") or "Camera").strip()[:40] or "Camera"
        user = str(body.get("user") or "admin").strip()[:64]
        existing = config.camera(body.get("id")) if body.get("id") else None
        if body.get("id") and not existing:
            raise HTTPException(404, "No such camera")
        password = str(body.get("password") or "")
        if not password and existing:
            password = (existing.get("onvif") or {}).get("password", "")
        try:
            onvif_port = int(body.get("onvif_port") or 8888)
        except (TypeError, ValueError):
            raise HTTPException(400, "The ONVIF port must be a number")
        try:
            saved = urlparse(existing.get("main_url") or "").port if existing else None
            rtsp_port = int(body.get("rtsp_port") or saved or 554)
            if not 0 < rtsp_port < 65536:
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(400, "The video port must be a number")

        log = []
        main_url, sub_url = await asyncio.to_thread(find_streams, ip, user, password, rtsp_port, log.append)
        if not main_url and rtsp_port != 554:
            main_url, sub_url = await asyncio.to_thread(find_streams, ip, user, password, 554, log.append)
        if not main_url:
            log.append("The camera's video wasn't found. Check the IP address, user name and password, "
                       "and that the camera is switched on.")
            return {"ok": False, "log": log}

        if existing:
            cfg = copy.deepcopy(existing)
        else:
            cfg = copy.deepcopy(DEFAULT_CAMERA)
            base = _re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "camera"
            cam_id, n = base, 2
            while config.camera(cam_id):
                cam_id, n = f"{base}-{n}", n + 1
            cfg["id"] = cam_id
        cfg["name"] = name
        cfg["main_url"], cfg["sub_url"] = main_url, sub_url
        cfg["onvif"] = {"host": ip, "port": onvif_port, "username": user, "password": password}
        if isinstance(cfg.get("tapo"), dict):
            cfg["tapo"]["blocked"] = False      # a new login or address: worth trying again (tapo.py)
        await asyncio.to_thread(hub.put_camera, cfg)
        log.append("Camera found and saved. It's starting now.")
        return {"ok": True, "log": log, "camera": camera_summary(cfg)}

    from . import camscan
    camscan.add_routes(app, hub)
    from . import tapo
    tapo.add_routes(app, hub)

    @app.post("/api/cameras/{cam_id}/diagnose")
    async def diagnose_camera(cam_id: str):
        """Checks how the camera's video can be read, for when it won't come online.

        The camera is paused while this runs, as many cameras allow only a few connections.
        """
        import copy

        from .camera import redact
        from .discovery import diagnose, list_paths

        c = config.camera(cam_id)
        if not c:
            raise HTTPException(404, "No such camera")
        cfg = copy.deepcopy(c)
        log = []
        cam = hub.cameras.get(cam_id)
        if cam:
            await asyncio.to_thread(cam.stop)
        try:
            await asyncio.to_thread(diagnose, cfg.get("main_url"), cfg.get("sub_url"), log.append)
            on = cfg.get("onvif") or {}
            if on.get("host"):
                await asyncio.to_thread(list_paths, on["host"], on.get("username", ""), on.get("password", ""),
                                        554, log.append)
        finally:
            await asyncio.to_thread(hub.put_camera, cfg)
        log = [redact(line) for line in log]
        for line in log:
            logging.getLogger("camhub.diagnose").info("[%s] %s", cam_id, line)
        return {"log": log}

    @app.delete("/api/cameras/{cam_id}")
    async def delete_camera(cam_id: str):
        if not config.camera(cam_id):
            raise HTTPException(404, "No such camera")
        await asyncio.to_thread(hub.remove_camera, cam_id)
        return {"ok": True}

    @app.put("/api/storage")
    async def put_storage(request: Request):
        body = await request.json()
        try:
            days = max(0, min(3650, int(body.get("retention_days", config.storage["retention_days"]))))
            free = max(0.0, min(10000.0, float(body.get("min_free_gb", config.storage["min_free_gb"]))))
        except (TypeError, ValueError):
            raise HTTPException(400, "Use whole numbers")
        config.storage["retention_days"] = days
        config.storage["min_free_gb"] = free
        config.save()
        return {"retention_days": days, "min_free_gb": free}

    backup.add_routes(app, hub)
    fullbackup.add_routes(app, hub)
    if getattr(hub, "shrinker", None) is not None:
        from . import shrink
        shrink.add_routes(app, hub)
    if getattr(hub, "updater", None):
        from .updater import add_routes as add_update_routes
        add_update_routes(app, hub)
    from . import releasenotes
    releasenotes.add_routes(app, hub)
    from .privacy import add_privacy_routes
    add_privacy_routes(app, hub)

    # ---- recordings -----------------------------------------------------------

    @app.get("/api/days")
    def days(camera: str = None):
        return hub.storage.days(camera)

    @app.get("/api/clips")
    def clips(date: str, camera: str = None):
        out = hub.storage.clips(date, camera)
        glance.annotate(hub, date, out)   # adds "vehicle" and "parcel" for the filters
        return out

    @app.get("/api/today")
    def today():
        """Today at a glance: recordings today with people, cars and parcels in them."""
        return glance.today(hub)

    # The home screen's status ("All quiet" or "2 things to check") and today's events (home.py).
    from . import home as home_mod
    home_mod.add_routes(app, hub)

    def clip_file(clip_id, ext):
        base = hub.storage.clip_base(clip_id)
        if not base or not os.path.isfile(base + ext):
            raise HTTPException(404, "Clip not found")
        return base + ext

    @app.get("/api/clips/{clip_id}/video")
    def clip_video(clip_id: str, download: int = 0):
        path = clip_file(clip_id, ".mp4")
        headers = {"Cache-Control": "private, max-age=86400"}
        if download:
            return FileResponse(path, media_type="video/mp4", filename=f"{clip_id}.mp4", headers=headers)
        return FileResponse(path, media_type="video/mp4", headers=headers)

    @app.get("/api/clips/{clip_id}/thumb")
    def clip_thumb(clip_id: str, w: int = 1280):
        """The recording's photo, which is full quality (from the main stream). w: the width to
        shrink it to (the clip list asks for small ones, alerts for 1280); 0 for full size."""
        path = clip_file(clip_id, ".jpg")
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            raise HTTPException(404, "Clip not found")
        # A new recording's photo is retaken once a person is seen, so don't keep it for long.
        age = time.time() - mtime
        headers = {"Cache-Control": "private, max-age=" + ("86400" if age > 600 else "30")}
        data = sized_jpeg(path, mtime, max(0, min(int(w), 4000)))
        if data is None:
            return FileResponse(path, media_type="image/jpeg", headers=headers)
        return Response(data, media_type="image/jpeg", headers=headers)

    @app.post("/api/clips/delete")
    async def delete_clips(request: Request):
        """Deletes several recordings at once (Select in the Recordings tab). Backups are kept."""
        body = await request.json()
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not ids or len(ids) > 5000:
            raise HTTPException(400, "Send the list of recordings to delete")
        deleted, missing, kept = [], [], []

        def run():
            for clip_id in dict.fromkeys(str(i) for i in ids):
                # Recordings marked Keep are only deleted one at a time, from the player.
                if hub.storage.clip_meta(clip_id).get("keep"):
                    kept.append(clip_id)
                    continue
                (deleted if hub.storage.delete_clip(clip_id) else missing).append(clip_id)
        await asyncio.to_thread(run)
        if deleted:
            log.info("Deleted %d recording(s) from the viewer", len(deleted))
        return {"ok": True, "deleted": deleted, "missing": missing, "kept": kept}

    @app.delete("/api/clips/{clip_id}")
    def delete_clip(clip_id: str):
        if not hub.storage.delete_clip(clip_id):
            raise HTTPException(404, "Clip not found")
        return {"ok": True}

    from .ai_api import add_ai_routes
    add_ai_routes(app, hub)
    from . import localai
    localai.add_routes(app, hub)
    if getattr(hub, "smart", None) is not None:
        from .smart_api import add_smart_routes
        add_smart_routes(app, hub)
        if getattr(hub.smart, "vehicle_info", None) is not None:
            from .vehicleinfo import add_routes as add_vehicle_info_routes
            add_vehicle_info_routes(app, hub)
        if getattr(hub.smart, "companies", None) is not None:
            from .companies import add_routes as add_company_routes
            add_company_routes(app, hub)

    # Night summaries and watching on TV.
    if getattr(hub, "summaries", None):
        from .summaries import add_routes as add_summary_routes
        add_summary_routes(app, hub)
    if getattr(hub, "timelapse", None):
        from .timelapse import add_routes as add_timelapse_routes
        add_timelapse_routes(app, hub)
    if getattr(hub, "search", None):
        from .search import add_routes as add_search_routes
        add_search_routes(app, hub)
    if getattr(hub, "captions", None):
        from .captions import add_routes as add_caption_routes
        add_caption_routes(app, hub)
    if getattr(hub, "deliveries", None):
        from .deliveries import add_routes as add_delivery_routes
        add_delivery_routes(app, hub)
    if getattr(hub, "bins", None):
        from .bins import add_routes as add_bin_routes
        add_bin_routes(app, hub)
    if getattr(hub, "stats", None):
        from .stats import add_routes as add_stats_routes
        add_stats_routes(app, hub)
    # Evidence export: a recording, its photos and a summary as a zip.
    if getattr(hub, "evidence", None) is None and getattr(hub, "config", None) is not None:
        from .evidence import Evidence
        hub.evidence = Evidence(hub)
    if getattr(hub, "evidence", None) is not None:
        from .evidence import add_routes as add_evidence_routes
        add_evidence_routes(app, hub)
    if getattr(hub, "wildlife", None) is not None:
        from .wildlife import add_routes as add_wildlife_routes
        add_wildlife_routes(app, hub)
    if getattr(hub, "doors", None):
        from .doors import add_routes as add_door_routes
        add_door_routes(app, hub)
    if getattr(hub, "perf", None) is not None:
        from .perf import add_routes as add_perf_routes
        add_perf_routes(app, hub)
    if getattr(hub, "climate", None):
        from .climate import add_routes as add_climate_routes
        add_climate_routes(app, hub)
    if getattr(hub, "daylight", None) is not None:
        from .daylight import add_routes as add_daylight_routes
        add_daylight_routes(app, hub)
    if getattr(hub, "noise", None) is not None:
        from .noise import add_routes as add_noise_routes
        add_noise_routes(app, hub)
    if getattr(hub, "weather", None) is not None:
        from .weather import add_routes as add_weather_routes
        add_weather_routes(app, hub)
    if getattr(hub, "weather_review", None) is not None:
        from .weatherai import add_routes as add_review_routes
        add_review_routes(app, hub)
    if getattr(hub, "extras", None) is not None:
        from .extras import add_routes as add_extra_routes
        add_extra_routes(app, hub)
    if getattr(hub, "beer_fridge", None) is not None:
        from .beerfridge import add_routes as add_fridge_routes
        add_fridge_routes(app, hub)
    if getattr(hub, "fridge_app", None) is not None:
        from .fridgeapp import add_routes as add_fridge_app_routes
        from .fridgebar import add_routes as add_bar_routes
        add_fridge_app_routes(app, hub)
        add_bar_routes(app, hub)
    if getattr(hub, "climate_app", None) is not None:
        from .climateapp import add_routes as add_climate_app_routes
        add_climate_app_routes(app, hub)
    if getattr(hub, "sky_lapse", None) is not None:
        from .skylapse import add_routes as add_skylapse_routes
        add_skylapse_routes(app, hub)
    if getattr(hub, "bbq", None) is not None:
        from .bbq import add_routes as add_bbq_routes
        add_bbq_routes(app, hub)
    if getattr(hub, "badges", None) is not None:
        from .badges import add_routes as add_badge_routes
        add_badge_routes(app, hub)
    if getattr(hub, "config", None) is not None:
        from .festive import add_routes as add_festive_routes
        add_festive_routes(app, hub)
    if getattr(hub, "wx_more", None) is not None:
        from .wxinsights import add_routes as add_wx_more_routes
        add_wx_more_routes(app, hub)
    if getattr(hub, "windscreen", None) is not None:
        from .windscreen import add_routes as add_windscreen_routes
        add_windscreen_routes(app, hub)
    if getattr(hub, "public_weather", None) is not None:
        from .publicweather import add_routes as add_site_routes
        add_site_routes(app, hub)
    if getattr(hub, "area", None) is not None:
        from .area import add_routes as add_area_routes
        add_area_routes(app, hub)
    # Sharper night pictures: a faster shutter at night (nightmode.py).
    if getattr(hub, "night", None) is not None:
        from .nightmode import add_routes as add_night_routes
        add_night_routes(app, hub)
    # The security assistant, event stories and the evening summary (assistant.py, stories.py).
    if getattr(hub, "config", None) is not None:
        from .assistant import add_routes as add_assistant_routes
        add_assistant_routes(app, hub)
        # Ask AI: the security agent, which looks things up across the app itself (agent.py).
        from .agent import add_routes as add_agent_routes
        add_agent_routes(app, hub)
        # Ask Alexa: questions answered out loud through Voice Monkey (alexa.py).
        from .alexa import add_routes as add_alexa_routes
        add_alexa_routes(app, hub)
    if getattr(hub, "tv", None):
        from .tv import add_routes as add_tv_routes
        add_tv_routes(app, hub)
    if getattr(hub, "tv_apps", None):
        from .tvapps import add_routes as add_tv_app_routes
        add_tv_app_routes(app, hub)

    # ---- live events (used for phone notifications) ---------------------------

    @app.get("/api/events")
    async def events(request: Request, since: int = 0):
        # The viewer (signed in with a cookie) gets the bookkeeping events too, to update its
        # lists; the phone app (a key in the Authorization header) only wants alerts.
        q = hub.events.subscribe(bookkeeping="authorization" not in request.headers)

        async def stream():
            try:
                yield "retry: 5000\n\n"
                for e in hub.events.since(since) if since else []:
                    yield f"id: {e['seq']}\ndata: {json.dumps(e)}\n\n"
                quiet = 0.0
                while not await request.is_disconnected():
                    try:
                        e = q.get_nowait()
                    except queue.Empty:
                        await asyncio.sleep(0.5)
                        quiet += 0.5
                        if quiet >= 20:
                            quiet = 0.0
                            yield ": keep-alive\n\n"
                        continue
                    quiet = 0.0
                    yield f"id: {e['seq']}\ndata: {json.dumps(e)}\n\n"
            finally:
                hub.events.unsubscribe(q)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return app
