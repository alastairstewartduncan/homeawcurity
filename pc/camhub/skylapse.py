"""Sky time-lapse: the weather camera's daylight hours as a short video, made each evening.

The day time-lapse (timelapse.py) shows a whole day and night of every camera, for security.
This one is for the weather: only the camera the Weather tab looks at (daylight.py), only from
first light to last light, with a picture more often (every 90 seconds by default), and each
picture labelled with the garden temperature and what the camera made of the sky then (sunny,
cloudy, raining...). Shown on the Weather tab, and on the public weather website if you say so.

Kept light on purpose, because the PC has no graphics card:
- Pictures are held in memory, not on disk (like the day time-lapse), as 1280x720 JPEGs: about
  40 MB on a winter day, 80 MB on a long summer day. Disk is written once, when the video is made.
- Each picture is the camera's full quality one (the same one face checks use, already covered
  by any privacy areas). When the PC is busy, the live picture is used instead, so nothing waits.
- The video is made once, about half an hour after dark, by FFmpeg on two threads at low
  priority; a winter day takes a few seconds.
- The average colour of the sky in each picture is kept too: the day's "sky colours" strip.

"keep_top" keeps only the top part of the picture (say 50 for the top half), so the website can
show just the sky and not the garden. Settings in config.json under "sky_lapse":
    {"enabled": true, "every": 90, "seconds": 20, "keep_days": 60, "keep_top": 100,
     "website": false, "website_days": 7}
Files: <storage>/_skylapse/<YYYY-MM-DD>.mp4, .jpg (the brightest moment) and .json.
"""
import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time

log = logging.getLogger("camhub.skylapse")

DEFAULTS = {"enabled": True, "every": 90, "seconds": 20, "keep_days": 60, "keep_top": 100,
            "website": False, "website_days": 7}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FOLDER = "_skylapse"
WIDTH, HEIGHT, FPS = 1280, 720, 25
MARGIN = 20             # minutes before dawn and after dusk still filmed
MAKE_AFTER = 30         # minutes after last light before the day's video is made
COLOURS = 48            # steps in the day's sky colour strip
MAX_PICTURES = 1400     # a cap on memory, whatever the settings (about 120 MB)


