"""Shrinks older recordings so the disk holds more of them.

After a few days (7 unless changed), each recording's video is made again with a more thorough
encoder. The picture looks the same to the eye and the file is often well under half the size,
because the camera's own encoder has to work in real time and can't squeeze as hard.

Never shrunk:
- recordings marked Keep (the star in the player), which are never deleted automatically either
- recordings exported as evidence, so the police or an insurer can be shown the original
- anything still being recorded or saved

Backups are never touched: the backup folder keeps the original video (backup.py doesn't copy
a shrunk video over a backup it has already made).

The new file is checked before it replaces the original: it must play for as long as the
original and be clearly smaller, or the original is kept and the recording isn't tried again.
It runs one recording at a time, at low priority, so recording and the viewer are never held up.
"""
import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time

from . import privacy, quiet

log = logging.getLogger("camhub.shrink")

DEFAULTS = {"enabled": True, "after_days": 7, "size": "full"}
SIZES = {
    # Same picture size as the camera, so number plates and faces stay as sharp as they were.
    "full": {"crf": "26", "scale": None},
    # Shrunk to 1080p (1920 wide): about half as big again.
    "hd": {"crf": "27", "scale": 1920},
}
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CAM_RE = re.compile(r"^[A-Za-z0-9-]+$")
MIN_SAVING = 0.85   # the new file must be at most 85% of the old one, or it isn't worth it
MAX_TRIES = 2
STATS_FILE = "shrink-stats.json"


def settings(config):
    s = dict(DEFAULTS)
    s.update((config.storage.get("shrink") or {}))
    if s.get("size") not in SIZES:
        s["size"] = "full"
    try:
        s["after_days"] = max(1, min(365, int(s.get("after_days") or 7)))
    except (TypeError, ValueError):
        s["after_days"] = 7
    s["enabled"] = bool(s.get("enabled"))
    return s


def protected(meta):
    """Recordings whose original video must stay as it is."""
    return bool(meta.get("keep") or meta.get("evidence"))


def _ffprobe():
    from .camera import FFMPEG
    folder, name = os.path.split(FFMPEG)
    probe = name.replace("ffmpeg", "ffprobe") if "ffmpeg" in name else "ffprobe"
    return os.path.join(folder, probe) if folder else probe


def duration(path):
    """Seconds of video in a file, or None if it can't be read."""
    try:
        r = subprocess.run([_ffprobe(), "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", path],
                           capture_output=True, timeout=60, creationflags=privacy._flags())
        return float(r.stdout.decode().strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def encode_cmd(src, dst, size="full"):
    from .camera import FFMPEG
    opts = SIZES.get(size, SIZES["full"])
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
           "-map", "0:v:0", "-map", "0:a?"]
    if opts["scale"]:
        # Only ever smaller, never bigger, and keep the shape.
        cmd += ["-vf", f"scale='min({opts['scale']},iw)':-2"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", opts["crf"], "-pix_fmt", "yuv420p",
            "-threads", "2", "-c:a", "copy", "-movflags", "+faststart", "-f", "mp4", dst]
    return cmd


