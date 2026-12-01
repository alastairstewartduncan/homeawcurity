"""Event stories: related alerts put together into one, such as "A courier left a parcel and
drove off", instead of "unknown vehicle", "person seen" and "parcel delivered" one after another.

How it works:
- Every alert-type event (a recording starting, a person, a stranger or family member, a
  vehicle, a parcel, the doorbell, a door opening, loitering, a line crossed ...) is put in the
  current story. A story stays open while things keep happening, and ends once it has been
  quiet for a while (2 minutes unless you change it) or after 20 minutes in all.
- The first alert goes out at once, as before: nothing is held back. Each later alert in the
  same story carries the story so far (story_title, story_text) and the story's id, so the phone
  replaces the one notification instead of adding another, and does so quietly. A few things
  still make it buzz again: a parcel taken, loitering, a line crossed, a watched number plate,
  a returning stranger and the doorbell being pressed.
- When the story ends, a "story" event goes out with the whole story, which replaces the
  notification once more (quietly), and the story is saved for the assistant and the evening
  summary (assistant/stories.jsonl next to config.json, kept for 90 days).

Everything is worked out on this PC with simple rules; nothing is sent anywhere.

Settings in config.json under assistant.stories: {"enabled": true, "gap_seconds": 120}.
"""
import datetime
import json
import logging
import os
import threading
import time
import uuid

log = logging.getLogger("camhub.stories")

DEFAULTS = {"enabled": True, "gap_seconds": 120}
MAX_SECONDS = 20 * 60
KEEP_DAYS = 90

STORY_TYPES = {
    "clip_started", "person", "stranger", "returning_stranger", "known_person", "vehicle",
    "vehicle_parked", "plate_watch", "parcel_arrived", "parcel_taken", "loitering", "line_crossed",
    "doorbell", "doorbell_motion", "door_opened", "post_arrived", "path_person", "path_motion",
}
# These buzz the phone again even when the story has already alerted.
LOUD = {"parcel_taken", "loitering", "line_crossed", "plate_watch", "returning_stranger", "doorbell"}
# The picture that best tells the story, best first.
PICTURE_ORDER = ("parcel_taken", "parcel_arrived", "returning_stranger", "stranger", "loitering",
                 "line_crossed", "doorbell", "plate_watch", "known_person", "vehicle_parked", "vehicle",
                 "path_person", "doorbell_motion", "person", "door_opened", "post_arrived", "clip_started")
PART_KEYS = ("type", "time", "camera", "camera_name", "title", "message", "clip", "picture", "alert",
             "person", "person_name", "known", "vehicle", "plate", "watch_name", "rule", "what", "taken_by",
             "sensor_name", "role", "known_people", "stranger", "unconfirmed", "returning", "minutes", "family",
             "order_text", "order")


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update(current or {})
    body = body if isinstance(body, dict) else {}
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "gap_seconds" in body:
        try:
            out["gap_seconds"] = max(30, min(900, int(body["gap_seconds"])))
        except (TypeError, ValueError):
            pass
    return out


# ---- telling the story -------------------------------------------------------------------

def _is_person(p):
    t = p.get("type")
    if t in ("person", "stranger", "returning_stranger", "known_person", "doorbell", "path_person",
             "parcel_taken"):
        return True
    if t in ("clip_started", "doorbell_motion", "loitering", "line_crossed"):
        return bool(p.get("person")) or p.get("what") == "person"
    return False


def meaningful(parts):
    """Parts that say more than "something moved"."""
    return [p for p in parts if p.get("type") not in ("clip_started", "path_motion", "doorbell_motion")
            or _is_person(p)]


def _join(words):
    words = [w for w in words if w]
    if not words:
        return ""
    if len(words) == 1:
        return words[0]
    return ", ".join(words[:-1]) + " and " + words[-1]


def _lower_first(text):
    text = str(text or "").strip()
    if len(text) > 1 and text[0].isupper() and not text[1].isupper():
        return text[0].lower() + text[1:]
    return text


