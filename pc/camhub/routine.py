"""Learns what's normal around the house, and alerts on what isn't.

Everything is worked out on this PC from the events it already sees. Nothing is sent anywhere.

What it learns: for each camera, at which hours of the day people (and vehicles) usually turn up,
counted as "on how many of the last 28 days was someone seen at about this time". After a week
of learning it alerts on:

- Unusual time: a person (not family) at an hour when nobody is normally seen, such as 3 AM.
- Lingering: someone staying in view for a few minutes at an unusual hour (or overnight while
  it's still learning).
- Same vehicle passing again and again: a car that isn't yours driving past several times in a
  short while (matched by its colour, or its number plate when read).

A thumbs down on one of these alerts ("this is normal") teaches it: that hour, or that vehicle,
won't be flagged again.

Settings (config.json "guard" > "routine"): see DEFAULTS.
Learned data: guard/routine.json next to config.json.
"""
import copy
import datetime
import json
import logging
import os
import queue
import threading
import time

log = logging.getLogger("camhub.routine")

DEFAULTS = {
    "enabled": True,
    "learn_days": 7,          # days of learning before it flags anything
    "rare_percent": 10,       # unusual if people are seen at this time on fewer days than this
    "unusual_alerts": True,   # alert for a person at an unusual time
    "linger_minutes": 2,      # alert for someone staying this long at an unusual time (0: off)
    "repeat_passes": 3,       # alert when the same vehicle passes this many times (0: off)
    "repeat_minutes": 30,     #   ... within this many minutes
}
WINDOW_DAYS = 28
NIGHT_HOURS = (23, 0, 1, 2, 3, 4)   # used for lingering until it has learned enough
EPISODE_GAP = 20                    # seconds without seeing anyone before a visit has ended
UNUSUAL_REPEAT = 30 * 60            # one unusual-time alert per camera in this time
PASS_GAP = 60                       # passes closer than this are the same drive-by
PASS_LIKENESS = 0.9

# Events that mean a person was here (family ones still count towards what's normal).
PERSON_TYPES = ("stranger", "returning_stranger", "known_person", "doorbell", "path_person")


def kind_of(e):
    """'person', 'vehicle' or None for one event."""
    t = e.get("type")
    if t in PERSON_TYPES or (t in ("clip_started", "person") and (t == "person" or e.get("person"))):
        return "person"
    if t in ("loitering", "line_crossed"):
        return "person" if e.get("person") or e.get("what") == "person" else "vehicle"
    if t in ("vehicle", "vehicle_parked", "plate_watch"):
        return "vehicle"
    return None


def is_family(e):
    return e.get("type") == "known_person" or bool(e.get("family"))


def _clean(body, cur):
    out = dict(cur)
    for k, v in DEFAULTS.items():
        if k not in body:
            continue
        if isinstance(v, bool):
            out[k] = bool(body[k])
            continue
        try:
            n = int(body[k])
        except (TypeError, ValueError):
            raise ValueError(f"{k} must be a number")
        lo, hi = {"learn_days": (1, 28), "rare_percent": (1, 50), "linger_minutes": (0, 60),
                  "repeat_passes": (0, 10), "repeat_minutes": (5, 240)}[k]
        out[k] = max(lo, min(hi, n))
    return out


