"""Thumbs up or down on alerts, so there are fewer false alarms.

Each alert on the phone (and in the Smart tab) has "Useful" and "Not useful". The vote is kept
against what the alert was: which camera, what kind of alert (and which line or area for line
and loitering alerts), and the time of day (night, morning, afternoon or evening).

- After a few "Not useful" votes for the same thing, and no "Useful" ones, those alerts are held
  back: still recorded and listed, just no phone alert. A "Useful" vote, or Undo in Settings,
  brings them back.
- "Not useful" on an unusual-time or lingering alert means "this is normal": that hour is learned
  as normal for that camera (routine.py). On a vehicle-passing alert, that vehicle is ignored.

Some alerts are never held back, whatever the votes: unusual-time, lingering, automatic
response, tamper and doorbell alerts.

Settings (config.json "guard" > "feedback"): {"enabled": true, "mute_after": 3}
Votes: guard/feedback.json next to config.json.
"""
import datetime
import json
import logging
import os
import re
import threading
import time

log = logging.getLogger("camhub.feedback")

DEFAULTS = {"enabled": True, "mute_after": 3}
KEEP_VOTES = 400
VOTE_DAYS = 60
NEVER_MUTE = ("unusual", "lingering", "repeat_vehicle", "auto_response", "tamper", "doorbell",
              "door_opened", "health", "who_is_this", "frost", "fridge", "bins_not_out")
BANDS = (("night", 0, 6), ("morning", 6, 12), ("afternoon", 12, 18), ("evening", 18, 24))
KIND_NAMES = {"motion": "Movement", "person": "Person seen", "stranger": "Unknown visitor",
              "vehicle": "Unknown vehicle", "vehicle_parked": "Vehicle parked", "loitering": "Loitering",
              "line_crossed": "Line crossed", "parcel_arrived": "Parcel delivered",
              "parcel_taken": "Parcel taken", "plate_watch": "Number plate", "path_person": "Someone on the path",
              "post_arrived": "Post", "door_left_open": "Door left open"}


def band_of(hour):
    for name, a, b in BANDS:
        if a <= hour < b:
            return name
    return "night"


def _hour_of(e):
    try:
        return datetime.datetime.fromisoformat(str(e.get("time"))[:19]).hour
    except (TypeError, ValueError):
        return datetime.datetime.now().hour


def kind_of(e):
    """The kind of alert, in the words votes are kept under."""
    t = str(e.get("type") or "")
    if t in ("clip_started", "person"):
        return "person" if (t == "person" or e.get("person")) else "motion"
    if t in ("stranger", "returning_stranger"):
        return "stranger"
    return t


def key_of(e):
    """(key, words) for an alert, or (None, None) if it can't be voted on."""
    cam = re.sub(r"[^\w-]", "", str(e.get("camera") or ""))[:40]
    kind = re.sub(r"[^\w-]", "", kind_of(e))[:30]
    if not cam or not kind:
        return None, None
    band = band_of(_hour_of(e))
    rule = str(e.get("rule") or "")[:40]
    key = f"{cam}|{kind}|{band}" + (f"|{rule}" if rule else "")
    words = KIND_NAMES.get(kind, kind.replace("_", " ").capitalize())
    if rule:
        words += f" ({rule})"
    words += f" at {e.get('camera_name') or cam}, {band}"
    return key, words