def facts(parts):
    """What a story's parts add up to, for the assistant and the evening summary too."""
    f = {"names": [], "stranger": False, "returning": False, "person": False, "vehicles": [],
         "unknown_vehicle": False, "plates": [], "watch": [], "parcel": False, "parcel_taken": False,
         "taken_by": None, "doorbell": False, "doors": [], "post": False, "parked": False,
         "loiter": [], "lines": [], "cameras": [], "clips": [], "order": None}

    def add(lst, v):
        if v and v not in lst:
            lst.append(v)

    for p in parts:
        t = p.get("type")
        add(f["cameras"], p.get("camera_name") or p.get("camera"))
        add(f["clips"], p.get("clip"))
        for n in p.get("known_people") or []:
            add(f["names"], n)
        if _is_person(p):
            f["person"] = True
        if t == "known_person":
            add(f["names"], p.get("person_name") or str(p.get("title") or "").split(": ", 1)[-1])
        elif t == "stranger" and not p.get("unconfirmed"):
            f["stranger"] = True
        elif t == "returning_stranger":
            f["stranger"] = f["returning"] = True
        elif t == "vehicle":
            if p.get("known") and p.get("vehicle"):
                add(f["vehicles"], p["vehicle"])
            else:
                f["unknown_vehicle"] = True
        elif t == "vehicle_parked":
            f["unknown_vehicle"] = f["parked"] = True
            add(f["plates"], p.get("plate"))
        elif t == "plate_watch":
            add(f["watch"], p.get("watch_name"))
            add(f["plates"], p.get("plate"))
        elif t == "parcel_arrived":
            f["parcel"] = True
            if isinstance(p.get("order"), dict) and p["order"].get("confidence") == "probably":
                f["order"] = p["order"]
        elif t == "parcel_taken":
            f["parcel_taken"] = True
            f["taken_by"] = p.get("taken_by") or f["taken_by"]
            add(f["names"], p.get("taken_by"))
        elif t == "doorbell":
            f["doorbell"] = True
        elif t == "door_opened":
            add(f["doors"], p.get("sensor_name") or "a door")
        elif t == "post_arrived":
            f["post"] = True
        elif t == "loitering":
            add(f["loiter"], p.get("rule"))
        elif t == "line_crossed":
            add(f["lines"], p.get("rule"))
    return f