def clean_settings(b, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    b = b or {}
    for k in ("enabled", "website"):
        if k in b:
            out[k] = bool(b[k])
    for k, lo, hi in (("every", 30, 600), ("seconds", 8, 120), ("keep_days", 1, 730), ("keep_top", 20, 100),
                      ("website_days", 1, 30)):
        if k in b:
            try:
                out[k] = int(max(lo, min(hi, float(b[k]))))
            except (TypeError, ValueError):
                pass
    return out


def _hm(dt):
    return dt.strftime("%H:%M") if dt else ""


def crop_top(img, keep_top):
    """The top keep_top % of the picture, scaled back to the full width and height."""
    if keep_top >= 100:
        return img
    import cv2

    h = img.shape[0]
    part = img[:max(8, int(h * keep_top / 100))]
    return cv2.resize(part, (img.shape[1], h), interpolation=cv2.INTER_LINEAR)


def sky_colour(img):
    """Average colour of the top fifth of the picture, as "#rrggbb"."""
    top = img[:max(1, img.shape[0] // 5)]
    b, g, r = (int(v) for v in top.reshape(-1, 3).mean(axis=0))
    return f"#{r:02x}{g:02x}{b:02x}"


def strip(colours, n=COLOURS):
    """Boils a day's colours down to n evenly spaced ones."""
    if len(colours) <= n:
        return list(colours)
    return [colours[int(i * (len(colours) - 1) / (n - 1))] for i in range(n)]


class SkyLapse:
    def __init__(self, hub, clock=time.monotonic, now=datetime.datetime.now):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.now = now
        self.config.data["sky_lapse"] = clean_settings({}, self.config.data.get("sky_lapse"))
        self.frames = {}            # date -> [(datetime, jpeg bytes, {"temp", "sky", "colour"})]
        self._frames_lock = threading.Lock()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._last_shot = -1e9
        self.busy = None
        self.progress = 0.0
        self.last_error = ""

    @property
    def settings(self):
        return self.config.data["sky_lapse"]

    def update_settings(self, body):
        self.config.data["sky_lapse"] = clean_settings(body, self.settings)
        self.config.save()
        return self.settings

    @property
    def folder(self):
        return os.path.join(self.hub.storage.root, FOLDER)

    def path(self, date, ext):
        if not DATE_RE.match(date or ""):
            return None
        return os.path.join(self.folder, date + ext)

    # ---- when it's light ------------------------------------------------------------------

    def window(self, day):
        """(start, end) datetimes to film on `day`: dawn to dusk with a margin, from the
        postcode's sun times. None when there's no postcode (then the camera's own light/dark
        reading decides)."""
        area = getattr(self.hub, "area", None)
        try:
            if area is None or not area.located():
                return None
            from .area import sun_times

            t = sun_times(day, *area.spot())
            a, b = t.get("dawn") or t.get("sunrise"), t.get("dusk") or t.get("sunset")
            if not a or not b:
                return None
            a, b = [x.astimezone().replace(tzinfo=None) if getattr(x, "tzinfo", None) else x for x in (a, b)]
            m = datetime.timedelta(minutes=MARGIN)
            return a - m, b + m
        except Exception:
            return None

    def is_light(self, now):
        w = self.window(now.date())
        if w is not None:
            return w[0] <= now <= w[1]
        dl = getattr(self.hub, "daylight", None)
        return bool(dl is not None and dl.state)

    def camera(self):
        dl = getattr(self.hub, "daylight", None)
        if dl is not None:
            return dl.camera()
        cams = getattr(self.hub, "cameras", {}) or {}
        for cid, cam in cams.items():
            return cid, cam
        return None, None

    # ---- background -----------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._loop, name="skylapse", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        if self._stop.wait(40):
            return
        while True:
            try:
                self.shoot()
                self.tick()
            except Exception:
                log.exception("Sky time-lapse check failed")
            if self._stop.wait(10):
                return

    def _weather_now(self):
        """(temperature, words) for the label: the garden sensor and the camera's sky reading."""
        temp = words = None
        dl = getattr(self.hub, "daylight", None)
        if dl is not None:
            try:
                temp = dl.outdoor()[0]
                latest = dl.latest or {}
                if dl.state is not None:
                    from . import sky
                    words = sky.describe(dl.state, latest.get("sun"), latest.get("falling"), latest.get("snow_lying"))
            except Exception:
                pass
        return temp, words

    def _picture(self, cam):
        """The camera's full quality picture (privacy areas covered), or the live one when the PC
        is busy or the full one can't be had. Never the uncovered picture."""
        from . import quiet

        img = None
        if not quiet.busy(self.hub):
            try:
                img = cam.hires_frame(timeout=8)
            except Exception:
                img = None
        if img is None:
            raw = getattr(cam, "_frame", None)
            img = raw.copy() if raw is not None else None
        return img

    def shoot(self, now=None, force=False):
        """Takes a picture if one is due and it's light. True if it took one."""
        s = self.settings
        if not s["enabled"]:
            return False
        now = now or self.now()
        mono = self.clock()
        if not force and (mono - self._last_shot < s["every"] or not self.is_light(now)):
            return False
        cid, cam = self.camera()
        if cam is None:
            return False
        try:
            if not cam.status().get("online", True):
                return False
        except Exception:
            pass
        img = self._picture(cam)
        if img is None or getattr(img, "size", 0) == 0:
            return False
        import cv2

        from .summaries import fit

        img = fit(img)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if not ok:
            return False
        self._last_shot = mono
        temp, words = self._weather_now()
        meta = {"temp": None if temp is None else round(float(temp), 1), "sky": words, "colour": sky_colour(img),
                "camera": cid}
        day = now.date().isoformat()
        with self._frames_lock:
            shots = self.frames.setdefault(day, [])
            shots.append((now, buf.tobytes(), meta))
            if len(shots) > MAX_PICTURES:
                del shots[1::2]          # too many: keep every other one (the day just gets coarser)
        return True

    def tick(self, now=None):
        """Makes today's video once it's been dark a while, and any earlier day's still in memory."""
        now = now or self.now()
        if not self.settings["enabled"] or self.busy:
            return False
        made = False
        with self._frames_lock:
            days = sorted(self.frames)
        today = now.date().isoformat()
        for day in days:
            info = self.get(day)
            if info and not info.get("partial"):
                continue
            if day == today and not self._evening(now):
                continue
            try:
                self.make(day)
                made = True
            except Exception as e:
                log.exception("Sky time-lapse for %s failed", day)
                self.last_error = str(e)
        with self._frames_lock:
            for d in [d for d in self.frames if d < today]:
                del self.frames[d]
        if made:
            self.prune(now.date())
        return made

    def _evening(self, now):
        """True once today's filming is over (MAKE_AFTER minutes after last light)."""
        with self._frames_lock:
            shots = self.frames.get(now.date().isoformat()) or []
        if not shots:
            return False
        w = self.window(now.date())
        if w is not None:
            return now >= w[1] + datetime.timedelta(minutes=MAKE_AFTER)
        # No postcode: when nothing has been filmed for a while in the afternoon or evening.
        return now.hour >= 14 and (now - shots[-1][0]).total_seconds() >= MAKE_AFTER * 60

    def make_in_background(self, date):
        if self.busy:
            return False

        def run():
            try:
                self.make(date, manual=True)
            except Exception as e:
                log.exception("Sky time-lapse for %s failed", date)
                self.last_error = str(e)
        threading.Thread(target=run, name="skylapse-make", daemon=True).start()
        return True

    # ---- making one ---------------------------------------------------------------------

    def make(self, date, manual=False):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("A sky time-lapse is already being made")
        self.busy, self.progress, self.last_error = date, 0.0, ""
        try:
            return self._make(date, manual)
        finally:
            self.busy = None
            self._lock.release()

    def _make(self, date, manual):
        from . import quiet

        quiet.background_thread()
        os.makedirs(self.folder, exist_ok=True)
        with self._frames_lock:
            pics = list(self.frames.get(date) or [])
        if len(pics) < 2:
            raise RuntimeError("Not enough sky pictures that day yet")
        temps = [m["temp"] for _, _, m in pics if m.get("temp") is not None]
        words = {}
        for _, _, m in pics:
            if m.get("sky"):
                words[m["sky"]] = words.get(m["sky"], 0) + 1
        now = self.now()
        info = {"date": date, "pictures": len(pics), "from": _hm(pics[0][0]), "to": _hm(pics[-1][0]),
                "seconds": 0, "video": False, "made": now.isoformat(timespec="seconds"), "manual": manual,
                "low": min(temps) if temps else None, "high": max(temps) if temps else None,
                "sky": sorted(words.items(), key=lambda kv: -kv[1])[:4],
                "colours": strip([m["colour"] for _, _, m in pics]),
                "keep_top": self.settings["keep_top"],
                "partial": date >= now.date().isoformat() and not self._evening(now)}
        started = time.monotonic()
        seconds = self._render(date, pics)
        info.update(seconds=round(seconds, 1), video=seconds > 0)
        info["text"] = headline(info)
        log.info("Sky time-lapse for %s: %d pictures, %.0f s long, made in %.1f s", date, len(pics), seconds,
                 time.monotonic() - started)
        tmp = self.path(date, ".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=1)
        os.replace(tmp, self.path(date, ".json"))
        site = getattr(self.hub, "public_weather", None)
        if site is not None and hasattr(site, "forget"):
            site.forget()
        return info

    def _render(self, date, pics):
        import cv2
        import numpy as np

        from .camera import FFMPEG, NO_WINDOW
        from .summaries import text

        keep_top = self.settings["keep_top"]
        target = self.settings["seconds"]
        # Pictures a second: as many as fill the length asked for, between 6 and 25. Below 25,
        # FFmpeg blends each picture into the next so the clouds drift rather than jump.
        fps = max(6, min(FPS, round(len(pics) / max(1, target))))
        vf = [] if fps >= FPS else ["-vf", f"framerate=fps={FPS}:interp_start=0:interp_end=255:scene=100"]
        part = self.path(date, ".mp4.part")
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{WIDTH}x{HEIGHT}", "-r", str(fps), "-i", "pipe:0",
               *vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-pix_fmt", "yuv420p", "-threads", "2",
               "-movflags", "+faststart", "-an", "-f", "mp4", part]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                creationflags=NO_WINDOW)
        day_name = datetime.date.fromisoformat(date).strftime("%a %d %b")
        first, last = pics[0][0], pics[-1][0]
        span = max(1.0, (last - first).total_seconds())
        best, best_level = None, -1.0
        written = 0
        try:
            for i, (t, jpg, meta) in enumerate(pics):
                img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                if img is None or img.shape[:2] != (HEIGHT, WIDTH):
                    continue
                img = crop_top(img, keep_top)
                level = float(img[::8, ::8].mean())
                if level > best_level:
                    best, best_level = img.copy(), level
                text(img, f"{day_name}  {t:%H:%M}", (18, 44), 1.0)
                label = "  ".join(x for x in (f"{meta['temp']:.1f} C" if meta.get("temp") is not None else "",
                                              meta.get("sky") or "") if x)
                if label:
                    text(img, label, (WIDTH - 18, 44), 1.0, right=True)
                # A thin bar along the bottom: how far through the day's light this is.
                frac = (t - first).total_seconds() / span
                cv2.rectangle(img, (0, HEIGHT - 6), (int(WIDTH * frac), HEIGHT), (60, 190, 255), -1)
                proc.stdin.write(img.tobytes())
                written += 1
                self.progress = (i + 1) / len(pics)
                if self._stop.is_set():
                    raise RuntimeError("Stopped")
            proc.stdin.close()
            err = proc.stderr.read().decode(errors="replace")
            if proc.wait(timeout=600) != 0:
                raise RuntimeError("FFmpeg couldn't make the video: " + err.strip()[-300:])
        except BaseException:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                os.remove(part)
            except OSError:
                pass
            raise
        if not written:
            os.remove(part)
            return 0
        os.replace(part, self.path(date, ".mp4"))
        if best is not None:
            ok, buf = cv2.imencode(".jpg", best, [cv2.IMWRITE_JPEG_QUALITY, 82])
            if ok:
                with open(self.path(date, ".jpg"), "wb") as f:
                    f.write(buf.tobytes())
        return written / fps

    # ---- the list -------------------------------------------------------------------------

    def get(self, date):
        p = self.path(date, ".json")
        if not p:
            return None
        try:
            with open(p, "r", encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            return None
        info["video"] = bool(info.get("video")) and os.path.isfile(self.path(date, ".mp4"))
        info["picture"] = os.path.isfile(self.path(date, ".jpg"))
        info["text"] = headline(info)
        return info

    def items(self, limit=None):
        try:
            names = sorted((f for f in os.listdir(self.folder) if f.endswith(".json")), reverse=True)
        except OSError:
            return []
        out = []
        for f in names:
            info = self.get(f[:-5])
            if info:
                out.append(info)
                if limit and len(out) >= limit:
                    break
        return out

    def delete(self, date):
        found = False
        for ext in (".mp4", ".jpg", ".json"):
            p = self.path(date, ext)
            if p and os.path.exists(p):
                os.remove(p)
                found = True
        return found

    def prune(self, today=None):
        today = today or self.now().date()
        cutoff = (today - datetime.timedelta(days=self.settings["keep_days"])).isoformat()
        try:
            names = os.listdir(self.folder)
        except OSError:
            return
        for f in names:
            if DATE_RE.match(f[:10]) and f[:10] < cutoff:
                try:
                    os.remove(os.path.join(self.folder, f))
                except OSError:
                    pass

    def today_so_far(self):
        with self._frames_lock:
            shots = self.frames.get(self.now().date().isoformat()) or []
            return {"pictures": len(shots), "from": _hm(shots[0][0]) if shots else "",
                    "to": _hm(shots[-1][0]) if shots else "",
                    "megabytes": round(sum(len(j) for _, j, _ in shots) / 1e6, 1),
                    "colours": strip([m["colour"] for _, _, m in shots])}

    def status(self):
        cid, _ = self.camera()
        w = self.window(self.now().date())
        return {"settings": self.settings, "camera": cid, "busy": self.busy, "progress": round(self.progress, 2),
                "error": self.last_error, "today": self.today_so_far(),
                "window": [_hm(w[0]), _hm(w[1])] if w else None}

    # ---- the website --------------------------------------------------------------------

    def public(self, everything=False):
        """What the weather website may show: the last few days with a video, when switched on.
        everything=True is for the station view inside the app, which shows them whatever the website shares."""
        s = self.settings
        if not everything and (not s["enabled"] or not s["website"]):
            return []
        out = []
        for info in self.items(limit=s["website_days"]):
            if info.get("video") and not info.get("partial"):
                out.append({k: info.get(k) for k in ("date", "from", "to", "seconds", "low", "high", "sky", "colours",
                                                     "picture", "text")})
        return out

    def public_file(self, date, ext, everything=False):
        """The path of a video or picture the website may serve, or None."""
        if ext not in (".mp4", ".jpg") or not DATE_RE.match(date or ""):
            return None
        if not any(i["date"] == date for i in self.public(everything)):
            return None
        p = self.path(date, ext)
        return p if p and os.path.isfile(p) else None


MOSTLY = {"Raining": "rainy", "Snowing": "snowy", "Snow on the ground": "snowy underfoot"}


def headline(info):
    if not info.get("video"):
        return "Not enough sky pictures that day."
    s = f"{info.get('from')} to {info.get('to')} in {round(info.get('seconds') or 0)} s"
    lo, hi = info.get("low"), info.get("high")
    if lo is not None and hi is not None:
        s += f", {lo:.1f} to {hi:.1f}°C" if lo != hi else f", {lo:.1f}°C"
    sky = info.get("sky") or []
    if sky:
        word = str(sky[0][0])
        s += ", mostly " + MOSTLY.get(word, word.lower())
    return s + "."


def add_routes(app, hub):
    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse

    sl = hub.sky_lapse

    def need(date, ext):
        p = sl.path(date, ext)
        if not p or not os.path.isfile(p):
            raise HTTPException(404, "No sky time-lapse for that day")
        return p

    @app.get("/api/skylapse")
    def list_skylapse():
        return {**sl.status(), "items": sl.items(limit=90)}

    @app.put("/api/skylapse/settings")
    async def put_skylapse(request: Request):
        sl.update_settings(await request.json())
        site = getattr(hub, "public_weather", None)
        if site is not None and hasattr(site, "forget"):
            site.forget()
        return sl.status()

    @app.post("/api/skylapse/make")
    async def make_skylapse(request: Request):
        """Makes today's so far (or another day still in memory) now."""
        try:
            body = await request.json()
        except ValueError:
            body = {}
        date = str((body or {}).get("date") or sl.now().date().isoformat())
        if not DATE_RE.match(date):
            raise HTTPException(400, "Bad date")
        if len(sl.frames.get(date) or []) < 2:
            raise HTTPException(409, "Not enough sky pictures yet. They're taken while it's light.")
        if not sl.make_in_background(date):
            raise HTTPException(409, "A sky time-lapse is already being made. Try again in a minute.")
        return {"started": True, "date": date}

    @app.get("/api/skylapse/{date}/video")
    def skylapse_video(date: str, download: int = 0):
        p = need(date, ".mp4")
        headers = {"Cache-Control": "private, max-age=600"}
        if download:
            return FileResponse(p, media_type="video/mp4", filename=f"sky-{date}.mp4", headers=headers)
        return FileResponse(p, media_type="video/mp4", headers=headers)

    @app.get("/api/skylapse/{date}/picture.jpg")
    def skylapse_picture(date: str):
        return FileResponse(need(date, ".jpg"), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})

    @app.delete("/api/skylapse/{date}")
    def delete_skylapse(date: str):
        if not sl.delete(date):
            raise HTTPException(404, "No sky time-lapse for that day")
        return {"ok": True}
