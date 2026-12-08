"""Day timelapses: each camera's whole day as a video of about 30 seconds, made just after
midnight, with the time on the picture and a red mark while something was being recorded.

A picture is taken every couple of minutes (86400 s / (30 s x 25 pictures a second) = one
every 115 s). They are kept in memory, not on disk, so the disk is still only written to when
something happens; the video is written once a day. If the PC restarts during the day the
pictures before then are lost, and the day's recording photos fill the gap instead.

Settings live in config.json under "timelapse":
    {"enabled": true, "seconds": 30, "ready": "00:10", "keep_days": 14}
Files: <storage>/_timelapse/<YYYY-MM-DD>_<camera>.mp4 with a .jpg picture (from midday) and a
.json of details. The folder name starts with "_" so it is never mistaken for a camera.
"""
import collections
import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time

from . import privacy, quiet

log = logging.getLogger("camhub.timelapse")

DEFAULTS = {"enabled": True, "seconds": 30, "ready": "00:10", "keep_days": 14}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CAM_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
FOLDER = "_timelapse"
WIDTH, HEIGHT, FPS = 1280, 720, 25
MIN_EVERY, MAX_EVERY = 20, 600


def clean_settings(b):
    out = dict(DEFAULTS)
    if "enabled" in b:
        out["enabled"] = bool(b["enabled"])
    v = str(b.get("ready") or DEFAULTS["ready"])
    out["ready"] = v if TIME_RE.match(v) else DEFAULTS["ready"]
    for k, lo, hi in (("seconds", 10, 300), ("keep_days", 1, 365)):
        try:
            out[k] = max(lo, min(hi, int(b.get(k, DEFAULTS[k]))))
        except (TypeError, ValueError):
            out[k] = DEFAULTS[k]
    return out


def every_seconds(s):
    """How often to take a picture so a whole day lasts about s["seconds"]."""
    return max(MIN_EVERY, min(MAX_EVERY, 86400 / (s["seconds"] * FPS)))


def _hires(cam):
    """A full quality picture for the timelapse: the latest keyframe (one picture to decode
    instead of a few dozen), from cameras that offer that."""
    try:
        return cam.hires_frame(timeout=8, quick=True)
    except TypeError:
        return cam.hires_frame(timeout=8)