class Routine:
    def __init__(self, hub, clock=time.time, local_now=datetime.datetime.now, mono=time.monotonic):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.local_now = local_now
        self.mono = mono
        g = self.config.data.setdefault("guard", {})
        cur = copy.deepcopy(DEFAULTS)
        cur.update({k: v for k, v in (g.get("routine") or {}).items() if k in DEFAULTS})
        g["routine"] = cur
        self.folder = os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "guard")
        self._path = os.path.join(self.folder, "routine.json")
        self._lock = threading.RLock()
        self.data = self._load()
        self._dirty = False
        self._last_unusual = {}     # camera -> clock of the last unusual-time alert
        self._episodes = {}         # camera -> {"start", "last", "sent", "family"}
        self._passes = []           # [{"time", "camera", "sig", "plate", "crop"}]
        self._repeat_refs = {}      # ref -> sig, for "this is normal" on a repeat alert
        self._events = None
        self._stop = threading.Event()

    # ---- settings and saved data ----

    @property
    def settings(self):
        return self.config.data["guard"]["routine"]

    def update(self, body):
        with self._lock:
            self.config.data["guard"]["routine"] = _clean(body, self.settings)
            self.config.save()
        return self.settings

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                d.setdefault("first_day", None)
                d.setdefault("days", {})
                d.setdefault("normal", {})
                d.setdefault("ignored_vehicles", [])
                return d
        except (OSError, ValueError):
            pass
        return {"first_day": None, "days": {}, "normal": {}, "ignored_vehicles": []}

    def save(self):
        with self._lock:
            if not self._dirty:
                return
            os.makedirs(self.folder, exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            os.replace(tmp, self._path)
            self._dirty = False

    # ---- learning ----

    def _today(self, now=None):
        return (now or self.local_now()).date()

    def learned_days(self, now=None):
        """Whole days learned so far (today doesn't count until it's over)."""
        first = self.data.get("first_day")
        if not first:
            return 0
        try:
            d0 = datetime.date.fromisoformat(first)
        except ValueError:
            return 0
        return max(0, min(WINDOW_DAYS, (self._today(now) - d0).days))

    def learning(self, now=None):
        return self.learned_days(now) < int(self.settings["learn_days"])

    def note(self, camera, kind, when=None):
        """Remembers that a person or vehicle was seen at this camera at this time."""
        when = when or self.local_now()
        day = when.date().isoformat()
        with self._lock:
            if not self.data.get("first_day"):
                self.data["first_day"] = day
            hours = self.data["days"].setdefault(camera, {}).setdefault(kind, {})
            days = hours.setdefault(str(when.hour), [])
            if day not in days:
                days.append(day)
                cutoff = (when.date() - datetime.timedelta(days=WINDOW_DAYS)).isoformat()
                hours[str(when.hour)] = [d for d in days if d > cutoff]
                self._dirty = True

    def usual_share(self, camera, kind, hour, now=None):
        """On what share of learned days (0 to 1) this kind was seen at this camera within an
        hour either side of `hour`. Today isn't counted, so a first visit is judged fairly."""
        now = now or self.local_now()
        n = self.learned_days(now)
        if n <= 0:
            return 1.0
        today = now.date()
        cutoff = today - datetime.timedelta(days=n)
        hours = (self.data["days"].get(camera) or {}).get(kind) or {}
        seen = set()
        for h in ((hour - 1) % 24, hour, (hour + 1) % 24):
            for d in hours.get(str(h), []):
                try:
                    dd = datetime.date.fromisoformat(d)
                except ValueError:
                    continue
                if cutoff <= dd < today:
                    seen.add(d)
        return len(seen) / n

    def is_normal_hour(self, camera, kind, hour):
        return hour in ((self.data["normal"].get(camera) or {}).get(kind) or [])

    def unusual(self, camera, kind, now=None):
        """True when this is an unusual time for this kind at this camera (after learning)."""
        now = now or self.local_now()
        if not self.settings["enabled"] or self.learning(now):
            return False
        if self.is_normal_hour(camera, kind, now.hour):
            return False
        return self.usual_share(camera, kind, now.hour, now) * 100 < float(self.settings["rare_percent"])

    def mark_normal(self, camera, kind, hour):
        """'This is normal': stop flagging this hour at this camera."""
        with self._lock:
            hours = self.data["normal"].setdefault(camera, {}).setdefault(kind, [])
            if hour not in hours:
                hours.append(int(hour))
                hours.sort()
            self._dirty = True
        self.save()

    def forget_normal(self, camera, kind, hour):
        with self._lock:
            hours = (self.data["normal"].get(camera) or {}).get(kind) or []
            if hour in hours:
                hours.remove(hour)
                self._dirty = True
        self.save()

    def ignore_vehicle(self, ref):
        sig = self._repeat_refs.get(ref)
        if sig is None:
            return False
        with self._lock:
            self.data["ignored_vehicles"] = (self.data["ignored_vehicles"] + [sig])[-30:]
            self._dirty = True
        self.save()
        return True

    # ---- running ----

    def start(self):
        self._events = self.hub.events.subscribe()
        threading.Thread(target=self._listen, name="routine", daemon=True).start()
        threading.Thread(target=self._watch, name="routine-linger", daemon=True).start()
        smart = getattr(self.hub, "smart", None)
        if smart is not None and hasattr(smart, "vehicle_pass_listeners"):
            smart.vehicle_pass_listeners.append(self.vehicle_passed)

    def stop(self):
        self._stop.set()
        if self._events is not None:
            self.hub.events.unsubscribe(self._events)
        try:
            self.save()
        except OSError:
            pass

    def _listen(self):
        last_save = self.mono()
        while not self._stop.is_set():
            try:
                e = self._events.get(timeout=1)
            except queue.Empty:
                e = None
            if e is not None:
                try:
                    self.on_event(e)
                except Exception:
                    log.exception("Routine check failed")
            if self.mono() - last_save > 300:
                last_save = self.mono()
                try:
                    self.save()
                except OSError:
                    log.exception("Couldn't save what's normal")

    def _watch(self):
        while not self._stop.wait(2):
            try:
                self.check_lingering()
            except Exception:
                log.exception("Lingering check failed")

    def on_event(self, e):
        """Learns from an event, and returns the unusual-time alert it published (if any)."""
        if e.get("test") or e.get("routine"):
            return None
        kind = kind_of(e)
        cam = e.get("camera")
        if kind is None or not cam:
            return None
        now = self.local_now()
        if is_family(e):
            ep = self._episodes.get(cam)
            if ep is not None:
                ep["family"] = True
        flag = (kind == "person" and not is_family(e) and self.settings["unusual_alerts"]
                and self.unusual(cam, kind, now))
        self.note(cam, kind, now)
        if not flag:
            return None
        t = self.clock()
        if t - self._last_unusual.get(cam, -1e18) < UNUSUAL_REPEAT:
            return None
        self._last_unusual[cam] = t
        share = self.usual_share(cam, kind, now.hour, now)
        n = self.learned_days(now)
        seen_days = round(share * n)
        name = e.get("camera_name") or cam
        when = now.strftime("%H:%M")
        if seen_days == 0:
            why = f"Nobody has been seen here around {when} in the last {n} days."
        else:
            why = f"People are only seen here around {when} on {seen_days} of the last {n} days."
        ev = {"type": "unusual", "smart": True, "routine": True, "camera": cam, "camera_name": name,
              "time": now.isoformat(timespec="seconds"), "person": True, "hour": now.hour, "kind": kind,
              "title": f"{name}: someone at an unusual time",
              "message": why + " Tap to watch.", "picture": e.get("picture"), "clip": e.get("clip"),
              "because": e.get("type")}
        self.hub.events.publish(ev)
        self._remember(ev)
        log.info("[%s] Unusual time for a person (%s)", cam, why)
        return ev

    # ---- lingering ----

    def check_lingering(self):
        """Looks at each camera: is someone staying a long while at an unusual time?"""
        s = self.settings
        if not s["enabled"] or not s["linger_minutes"]:
            return []
        sent = []
        mono = self.mono()
        for cam in list(getattr(self.hub, "cameras", {}).values()):
            lp = getattr(cam, "last_person", None)
            ep = self._episodes.get(cam.id)
            if lp and mono - lp[0] < 4:
                if ep is None or lp[0] - ep["last"] > EPISODE_GAP:
                    ep = self._episodes[cam.id] = {"start": lp[0], "last": lp[0], "sent": False, "family": False}
                ep["last"] = max(ep["last"], lp[0])
            elif ep is not None and mono - ep["last"] > EPISODE_GAP:
                self._episodes.pop(cam.id, None)
                continue
            if ep is None or ep["sent"] or ep["family"]:
                continue
            stayed = ep["last"] - ep["start"]
            if stayed < float(s["linger_minutes"]) * 60:
                continue
            now = self.local_now()
            if self.learning(now):
                odd = now.hour in NIGHT_HOURS
            else:
                odd = self.unusual(cam.id, "person", now)
            if not odd:
                continue
            ep["sent"] = True
            sent.append(self._linger_event(cam, stayed, now))
        return sent

    def _linger_event(self, cam, stayed, now):
        name = (getattr(cam, "cfg", None) or {}).get("name") or cam.id
        mins = max(1, int(round(stayed / 60)))
        clip = getattr(cam, "clip", None)
        ev = {"type": "lingering", "smart": True, "routine": True, "camera": cam.id, "camera_name": name,
              "time": now.isoformat(timespec="seconds"), "person": True, "hour": now.hour, "kind": "person",
              "minutes": mins, "title": f"{name}: someone lingering",
              "message": f"Someone has been here for {mins} min at {now.strftime('%H:%M')}, "
                         "when nobody normally is. Tap to watch.",
              "clip": clip.clip_id if clip is not None else None,
              "picture": self._picture_now(cam)}
        self.hub.events.publish(ev)
        self._remember(ev)
        log.info("[%s] Someone lingering for %d min", cam.id, mins)
        return ev

    def _picture_now(self, cam):
        """The camera's picture now, kept with the smart alert pictures."""
        smart = getattr(self.hub, "smart", None)
        if smart is None or not hasattr(cam, "latest_jpeg"):
            return None
        try:
            data, _ = cam.latest_jpeg(88)
            name = smart.store.put_pic(data, "e") if data else None
        except Exception:
            return None
        return f"/api/smart/pics/{name}" if name else None

    # ---- vehicles passing again and again ----

    def vehicle_passed(self, watcher, sig, crop=None, plate=None, known=False):
        """Called by smart.py when a vehicle drives past without stopping."""
        s = self.settings
        if not s["enabled"] or not s["repeat_passes"] or known or sig is None:
            return None
        from . import faces as facemod

        for ig in self.data.get("ignored_vehicles") or []:
            try:
                if facemod.vehicle_likeness(ig, sig) >= PASS_LIKENESS:
                    return None
            except Exception:
                continue
        t = self.clock()
        window = float(s["repeat_minutes"]) * 60
        with self._lock:
            self._passes = [p for p in self._passes if t - p["time"] < window]
            same = [p for p in self._passes if p["camera"] == watcher.id and not p.get("used")
                    and (plate and p.get("plate") == plate
                         or facemod.vehicle_likeness(p["sig"], sig) >= PASS_LIKENESS)]
            if same and t - same[-1]["time"] < PASS_GAP:
                return None     # the same drive-by, seen twice
            self._passes.append({"time": t, "camera": watcher.id, "sig": sig, "plate": plate})
            if len(same) + 1 < int(s["repeat_passes"]):
                return None
            for p in same:
                p["used"] = True
            self._passes[-1]["used"] = True
            first = same[0]["time"]
        mins = max(1, int(round((t - first) / 60)))
        n = len(same) + 1
        ref = f"v{int(t)}"
        self._repeat_refs[ref] = sig
        if len(self._repeat_refs) > 50:
            self._repeat_refs.pop(next(iter(self._repeat_refs)))
        name = getattr(watcher, "name", watcher.id)
        picture = None
        smart = getattr(self.hub, "smart", None)
        if crop is not None and smart is not None:
            try:
                pic = smart.store.put_pic(crop, "e")
                picture = f"/api/smart/pics/{pic}" if pic else None
            except Exception:
                picture = None
        now = self.local_now()
        plate_txt = f" ({plate})" if plate else ""
        ev = {"type": "repeat_vehicle", "smart": True, "routine": True, "camera": watcher.id,
              "camera_name": name, "time": now.isoformat(timespec="seconds"), "passes": n,
              "minutes": mins, "vehicle_ref": ref, "plate": plate, "hour": now.hour, "kind": "vehicle",
              "title": f"{name}: same vehicle passing again",
              "message": f"A vehicle that isn't yours{plate_txt} has driven past {n} times in {mins} min.",
              "picture": picture}
        self.hub.events.publish(ev)
        self._remember(ev)
        log.info("[%s] Same vehicle passed %d times in %d min", watcher.id, n, mins)
        return ev

    def _remember(self, ev):
        smart = getattr(self.hub, "smart", None)
        if smart is not None and hasattr(smart, "remember"):
            try:
                smart.remember(ev)
            except Exception:
                log.exception("Couldn't list the alert")

    # ---- for the settings screen ----

    def public(self, now=None):
        now = now or self.local_now()
        n = self.learned_days(now)
        cams = []
        for cam_id, kinds in sorted(self.data["days"].items()):
            row = {"camera": cam_id, "name": self._cam_name(cam_id), "hours": {}}
            for kind in ("person", "vehicle"):
                hours = kinds.get(kind) or {}
                row["hours"][kind] = [round(100 * len(hours.get(str(h), [])) / n) if n else 0 for h in range(24)]
            row["normal"] = self.data["normal"].get(cam_id) or {}
            cams.append(row)
        return {"settings": dict(self.settings), "learned_days": n,
                "learning": self.learning(now), "cameras": cams}

    def _cam_name(self, cam_id):
        for c in self.config.cameras:
            if c.get("id") == cam_id:
                return c.get("name") or cam_id
        return cam_id
