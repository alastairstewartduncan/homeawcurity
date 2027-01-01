"""One camera: reads its streams, watches for motion and people, records clips.

Two background threads per camera:
- StreamReader copies the main (high quality) stream through ffmpeg as MPEG-TS and
  keeps the last few seconds in memory. When a clip is open it also feeds that clip.
- Analyzer decodes the small sub stream with OpenCV, looks for motion outside the
  ignore zones and, if asked, checks for people. It also serves the live picture.

Nothing is written to disk unless a clip is being recorded.
"""
import collections
import datetime
import inspect
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

import cv2
import numpy as np

from . import perf, privacy
from .follow import Follower
from .tamper import TamperWatch
from .tsbuffer import PreRollBuffer, TsPacketizer, TsStream, count_pictures
from .viewmotion import FULL_FRAME, ViewTracker, project_masks

log = logging.getLogger("camhub.camera")

FFMPEG = os.environ.get("CAMHUB_FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # hide console windows on Windows


def redact(text):
    """Hides camera passwords before anything goes in the log."""
    text = re.sub(r"(rtsps?://)[^/@\s]+@", r"\1****@", text)
    return re.sub(r"(password=)[^&_\s]+", r"\1****", text, flags=re.I)


def _is_rtsp(url):
    return url.lower().startswith(("rtsp://", "rtsps://"))


def _input_args(url, wallclock=False):
    # Some cameras (Hiseeu/XMeye) send packets without timestamps, which MPEG-TS can't
    # hold. Stamping them with the PC's clock fixes that.
    extra = ["-use_wallclock_as_timestamps", "1"] if wallclock else []
    if _is_rtsp(url):
        return ["-rtsp_transport", "tcp", "-timeout", "10000000", *extra, "-i", url]
    # Anything else (a test video file) is played in real time, on a loop.
    return ["-re", "-stream_loop", "-1", *extra, "-i", url]


def _plain_error(text):
    """Turns an ffmpeg error line into something a person can act on."""
    text = re.sub(r"^\[[^\]]*\]\s*", "", text)
    low = text.lower()
    if "401" in low or "unauthorized" in low:
        return "the camera refused the user name or password."
    if "connection refused" in low:
        return "the camera refused the connection. Check its IP address."
    if "timed out" in low or "timeout" in low:
        return "the camera didn't answer in time. Check it's on and connected."
    if "pts" in low or "mux" in low:
        return "the camera's video has missing timestamps. Trying another way to read it."
    return text[:200]


class FfmpegCapture:
    """Decodes a stream with our own ffmpeg, for when OpenCV can't open it itself.

    Offers the parts of cv2.VideoCapture the analyzer uses: read(), get(), release().
    """

    MAX_WIDTH = 960

    def __init__(self, url):
        from .discovery import probe

        self.proc = None
        info = probe(url, timeout=10) if _is_rtsp(url) else self._probe_file(url)
        if not info:
            return
        w, h = info[0], info[1]
        if w > self.MAX_WIDTH:
            h = int(h * self.MAX_WIDTH / w) // 2 * 2
            w = self.MAX_WIDTH
        self.size = (w, h)
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", *_input_args(url, wallclock=_is_rtsp(url)),
               "-map", "0:v:0", "-an",
               "-vf", f"scale={w}:{h}", "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"]
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except OSError:
            self.proc = None
            return
        threading.Thread(target=self._log_stderr, daemon=True).start()

    def _log_stderr(self):
        for line in self.proc.stderr:
            text = line.decode(errors="replace").strip()
            if text and not text.startswith("Last message repeated"):
                log.warning("ffmpeg (live picture): %s", redact(text))

    @staticmethod
    def _probe_file(path):
        from .discovery import _ffprobe

        try:
            r = subprocess.run([_ffprobe(), "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=width,height", "-of", "csv=p=0", path],
                               capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
            w, h = r.stdout.strip().split(",")[:2]
            return int(w), int(h), None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None

    def isOpened(self):
        return self.proc is not None

    def read(self):
        w, h = self.size
        need = w * h * 3
        buf = bytearray()
        while len(buf) < need:
            chunk = self.proc.stdout.read(need - len(buf))
            if not chunk:
                return False, None
            buf += chunk
        return True, np.frombuffer(bytes(buf), np.uint8).reshape(h, w, 3)

    def get(self, prop):
        return 0

    def set(self, *a):
        return False

    def release(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()


class ClipWriter:
    """Pipes MPEG-TS into ffmpeg, which writes an MP4 without re-encoding the video."""

    def __init__(self, base_path, clip_id, cam_id, started, trigger, person, thumb_jpeg, header_bytes,
                 started_mono=None, privacy_settings=None, views=None):
        self.base = base_path
        self.privacy = privacy_settings  # areas to cover once the clip is finished, or None
        # Where the privacy areas were over time, when the camera turned by itself during the
        # clip: views(start, end) -> [(seconds into the clip, masks)] or None.
        self.views = views
        self.clip_id = clip_id
        self.cam_id = cam_id
        self.started = started
        self.started_mono = started_mono or time.monotonic()
        self.trigger = trigger
        self.person = person
        self.seen = []  # names and things spotted during the clip, e.g. "Stranger", "Parcel"
        self.part = base_path + ".mp4.part"
        if thumb_jpeg is not None:
            with open(base_path + ".jpg", "wb") as f:
                f.write(thumb_jpeg)
        cmd = [
            FFMPEG, "-hide_banner", "-loglevel", "error",
            "-fflags", "+genpts+discardcorrupt", "-f", "mpegts", "-i", "pipe:0",
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c", "copy", "-avoid_negative_ts", "make_zero",
            "-f", "mp4", "-y", self.part,
        ]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self.q = queue.Queue(maxsize=2000)
        self.closed = False
        self.thread = threading.Thread(target=self._pump, name=f"clip-{clip_id}", daemon=True)
        self.thread.start()
        if header_bytes:
            self.write(header_bytes)

    def write(self, data):
        if self.closed:
            return
        try:
            self.q.put_nowait(data)
        except queue.Full:
            log.warning("Clip writer for %s is falling behind, dropping data", self.clip_id)

    def _pump(self):
        try:
            while True:
                data = self.q.get()
                if data is None:
                    break
                self.proc.stdin.write(data)
        except (BrokenPipeError, OSError, ValueError):
            log.error("Clip writer for %s stopped early", self.clip_id)
        finally:
            try:
                self.proc.stdin.close()
            except OSError:
                pass

    def close(self, on_done=None):
        """Finishes the file in the background, then calls on_done(meta or None)."""
        if self.closed:
            return
        self.closed = True
        self.ended_mono = time.monotonic()
        duration = round(self.ended_mono - self.started_mono, 1)
        self.q.put(None)

        def finish():
            self.thread.join(timeout=30)
            # The pump has closed ffmpeg's input. Python 3.12's communicate() tries to flush it
            # again and fails, which left every finished clip unsaved, so let go of it first.
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            self.proc.stdin = None
            try:
                _, err = self.proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                _, err = self.proc.communicate()
            meta = None
            if self.proc.returncode == 0 and os.path.exists(self.part) and os.path.getsize(self.part) > 0:
                masked = self._cover_privacy_areas()
                os.replace(self.part, self.base + ".mp4")
                meta = {
                    "id": self.clip_id,
                    "camera": self.cam_id,
                    "start": self.started.isoformat(timespec="seconds"),
                    "duration": duration,
                    "person": self.person,
                    "trigger": self.trigger,
                }
                if masked:
                    meta["privacy_masked"] = True
                if self.seen:
                    meta["seen"] = list(self.seen)
                with open(self.base + ".json", "w", encoding="utf-8") as f:
                    json.dump(meta, f)
                log.info("Saved clip %s (%.0f s)", self.clip_id, duration)
            else:
                log.error("Clip %s failed: %s", self.clip_id, (err or b"").decode(errors="replace")[-500:])
                for p in (self.part, self.base + ".jpg"):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            if on_done:
                on_done(meta)

        threading.Thread(target=finish, name=f"finish-{self.clip_id}", daemon=True).start()

    def _cover_privacy_areas(self):
        """Makes the finished clip again with the privacy areas covered. True if it did."""
        if not self.privacy:
            return False
        tmp = self.base + ".private.mp4.part"
        timeline = None
        if self.views is not None:
            try:
                timeline = self.views(self.started_mono, getattr(self, "ended_mono", time.monotonic()))
            except Exception:
                log.exception("Couldn't work out where the privacy areas were during clip %s", self.clip_id)
                timeline = [(0.0, FULL_FRAME)]
        if privacy.mask_clip(self.part, tmp, self.privacy, timeline):
            os.replace(tmp, self.part)
            log.info("Covered the privacy areas in clip %s", self.clip_id)
            return True
        log.error("Clip %s is kept without its privacy areas covered", self.clip_id)
        return False

    def mark_person(self):
        self.person = True

    def add_seen(self, label):
        if label and label not in self.seen:
            self.seen.append(label)


def sharpness(img):
    """How sharp a picture is (more is sharper): the spread of its edges, on a small grey copy."""
    h, w = img.shape[:2]
    s = min(1.0, 640 / max(1, w))
    small = cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


class Camera:
    ANALYZE_FPS = 5
    # Movement smaller than the setting, down to this share of it, still gets a look for
    # people (someone far away moves only a few dots), though only a person found records it.
    FAINT_SHARE = 0.35
    FAINT_STREAK = 3
    # A person found with less certainty than the setting plus this is "doubtful": it only
    # counts once seen again near the same place within DOUBT_SECONDS (a shadow or a bush
    # that looks like someone for a moment isn't seen twice), and only starts a recording
    # if something actually moves where it stands (a statue or a coat on a hook doesn't).
    SURE_MARGIN = 0.1
    DOUBT_SECONDS = 4.0
    STILL_SHARE = 0.03
    # Something the detector keeps calling a person in the very same place (a boat cover, a
    # coat, a bin) is a "fixture": after FIXTURE_LOOKS sightings over FIXTURE_SECONDS without
    # it shifting, it no longer counts, until it hasn't been seen for FIXTURE_FORGET.
    FIXTURE_LOOKS = 4
    FIXTURE_SECONDS = 20.0
    FIXTURE_FORGET = 600.0
    # Person detection may use at most about this share of the time (the model is shared by
    # every camera, and the PC does other work): the next look waits for cost / DUTY.
    DUTY = 0.25
    FAINT_EVERY = 2.0
    LIVE_FPS = 10
    HIRES_REUSE = 0.8     # seconds a full quality picture is reused for
    PHOTO_QUALITY = 90    # JPEG quality of alert photos and recording pictures
    PHOTO_MAX_WAIT = 6    # longest an alert waits for its full quality photo (seconds)

    def __init__(self, cfg, storage, events, detector, ptz=None):
        self.cfg = cfg  # this camera's dict inside the shared config (edited in place)
        self.id = cfg["id"]
        self.storage = storage
        self.events = events
        self.detector = detector
        self.ptz = ptz
        from .audio import AudioRelay
        self.audio = AudioRelay(self.id, lambda: self.cfg.get("sub_url") or self.cfg.get("main_url"))
        from .talk import Talker
        self.talker = Talker(self.id, lambda: self.cfg.get("main_url"))
        # A Tapo camera's spotlight, siren, privacy mode and so on (tapo.py). Idle on other makes.
        from .tapo import TapoControl
        self.tapo = TapoControl(self.id, cfg)
        self.tapo.on_change = lambda: self.ptz_moved(manual=False, seconds=3)
        self.talker.tapo = self.tapo

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self.ts = TsStream()
        self.preroll = PreRollBuffer(self.motion["pre_seconds"])
        self.clip = None
        self.last_activity = 0.0
        self.stream_online = False
        self.analyzer_online = False
        # When video last arrived (time.monotonic()), so health.py can spot a stream that's
        # connected but has quietly stopped sending.
        self.last_packet_at = None
        self.last_frame_at = None
        # Set by nightmode.py: clears up grey night vision pictures for the live view and photos.
        self.enhance = None
        self.stream_problem = None    # why the main stream isn't running, shown in the viewer
        self.analyzer_problem = None
        self._use_ffmpeg_decoder = False
        self._connecting_since = None
        self._sub_failures = 0      # tries in a row the small stream gave no pictures
        self._sub_failed_url = None

        self._frame = None          # latest sub stream frame (BGR)
        self._frame_id = 0
        self._frame_cond = threading.Condition()
        self._jpeg_cache = (None, None)
        # Full quality pictures from the main stream (hires_frame): one made at a time, and
        # one made moments ago is reused rather than decoded again.
        self._hires_lock = threading.Lock()
        self._hires_last = (0.0, False, None)   # (when, sharpest, picture)
        # Alert pictures: taken from the main stream, then the alert is sent, in order.
        self._photo_q = queue.Queue(maxsize=20)
        self._photo_thread = None
        self._mask = None
        self._mask_key = None
        self.motion_level = 0.0
        self.motion_x = 0.5         # where across the picture the movement is (0 left, 1 right)
        self.motion_box = None      # (x1, y1, x2, y2) 0-1: the biggest patch of movement just now
        self._fg = None             # the last movement map (small picture, 255 where it moved)
        self._doubts = collections.deque(maxlen=30)   # (time, box) doubtful people seen
        self._spots = []            # [{"box", "first", "last", "looks"}] "people" that never shift
        self._moving_person_at = -1e9   # when a person last moved (for the smart rules)
        self._quiet_until = 0.0     # ignore motion until then: the camera itself is turning
        self._patrol_pause_until = 0.0
        self._patrol_i = -1
        self._follow_next = 0.0
        self.last_person = None     # (time, boxes)
        self.smart = None           # smart.CameraWatcher: faces, cars, parcels, lines and loitering
        self.wildlife = None        # wildlife.Wildlife: the animal log, and animals kept from alerting
        self.last_animals = (0.0, [])   # (time, [{"label", "conf", "box"}]) last animals seen
        # Following people and zooming in on faces (follow.py), and keeping track of where the
        # camera points meanwhile, so privacy areas stay covered (viewmotion.py).
        self.view = ViewTracker()
        self.follower = Follower(self)
        self._raw = None
        self._view_logged = self.view.version
        self.view_log = collections.deque(maxlen=4000)   # (time, privacy areas in that view)
        # Tamper alerts (tamper.py): the picture going black, covered or blurred, or the camera
        # being moved. health.py sets on_tamper, and is told when an alert starts or ends.
        self.tamper = TamperWatch()
        self.on_tamper = None

    @property
    def motion(self):
        return self.cfg["motion"]

    # ---- lifecycle ----------------------------------------------------------

    def start(self):
        self._connecting_since = time.monotonic()
        threading.Thread(target=self._stream_loop, name=f"stream-{self.id}", daemon=True).start()
        threading.Thread(target=self._analyze_loop, name=f"analyze-{self.id}", daemon=True).start()
        self.talker.start()
        self.tapo.start()
        if self.ptz is not None:
            threading.Thread(target=self._ptz_loop, name=f"ptz-{self.id}", daemon=True).start()
            threading.Thread(target=self._patrol_loop, name=f"patrol-{self.id}", daemon=True).start()

    @property
    def ptz_cfg(self):
        return self.cfg.setdefault("ptz", {"presets": [], "patrol": {"enabled": False, "dwell_seconds": 30},
                                           "follow_motion": False})

    def ptz_moved(self, manual=True, seconds=6):
        """Call whenever the camera turns, so turning doesn't count as motion."""
        now = time.monotonic()
        self._quiet_until = max(self._quiet_until, now + seconds)
        if manual:
            # Someone is steering by hand: don't let the patrol pull the camera away, and stop
            # following anyone.
            self._patrol_pause_until = now + 120
            self.follower.cancel()

    # ---- following people (follow.py) ----

    def raw_frame(self):
        return self._raw

    def keep_recording(self, now):
        """Someone is being followed: keep the clip going (or start one) so it's one clip."""
        with self._lock:
            self._patrol_pause_until = max(self._patrol_pause_until, now + 60)
            if self.clip is not None:
                self.last_activity = max(self.last_activity, now)
            else:
                self._start_clip("person", True, self._frame, None)

    def record_for(self, seconds, trigger="door"):
        """A door opened (doors.py): record for at least this long, or keep the current recording
        going. Its "recording started" event says not to alert, as the door alert goes instead.
        Returns the recording's id, or None when the camera can't record right now."""
        now = time.monotonic()
        with self._lock:
            if self.clip is None:
                self._start_clip(trigger, False, self._frame, None, alert=False)
            if self.clip is None:
                return None
            # Keep going for `seconds` (the clip ends post_seconds after the last activity).
            self.last_activity = max(self.last_activity, now + max(0, seconds - self.motion["post_seconds"]))
            return self.clip.clip_id

    def smart_look_now(self):
        if self.smart is not None:
            self.smart.look_now()

    def privacy_now(self):
        """The privacy areas where they are in the picture now (moved if the camera has turned
        by itself; the whole picture if it can't tell where it points)."""
        s = privacy.settings_of(self.cfg)
        if not s["masks"] or not self.view.active:
            return s
        if self.view.lost:
            return dict(s, masks=FULL_FRAME)
        return dict(s, masks=project_masks(s["masks"], self.view.matrix()))

    def _log_view(self, now):
        if self.view.version == self._view_logged:
            return
        self._view_logged = self.view.version
        masks = privacy.settings_of(self.cfg)["masks"]
        if masks:
            self.view_log.append((now, self.privacy_now()["masks"]))

    def privacy_recent(self, seconds=3.0):
        """The privacy areas covering everywhere they've been lately (for pictures taken from the
        main stream, which may be a moment older than the live picture)."""
        s = self.privacy_now()
        if not s["masks"]:
            return s
        since = time.monotonic() - seconds
        extra = [m for t, ms in list(self.view_log) if t >= since for m in ms]
        if not extra:
            return s
        return dict(s, masks=s["masks"] + extra)

    def views_between(self, start, end):
        """Where the privacy areas were during a clip, as [(seconds into it, masks)], or None if
        they never moved."""
        log_ = list(self.view_log)
        home = base = privacy.settings_of(self.cfg)["masks"]
        for t, ms in log_:
            if t <= start:
                base = ms
        changes = [(round(t - start, 3), ms) for t, ms in log_ if start < t <= end]
        if not changes and base == home:
            return None
        return [(0.0, base)] + changes

    def _patrol_loop(self):
        last_move = 0.0
        while not self._stop.wait(1):
            p = self.ptz_cfg
            patrol = p.get("patrol") or {}
            presets = p.get("presets") or []
            if not patrol.get("enabled") or len(presets) < 2 or not (self.ptz and self.ptz.available):
                continue
            now = time.monotonic()
            # Stay put while recording, so the camera keeps watching what set it off.
            if self.clip is not None or now < self._patrol_pause_until:
                continue
            dwell = max(10, min(3600, int(patrol.get("dwell_seconds") or 30)))
            if now - last_move < dwell:
                continue
            self._patrol_i = (self._patrol_i + 1) % len(presets)
            target = presets[self._patrol_i]
            try:
                self.ptz.goto_preset(target["token"])
                self.ptz_moved(manual=False, seconds=8)
                log.info("[%s] Patrol: turning to %s", self.id, target.get("name"))
            except Exception as e:
                log.warning("[%s] Patrol couldn't turn to %s: %s", self.id, target.get("name"), e)
            last_move = now

    def _follow(self, now):
        """Turns a little towards movement at the edge of the picture."""
        if not self.ptz_cfg.get("follow_motion") or not (self.ptz and self.ptz.available):
            return
        if self.follower.active or self.follower.enabled():
            return      # following people on the property does this properly
        if now < self._follow_next or not (self.motion_x < 0.2 or self.motion_x > 0.8):
            return
        self._follow_next = now + 8
        self._patrol_pause_until = now + 60
        self.ptz_moved(manual=False, seconds=4)
        direction = -0.6 if self.motion_x < 0.5 else 0.6

        def turn():
            try:
                self.ptz.nudge(direction)
            except Exception as e:
                log.warning("[%s] Couldn't turn towards the movement: %s", self.id, e)

        threading.Thread(target=turn, daemon=True).start()

    def _ptz_loop(self):
        # The camera may be asleep or rebooting when we start, so keep trying until pan and
        # tilt answer. Otherwise the arrows would stay hidden until A.S.D Home Security restarts.
        wait = 15
        while not self._stop.is_set() and not self.ptz.available:
            if self.ptz.connect():
                break
            self._stop.wait(wait)
            wait = min(wait * 2, 300)

    def stop(self):
        self._stop.set()
        self.audio.stop()
        self.talker.stop()
        # In the background: a camera that isn't answering mustn't hold up the rest.
        threading.Thread(target=self.tapo.stop, name=f"tapo-stop-{self.id}", daemon=True).start()
        proc = getattr(self, "_proc", None)
        if proc and proc.poll() is None:
            proc.kill()
        with self._lock:
            if self.clip:
                self._close_clip()

    def kick_stream(self):
        """Drops the main stream so it reconnects, when it's stuck (health.py)."""
        proc = getattr(self, "_proc", None)
        if proc and proc.poll() is None:
            log.warning("[%s] No video has arrived for a while: reconnecting to the camera", self.id)
            proc.kill()
            return True
        return False

    def video_age(self, now=None):
        """Seconds since the last video arrived on either stream (the older of the two), or None."""
        now = time.monotonic() if now is None else now
        ages = [now - t for t in (self.last_packet_at, self.last_frame_at) if t is not None]
        return max(ages) if ages else None

    def status(self):
        with self._lock:
            return {
                "id": self.id,
                "name": self.cfg.get("name") or self.id,
                "online": self.stream_online and self.analyzer_online,
                "stream_online": self.stream_online,
                "analyzer_online": self.analyzer_online,
                "problem": self.problem(),
                "video_age": (round(self.video_age(), 1) if self.video_age() is not None else None),
                "recording": self.clip is not None,
                "recording_clip": self.clip.clip_id if self.clip else None,
                "motion_level": round(self.motion_level, 2),
                "ptz": bool(self.ptz and self.ptz.available),
                "ptz_error": self.ptz.error if self.ptz else "Not configured",
                "ptz_zoom": bool(self.ptz and self.ptz.available and self.ptz.zoom),
                "talk": self.talker.available,
                "tapo": self.tapo.brief(),
                "presets": [{"name": p.get("name"), "token": p.get("token")} for p in self.ptz_cfg.get("presets", [])],
                "patrol": bool((self.ptz_cfg.get("patrol") or {}).get("enabled")),
                "patrol_seconds": int((self.ptz_cfg.get("patrol") or {}).get("dwell_seconds") or 30),
                "follow_motion": bool(self.ptz_cfg.get("follow_motion")),
                "following": self.follower.status() if self.ptz else None,
                "person_detection": self.detector.available,
                "person_model": getattr(self.detector, "model", None),
            }

    def problem(self):
        """A short reason the camera is offline, or None."""
        if self.stream_online and self.analyzer_online:
            return None
        if self.tapo.privacy:
            return "Privacy mode is on, so the camera isn't sending a picture."
        if not self.cfg.get("main_url"):
            return "No video address saved yet. Open Settings > Cameras and press Find and save."
        parts = []
        if not self.stream_online and self.stream_problem:
            parts.append("Recording stream: " + self.stream_problem)
        if not self.analyzer_online and self.analyzer_problem:
            parts.append("Live picture: " + self.analyzer_problem)
        if not parts and self._connecting_since and time.monotonic() - self._connecting_since > 30:
            return ("Still waiting for video from the camera after 30 seconds. "
                    "Check it isn't in use by too many apps, and see the log for details.")
        return " ".join(parts) or "Connecting to the camera…"

    # ---- main stream: memory buffer and clip writing ------------------------

    # Ways of reading the main stream, tried in order until one keeps running.
    STREAM_MODES = [
        {"wallclock": False, "audio": True},
        {"wallclock": True, "audio": True},
        {"wallclock": True, "audio": False},
        # Last resort: make new video. Uses more of the PC's processor, but every frame gets a
        # proper timestamp.
        {"wallclock": True, "audio": False, "encode": True},
    ]

    def _stream_cmd(self, url, mode):
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", *_input_args(url, mode["wallclock"]),
               "-map", "0:v:0"]
        if mode.get("encode"):
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-crf", "23",
                    "-g", "50", "-fps_mode", "passthrough"]
        else:
            cmd += ["-c:v", "copy"]
        if mode["audio"]:
            # Cameras often send G.711 audio, which MP4 can't hold. AAC is tiny to make.
            cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "64k", "-ar", "16000"]
        else:
            cmd += ["-an"]
        return cmd + ["-f", "mpegts", "-mpegts_flags", "+resend_headers", "pipe:1"]

    def _stream_loop(self):
        backoff = 2
        mode_i = 0
        while not self._stop.is_set():
            url = self.cfg.get("main_url")
            if not url:
                time.sleep(5)
                continue
            if url != getattr(self, "_mode_url", None):
                self._mode_url, mode_i = url, 0
            mode = self.STREAM_MODES[mode_i]
            cmd = self._stream_cmd(url, mode)
            self._stream_errors = []
            log.info("[%s] Connecting to main stream%s%s%s", self.id,
                     " (timestamps from the PC clock)" if mode["wallclock"] else "",
                     ", without sound" if not mode["audio"] else "",
                     ", re-encoding the video" if mode.get("encode") else "")
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
                self._proc = proc
            except FileNotFoundError:
                self.stream_problem = "ffmpeg is missing. Reinstall A.S.D Home Security."
                log.error("ffmpeg was not found. Install it and try again.")
                time.sleep(30)
                continue
            err_thread = threading.Thread(target=self._log_stderr, args=(proc, "main stream"), daemon=True)
            err_thread.start()
            packets = TsPacketizer()
            self.ts = TsStream()
            self.preroll = PreRollBuffer(self.motion["pre_seconds"])
            got_data = False
            started = time.monotonic()
            while not self._stop.is_set():
                data = proc.stdout.read(188 * 256)
                if not data:
                    break
                now = time.monotonic()
                self.last_packet_at = now
                perf.note_video(self.id, len(data), self.clip is not None)
                with self._lock:
                    self.preroll.seconds = self.motion["pre_seconds"]
                    for pkt in packets.feed(data):
                        key = self.ts.inspect(pkt)
                        self.preroll.add(pkt, key, now)
                        if self.clip:
                            self.clip.write(pkt)
                    self._check_clip_end(now)
                # Online once real video (a keyframe) has arrived, not just the stream headers.
                if not got_data and self.preroll.gops:
                    got_data = True
                    self.stream_online = True
                    self.stream_problem = None
                    backoff = 2
                    log.info("[%s] Main stream connected", self.id)
            ran_for = time.monotonic() - started
            self.stream_online = False
            proc.kill()
            proc.wait()
            with self._lock:
                if self.clip:
                    self._close_clip()
            err_thread.join(timeout=2)
            if not self._stop.is_set():
                errors = list(self._stream_errors)
                if errors:
                    self.stream_problem = _plain_error(errors[0])
                elif not got_data:
                    self.stream_problem = "the camera sent no video."
                # Failing straight away on timestamps or muxing means this way of reading the
                # stream doesn't suit the camera: try the next one.
                muxing = any("pts" in e or "mux" in e.lower() for e in errors)
                if muxing and ran_for < 30 and mode_i < len(self.STREAM_MODES) - 1:
                    mode_i += 1
                    log.warning("[%s] The camera's stream needs a different setting, trying again", self.id)
                    backoff = 1
                log.warning("[%s] Main stream lost, retrying in %d s", self.id, backoff)
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)

    def _log_stderr(self, proc, what):
        for line in proc.stderr:
            text = line.decode(errors="replace").strip()
            if text:
                text = redact(text)
                log.warning("[%s] ffmpeg (%s): %s", self.id, what, text)
                if not text.startswith("Last message repeated"):
                    errs = getattr(self, "_stream_errors", None)
                    if errs is not None and len(errs) < 20:
                        errs.append(text)

    def _start_clip(self, trigger, person, frame, boxes, alert=None):
        """Called with the lock held. alert=False: the phone isn't told (something else alerts)."""
        if self.clip or not self.stream_online or not self.preroll.gops:
            return
        started = datetime.datetime.now() - datetime.timedelta(
            seconds=max(0.0, time.monotonic() - self.preroll.gops[0][0]))
        clip_id, base = self.storage.new_clip_paths(self.id, started)
        thumb = None
        if frame is not None:
            img = frame.copy()
            h, w = img.shape[:2]
            for _, (x1, y1, x2, y2) in boxes or []:
                cv2.rectangle(img, (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h)), (0, 200, 255), 2)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
            thumb = buf.tobytes() if ok else None
        header = self.ts.headers() + self.preroll.snapshot()
        self.clip = ClipWriter(base, clip_id, self.id, started, trigger, person, thumb, header,
                               started_mono=self.preroll.gops[0][0],
                               privacy_settings=privacy.for_recording(self.cfg),
                               views=self.views_between)
        self.last_activity = time.monotonic()
        log.info("[%s] Recording started (%s)", self.id, trigger)
        # The quick picture above is from the small stream. Swap it for a full quality photo
        # from the main stream before the alert goes out, so the phone shows the sharp one.
        self._queue_photo(base + ".jpg" if trigger != "continued" else None, boxes, {
            "type": "clip_started", "camera": self.id, "camera_name": self.cfg.get("name") or self.id,
            "clip": clip_id, "trigger": trigger, "person": person,
            "time": datetime.datetime.now().isoformat(timespec="seconds"),
            **({} if alert is None else {"alert": bool(alert)}),
        })

    def _check_clip_end(self, now):
        if not self.clip:
            return
        quiet_for = now - self.last_activity
        length = now - self.clip.started_mono - self.motion["pre_seconds"]
        if quiet_for > self.motion["post_seconds"]:
            self._close_clip()
        elif length > self.motion["max_clip_minutes"] * 60:
            # Long activity: finish this clip and carry straight on in a new one.
            self._close_clip()
            self._start_clip("continued", False, self._frame, None)

    def _close_clip(self):
        clip = self.clip
        self.clip = None
        if clip is None:
            return
        log.info("[%s] Recording stopped", self.id)

        def done(meta):
            self.events.publish({"type": "clip_saved" if meta else "clip_failed", "camera": self.id,
                                 "clip": clip.clip_id, "meta": meta})

        clip.close(done)

    # ---- sub stream: motion, people and live view ---------------------------

    def _open_capture(self, url):
        """Opens the stream with OpenCV, or with our own ffmpeg if OpenCV can't."""
        if not self._use_ffmpeg_decoder:
            os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
            # Without timeouts OpenCV can wait for ever on a camera that stops sending (seen on a
            # Hiseeu WHC905), leaving the live picture frozen with nothing in the log.
            params = []
            for name in ("CAP_PROP_OPEN_TIMEOUT_MSEC", "CAP_PROP_READ_TIMEOUT_MSEC"):
                if hasattr(cv2, name):
                    params += [getattr(cv2, name), 15000]
            cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, params) if params else cv2.VideoCapture(url, cv2.CAP_FFMPEG)
            if cap.isOpened():
                return cap
            cap.release()
            log.warning("[%s] OpenCV couldn't open the stream, so ffmpeg will decode it instead", self.id)
            self._use_ffmpeg_decoder = True
        cap = FfmpegCapture(url)
        if cap.isOpened():
            return cap
        # Try OpenCV again next time, in case the camera was just busy.
        self._use_ffmpeg_decoder = False
        return None

    # After this many tries in a row with no pictures from the small stream, the live picture
    # and motion detection use the main stream instead.
    SUB_GIVE_UP = 2

    def _analyze_url(self):
        """The stream to watch: the small one, unless it keeps giving no pictures."""
        sub, main = self.cfg.get("sub_url"), self.cfg.get("main_url")
        if sub != self._sub_failed_url:
            self._sub_failed_url, self._sub_failures = sub, 0
        if sub and (self._sub_failures < self.SUB_GIVE_UP or not main):
            return sub
        if sub and self._sub_failures == self.SUB_GIVE_UP:
            self._sub_failures += 1  # only say it once
            log.warning("[%s] The small stream gives no pictures, so the main stream will be used for "
                        "the live picture and motion detection. Press Find and save in Settings > Cameras "
                        "to look for a better small stream.", self.id)
        return main

    def _analyze_loop(self):
        backoff = 2
        while not self._stop.is_set():
            url = self._analyze_url()
            if not url:
                time.sleep(5)
                continue
            using_sub = url == self.cfg.get("sub_url") and url != self.cfg.get("main_url")
            cap = self._open_capture(url)
            if cap is None:
                if using_sub:
                    self._sub_failures += 1
                    if self._sub_failures >= self.SUB_GIVE_UP:
                        self._use_ffmpeg_decoder = False
                        continue
                self.analyzer_problem = "couldn't open the camera's video. Check its IP address and login."
                log.warning("[%s] Could not open the stream for motion detection, retrying in %d s", self.id, backoff)
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            log.info("[%s] Motion detection running", self.id)
            got_frame = False
            is_file = not _is_rtsp(url)
            src_fps = cap.get(cv2.CAP_PROP_FPS) or 25
            if not 1 <= src_fps <= 120:
                src_fps = 25
            bg = None
            bg_key = None
            streak = 0
            faint_streak = 0
            last_analyze = 0.0
            last_check = 0.0
            failures = 0
            while not self._stop.is_set():
                t0 = time.monotonic()
                ok, frame = cap.read()
                if not ok or frame is None or frame.size == 0:
                    if is_file:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        failures += 1
                        if failures < 3:
                            continue
                    break
                failures = 0
                # While the camera turns by itself, follow where it points (on the picture as it
                # comes, before anything is covered).
                view_ok = True
                if self.view.active:
                    view_ok = self.view.update(frame)
                self._raw = frame
                self._log_view(time.monotonic())
                # Cover the privacy areas before the picture is used for anything.
                frame = privacy.apply_to_frame(frame, self.privacy_now())
                if not got_frame:
                    got_frame = True
                    backoff = 2
                    if using_sub:
                        self._sub_failures = 0
                    self.analyzer_online = True
                    self.analyzer_problem = None
                self.last_frame_at = time.monotonic()
                with self._frame_cond:
                    self._frame = frame
                    self._frame_id += 1
                    self._frame_cond.notify_all()
                self._check_tamper(frame)
                now = time.monotonic()
                if now - last_analyze >= 1.0 / self.ANALYZE_FPS:
                    last_analyze = now
                    m = self.motion
                    key = (m["sensitivity"],)
                    turning = now < self._quiet_until
                    steering = self.follower.steering and not turning
                    objects = None
                    if turning:
                        # The camera is turning, so everything "moves". Start afresh afterwards.
                        bg, streak, faint_streak = None, 0, 0
                        self.motion_level = 0.0
                        self._fg = self.motion_box = None
                    elif steering:
                        # We're turning the camera to follow someone: motion can't be measured,
                        # so just keep looking for them, and keep recording while they're seen.
                        bg, streak, faint_streak = None, 0, 0
                        self.motion_level = 0.0
                        self._fg = self.motion_box = None
                        cost = float(getattr(self.detector, "cost", 0.0) or 0.0)
                        if self.detector.available and now - last_check >= max(0.25, cost / self.DUTY):
                            last_check = now
                            objects = self._detect(frame)
                            people = self._people(objects)
                            if people:
                                self._on_motion(frame, now, people)
                    else:
                        if bg is None or key != bg_key:
                            var = float(np.interp(m["sensitivity"], [1, 10], [60, 8]))
                            bg = cv2.createBackgroundSubtractorMOG2(history=300, varThreshold=var, detectShadows=False)
                            bg_key = key
                            streak = 0
                        level = self._motion_level(bg, frame)
                        self.motion_level = level
                        need = float(m["min_area_percent"])
                        moving = level >= need
                        streak = streak + 1 if moving else 0
                        moving = streak >= 2
                        # Small movement (someone far off) is looked at too, but only records
                        # if a person is found.
                        faint = level >= need * self.FAINT_SHARE and self.motion_box is not None
                        faint_streak = faint_streak + 1 if faint else 0
                        faint = faint_streak >= self.FAINT_STREAK
                        # Look for people (and vehicles) about once a second while things move,
                        # and also while the smart rules are following someone who stands still.
                        smart = self.smart
                        want = (moving or faint or (smart is not None and smart.wants_detection(now))
                                or self.follower.active)
                        interval = smart.detect_interval() if smart is not None else 1.0
                        if self.follower.active:
                            interval = 0.25
                        if faint and not moving and not self.follower.active:
                            interval = max(interval, self.FAINT_EVERY)
                        cost = float(getattr(self.detector, "cost", 0.0) or 0.0)
                        interval = max(interval, cost / self.DUTY)
                        if want and self.detector.available and now - last_check >= interval:
                            last_check = now
                            objects = self._detect(frame, focus=self.motion_box if (moving or faint) else None)
                        people = self._people(objects)
                        if moving:
                            self._follow(now)
                            self._on_motion(frame, now, people)
                        elif people and faint:
                            # Someone far away: the movement was small, but it's a person.
                            self._on_motion(frame, now, people)
                        elif people:
                            # Someone standing still: keep an open recording going while they're there.
                            self._still_person(now, people)
                    if self.wildlife is not None:
                        try:
                            self.wildlife.tick(now)
                        except Exception:
                            log.exception("[%s] Wildlife log failed", self.id)
                    if self.ptz is not None:
                        try:
                            self.follower.step(now, objects, view_ok)
                        except Exception:
                            log.exception("[%s] Following failed", self.id)
                    if self.smart is not None:
                        try:
                            self.smart.on_frame(frame, now, streak >= 2, self._for_smart(objects, now), turning, follow=steering)
                        except Exception:
                            log.exception("[%s] Smart detection failed", self.id)
                if is_file:
                    delay = 1.0 / src_fps - (time.monotonic() - t0)
                    if delay > 0:
                        time.sleep(delay)
            cap.release()
            self.analyzer_online = False
            if not got_frame:
                self.analyzer_problem = "the camera's video opened but no pictures could be decoded."
                if not isinstance(cap, FfmpegCapture):
                    log.warning("[%s] OpenCV gave no pictures, so ffmpeg will decode it instead", self.id)
                    self._use_ffmpeg_decoder = True
                elif using_sub:
                    self._sub_failures += 1
                    if self._sub_failures >= self.SUB_GIVE_UP:
                        self._use_ffmpeg_decoder = False
                        continue
            if not self._stop.is_set():
                log.warning("[%s] Motion stream lost, retrying in %d s", self.id, backoff)
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)

    def _check_tamper(self, frame):
        cb = self.on_tamper
        if cb is None or not self.tamper.enabled:
            return
        now = time.monotonic()
        try:
            if now < self._quiet_until or self.follower.state != "idle" or self.view.active or self.tapo.privacy:
                change = self.tamper.pause(now)     # this PC is turning or zooming the camera
            else:
                change = self.tamper.feed(frame, now)
            if change:
                cb(self, change)
        except Exception:
            log.exception("[%s] Tamper check failed", self.id)

    def _zone_mask(self, shape):
        zones = self.motion.get("ignore_zones") or []
        key = (shape, json.dumps(zones, sort_keys=True))
        if key != self._mask_key:
            h, w = shape
            mask = np.full((h, w), 255, np.uint8)
            for z in zones:
                pts = np.array([[int(x * w), int(y * h)] for x, y in z.get("points", [])], np.int32)
                if len(pts) >= 3:
                    cv2.fillPoly(mask, [pts], 0)
            self._mask = mask
            self._mask_key = key
        return self._mask

    def _motion_level(self, bg, frame):
        h, w = frame.shape[:2]
        small_w = 320
        small = cv2.resize(frame, (small_w, max(1, int(h * small_w / w))), interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        fg = bg.apply(gray)
        mask = self._zone_mask(gray.shape)
        fg = cv2.bitwise_and(fg, mask)
        fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        area = max(1, int(np.count_nonzero(mask)))
        cols = np.count_nonzero(fg, axis=0)
        if cols.sum():
            self.motion_x = float((cols * np.arange(len(cols))).sum() / cols.sum() / max(1, len(cols) - 1))
        level = 100.0 * np.count_nonzero(fg) / area
        self._fg = fg
        self.motion_box = _biggest_patch(fg)
        # Stats: where in the picture things move (hot spots).
        hook = getattr(self, "on_motion_mask", None)
        if hook is not None and level >= float(self.motion["min_area_percent"]):
            try:
                hook(fg)
            except Exception:
                pass
        return level

    def _in_ignore_zone(self, box):
        x1, y1, x2, y2 = box
        # Use the feet (bottom middle of the box): that is where the person stands.
        px, py = (x1 + x2) / 2, y2
        for z in self.motion.get("ignore_zones") or []:
            pts = np.array(z.get("points", []), np.float32)
            if len(pts) >= 3 and cv2.pointPolygonTest(pts, (float(px), float(py)), False) >= 0:
                return True
        return False

    def _person_level(self):
        """How sure the person detector must be: the setting, made a little stricter on this
        camera after "not a person" answers on the review screen (tuning.py)."""
        conf = float(self.motion.get("person_confidence", 0.5))
        tuning = getattr(self, "tuning", None)
        if tuning is None:
            return conf
        try:
            return tuning.person_level(self.id, conf)
        except Exception:
            return conf

    def _find_people(self, frame):
        found = self.detector.detect(frame, self._person_level())
        return [d for d in found if not self._in_ignore_zone(d[1])]

    def _detect(self, frame, focus=None):
        """People and vehicles in the picture: [{"kind", "conf", "box", "ignored"}].
        "ignored" means standing in an ignore zone. focus: where something small moved, looked
        at closer if nobody is found there at first."""
        conf = self._person_level()
        tuning = getattr(self, "tuning", None)
        out = []
        moved = self.view.active
        wild = self.wildlife
        every = getattr(self.detector, "detect_all", None)
        if every is not None and wild is not None:
            extra = {"focus": focus} if focus is not None and _takes_focus(every) else {}
            found = every(frame, conf, max(0.4, conf), 0.45, **extra)
        else:
            some = self.detector.detect_objects
            extra = {"focus": focus} if focus is not None and _takes_focus(some) else {}
            found = [(k, k, c, b) for k, c, b in some(frame, conf, max(0.4, conf), **extra)]
        now = time.monotonic()
        sure = conf + self.SURE_MARGIN
        for kind, label, c, box in found:
            # Where they are in the camera's usual view, which is what the drawn areas are for.
            home = self.view.box_to_home(box) if moved else box
            o = {"kind": kind, "conf": c, "box": box, "home": home, "ignored": self._in_ignore_zone(home)}
            if kind == "animal":
                o["label"] = label
            if kind == "person":
                if self._fixture(box, now):
                    continue        # it's been in exactly this spot all along: not a person
                if tuning is not None and tuning.in_false_spot(self.id, home, c, conf):
                    continue        # you said there was nobody here (a hedge, a boat cover)
                o["moving"] = self._moved_in(box)
                again = self._seen_before(box, now)
                if c < sure and not self.follower.active and not again:
                    continue        # a doubtful first sighting: wait to see it again
            out.append(o)
        if wild is not None:
            out = self._sort_animals(frame, out, wild)
        return out

    def _people(self, objects):
        """[(conf, box)] of the people who count for recording: not in an ignore zone, and
        something moves where they stand (a real person shifts at least a little; a parked
        car's shape or a boat cover that the model takes for a person doesn't)."""
        return [(o["conf"], o["box"]) for o in objects or []
                if o["kind"] == "person" and not o["ignored"] and o.get("moving", True)]

    # A visit stays "on" for the smart rules this long after a person last moved, so someone
    # who walks up and then stands still at the door is still looked at.
    VISIT_STILL = 60.0

    def _for_smart(self, objects, now):
        """The smart rules (faces, visitors, loitering) only get people who move, or who stand
        still during a visit that began with someone moving. A still "person" on its own (a
        jittery box at night, a shape in a hedge) would otherwise keep them looking, and each
        face look decodes a full 5MP picture."""
        if not objects:
            return objects
        if any(o["kind"] == "person" and o.get("moving", True) for o in objects):
            self._moving_person_at = now
            return objects
        if now - self._moving_person_at < self.VISIT_STILL:
            return objects
        return [o for o in objects if o["kind"] != "person" or o.get("moving", True)]

    def _fixture(self, box, now):
        """True if box is a "person" that has stayed in exactly the same place (see FIXTURE_*).
        Remembers this sighting."""
        self._spots = [sp for sp in self._spots if now - sp["last"] < self.FIXTURE_FORGET]
        for sp in self._spots:
            if _box_iou(sp["box"], box) >= 0.8:
                sp["last"] = now
                sp["looks"] += 1
                return sp["looks"] >= self.FIXTURE_LOOKS and now - sp["first"] >= self.FIXTURE_SECONDS
        self._spots.append({"box": box, "first": now, "last": now, "looks": 1})
        del self._spots[:-40]
        return False

    def _seen_before(self, box, now):
        """A person was seen near here moments ago (the same person, seen again). Remembers
        this sighting for next time."""
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        seen = False
        for t, b in self._doubts:
            if now - t > self.DOUBT_SECONDS:
                continue
            bx, by = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if abs(cx - bx) < 0.12 and abs(cy - by) < 0.12:
                seen = True
                break
        self._doubts.append((now, box))
        return seen

    def _moved_in(self, box):
        """Something moved inside box just now. True when motion isn't being measured."""
        fg = self._fg
        if fg is None:
            return True
        h, w = fg.shape[:2]
        x1, y1 = int(box[0] * w), int(box[1] * h)
        x2, y2 = max(x1 + 1, int(np.ceil(box[2] * w))), max(y1 + 1, int(np.ceil(box[3] * h)))
        part = fg[y1:y2, x1:x2]
        return part.size > 0 and np.count_nonzero(part) / part.size >= self.STILL_SHARE

    def _still_person(self, now, people):
        """Someone seen but hardly moving: an open recording carries on, none is started."""
        self.last_person = (now, people)
        with self._lock:
            if self.clip is not None:
                self.last_activity = max(self.last_activity, now)

    def _sort_animals(self, frame, objects, wild):
        """Animals aren't people: "people" that are really an animal are dropped, the animals
        go to the wildlife log, and only people and vehicles are passed on."""
        from .wildlife import drop_animal_people
        now = time.monotonic()
        objects = drop_animal_people(objects)
        kept, animals = [], [o for o in objects if o["kind"] == "animal"]
        for o in objects:
            if o["kind"] == "animal":
                continue
            if o["kind"] == "person":
                try:
                    label = wild.check_person(self.id, frame, o["box"], o["conf"], now)
                except Exception:
                    log.exception("[%s] Closer look at a person failed", self.id)
                    label = None
                if label:
                    animals.append({"kind": "animal", "label": label, "conf": o["conf"], "box": o["box"]})
                    continue
            kept.append(o)
        if animals:
            self.last_animals = (now, [{"label": a["label"], "conf": a["conf"], "box": a["box"]} for a in animals])
            person_recent = self.last_person is not None and now - self.last_person[0] < 20
            try:
                wild.seen(self, frame, self.last_animals[1], now,
                          person_recent=person_recent or any(o["kind"] == "person" for o in kept))
            except Exception:
                log.exception("[%s] Wildlife log failed", self.id)
        return kept

    def animals_only(self, now, people):
        """The movement is just an animal: animals seen in the last few seconds, and no people."""
        wild = self.wildlife
        return (not people and wild is not None and wild.quiet()
                and self.last_animals[1] and now - self.last_animals[0] < 4.0)

    def add_seen(self, label):
        """Notes on the recording in progress who or what was seen (shown with the clip)."""
        with self._lock:
            if self.clip is not None:
                self.clip.add_seen(label)

    def hires_frame(self, timeout=10, sharpest=False, quick=False):
        """A full quality picture from the main stream, made from the last second or two held
        in memory. Used to recognise faces, which are too small in the live picture.
        sharpest: of the last few pictures, the least blurred (people move, the camera turns).
        quick: the latest keyframe, which may be a couple of seconds old, but takes decoding one
        picture rather than up to a few dozen (for the timelapse, where a moment doesn't matter)."""
        if quick:
            with self._hires_lock:
                return self._make_hires(timeout, False, quick=True)
        with self._hires_lock:
            when, was_sharpest, img = self._hires_last
            if img is not None and time.monotonic() - when < self.HIRES_REUSE and (was_sharpest or not sharpest):
                return img
            img = self._make_hires(timeout, sharpest)
            if img is not None:
                self._hires_last = (time.monotonic(), sharpest, img)
            return img

    def hires_burst(self, timeout=10):
        """The last few full quality pictures (up to five, a tenth of a second or so apart),
        oldest first. In the dark these are averaged (nightvision.stack) to read the number
        plate of a vehicle standing still: the grain differs from picture to picture, the
        plate doesn't."""
        with self._hires_lock:
            return self._make_hires(timeout, False, burst=True) or []

    def _make_hires(self, timeout, sharpest, burst=False, quick=False):
        with self._lock:
            if not self.stream_online or not self.preroll.gops:
                return None
            gops = list(self.preroll.gops)
            # The newest group may have only just begun: then take the one before it too.
            if len(gops) > 1 and time.monotonic() - gops[-1][0] < 0.6:
                gops = gops[-2:]
            else:
                gops = gops[-1:]
            body = b"".join(bytes(g[1]) for g in gops)
            data = self.ts.headers() + body
            total = count_pictures(body, self.ts.video_pid)
        out = self._hires_jpegs(data, total, timeout, quick=quick)
        if out is None:
            return None
        starts = [m.start() for m in re.finditer(b"\xff\xd8\xff", out)]
        if not starts:
            return None
        # Every third picture of the last second or so: the sharpest of up to five (someone
        # walking, or the camera still settling after a turn or zoom, blurs some of them).
        pick = starts[-5:] if (sharpest or burst) else starts[-1:]
        if burst:
            masks = self.privacy_recent()
            frames = []
            for i, a in enumerate(pick):
                b = pick[i + 1] if i + 1 < len(pick) else len(out)
                cand = cv2.imdecode(np.frombuffer(out[a:b], np.uint8), cv2.IMREAD_COLOR)
                if cand is not None and cand.size:
                    frames.append(privacy.apply_to_frame(cand, masks))
            return frames
        img, best = None, -1.0
        for i, a in enumerate(pick):
            b = pick[i + 1] if i + 1 < len(pick) else len(out)
            cand = cv2.imdecode(np.frombuffer(out[a:b], np.uint8), cv2.IMREAD_COLOR)
            if cand is None or cand.size == 0:
                continue
            score = sharpness(cand) if len(pick) > 1 else 0.0
            if score >= best:
                img, best = cand, score
        if img is None:
            return None
        return privacy.apply_to_frame(img, self.privacy_recent())

    HIRES_KEEP = 15    # only the last this many pictures are made into JPEGs (every third of them)

    @staticmethod
    def _hires_select(total, keep):
        """The ffmpeg picture filter: every third picture, and only of the last `keep` when we
        know how many there are. Every picture from the keyframe on has to be decoded anyway,
        but making each one into a full size JPEG costs about a third as much again."""
        if total and total > keep:
            first = total - keep
            return f"select='gte(n\\,{first})*not(mod(n-{first}\\,3))'"
        return "select='not(mod(n\\,3))'"

    def _hires_jpegs(self, data, total, timeout, quick=False):
        """Decodes the held main stream into JPEGs (bytes, one after another), or None.
        quick: only the first keyframe."""
        def run(select):
            if quick:
                cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-skip_frame", "nokey", "-f", "mpegts",
                       "-i", "pipe:0", "-an", "-frames:v", "1",
                       "-c:v", "mjpeg", "-q:v", "2", "-f", "image2pipe", "pipe:1"]
            else:
                cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "mpegts", "-i", "pipe:0", "-an",
                       "-vf", select, "-fps_mode", "vfr",
                       "-c:v", "mjpeg", "-q:v", "2", "-f", "image2pipe", "pipe:1"]
            try:
                return subprocess.run(cmd, input=data, capture_output=True, timeout=timeout,
                                      creationflags=NO_WINDOW).stdout
            except (OSError, subprocess.TimeoutExpired):
                return None
        out = run(self._hires_select(total, self.HIRES_KEEP))
        if quick:
            return out
        if not out and total and total > self.HIRES_KEEP:
            # Counted wrong (a camera that splits pictures over packets): make them all instead.
            out = run(self._hires_select(None, self.HIRES_KEEP))
        return out

    def photo_jpeg(self, boxes=None, quality=None, timeout=8):
        """A full quality photo from the main stream as a JPEG, with boxes (0 to 1) marked on
        it, or None if the main stream has nothing to give."""
        img = self.hires_frame(timeout=timeout, sharpest=True)
        if img is None:
            return None
        img = self._enhanced(img).copy()
        h, w = img.shape[:2]
        t = max(2, w // 640)
        for _, (x1, y1, x2, y2) in boxes or []:
            cv2.rectangle(img, (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h)), (0, 200, 255), t)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality or self.PHOTO_QUALITY])
        return buf.tobytes() if ok else None

    def _queue_photo(self, path, boxes, event):
        """Takes a full quality photo for the recording at path (when given), then sends event.
        Done in the background, one at a time, so alerts keep their order and the motion
        checks never wait for it. Only the recording's own picture is written: no extra disk use."""
        job = (time.monotonic(), path, list(boxes or []), event)
        if self._photo_thread is None or not self._photo_thread.is_alive():
            self._photo_thread = threading.Thread(target=self._photo_loop, name=f"photo-{self.id}", daemon=True)
            self._photo_thread.start()
        try:
            self._photo_q.put_nowait(job)
        except queue.Full:
            self.events.publish(event)

    def _photo_loop(self):
        while True:
            try:
                queued, path, boxes, event = self._photo_q.get(timeout=60)
            except queue.Empty:
                if self._stop.is_set():
                    return
                continue
            try:
                # Don't hold an alert back for long: if it's been waiting, send it as it is.
                if path and os.path.exists(path) and time.monotonic() - queued < self.PHOTO_MAX_WAIT:
                    data = self.photo_jpeg(boxes, timeout=self.PHOTO_MAX_WAIT)
                    if data:
                        tmp = path + ".tmp"
                        with open(tmp, "wb") as f:
                            f.write(data)
                        os.replace(tmp, path)
            except Exception:
                log.exception("[%s] Couldn't take the full quality photo", self.id)
            self.events.publish(event)

    def _on_motion(self, frame, now, people):
        m = self.motion
        with self._lock:
            if self.clip is not None:
                self.last_activity = max(self.last_activity, now)
        if people:
            self.last_person = (now, people)
        with self._lock:
            if self.clip:
                self.last_activity = max(self.last_activity, now)
                if people and not self.clip.person:
                    self.clip.mark_person()
                    # The recording began with movement only: retake its photo with the person
                    # in it, then send the person alert (which shows that photo).
                    self._queue_photo(self.clip.base + ".jpg", people, {
                        "type": "person", "camera": self.id,
                        "camera_name": self.cfg.get("name") or self.id,
                        "clip": self.clip.clip_id,
                        "time": datetime.datetime.now().isoformat(timespec="seconds")})
                return
            if m.get("person_only") and self.detector.available:
                if people:
                    self._start_clip("person", True, frame, people)
            elif self.animals_only(now, people):
                # Just a fox or a cat: record it, but don't alert.
                self._start_clip("animal", False, frame, None, alert=False)
            else:
                self._start_clip("person" if people else "motion", bool(people), frame, people)

    # ---- live view ----------------------------------------------------------

    def _enhanced(self, frame):
        fix = self.enhance
        if fix is None:
            return frame
        try:
            return fix(frame)
        except Exception:
            return frame

    def latest_jpeg(self, quality=75):
        with self._frame_cond:
            frame, fid = self._frame, self._frame_id
        if frame is None or frame.size == 0:
            return None, 0
        cached_id, cached = self._jpeg_cache
        if cached_id == fid:
            return cached, fid
        frame = self._enhanced(frame)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            return None, fid
        data = buf.tobytes()
        self._jpeg_cache = (fid, data)
        return data, fid

    def wait_frame(self, after_id, timeout=2.0):
        with self._frame_cond:
            self._frame_cond.wait_for(lambda: self._frame_id != after_id, timeout=timeout)


def _box_iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _takes_focus(fn):
    try:
        return "focus" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def _biggest_patch(fg):
    """The biggest patch of movement in a movement map, as a 0-1 box, or None."""
    if fg is None or not np.count_nonzero(fg):
        return None
    n, _, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(fg, np.ones((5, 5), np.uint8)), connectivity=8)
    if n <= 1:
        return None
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, bw, bh = (int(v) for v in stats[i, :4])
    h, w = fg.shape[:2]
    return (x / w, y / h, (x + bw) / w, (y + bh) / h)
