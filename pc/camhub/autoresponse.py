"""Automatic response: when you're away and it's sure something's wrong, act straight away.

It adds up how worrying the last few minutes at a camera have been. Each alert counts for
something (a stranger a fair amount, someone loitering or lingering at 3 AM a lot, a door opening
while you're out the most), and more at night. When that adds up past how sure you asked it to be,
it does, in one go:

- switches on the garden light (a Sonoff, Hue or Home Assistant light from Smart home) for a
  few minutes, after dark only if you like;
- runs an Alexa link (for example a Voice Monkey announcement: "You're being recorded");
- has the camera follow them (needs "Our property" drawn in the Smart tab);
- saves an evidence pack of the recordings once they're finished, kept on this PC;
- and tells your phone what it did and why.

Family being recognised cancels it, and a delivery counts for less. It runs once, then waits
(cooldown) before it can run again. Everything runs on this PC; the light and Alexa are reached
the same way as Smart home rules.

Settings (config.json "guard" > "response"): see DEFAULTS.
Evidence packs: evidence/auto/ next to config.json.
"""
import copy
import datetime
import logging
import os
import queue
import re
import threading
import time

from .presence import in_schedule

log = logging.getLogger("camhub.autoresponse")

DEFAULTS = {
    "enabled": True,
    "only_away": True,        # only when nobody is home (home/away mode)
    "sureness": "balanced",   # cautious, balanced or eager
    "light": True,
    "light_device": "auto",   # a Smart home device id, "auto" (the first light found) or ""
    "light_target": "",       # which light, for Hue and Home Assistant
    "light_minutes": 10,
    "light_dark_only": True,
    "dark_from": "16:30",
    "dark_until": "07:30",
    "alexa": True,
    "alexa_device": "auto",   # a Smart home Alexa link, "auto" (the first one) or ""
    "follow": True,
    "follow_seconds": 120,
    "evidence": True,
    "cooldown_minutes": 15,
}
SURENESS = {"cautious": 0.85, "balanced": 0.7, "eager": 0.5}
WINDOW = 180          # seconds of alerts added together
NIGHT_BONUS = 0.15
EVIDENCE_WAIT = 15 * 60
KEEP_PACKS = 30
LIGHT_KINDS = ("sonoff", "hue", "home_assistant", "tapo")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def weight_of(e):
    """How worrying one event is on its own (0 to 1), and the words for it. (0, None) for
    events that don't count."""
    t = e.get("type")
    if e.get("test"):
        return 0.0, None
    if t == "stranger":
        return (0.3, "a person (face not seen)") if e.get("unconfirmed") else (0.6, "an unknown visitor")
    if t == "returning_stranger":
        return 0.7, "a returning stranger"
    if t == "loitering" and (e.get("person") or e.get("what") == "person") and not e.get("family"):
        return 0.7, f"loitering by {e.get('rule') or 'an area'}"
    if t == "line_crossed" and e.get("person") and not e.get("family"):
        return 0.4, f"crossing {e.get('rule') or 'a line'}"
    if t == "suspicious" and not e.get("family"):
        return 0.8, {"door_handle": "someone trying a door", "peering": "someone looking in a window",
                     "crouching_car": "someone crouching by a car",
                     "tools_night": "someone carrying a tool"}.get(e.get("behaviour"), "suspicious behaviour")
    if t == "car_security" and not e.get("family") and e.get("alert") is not False:
        return {"left": (0.9, "your car leaving"), "moved": (0.9, "your car being moved")}.get(
            e.get("car_event"), (0.8, "someone hanging around your car"))
    if t == "lingering":
        return 0.8, "lingering at an unusual time"
    if t == "unusual":
        return 0.5, "someone at an unusual time"
    if t == "door_opened":
        return 0.8, f"{e.get('sensor_name') or 'a door'} opened"
    if t == "path_person":
        return 0.4, "someone on the path"
    if t == "repeat_vehicle":
        return 0.4, "the same vehicle passing again and again"
    if t == "vehicle_parked":
        return 0.2, "an unknown vehicle parked"
    if t == "health" and e.get("state") == "problem" and e.get("kind") == "tamper":
        return 0.7, "the camera being covered or moved"
    if t in ("person", "clip_started") and e.get("person") and not e.get("held"):
        return 0.3, "a person"
    return 0.0, None