class Shrinker:
    def __init__(self, config, storage, busy=None, hub=None):
        self.config = config
        self.storage = storage
        self.hub = hub     # for how busy the PC is (quiet.py): shrinking waits for a quieter time
        self.busy = busy or (lambda clip_id: False)   # True while a clip is still being written
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.current = None
        self.stats = self._load_stats()

    # ---- what's been saved ---------------------------------------------------------

    @property
    def _stats_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(self.config.path)), STATS_FILE)

    def _load_stats(self):
        try:
            with open(self._stats_path, "r", encoding="utf-8") as f:
                s = json.load(f)
            return {"clips": int(s.get("clips", 0)), "saved_bytes": int(s.get("saved_bytes", 0)),
                    "last": s.get("last")}
        except (OSError, ValueError, TypeError, AttributeError):
            return {"clips": 0, "saved_bytes": 0, "last": None}

    def _save_stats(self):
        try:
            tmp = self._stats_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.stats, f)
            os.replace(tmp, self._stats_path)
        except OSError:
            pass

    def status(self):
        s = settings(self.config)
        return {**s, "clips": self.stats["clips"], "saved_bytes": self.stats["saved_bytes"],
                "last": self.stats.get("last"), "working_on": self.current,
                "waiting": self.count_waiting() if s["enabled"] else 0}

    # ---- which recordings ------------------------------------------------------------

    def candidates(self, today=None):
        """Recordings old enough to shrink, oldest first: (clip id, path without extension)."""
        s = settings(self.config)
        today = today or datetime.date.today()
        cutoff = (today - datetime.timedelta(days=s["after_days"])).isoformat()
        root = self.storage.root
        try:
            cams = [c for c in os.listdir(root) if CAM_RE.match(c) and os.path.isdir(os.path.join(root, c))]
        except OSError:
            return
        days = []
        for cam in cams:
            try:
                days += [(d, cam) for d in os.listdir(os.path.join(root, cam)) if DAY_RE.match(d) and d < cutoff]
            except OSError:
                continue
        for day, cam in sorted(days):
            folder = os.path.join(root, cam, day)
            try:
                files = set(os.listdir(folder))
            except OSError:
                continue
            for f in sorted(files):
                if not f.endswith(".mp4"):
                    continue
                stem = f[:-4]
                if stem + ".mp4.part" in files:
                    continue
                clip_id = f"{cam}_{day.replace('-', '')}_{stem}"
                meta = self.storage._read_meta(os.path.join(folder, stem + ".json"))
                if meta.get("shrunk") or meta.get("shrink_skip") or protected(meta):
                    continue
                if int(meta.get("shrink_tries") or 0) >= MAX_TRIES:
                    continue
                yield clip_id, os.path.join(folder, stem)

    def count_waiting(self, limit=100000):
        n = 0
        for _ in self.candidates():
            n += 1
            if n >= limit:
                break
        return n

    # ---- shrinking one --------------------------------------------------------------

    def shrink(self, clip_id, base):
        """Shrinks one recording. Returns the bytes saved (0 if it was kept as it was)."""
        src = base + ".mp4"
        tmp = base + ".shrink.mp4"
        s = settings(self.config)
        try:
            st = os.stat(src)
        except OSError:
            return 0
        old_len = duration(src)
        if not old_len:
            self._mark(clip_id, {"shrink_skip": "unreadable"})
            return 0
        self.current = clip_id
        try:
            with privacy._encode_lock:   # one video encode at a time on this PC
                if self._stop.is_set():
                    return 0
                try:
                    r = subprocess.run(encode_cmd(src, tmp, s["size"]), capture_output=True,
                                       timeout=max(600, int(old_len * 20)), creationflags=_idle_flags())
                    ok = r.returncode == 0
                    err = r.stderr.decode(errors="replace")[-300:]
                except (OSError, subprocess.TimeoutExpired) as e:
                    ok, err = False, str(e)
            if not ok or not os.path.exists(tmp):
                log.warning("Couldn't shrink %s: %s", clip_id, err)
                self._fail(clip_id)
                return 0
            new_size = os.path.getsize(tmp)
            new_len = duration(tmp)
            if not new_len or abs(new_len - old_len) > max(1.0, old_len * 0.03):
                log.warning("Shrunk %s didn't play for as long as the original (%.1fs, was %.1fs), so "
                            "the original is kept", clip_id, new_len or 0, old_len)
                self._fail(clip_id)
                return 0
            if new_size > st.st_size * MIN_SAVING:
                # Already as small as it'll go (a quiet scene, or the camera squeezes it well).
                self._mark(clip_id, {"shrink_skip": "already small"})
                return 0
            # The clip may have been deleted, marked Keep or exported meanwhile: check again.
            meta = self.storage.clip_meta(clip_id)
            if not os.path.exists(src) or protected(meta) or self.busy(clip_id):
                return 0
            try:
                os.replace(tmp, src)
            except OSError:
                # Being played or copied right now (Windows won't replace an open file). Try later.
                return 0
            try:
                os.utime(src, (st.st_atime, st.st_mtime))   # it's still the recording from then
            except OSError:
                pass
            saved = st.st_size - new_size
            self._mark(clip_id, {"shrunk": {"from": st.st_size, "to": new_size, "size": s["size"],
                                            "at": datetime.datetime.now().isoformat(timespec="seconds")}})
            self.storage.forget_usage()
            with self._lock:
                self.stats["clips"] += 1
                self.stats["saved_bytes"] += saved
                self.stats["last"] = clip_id
                self._save_stats()
            log.info("Shrunk %s from %.1f MB to %.1f MB", clip_id, st.st_size / 1e6, new_size / 1e6)
            return saved
        finally:
            self.current = None
            try:
                os.remove(tmp)
            except OSError:
                pass

    def _mark(self, clip_id, values):
        self.storage.update_meta(clip_id, values)

    def _fail(self, clip_id):
        tries = int(self.storage.clip_meta(clip_id).get("shrink_tries") or 0) + 1
        self._mark(clip_id, {"shrink_tries": tries})

    # ---- running in the background ------------------------------------------------------

    def run_once(self, limit=None, budget_seconds=1500):
        """Shrinks waiting recordings for up to budget_seconds. Returns how many were done."""
        if not settings(self.config)["enabled"]:
            return 0
        done = 0
        started = time.monotonic()
        for clip_id, base in list(self.candidates()):
            if self._stop.is_set() or not settings(self.config)["enabled"]:
                break
            if self.busy(clip_id):
                continue
            if self.hub is not None and quiet.busy(self.hub):
                log.info("The PC is busy, so shrinking recordings waits for a quieter time")
                break
            if self.shrink(clip_id, base):
                done += 1
            if (limit and done >= limit) or time.monotonic() - started > budget_seconds:
                break
        return done

    def start(self, interval=1800, first_delay=300):
        def loop():
            # Let the recorder settle after starting up before using the processor.
            if self._stop.wait(first_delay):
                return
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception:
                    log.exception("Shrinking recordings failed")
                self._stop.wait(interval)

        threading.Thread(target=loop, name="shrink", daemon=True).start()

    def stop(self):
        self._stop.set()


