"""Health alerts: tell the phone when something needs looking at.

- a camera has been offline for a few minutes (and again when it's back)
- the recordings disk is nearly full, or the recordings folder can't be reached
- a recording couldn't be saved
- a camera has been tampered with: its picture suddenly went black, was covered or blurred, or
  the camera was knocked or turned (tamper.py), with a before and after picture
- recording has stopped: a camera is connected but no video has arrived for a couple of minutes
  (we also reconnect to it, which usually fixes it)
- the recorder or the PC restarted without being asked to (a crash, a power cut, Windows Update),
  and for how long nothing was recorded
- the PC is struggling: the processor flat out or too hot, or memory nearly full, for a while

These are sent whether you're home or away. The phone also warns by itself if it can't reach
the PC at all (for example after a power cut), since the PC can't send anything then.

Settings (config.json, "health"):
  camera_offline_minutes  how long a camera must be offline before an alert (0 turns it off)
  disk_alerts             warn about disk space and the recordings folder
  recording_alerts        warn when a recording couldn't be saved
  tamper_alerts           warn when a camera is covered, blurred, blacked out or moved
  tamper_sensitivity      "low", "normal" or "high": how long and how big a change must be
  stall_alerts            warn when a connected camera stops sending video
  restart_alerts          warn when the recorder or PC restarted unexpectedly
  pc_alerts               warn when the PC is overloaded, too hot or short of memory
  cpu_busy_percent        processor use (averaged over 10 minutes) counted as overloaded
  cpu_hot_c               temperature counted as too hot, if the PC reports one

The recorder writes a small heartbeat file (health/heartbeat.json next to config.json) every
couple of minutes, so after a restart it can tell how long it was down and whether that was
planned. The Restart shortcuts and updates mark their restarts as planned.
"""
import collections
import datetime
import json
import logging
import os
import queue
import shutil
import threading
import time

from . import pcstats, platforms
from . import tamper as tampermod

log = logging.getLogger("camhub.health")

DEFAULT_HEALTH = {
    "camera_offline_minutes": 5,
    "disk_alerts": True,
    "recording_alerts": True,
    "tamper_alerts": True,
    "tamper_sensitivity": "normal",
    "stall_alerts": True,
    "restart_alerts": True,
    "pc_alerts": True,
    "cpu_busy_percent": 90,
    "cpu_hot_c": 85,
}
GB = 1024 ** 3
BOOLS = ("disk_alerts", "recording_alerts", "tamper_alerts", "stall_alerts", "restart_alerts", "pc_alerts")
PLANNED_FILE = "planned-restart"   # written by restart.cmd and friends before they stop the recorder


def _clock_text(t):
    return datetime.datetime.fromtimestamp(t).strftime("%H:%M on %a %d %b").replace(" 0", " ")