class Feedback:
    def __init__(self, hub, clock=time.time):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        g = self.config.data.setdefault("guard", {})
        cur = dict(DEFAULTS)
        cur.update({k: v for k, v in (g.get("feedback") or {}).items() if k in DEFAULTS})
        g["feedback"] = cur
        self.folder = os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "guard")
        self._path = os.path.join(self.folder, "feedback.json")
        self._lock = threading.RLock()
        self.data = self._load()

    @property
    def settings(self):
        return self.config.data["guard"]["feedback"]

    def update(self, body):
        with self._lock:
            s = dict(self.settings)
            if "enabled" in body:
                s["enabled"] = bool(body["enabled"])
            if "mute_after" in body:
                try:
                    s["mute_after"] = max(2, min(10, int(body["mute_after"])))
                except (TypeError, ValueError):
                    raise ValueError("mute_after must be a number")
            self.config.data["guard"]["feedback"] = s
            self.config.save()
        return s

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                d.setdefault("votes", [])
                d.setdefault("muted", {})
                return d
        except (OSError, ValueError):
            pass
        return {"votes": [], "muted": {}}

    def _save(self):
        os.makedirs(self.folder, exist_ok=True)
        tmp = self._path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, self._path)

    # ---- votes ----

    def tally(self, key):
        cutoff = self.clock() - VOTE_DAYS * 86400
        up = down = 0
        for v in self.data["votes"]:
            if v["key"] == key and v["at"] >= cutoff:
                if v["vote"] == "up":
                    up += 1
                else:
                    down += 1
        return up, down

    def vote(self, e, vote):
        """Records a vote on an alert. Returns {"said": words for the person, "muted": bool}."""
        if vote not in ("up", "down"):
            raise ValueError("Vote up or down")
        key, words = key_of(e)
        if key is None:
            raise ValueError("That alert can't be rated")
        t = str(e.get("type") or "")
        said = None
        # "Not useful" on what's-normal alerts teaches what's normal.
        routine = getattr(self.hub, "routine", None)
        if vote == "down" and routine is not None:
            if t in ("unusual", "lingering"):
                routine.mark_normal(e.get("camera"), e.get("kind") or "person", int(e.get("hour", _hour_of(e))))
                said = f"Got it. People around {int(e.get('hour', _hour_of(e))):02d}:00 at " \
                       f"{e.get('camera_name') or e.get('camera')} are normal now."
            elif t == "repeat_vehicle" and e.get("vehicle_ref"):
                if routine.ignore_vehicle(str(e["vehicle_ref"])):
                    said = "Got it. That vehicle won't be flagged again."
        with self._lock:
            self.data["votes"].append({"key": key, "vote": vote, "at": self.clock(), "type": t,
                                       "title": str(e.get("title") or "")[:120], "words": words})
            cutoff = self.clock() - VOTE_DAYS * 86400
            self.data["votes"] = [v for v in self.data["votes"] if v["at"] >= cutoff][-KEEP_VOTES:]
            up, down = self.tally(key)
            muted = key in self.data["muted"]
            n = int(self.settings["mute_after"])
            if vote == "up" and muted:
                self.data["muted"].pop(key, None)
                muted = False
                said = said or f"Thanks. {words} alerts are back on."
            elif (vote == "down" and not muted and t not in NEVER_MUTE and self.settings["enabled"]
                  and down >= n and up == 0):
                self.data["muted"][key] = {"since": self.clock(), "words": words, "downs": down}
                muted = True
                said = said or f"Thanks. {words} won't alert any more. Undo in Settings > Alerts."
            self._save()
        if said is None:
            if vote == "up":
                said = "Thanks. Glad it helped."
            elif t in NEVER_MUTE:
                said = "Thanks, noted."
            else:
                left = max(0, int(self.settings["mute_after"]) - down)
                said = (f"Thanks. {left} more like this and these alerts will be held back."
                        if left else "Thanks, noted.")
        log.info("Alert vote %s for %s", vote, key)
        return {"said": said, "muted": muted, "key": key}

    def unmute(self, key):
        with self._lock:
            found = self.data["muted"].pop(key, None) is not None
            if found:
                # Start counting again from nothing.
                self.data["votes"] = [v for v in self.data["votes"] if v["key"] != key]
                self._save()
        return found

    # ---- holding back alerts ----

    def tag_event(self, e):
        """Holds back alerts that votes have muted. Called for every event, before home/away."""
        if not self.data["muted"] or not self.settings["enabled"] or "alert" in e:
            return e
        if str(e.get("type") or "") in NEVER_MUTE:
            return e
        key, _ = key_of(e)
        if key is not None and key in self.data["muted"]:
            e["alert"] = False
            e["held"] = "not useful"
        return e

    def public(self):
        with self._lock:
            muted = [{"key": k, "words": m.get("words") or k, "since": m.get("since")}
                     for k, m in sorted(self.data["muted"].items(), key=lambda kv: -kv[1].get("since", 0))]
            recent = list(reversed(self.data["votes"][-15:]))
            ups = sum(1 for v in self.data["votes"] if v["vote"] == "up")
            downs = len(self.data["votes"]) - ups
        return {"settings": dict(self.settings), "muted": muted, "recent": recent,
                "ups": ups, "downs": downs}