def narrate(parts, final=False):
    """(title, sentence) for a story. Title is the sentence without its full stop."""
    f = facts(parts)
    in_vehicle = bool(f["vehicles"] or f["unknown_vehicle"] or f["watch"])
    names = f["names"]
    courier = f["parcel"] and not names and (f["person"] or in_vehicle)
    if names:
        subject = _join(names + (["someone you don't know"] if f["stranger"] else []))
    elif f["watch"]:
        subject = _join(f["watch"])
    elif courier:
        # "A DPD courier" when the delivery email says who brought it.
        c = (f["order"] or {}).get("courier")
        subject = f"A {c} courier" if c and c != "Amazon" else "An Amazon driver" if c else "A courier"
    elif f["returning"]:
        subject = "A returning visitor"
    elif f["stranger"]:
        subject = "Someone you don't know"
    elif f["person"]:
        subject = "Someone"
    elif f["vehicles"]:
        subject = _join(f["vehicles"])
    elif f["unknown_vehicle"]:
        subject = "A vehicle"
    elif f["post"]:
        subject = "The post"
    elif f["doors"]:
        subject = _join(f["doors"])
    else:
        subject = "Movement"
    people = f["person"] or bool(names) or courier
    clauses = []
    if people and in_vehicle and not f["watch"] and not courier:
        if f["vehicles"] and not f["unknown_vehicle"]:
            clauses.append(f"arrived in {_join(['the ' + v if not v[:1].isupper() else v for v in f['vehicles']])}")
        else:
            clauses.append("pulled up in a vehicle")
    if f["doorbell"]:
        clauses.append("rang the doorbell")
    if f["parcel"]:
        if f["order"]:
            from .mailorders import label
            clauses.append(f"left a parcel ({label(f['order'], short=True)})")
        else:
            clauses.append("left a parcel")
    if f["parcel_taken"]:
        clauses.append("took the parcel in" if f["taken_by"] else "took the parcel")
    for r in f["loiter"]:
        clauses.append(f"hung around by {_lower_first(r)}")
    for r in f["lines"]:
        clauses.append(f"crossed {_lower_first(r)}")
    if f["post"] and subject != "The post":
        clauses.append("delivered the post")
    if (people or in_vehicle) and f["doors"]:
        clauses.append(f"opened the {_join([_lower_first(d) for d in f['doors']])}")
    if f["parked"]:
        plate = f" ({f['plates'][0]})" if f["plates"] else ""
        clauses.append(f"parked{plate}" if people else f"stayed parked{plate}")
    elif f["plates"] and f["watch"]:
        clauses.append(f"arrived ({f['plates'][0]})")
    if final and clauses:
        if in_vehicle and people and f["unknown_vehicle"] and not names and not f["parked"] and not f["doors"]:
            clauses.append("drove off")
        elif people and not f["doors"] and not names and not f["parcel_taken"]:
            clauses.append("left")
    if not clauses:
        if subject == "The post":
            clauses.append("arrived")
        elif subject == "Movement":
            clauses.append("was seen")
        elif f["doors"] and not people:
            clauses.append("opened")
        elif people:
            clauses.append("came by")
        elif f["vehicles"] and not f["unknown_vehicle"]:
            clauses.append("arrived")
        else:
            clauses.append("stopped")
    sentence = f"{subject} {_join(clauses)}"
    sentence = sentence[0].upper() + sentence[1:]
    return sentence, sentence + "."


def _hm(iso):
    return str(iso or "")[11:16]


def best_picture(parts):
    for t in PICTURE_ORDER:
        for p in parts:
            if p.get("type") == t and p.get("picture"):
                return p["picture"]
    return None


def best_clip(parts):
    for p in parts:
        if p.get("clip") and _is_person(p):
            return p["clip"]
    return next((p["clip"] for p in parts if p.get("clip")), None)


class Story:
    def __init__(self, now, when):
        self.id = uuid.uuid4().hex[:12]
        self.started = now
        self.last = now
        self.start_time = when
        self.end_time = when
        self.parts = []
        self.alerted = False

    def record(self, final=False):
        parts = meaningful(self.parts) or self.parts
        title, text = narrate(parts, final)
        f = facts(parts)
        start, end = _hm(self.start_time), _hm(self.end_time)
        when = start if start == end else f"{start} to {end}"
        where = _join(f["cameras"])
        return {"id": self.id, "start": self.start_time, "end": self.end_time, "title": title, "text": text,
                "detail": f"{when}{' · ' + where if where else ''}", "picture": best_picture(parts),
                "clip": best_clip(parts), "alerted": self.alerted, "facts": f,
                "parts": [{k: p.get(k) for k in ("type", "time", "camera_name", "title", "clip", "picture")}
                          for p in self.parts[:40]]}