def _clean(body, cur):
    out = dict(cur)
    for k, v in DEFAULTS.items():
        if k not in body:
            continue
        val = body[k]
        if isinstance(v, bool):
            out[k] = bool(val)
        elif isinstance(v, int):
            try:
                n = int(val)
            except (TypeError, ValueError):
                raise ValueError(f"{k} must be a number")
            lo, hi = {"light_minutes": (1, 120), "follow_seconds": (10, 600),
                      "cooldown_minutes": (1, 240)}[k]
            out[k] = max(lo, min(hi, n))
        elif k == "sureness":
            if val not in SURENESS:
                raise ValueError("Choose cautious, balanced or eager")
            out[k] = val
        elif k in ("dark_from", "dark_until"):
            if not TIME_RE.match(str(val)):
                raise ValueError("Times look like 16:30")
            out[k] = str(val)
        else:
            out[k] = str(val or "")[:120]
    return out


class AutoResponse:
    def __init__(self, hub, clock=time.time, local_now=datetime.datetime.now, mono=time.monotonic):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.local_now = local_now
        self.mono = mono
        g = self.config.data.setdefault("guard", {})
        cur = copy.deepcopy(DEFAULTS)
        cur.update({k: v for k, v in (g.get("response") or {}).items() if k in DEFAULTS})
        g["response"] = cur
        self.folder = os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "evidence", "auto")
        self._lock = threading.RLock()
        self._recent = {}           # camera -> [(clock, weight, words, event)]
        self._last_run = None       # clock of the last response
        self._waiting = []          # evidence packs waiting for recordings: {"clips", "until", "title"}
        self._saved = set()         # recordings finished saving
        self.history = []           # the last few responses, newest first
        self._events = None
        self._stop = threading.Event()

    @property
    def settings(self):
        return self.config.data["guard"]["response"]

    def update(self, body):
        with self._lock:
            self.config.data["guard"]["response"] = _clean(body, self.settings)
            self.config.save()
        return self.settings

    # ---- devices ----

    def _devices(self):
        links = getattr(self.hub, "home_links", None)
        return list(links.data["devices"]) if links is not None else []

    def light_device(self):
        s = self.settings
        if not s["light"] or not s["light_device"]:
            return None
        devs = self._devices()
        if s["light_device"] == "auto":
            for kind in LIGHT_KINDS:
                d = next((d for d in devs if d.get("kind") == kind), None)
                if d is not None:
                    return d
            return None
        return next((d for d in devs if d.get("id") == s["light_device"]), None)

    def alexa_device(self):
        s = self.settings
        if not s["alexa"] or not s["alexa_device"]:
            return None
        devs = self._devices()
        if s["alexa_device"] == "auto":
            return next((d for d in devs if d.get("kind") == "alexa"), None)
        return next((d for d in devs if d.get("id") == s["alexa_device"]), None)

    # ---- running ----

    def start(self):
        self._events = self.hub.events.subscribe()
        threading.Thread(target=self._listen, name="autoresponse", daemon=True).start()

    def stop(self):
        self._stop.set()
        if self._events is not None:
            self.hub.events.unsubscribe(self._events)

    def _listen(self):
        while not self._stop.is_set():
            try:
                e = self._events.get(timeout=5)
            except queue.Empty:
                e = None
            try:
                if e is not None:
                    self.on_event(e)
                self.check_evidence()
            except Exception:
                log.exception("Automatic response check failed")

    def is_away(self):
        presence = getattr(self.hub, "presence", None)
        if presence is None:
            return True
        try:
            return presence.state().get("where") != "home"
        except Exception:
            return True

    def is_dark(self, now=None):
        s = self.settings
        now = now or self.local_now()
        return in_schedule([{"days": list(range(7)), "start": s["dark_from"], "end": s["dark_until"]}], now)

    def score(self, cam, now_clock=None):
        """(how sure, 0 to 1; reasons) from the last few minutes at one camera."""
        t = self.clock() if now_clock is None else now_clock
        items = [x for x in self._recent.get(cam, []) if t - x[0] <= WINDOW]
        self._recent[cam] = items
        if any(x[3].get("type") == "known_person" or x[3].get("family") for x in items):
            return 0.0, ["family recognised"]
        night = self.is_dark()
        left = 1.0
        reasons = []
        for _, w, words, _e in items:
            if night:
                w = min(0.95, w + NIGHT_BONUS)
            left *= 1 - w
            if words not in reasons:
                reasons.append(words)
        sure = 1 - left
        if any(x[3].get("type") == "parcel_arrived" for x in items):
            sure *= 0.5
            reasons.append("but a parcel was delivered")
        return sure, reasons

    def on_event(self, e):
        """Adds up an event; runs the response when sure enough. Returns the response or None."""
        t = e.get("type")
        if t == "clip_saved" and e.get("clip"):
            with self._lock:
                if len(self._saved) > 2000 and not self._waiting:
                    self._saved.clear()
                self._saved.add(e["clip"])
            return None
        cam = e.get("camera") or ("doors" if e.get("doors") else None)
        if not cam or t == "auto_response":
            return None
        w, words = weight_of(e)
        family = t == "known_person" or e.get("family")
        if not w and not family and t != "parcel_arrived":
            return None
        now = self.clock()
        with self._lock:
            self._recent.setdefault(cam, []).append((now, w, words, e))
            s = self.settings
            if not s["enabled"] or not w:
                return None
            if s["only_away"] and not self.is_away():
                return None
            if self._last_run is not None and now - self._last_run < float(s["cooldown_minutes"]) * 60:
                # Still going on: keep collecting recordings for the evidence pack.
                if self._waiting and e.get("clip") and e["clip"] not in self._waiting[-1]["clips"]:
                    self._waiting[-1]["clips"].append(e["clip"])
                    self._waiting[-1]["touched"] = now
                return None
            sure, reasons = self.score(cam, now)
            if sure < SURENESS[s["sureness"]]:
                return None
            self._last_run = now
            items = list(self._recent.get(cam, []))
        return self.run(cam, e, sure, reasons, items)

    def run(self, cam, e, sure, reasons, items, test=False):
        s = self.settings
        name = e.get("camera_name") or e.get("sensor_name") or ("Doors" if cam == "doors" else cam)
        done, failed = [], []
        links = getattr(self.hub, "home_links", None)
        actions = []
        light = self.light_device()
        if light is not None and (not s["light_dark_only"] or self.is_dark() or test):
            actions.append({"device": light["id"], "do": "on", "target": s["light_target"] or "",
                            "for_minutes": int(s["light_minutes"])})
            done.append(f"{light.get('name') or 'light'} on for {s['light_minutes']} min")
        alexa = self.alexa_device()
        if alexa is not None:
            actions.append({"device": alexa["id"], "do": "run", "target": "", "for_minutes": 0})
            done.append("Alexa warning")
        if actions and links is not None:
            rule = {"id": "auto-response", "name": "Automatic response", "actions": actions}
            links._jobs.put(lambda r=rule, ev=dict(e): links.run_rule(r, ev))
        if s["follow"]:
            c = getattr(self.hub, "cameras", {}).get(cam)
            f = getattr(c, "follower", None) if c is not None else None
            if f is not None and hasattr(f, "boost"):
                if f.boost(float(s["follow_seconds"])):
                    done.append("camera following")
                else:
                    failed.append("the camera can't follow (draw \"Our property\" in the Smart tab)")
        clips = []
        c = getattr(getattr(self.hub, "cameras", {}).get(cam), "clip", None)
        if c is not None and getattr(c, "clip_id", None):
            clips.append(c.clip_id)
        for x in items:
            c = x[3].get("clip")
            if c and c not in clips:
                clips.append(c)
        if s["evidence"]:
            when = self.local_now()
            with self._lock:
                self._waiting.append({"clips": clips, "until": self.clock() + EVIDENCE_WAIT, "touched": self.clock(),
                                      "title": f"{name} automatic response", "time": when.isoformat(timespec="seconds"),
                                      "camera": cam})
            done.append("evidence pack being saved")
        because = ", ".join(r for r in reasons if r)
        msg = (("Done: " + ", ".join(done) + ". ") if done else "Nothing to switch on yet. ") + \
            (f"Because of {because}." if because else "")
        if failed:
            msg += " Not done: " + "; ".join(failed) + "."
        ev = {"type": "auto_response", "smart": True, "camera": cam, "camera_name": name,
              "time": self.local_now().isoformat(timespec="seconds"),
              "title": f"{name}: automatic response{' (test)' if test else ''}", "message": msg,
              "picture": e.get("picture"), "clip": e.get("clip"), "sure": round(sure, 2),
              "reasons": reasons, "done": done, "test": bool(test)}
        self.history.insert(0, {k: ev[k] for k in ("time", "camera_name", "message", "sure", "test")})
        del self.history[10:]
        log.info("[%s] Automatic response (%.0f%% sure): %s", cam, sure * 100, msg)
        self.hub.events.publish(ev)
        self._remember(ev)
        return ev

    def test(self, cam=None):
        """The "Try it now" button: runs everything once, as if it were sure."""
        cams = list(getattr(self.hub, "cameras", {}).keys())
        cam = cam if cam in cams else (cams[0] if cams else "test")
        name = (self.hub.cameras[cam].cfg.get("name") if cam in getattr(self.hub, "cameras", {}) else None) or cam
        e = {"type": "test", "camera": cam, "camera_name": name}
        return self.run(cam, e, 1.0, ["a test"], [], test=True)

    def cancel(self):
        """Stop: light off and the camera back where it was."""
        out = []
        light = self.light_device()
        links = getattr(self.hub, "home_links", None)
        if light is not None and links is not None:
            rule = {"id": "auto-response-off", "name": "Automatic response (stopped)",
                    "actions": [{"device": light["id"], "do": "off", "target": self.settings["light_target"] or ""}]}
            links._jobs.put(lambda r=rule: links.run_rule(r, {"type": "test", "camera_name": "Stop"}))
            out.append("light off")
        for c in getattr(self.hub, "cameras", {}).values():
            f = getattr(c, "follower", None)
            if f is not None and getattr(f, "boost_until", 0):
                f.boost_until = 0.0
                out.append(f"{c.cfg.get('name') or c.id} stops following")
        return out

    # ---- evidence packs ----

    def check_evidence(self):
        """Builds evidence packs once their recordings have finished saving and things have been
        quiet for a couple of minutes (or after waiting long enough)."""
        now = self.clock()
        ready = []
        with self._lock:
            for w in list(self._waiting):
                done = all(c in self._saved for c in w["clips"]) and now - w["touched"] >= 120
                if done or now >= w["until"]:
                    self._waiting.remove(w)
                    ready.append(w)
        for w in ready:
            self._build(w)
        return ready

    def _build(self, w):
        ev = getattr(self.hub, "evidence", None)
        if ev is None:
            return None
        clips = [c for c in w["clips"] if ev._clip_exists(c)]
        if not clips:
            log.info("No finished recordings for the automatic response evidence pack")
            return None
        try:
            path, zname, sha = ev.build(clips, ev._sightings(clips), title=w["title"])
            os.makedirs(self.folder, exist_ok=True)
            dest = os.path.join(self.folder, zname)
            os.replace(path, dest)
        except Exception:
            log.exception("Couldn't save the automatic response evidence pack")
            return None
        self._tidy()
        log.info("Automatic response evidence pack saved: %s", dest)
        self.hub.events.publish({"type": "auto_evidence", "camera": w.get("camera"), "file": zname,
                                 "time": self.local_now().isoformat(timespec="seconds")})
        return dest

    def packs(self):
        try:
            names = [n for n in os.listdir(self.folder) if n.endswith(".zip")]
        except OSError:
            return []
        out = []
        for n in names:
            p = os.path.join(self.folder, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"file": n, "bytes": st.st_size, "time": st.st_mtime})
        return sorted(out, key=lambda x: -x["time"])

    def pack_path(self, name):
        name = os.path.basename(name or "")
        if not re.fullmatch(r"[A-Za-z0-9-]+\.zip", name):
            return None
        p = os.path.join(self.folder, name)
        return p if os.path.isfile(p) else None

    def _tidy(self):
        for x in self.packs()[KEEP_PACKS:]:
            try:
                os.remove(os.path.join(self.folder, x["file"]))
            except OSError:
                pass

    def _remember(self, ev):
        smart = getattr(self.hub, "smart", None)
        if smart is not None and hasattr(smart, "remember"):
            try:
                smart.remember(ev)
            except Exception:
                log.exception("Couldn't list the alert")

    # ---- for the settings screen ----

    def public(self):
        light, alexa = self.light_device(), self.alexa_device()
        devs = self._devices()
        return {"settings": dict(self.settings),
                "light_now": light.get("name") if light else None,
                "alexa_now": alexa.get("name") if alexa else None,
                "lights": [{"id": d["id"], "name": d.get("name") or d["id"], "kind": d.get("kind")}
                           for d in devs if d.get("kind") in LIGHT_KINDS + ("mqtt",)],
                "alexas": [{"id": d["id"], "name": d.get("name") or d["id"], "kind": d.get("kind")}
                           for d in devs if d.get("kind") in ("alexa", "webhook")],
                "away": self.is_away(), "dark": self.is_dark(),
                "history": list(self.history), "packs": self.packs()[:10]}