def _duration(seconds):
    m = int(max(0, seconds) // 60)
    if m < 1:
        return "less than a minute"
    if m < 60:
        return "1 minute" if m == 1 else f"{m} minutes"
    h, m = divmod(m, 60)
    hours = "1 hour" if h == 1 else f"{h} hours"
    return hours if not m else f"{hours} {m} min"


def restart_notice(prev, boot, now, version, planned):
    """What to say after a start, given the last heartbeat (or None). Returns (title, message) or None.

    prev: {"t": last heartbeat time, "clean": stopped normally, "version": ...}
    boot: when the PC was switched on (Unix time) or None.
    """
    if not prev or not prev.get("t"):
        return None   # first run
    last = float(prev["t"])
    if planned or prev.get("clean") or (version and prev.get("version") and version != prev.get("version")):
        planned_stop = True
    else:
        planned_stop = False
    down = now - last
    pc_restarted = boot is not None and boot > last + 5
    if pc_restarted:
        off = max(0, boot - last)
        title = "The PC restarted"
        msg = (f"The PC was off or restarting from about {_clock_text(last)} for {_duration(off)}, so "
               f"nothing was recorded then. Recording is back on since {_clock_text(now)}. ")
        if not planned_stop:
            if os.name == "nt" or not platforms.packaged():
                msg += ("If you didn't restart it, it may have been a power cut or Windows Update. Turning off "
                        "automatic restarts in Windows Update (active hours) avoids gaps at night.")
            else:
                msg += "If you didn't restart it, it may have been a power cut."
        return title, msg.strip()
    if planned_stop:
        return None
    return ("The recorder restarted",
            f"A.S.D Home Security stopped unexpectedly at about {_clock_text(last)} and restarted itself, "
            f"so nothing was recorded for {_duration(down)}. It's recording again now.")


def low_disk_threshold(min_free_gb):
    """Free space below which we warn. Old clips are deleted to keep `min_free_gb` free,
    so falling well below it means something else is filling the disk."""
    return max(2.0, float(min_free_gb or 0) / 2) * GB


class HealthMonitor:
    CHECK_SECONDS = 30
    DISK_CHECK_SECONDS = 300
    HEARTBEAT_SECONDS = 120
    STALL_SECONDS = 120          # connected but no video for this long counts as stopped
    BUSY_WINDOW = 600            # processor and memory are judged over the last 10 minutes
    TEMP_CHECK_SECONDS = 300
    LOW_MEMORY_PERCENT = 95
    NOTICE_HOURS = 12            # restart notices stay on the Health card this long

    def __init__(self, hub, clock=time.monotonic):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        cur = self.config.data.get("health") or {}
        merged = dict(DEFAULT_HEALTH)
        merged.update({k: v for k, v in cur.items() if k in DEFAULT_HEALTH})
        if merged["tamper_sensitivity"] not in tampermod.LEVELS:
            merged["tamper_sensitivity"] = "normal"
        self.config.data["health"] = merged
        folder = os.path.dirname(getattr(self.config, "path", "") or "")
        self.folder = os.path.join(folder, "health") if folder else None
        self.version = None
        try:
            from . import __version__ as v
            self.version = v
        except Exception:
            pass
        self._cpu = None
        self._cpu_samples = collections.deque()    # (clock, percent)
        self._mem_samples = collections.deque()    # (clock, used percent)
        self._temp = None
        self._temp_hot = 0
        self._last_temp = None
        self._last_beat = None
        self._kicked = {}            # camera id -> clock time we last reconnected it
        self._lock = threading.RLock()
        self.problems = {}           # key -> {"key", "kind", "camera", "title", "message", "since"}
        self._offline_since = {}     # camera id -> clock time it went offline
        self._last_disk = None
        self._stop = threading.Event()
        self._events = None
        self._started_at = time.time()

    @property
    def settings(self):
        return self.config.data["health"]

    # ---- running -----------------------------------------------------------------

    def start(self):
        self._events = self.hub.events.subscribe()
        try:
            self.check_restart()
        except Exception:
            log.exception("Couldn't check how the last run ended")
        threading.Thread(target=self._loop, name="health", daemon=True).start()

    def stop(self):
        self._stop.set()
        if self._events is not None:
            self.hub.events.unsubscribe(self._events)
        self.heartbeat(clean=True)

    # ---- heartbeat and restarts ----------------------------------------------------

    def _path(self, name):
        return os.path.join(self.folder, name) if self.folder else None

    def heartbeat(self, clean=False):
        path = self._path("heartbeat.json")
        if not path:
            return
        try:
            os.makedirs(self.folder, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"t": time.time(), "clean": bool(clean), "version": self.version,
                           "pid": os.getpid()}, f)
            os.replace(tmp, path)
        except OSError as e:
            log.debug("Couldn't write the heartbeat: %s", e)

    def check_restart(self, now=None, boot=None):
        """Called once at start: says if the recorder or the PC restarted when it shouldn't have."""
        now = now or time.time()
        path = self._path("heartbeat.json")
        prev = None
        if path:
            try:
                with open(path) as f:
                    prev = json.load(f)
            except (OSError, ValueError):
                prev = None
        planned_path = self._path(PLANNED_FILE)
        planned = False
        if planned_path and os.path.exists(planned_path):
            try:
                # Only counts if it was written shortly before this start.
                planned = now - os.path.getmtime(planned_path) < 3600
                os.remove(planned_path)
            except OSError:
                pass
        self.heartbeat()
        self._last_beat = self.clock()
        if not self.settings.get("restart_alerts", True):
            return None
        notice = restart_notice(prev, pcstats.boot_time() if boot is None else boot, now, self.version, planned)
        if notice:
            title, message = notice
            self._raise("restart", "restarted", None, title, message,
                        {"expires": now + self.NOTICE_HOURS * 3600})
        return notice

    def _expire(self, now=None):
        now = now or time.time()
        for key, p in list(self.problems.items()):
            if p.get("expires") and p["expires"] <= now:
                self._clear(key, quiet=True)

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._drain_events()
                self.check()
                presence = getattr(self.hub, "presence", None)
                if presence is not None:
                    presence.check()
            except Exception:
                log.exception("Health check failed")
            self._stop.wait(self.CHECK_SECONDS)

    def _drain_events(self):
        while self._events is not None:
            try:
                e = self._events.get_nowait()
            except queue.Empty:
                return
            self.on_event(e)

    # ---- checks ------------------------------------------------------------------

    def check(self):
        self.check_cameras()
        now = self.clock()
        if self._last_disk is None or now - self._last_disk >= self.DISK_CHECK_SECONDS:
            self._last_disk = now
            self.check_disk()
        self.check_pc()
        self._expire()
        if self._last_beat is None or now - self._last_beat >= self.HEARTBEAT_SECONDS:
            self._last_beat = now
            self.heartbeat()

    def check_cameras(self):
        now = self.clock()
        minutes = float(self.settings.get("camera_offline_minutes") or 0)
        cams = dict(self.hub.cameras)
        for cam_id in list(self._offline_since):
            if cam_id not in cams:
                self._offline_since.pop(cam_id, None)
                self._clear(f"offline:{cam_id}", quiet=True)
        for cam_id, cam in cams.items():
            st = cam.status()
            key = f"offline:{cam_id}"
            if getattr(getattr(cam, "tapo", None), "privacy", False):
                # Switched off on purpose: no picture is what was asked for.
                self._offline_since.pop(cam_id, None)
                self._clear(key, quiet=True)
                self._clear(f"stalled:{cam_id}", quiet=True)
                continue
            if st.get("online"):
                self._offline_since.pop(cam_id, None)
                self._clear(key, title=f"{st['name']} is back online",
                            message="The camera's video is coming through again.")
                self.check_stall(cam_id, cam, st["name"], now)
                continue
            self._clear(f"stalled:{cam_id}", quiet=True)   # the offline alert covers it now
            since = self._offline_since.setdefault(cam_id, now)
            if minutes > 0 and now - since >= minutes * 60:
                mins = int((now - since) // 60)
                took = "1 minute" if mins == 1 else f"{mins} minutes"
                why = st.get("problem") or "It isn't sending video."
                self._raise(key, "camera_offline", cam_id,
                            f"{st['name']} is offline",
                            f"No video for {took}, so nothing is being recorded. {why}")
            elif minutes <= 0:
                self._clear(key, quiet=True)

    def check_stall(self, cam_id, cam, name, now):
        """A camera that says it's connected but has stopped sending video: nothing gets recorded."""
        key = f"stalled:{cam_id}"
        age = cam.video_age() if hasattr(cam, "video_age") else None
        if age is None or age < self.STALL_SECONDS:
            if age is not None:
                self._clear(key, title=f"{name} is recording again",
                            message="Video is coming through from the camera again.")
            return
        # Try to fix it ourselves first: reconnect, at most every 5 minutes.
        if now - self._kicked.get(cam_id, -1e9) >= 300 and hasattr(cam, "kick_stream"):
            self._kicked[cam_id] = now
            try:
                cam.kick_stream()
            except Exception:
                log.exception("Couldn't reconnect %s", cam_id)
        if not self.settings.get("stall_alerts", True):
            self._clear(key, quiet=True)
            return
        self._raise(key, "recording_stopped", cam_id, f"Recording has stopped on {name}",
                    f"The camera is connected but no video has come through for {_duration(age)}, so "
                    "movement isn't being recorded. The PC is reconnecting to it. If this keeps "
                    "happening, restart the camera (switch it off and on).")

    def check_pc(self):
        """Processor flat out, PC too hot, or memory nearly full, for a while."""
        now = self.clock()
        if self._cpu is None:
            self._cpu = pcstats.CpuMeter()
            cpu = None
        else:
            cpu = self._cpu.read()
        mem = pcstats.memory()
        for samples, value in ((self._cpu_samples, cpu), (self._mem_samples, mem and mem["used_percent"])):
            if value is not None:
                samples.append((now, value))
            while samples and now - samples[0][0] > self.BUSY_WINDOW:
                samples.popleft()
        if self._last_temp is None or now - self._last_temp >= self.TEMP_CHECK_SECONDS:
            self._last_temp = now
            self._temp = pcstats.temperature()
            hot = float(self.settings.get("cpu_hot_c") or 85)
            if self._temp is not None and self._temp >= hot:
                self._temp_hot += 1
            elif self._temp is None or self._temp < hot - 5:
                self._temp_hot = 0
        on = self.settings.get("pc_alerts", True)
        # Processor: judged on a full 10 minutes of readings, so a burst (an update, a scan) doesn't count.
        busy = float(self.settings.get("cpu_busy_percent") or 90)
        full = self._cpu_samples and now - self._cpu_samples[0][0] >= self.BUSY_WINDOW * 0.9
        avg = sum(v for _, v in self._cpu_samples) / len(self._cpu_samples) if self._cpu_samples else 0
        if on and full and avg >= busy:
            self._raise("pc:cpu", "pc_busy", None, "The PC is overloaded",
                        f"The processor has been {avg:.0f}% busy for the last 10 minutes, so the cameras "
                        "may miss movement or drop video. Close other programs on the PC, or check Task "
                        "Manager for something using it all.")
        elif not on or avg < busy - 15:
            self._clear("pc:cpu", quiet=not on, title="The PC isn't overloaded any more",
                        message=f"The processor is {avg:.0f}% busy now.")
        # Temperature: two readings in a row (10 minutes) at or above the limit.
        if on and self._temp_hot >= 2:
            self._raise("pc:hot", "pc_hot", None, "The PC is too hot",
                        f"The PC reports {self._temp:.0f}°C. Check its fans and vents aren't blocked and it "
                        "isn't in a hot spot. Overheating PCs slow down or switch off.")
        elif not on or self._temp_hot == 0:
            self._clear("pc:hot", quiet=not on, title="The PC has cooled down",
                        message=(f"It's at {self._temp:.0f}°C now." if self._temp is not None else ""))
        # Memory.
        full_m = self._mem_samples and now - self._mem_samples[0][0] >= self.BUSY_WINDOW * 0.9
        mavg = sum(v for _, v in self._mem_samples) / len(self._mem_samples) if self._mem_samples else 0
        if on and full_m and mavg >= self.LOW_MEMORY_PERCENT:
            self._raise("pc:memory", "pc_memory", None, "The PC is nearly out of memory",
                        f"{mavg:.0f}% of the PC's memory has been in use for 10 minutes, so recordings may "
                        "fail. Close other programs, or restart the PC when it's convenient.")
        elif not on or mavg < self.LOW_MEMORY_PERCENT - 10:
            self._clear("pc:memory", quiet=not on, title="The PC has memory free again", message="")

    def pc_status(self):
        cpu = self._cpu_samples[-1][1] if self._cpu_samples else None
        snap = pcstats.snapshot(cpu=cpu, temp=self._temp)
        snap["cpu_average"] = (round(sum(v for _, v in self._cpu_samples) / len(self._cpu_samples))
                               if self._cpu_samples else None)
        return snap

    def check_disk(self):
        if not self.settings.get("disk_alerts", True):
            self._clear("disk:folder", quiet=True)
            self._clear("disk:low", quiet=True)
            return
        root = self.hub.storage.root
        try:
            usage = shutil.disk_usage(root)
            reachable = os.path.isdir(root) and os.access(root, os.W_OK)
        except OSError:
            usage, reachable = None, False
        if not reachable:
            self._raise("disk:folder", "disk_folder", None, "Recordings can't be saved",
                        f"The recordings folder {root} can't be reached or written to. If it's on a "
                        "USB or network drive, check it's plugged in and switched on.")
            return
        self._clear("disk:folder", title="Recordings folder is back",
                    message="Recordings can be saved again.")
        limit = low_disk_threshold(self.config.storage.get("min_free_gb"))
        free_gb = usage.free / GB
        if usage.free < limit:
            self._raise("disk:low", "disk_low", None, "Disk nearly full",
                        f"Only {free_gb:.1f} GB is free on the recordings disk. Old clips are being "
                        "deleted to make room, so you may lose older recordings. Free up space on the PC "
                        "or keep recordings for fewer days.")
        elif usage.free >= limit * 1.2:  # a little gap so it doesn't flap on and off
            self._clear("disk:low", title="Disk space is fine again",
                        message=f"{free_gb:.1f} GB is free on the recordings disk.")

    def on_event(self, e):
        t = e.get("type")
        cam_id = e.get("camera")
        if t == "clip_failed" and self.settings.get("recording_alerts", True):
            cam = self.hub.cameras.get(cam_id)
            name = (cam.cfg.get("name") if cam else None) or cam_id or "A camera"
            self._raise(f"recording:{cam_id}", "recording_failed", cam_id,
                        f"A recording on {name} wasn't saved",
                        "The video couldn't be written to the disk. Check the recordings disk has "
                        "space and is working.")
        elif t == "clip_saved":
            self._clear(f"recording:{cam_id}", title="Recordings are saving again",
                        message="The last recording was saved properly.")

    # ---- tamper alerts (tamper.py) ---------------------------------------------------

    def attach(self, cam):
        """Called for each camera as it's made: it tells us when it has been tampered with."""
        cam.tamper.sensitivity = self.settings["tamper_sensitivity"]
        cam.tamper.enabled = bool(self.settings["tamper_alerts"])
        cam.on_tamper = self.on_tamper

    def on_tamper(self, cam, change):
        key = f"tamper:{cam.id}"
        name = cam.cfg.get("name") or cam.id
        kind = change.get("kind")
        state = change.get("state")
        if state == "cleared" or not self.settings.get("tamper_alerts", True):
            self._clear(key, quiet=True)
            return
        if state == "ok":
            title, message = tampermod.BACK.get(kind, ("{cam}: picture is back", ""))
            self._clear(key, title=title.format(cam=name), message=message)
            return
        title, message = tampermod.KINDS[kind]
        pic = None
        try:
            jpeg = tampermod.before_after(change.get("before"), change.get("after"))
            smart = getattr(self.hub, "smart", None)
            if jpeg and smart is not None:
                name_ = smart.store.put_pic(jpeg, "e")
                pic = f"/api/smart/pics/{name_}" if name_ else None
        except Exception:
            log.exception("Couldn't make the tamper alert picture")
        with self._lock:
            old = self.problems.pop(key, None)  # a new kind of tamper (moved, then covered): alert again
        if old is not None and old.get("tamper") == kind:
            with self._lock:
                self.problems[key] = old
            return
        self._raise(key, "camera_tamper", cam.id, title.format(cam=name), message,
                    {"tamper": kind, "picture": pic, "clip": getattr(getattr(cam, "clip", None), "clip_id", None)})
        if hasattr(cam, "add_seen"):
            try:
                cam.add_seen("Tamper")
            except Exception:
                pass

    # ---- problems --------------------------------------------------------------------

    def _raise(self, key, kind, cam_id, title, message, extra=None):
        with self._lock:
            if key in self.problems:
                # Keep the wording fresh in the viewer (minutes offline), but don't alert again.
                self.problems[key].update(title=title, message=message)
                return
            self.problems[key] = {"key": key, "kind": kind, "camera": cam_id, "title": title,
                                  "message": message, "since": time.time(), **(extra or {})}
        log.warning("Health: %s. %s", title, message)
        self.hub.events.publish({"type": "health", "state": "problem", "key": key, "kind": kind,
                                 "camera": cam_id, "title": title, "message": message, **(extra or {})})

    def _clear(self, key, title=None, message=None, quiet=False):
        with self._lock:
            p = self.problems.pop(key, None)
        if p is None:
            return
        log.info("Health: %s is fixed", p["title"])
        if quiet:
            self.hub.events.publish({"type": "health", "state": "cleared", "key": key, "kind": p["kind"],
                                     "camera": p["camera"], "title": "", "message": ""})
            return
        self.hub.events.publish({"type": "health", "state": "ok", "key": key, "kind": p["kind"],
                                 "camera": p["camera"], "title": title or f"{p['title']}: fixed",
                                 "message": message or ""})

    def status(self):
        with self._lock:
            return sorted(self.problems.values(), key=lambda p: p["since"])

    def update(self, body):
        s = self.settings
        if "camera_offline_minutes" in body:
            try:
                s["camera_offline_minutes"] = max(0, min(1440, int(body["camera_offline_minutes"])))
            except (TypeError, ValueError):
                raise ValueError("Minutes must be a whole number")
        for k in BOOLS:
            if k in body:
                s[k] = bool(body[k])
        for k, lo, hi in (("cpu_busy_percent", 50, 100), ("cpu_hot_c", 50, 110)):
            if k in body:
                try:
                    s[k] = max(lo, min(hi, int(float(body[k]))))
                except (TypeError, ValueError):
                    raise ValueError("Enter a whole number")
        if "tamper_sensitivity" in body:
            if body["tamper_sensitivity"] not in tampermod.LEVELS:
                raise ValueError("Choose low, normal or high")
            s["tamper_sensitivity"] = body["tamper_sensitivity"]
        for cam in list(self.hub.cameras.values()):
            t = getattr(cam, "tamper", None)
            if t is not None:
                t.sensitivity = s["tamper_sensitivity"]
                if t.enabled and not s["tamper_alerts"]:
                    t.reset()
                t.enabled = bool(s["tamper_alerts"])
        for flag, prefix in (("tamper_alerts", "tamper:"), ("stall_alerts", "stalled:"),
                             ("restart_alerts", "restart"), ("pc_alerts", "pc:")):
            if not s[flag]:
                for key in [k for k in list(self.problems) if k.startswith(prefix)]:
                    self._clear(key, quiet=True)
        self.config.save()
        self._last_disk = None  # check the disk again on the next pass
        return dict(s)