class StoryTeller:
    def __init__(self, hub, clock=time.time, start_thread=True):
        self.hub = hub
        self.clock = clock
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self.open = None
        self.folder = os.path.join(os.path.dirname(hub.config.path), "assistant")
        self.path = os.path.join(self.folder, "stories.jsonl")
        self._ensure_section()
        self._start_thread = start_thread

    # ---- settings ----

    def _ensure_section(self):
        a = self.hub.config.data.get("assistant")
        if not isinstance(a, dict):
            a = self.hub.config.data["assistant"] = {}
        a["stories"] = clean_settings({}, a.get("stories") if isinstance(a.get("stories"), dict) else None)

    @property
    def settings(self):
        return self.hub.config.data["assistant"]["stories"]

    def start(self):
        if self._start_thread:
            threading.Thread(target=self._loop, name="stories", daemon=True).start()
        threading.Thread(target=self.prune, name="stories-tidy", daemon=True).start()

    def stop(self):
        self._stop.set()
        self.tick(force=True)

    def _loop(self):
        while not self._stop.wait(5):
            try:
                self.tick()
            except Exception:
                log.exception("Story check failed")

    # ---- putting events into stories (called for every event, before it goes out) ----

    def tag(self, event):
        if not isinstance(event, dict) or event.get("type") not in STORY_TYPES or event.get("story"):
            return event
        if event.get("test") or not self.settings["enabled"]:
            return event
        now = self.clock()
        when = str(event.get("time") or datetime.datetime.now().isoformat(timespec="seconds"))[:19]
        with self._lock:
            s = self.open
            if s is not None and (now - s.last > self.settings["gap_seconds"] or now - s.started > MAX_SECONDS):
                self._close(s)
                s = None
            if s is None:
                s = self.open = Story(now, when)
            s.last = now
            s.end_time = max(s.end_time, when)
            part = {k: event.get(k) for k in PART_KEYS if event.get(k) is not None}
            part["time"] = when
            s.parts.append(part)
            event["story"] = s.id
            mean = meaningful(s.parts)
            if len(mean) >= 2 or (len(s.parts) >= 2 and mean):
                title, text = narrate(mean)
                event["story_title"] = title
                event["story_text"] = text
            if event.get("alert", True) is not False:
                if s.alerted and event.get("type") not in LOUD:
                    event["story_quiet"] = True
                s.alerted = True
        return event

    def tick(self, force=False):
        now = self.clock()
        with self._lock:
            s = self.open
            if s is None:
                return None
            if not force and now - s.last <= self.settings["gap_seconds"] and now - s.started <= MAX_SECONDS:
                return None
            return self._close(s)

    def _close(self, s):
        """Ends a story: saves it, and sends the whole story to replace the phone's notification."""
        if self.open is s:
            self.open = None
        mean = meaningful(s.parts)
        if not mean:
            return None     # just movement: nothing to tell
        rec = s.record(final=True)
        self._save(rec)
        if len(mean) >= 2 or len(s.parts) >= 2:
            first = s.parts[0]
            event = {"type": "story", "smart": True, "story": s.id, "story_final": True, "story_quiet": True,
                     "camera": first.get("camera"), "camera_name": first.get("camera_name"),
                     "time": rec["end"], "title": rec["title"], "message": f"{rec['text']} {rec['detail']}.",
                     "story_title": rec["title"], "story_text": f"{rec['text']} {rec['detail']}.",
                     "picture": rec["picture"], "clip": rec["clip"], "alert": bool(s.alerted)}
            threading.Thread(target=self.hub.events.publish, args=(event,), daemon=True).start()
        log.info("Story: %s (%s)", rec["text"], rec["detail"])
        return rec

    # ---- the saved stories ----

    def _save(self, rec):
        try:
            os.makedirs(self.folder, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            log.exception("Couldn't save a story")

    def stories(self, start=None, end=None, limit=500):
        """Saved stories, newest first, optionally between two "YYYY-MM-DDTHH:MM:SS" times."""
        out = []
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if start and r.get("end", "") < start:
                        continue
                    if end and r.get("start", "") >= end:
                        continue
                    out.append(r)
        except OSError:
            pass
        with self._lock:
            s = self.open
            if s is not None and meaningful(s.parts):
                r = s.record()
                r["open"] = True
                if (not start or r["end"] >= start) and (not end or r["start"] < end):
                    out.append(r)
        out.sort(key=lambda r: r.get("start", ""), reverse=True)
        return out[:limit]

    def prune(self, today=None):
        cutoff = ((today or datetime.date.today()) - datetime.timedelta(days=KEEP_DAYS)).isoformat()
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return
        keep = []
        for ln in lines:
            try:
                if json.loads(ln).get("end", "") >= cutoff:
                    keep.append(ln)
            except ValueError:
                pass
        if len(keep) != len(lines):
            with self._lock:
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.writelines(keep)
                os.replace(tmp, self.path)