def _idle_flags():
    """Lowest priority on Windows, so the PC and the recorder always come first."""
    flags = privacy._flags()
    if os.name == "nt":
        flags = (flags & ~0x00004000) | 0x00000040   # IDLE_PRIORITY_CLASS instead of below normal
    return flags


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    @app.get("/api/shrink")
    def get_shrink():
        return hub.shrinker.status()

    @app.put("/api/shrink")
    async def put_shrink(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(400, "Send the settings")
        cur = settings(hub.config)
        if "enabled" in body:
            cur["enabled"] = bool(body["enabled"])
        if "after_days" in body:
            try:
                cur["after_days"] = max(1, min(365, int(body["after_days"])))
            except (TypeError, ValueError):
                raise HTTPException(400, "Use a whole number of days")
        if "size" in body:
            if body["size"] not in SIZES:
                raise HTTPException(400, "Unknown size")
            cur["size"] = body["size"]
        hub.config.storage["shrink"] = {k: cur[k] for k in DEFAULTS}
        hub.config.save()
        return hub.shrinker.status()

    @app.post("/api/clips/{clip_id}/keep")
    async def keep_clip(clip_id: str, request: Request):
        """Marks a recording Keep (never shrunk or deleted automatically), or unmarks it."""
        body = await request.json()
        keep = bool(body.get("keep")) if isinstance(body, dict) else True
        if not hub.storage.update_meta(clip_id, {"keep": keep}):
            raise HTTPException(404, "Clip not found")
        return {"ok": True, "keep": keep}