class Timelapses:
    def __init__(self, hub):
        self.hub = hub
        self.config = hub.config
        self.config.data["timelapse"] = clean_settings(self.config.data.get("timelapse") or {})
        # camera id -> date -> [(datetime, jpeg bytes, recording?)]
        self.frames = collections.defaultdict(lambda: collections.defaultdict(list))
        self._frames_lock = threading.Lock()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._last_shot = {}
        self.busy = None
        self.progress = 0.0
        self.last_error = ""

    @property
    def settings(self):
        return self.config.data["timelapse"]

    @property
    def folder(self):
        return os.path.join(self.hub.storage.root, FOLDER)

    def path(self, date, cam_id, ext):
        if not DATE_RE.match(date or "") or not CAM_RE.match(cam_id or ""):
            return None
        return os.path.join(self.folder, f"{date}_{cam_id}{ext}")

    # ---- background -----------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._clock, name="timelapse", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _clock(self):
        quiet.background_thread()
        if self._stop.wait(30):
            return
        while True:
            try:
                self.shoot()
                self.tick()
            except Exception:
                log.exception("Timelapse check failed")
            if self._stop.wait(10):
                return

    def shoot(self, now=None, force=False):
        """Takes a picture from each camera that is due one. Returns how many were taken."""
        if not self.settings["enabled"]:
            return 0
        import cv2

        from .summaries import fit

        now = now or datetime.datetime.now()
        mono = time.monotonic()
        gap = every_seconds(self.settings)
        taken = 0
        for cam_id, cam in list(self.hub.cameras.items()):
            if not force and mono - self._last_shot.get(cam_id, -1e9) < gap:
                continue
            img = None
            try:
                st = cam.status()
            except Exception:
                st = {}
            if not st.get("online", True):
                continue
            try:
                img = _hires(cam)
            except Exception:
                img = None
            if img is None:
                raw = getattr(cam, "_frame", None)
                img = raw.copy() if raw is not None else None
            if img is None:
                continue
            ok, buf = cv2.imencode(".jpg", fit(img), [cv2.IMWRITE_JPEG_QUALITY, 72])
            if not ok:
                continue
            self._last_shot[cam_id] = mono
            with self._frames_lock:
                self.frames[cam_id][now.date().isoformat()].append((now, buf.tobytes(), bool(st.get("recording"))))
            taken += 1
        return taken

    def tick(self, now=None):
        """After the ready time, makes yesterday's timelapses that aren't made yet."""
        s = self.settings
        now = now or datetime.datetime.now()
        if not s["enabled"] or now.strftime("%H:%M") < s["ready"] or self.busy:
            return False
        day = (now.date() - datetime.timedelta(days=1)).isoformat()
        made = False
        for cam_id in self._cameras_for(day):
            info = self.get(day, cam_id)
            if not info or info.get("partial"):
                try:
                    self.make(day, cam_id)
                    made = True
                except Exception as e:
                    log.exception("Timelapse for %s %s failed", day, cam_id)
                    self.last_error = str(e)
        self._forget_before(now.date().isoformat())
        if made:
            self.prune(now.date())
        return made

    def _cameras_for(self, day):
        """Cameras with something for that day: pictures in memory or recordings."""
        cams = set()
        with self._frames_lock:
            for cam_id, days in self.frames.items():
                if days.get(day):
                    cams.add(cam_id)
        for c in self.hub.storage.clips(day):
            cams.add(c["camera"])
        return sorted(c for c in cams if CAM_RE.match(c))

    def _forget_before(self, date):
        with self._frames_lock:
            for days in self.frames.values():
                for d in [d for d in days if d < date]:
                    del days[d]

    def make_in_background(self, date, cam_id=None):
        if self.busy:
            return False

        def run():
            for c in ([cam_id] if cam_id else self._cameras_for(date) or list(self.hub.cameras)):
                try:
                    self.make(date, c, manual=True)
                except Exception as e:
                    log.exception("Timelapse for %s %s failed", date, c)
                    self.last_error = str(e)
        threading.Thread(target=run, name="timelapse-make", daemon=True).start()
        return True

    # ---- making one -----------------------------------------------------------------

    def pictures_for(self, date, cam_id):
        """The day's pictures in time order: [(datetime, jpeg or path, recording?)]. Gaps of
        more than a few minutes in memory (the PC was restarted, or the camera was offline)
        are filled with the photos of recordings made then."""
        with self._frames_lock:
            shots = list(self.frames.get(cam_id, {}).get(date, []))
        gap = every_seconds(self.settings) * 3
        times = [t for t, _, _ in shots]
        clips = []
        for c in self.hub.storage.clips(date, cam_id):
            try:
                t = datetime.datetime.fromisoformat(c["start"])
            except ValueError:
                continue
            base = self.hub.storage.clip_base(c["id"])
            if base and os.path.isfile(base + ".jpg"):
                clips.append((t, base + ".jpg", True))
        # Recording photos only where there is no picture from memory nearby.
        extra = [c for c in clips if not any(abs((c[0] - t).total_seconds()) < gap for t in times)]
        out = sorted(shots + extra, key=lambda x: x[0])
        return out

    def make(self, date, cam_id, manual=False):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("A timelapse is already being made")
        self.busy, self.progress, self.last_error = f"{date}_{cam_id}", 0.0, ""
        try:
            return self._make(date, cam_id, manual)
        finally:
            self.busy = None
            self._lock.release()

    def _make(self, date, cam_id, manual):
        os.makedirs(self.folder, exist_ok=True)
        pics = self.pictures_for(date, cam_id)
        cam_cfg = self.config.camera(cam_id) or {}
        name = cam_cfg.get("name") or cam_id
        info = {"date": date, "camera": cam_id, "camera_name": name, "pictures": len(pics),
                "recordings": len(self.hub.storage.clips(date, cam_id)), "seconds": 0, "video": False,
                "from": pics[0][0].strftime("%H:%M") if pics else "", "to": pics[-1][0].strftime("%H:%M") if pics else "",
                "made": datetime.datetime.now().isoformat(timespec="seconds"), "manual": manual, "marks": [],
                # Today so far: made again in full after midnight.
                "partial": date >= datetime.date.today().isoformat()}
        for ext in (".mp4", ".jpg"):
            try:
                os.remove(self.path(date, cam_id, ext))
            except OSError:
                pass
        if len(pics) >= 2:
            started = time.monotonic()
            seconds, marks = self._render(date, cam_id, name, pics)
            info.update(seconds=round(seconds, 1), video=seconds > 0, marks=marks)
            log.info("Timelapse for %s %s: %d pictures, %.0f s long, made in %d s", date, cam_id, len(pics),
                     seconds, time.monotonic() - started)
        tmp = self.path(date, cam_id, ".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=1)
        os.replace(tmp, self.path(date, cam_id, ".json"))
        if info["video"] and not manual:
            self.hub.events.publish({"type": "timelapse", "date": date, "camera": cam_id, "camera_name": name,
                                     "seconds": info["seconds"], "text": headline(info)})
        return info

    def _render(self, date, cam_id, name, pics):
        import cv2
        import numpy as np

        from .camera import FFMPEG
        from .summaries import fit, text

        target = self.settings["seconds"]
        # Few pictures (a short day so far): slow down rather than flash by, down to 4 a second.
        fps = max(4, min(FPS, round(len(pics) / max(1, target))))
        part = self.path(date, cam_id, ".mp4.part")
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{WIDTH}x{HEIGHT}", "-r", str(fps), "-i", "pipe:0",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-threads", "2",
               "-movflags", "+faststart", "-f", "mp4", part]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                creationflags=privacy._flags())  # below normal priority
        written = 0
        marks = []
        thumb, thumb_gap = None, 1e9
        noon = datetime.datetime.combine(datetime.date.fromisoformat(date), datetime.time(12, 0))
        day_name = datetime.date.fromisoformat(date).strftime("%a %d %b")
        try:
            for i, (t, src, recording) in enumerate(pics):
                if isinstance(src, (bytes, bytearray)):
                    img = cv2.imdecode(np.frombuffer(src, np.uint8), cv2.IMREAD_COLOR)
                else:
                    img = cv2.imread(src)
                if img is None or img.size == 0:
                    continue
                img = fit(img)
                if abs((t - noon).total_seconds()) < thumb_gap:
                    thumb, thumb_gap = img.copy(), abs((t - noon).total_seconds())
                text(img, f"{name}  {day_name}  {t:%H:%M}", (16, 40), 0.9)
                if recording:
                    cv2.circle(img, (WIDTH - 30, 30), 10, (40, 40, 230), -1, cv2.LINE_AA)
                    text(img, "Recording", (WIDTH - 48, 40), 0.8, right=True)
                    if not marks or written / fps - marks[-1]["t"] > 1.0:
                        marks.append({"t": round(written / fps, 2), "time": t.strftime("%H:%M")})
                # A thin bar along the bottom showing how far through the day this is.
                frac = (t.hour * 3600 + t.minute * 60 + t.second) / 86400
                cv2.rectangle(img, (0, HEIGHT - 6), (int(WIDTH * frac), HEIGHT), (0, 200, 255), -1)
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
            return 0, []
        os.replace(part, self.path(date, cam_id, ".mp4"))
        if thumb is not None:
            ok, buf = cv2.imencode(".jpg", thumb, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                with open(self.path(date, cam_id, ".jpg"), "wb") as f:
                    f.write(buf.tobytes())
        return written / fps, marks

    # ---- the list ---------------------------------------------------------------------

    def items(self):
        out = []
        try:
            names = sorted((f for f in os.listdir(self.folder) if f.endswith(".json")), reverse=True)
        except OSError:
            return out
        for f in names:
            date, _, cam_id = f[:-5].partition("_")
            info = self.get(date, cam_id)
            if info:
                info = {k: v for k, v in info.items() if k != "marks"}
                info["text"] = headline(info)
                out.append(info)
        return out

    def get(self, date, cam_id):
        p = self.path(date, cam_id, ".json")
        if not p:
            return None
        try:
            with open(p, "r", encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            return None
        info["video"] = bool(info.get("video")) and os.path.isfile(self.path(date, cam_id, ".mp4"))
        info["picture"] = os.path.isfile(self.path(date, cam_id, ".jpg"))
        info["text"] = headline(info)
        return info

    def delete(self, date, cam_id):
        found = False
        for ext in (".mp4", ".jpg", ".json"):
            p = self.path(date, cam_id, ext)
            if p and os.path.exists(p):
                os.remove(p)
                found = True
        return found

    def prune(self, today=None):
        today = today or datetime.date.today()
        cutoff = (today - datetime.timedelta(days=self.settings["keep_days"])).isoformat()
        try:
            names = os.listdir(self.folder)
        except OSError:
            return
        for f in names:
            date = f[:10]
            if DATE_RE.match(date) and date < cutoff:
                try:
                    os.remove(os.path.join(self.folder, f))
                except OSError:
                    pass

    def memory_status(self):
        with self._frames_lock:
            n = sum(len(v) for days in self.frames.values() for v in days.values())
            size = sum(len(j) for days in self.frames.values() for v in days.values() for _, j, _ in v)
        return {"pictures": n, "megabytes": round(size / 1e6, 1), "every_seconds": round(every_seconds(self.settings))}


def headline(info):
    if not info.get("video"):
        return "Not enough pictures that day for a timelapse."
    s = f"{info.get('from')} to {info.get('to')} in {round(info.get('seconds') or 0)} s"
    n = info.get("recordings") or 0
    if n:
        s += f", {n} recording{'s' if n != 1 else ''}"
    return s + "."


def add_routes(app, hub):
    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse

    tl = hub.timelapse

    def need(date, cam, ext):
        p = tl.path(date, cam, ext)
        if not p or not os.path.isfile(p):
            raise HTTPException(404, "No timelapse for that day")
        return p

    @app.get("/api/timelapses")
    def list_timelapses():
        return {"settings": tl.settings, "items": tl.items(), "busy": tl.busy,
                "progress": round(tl.progress, 2), "error": tl.last_error, "memory": tl.memory_status()}

    @app.put("/api/timelapses/settings")
    async def put_timelapse_settings(request: Request):
        body = await request.json()
        merged = dict(tl.settings)
        merged.update(body or {})
        hub.config.data["timelapse"] = clean_settings(merged)
        hub.config.save()
        return hub.config.data["timelapse"]

    @app.post("/api/timelapses/make")
    async def make_timelapse(request: Request):
        """Makes one now: today so far unless another day is given."""
        try:
            body = await request.json()
        except ValueError:
            body = {}
        body = body or {}
        date = str(body.get("date") or datetime.date.today().isoformat())
        cam = body.get("camera") or None
        if not DATE_RE.match(date) or (cam and not CAM_RE.match(str(cam))):
            raise HTTPException(400, "Bad date or camera")
        if not tl.make_in_background(date, cam):
            raise HTTPException(409, "A timelapse is already being made. Try again in a minute.")
        return {"started": True, "date": date}

    @app.get("/api/timelapses/{date}/{cam}")
    def get_timelapse(date: str, cam: str):
        info = tl.get(date, cam)
        if not info:
            raise HTTPException(404, "No timelapse for that day")
        return info

    @app.get("/api/timelapses/{date}/{cam}/video")
    def timelapse_video(date: str, cam: str, download: int = 0):
        p = need(date, cam, ".mp4")
        headers = {"Cache-Control": "private, max-age=600"}
        if download:
            return FileResponse(p, media_type="video/mp4", filename=f"timelapse-{cam}-{date}.mp4", headers=headers)
        return FileResponse(p, media_type="video/mp4", headers=headers)

    @app.get("/api/timelapses/{date}/{cam}/picture.jpg")
    def timelapse_picture(date: str, cam: str):
        return FileResponse(need(date, cam, ".jpg"), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})

    @app.delete("/api/timelapses/{date}/{cam}")
    def delete_timelapse(date: str, cam: str):
        if not tl.delete(date, cam):
            raise HTTPException(404, "No timelapse for that day")
        return {"ok": True}
