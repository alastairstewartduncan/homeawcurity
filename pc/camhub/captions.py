"""A one-line caption for every recording, such as "Someone in a red coat walked up to the house
and left a parcel", so the Recordings list says what happened and the Find box can search them.

Everything is worked out on this PC from what it already knows about each recording, with no AI
service:
- who and what was noted while it was made ("seen": family names, Stranger, your cars, Parcel,
  Loitering by ..., Crossed ...), and the smart alerts that belong to it (a parcel is usually
  spotted just after the person who left it has gone, glance.py);
- the pictures and close-ups that search by description (search.py) already took from it, with
  the same local CLIP model: it is asked which colour and kind of clothes a person is wearing,
  and the colour and kind of a vehicle, and only answers it is fairly sure of are used;
- where the person is in each of those pictures: getting bigger means walking up to the house,
  smaller means walking away, moving across means walking past.

If an AI description was asked for (recordings_ai.py, "ai_summary"), the list shows that first;
the caption is still kept and searched.

A caption is written a couple of minutes after a recording is saved (so the parcel and car alerts
that follow a visit are counted), into the recording's .json file as "caption", with
"caption_words" (the words it can be found by). Recordings from the last couple of weeks without
one are captioned in the background.

Settings live in config.json under "captions": {"enabled": true, "backfill_days": 14}
"""
import datetime
import logging
import queue
import re
import threading
import time

import numpy as np

from . import glance, quiet

log = logging.getLogger("camhub.captions")

DEFAULTS = {"enabled": True, "backfill_days": 14}
VERSION = 1             # bump to write every caption again
DELAY = 150             # seconds after a recording is saved before it's captioned
RETRY = 60              # seconds to wait for search to look at the recording first
MAX_TRIES = 8
MAX_LEN = 170

# What CLIP is asked about a person or a vehicle close-up. Only an answer with at least this
# share of the votes (out of all the choices) is used.
COLOURS = ["black", "white", "grey", "red", "blue", "green", "yellow", "orange", "brown", "pink", "purple",
           "beige"]
CAR_COLOURS = COLOURS + ["silver"]
CLOTHES = {"coat": "a coat", "jacket": "a jacket", "hoodie": "a hoodie", "jumper": "a jumper",
           "t-shirt": "a t-shirt", "shirt": "a shirt", "dress": "a dress", "hi-vis": "a hi-vis vest",
           "uniform": "a uniform"}
CLOTHES_PROMPTS = {"coat": "a person wearing a long coat", "jacket": "a person wearing a jacket",
                   "hoodie": "a person wearing a hoodie", "jumper": "a person wearing a jumper",
                   "t-shirt": "a person wearing a t-shirt", "shirt": "a person wearing a shirt",
                   "dress": "a person wearing a dress",
                   "hi-vis": "a person wearing a yellow high-visibility vest",
                   "uniform": "a delivery driver in uniform"}
VEHICLE_TYPES = {"car": "a car", "van": "a van", "lorry": "a lorry", "motorbike": "a motorbike",
                 "bus": "a bus", "bicycle": "a bicycle"}
SURE = {"colour": 0.42, "clothes": 0.38, "vehicle": 0.45}
LOGIT_SCALE = 100.0     # CLIP's own scale for turning similarities into votes
NIGHT_SATURATION = 14   # close-ups with less colour than this are the camera's infrared night mode

# Movement between the first and last picture a person is in.
TOWARDS = 1.6
AWAY = 0.6
ACROSS = 0.25

SPECIAL = {"stranger", "person", "returning stranger", "vehicle", "unknown vehicle", "parked vehicle", "parcel"}

# ---- searching captions ----

STOP = {"a", "an", "the", "in", "on", "at", "of", "with", "and", "or", "wearing", "wear", "who", "was", "were",
        "is", "are", "by", "to", "up", "for", "some", "any", "show", "me", "find", "recording", "recordings",
        "clip", "clips", "video", "videos", "that", "this", "my", "our", "from", "dressed", "had", "has"}
SAME = {
    "person": {"person", "people", "someone", "somebody", "man", "men", "woman", "women", "guy", "lady", "kid", "kids",
               "child", "children", "boy", "girl", "visitor", "visitors", "human"},
    "courier": {"courier", "couriers", "delivery", "deliveries", "postman", "postwoman", "driver", "deliveryman"},
    "parcel": {"parcel", "parcels", "package", "packages", "box", "boxes"},
    "vehicle": {"vehicle", "vehicles"},
    "car": {"car", "cars", "taxi"},
    "van": {"van", "vans"},
    "lorry": {"lorry", "lorries", "truck", "trucks"},
    "motorbike": {"motorbike", "motorbikes", "motorcycle", "motorcycles", "moped", "scooter"},
    "bicycle": {"bicycle", "bicycles", "bike", "bikes", "cyclist"},
    "grey": {"grey", "gray"},
    "hi-vis": {"hi-vis", "hivis", "high-vis", "highvis", "high-visibility", "fluorescent"},
    "jumper": {"jumper", "jumpers", "sweater", "sweatshirt"},
    "coat": {"coat", "coats"},
    "jacket": {"jacket", "jackets"},
    "hoodie": {"hoodie", "hoodies", "hooded", "hood"},
    "stranger": {"stranger", "strangers", "unknown", "unrecognised", "unrecognized"},
    "night": {"night", "dark", "nighttime", "evening"},
    "took": {"took", "take", "taken", "taking", "stole", "stolen", "pinched", "nicked"},
    "left": {"left", "leave", "leaving", "dropped", "delivered"},
    "loitering": {"loitering", "loitered", "hung", "hanging", "lingering", "lingered"},
    "towards": {"approached", "approaching", "towards"},
    "away": {"away", "leaving"},
    "past": {"past", "passed", "passing", "walked"},
    "animal": {"animal", "animals"},
}
CANON = {w: k for k, words in SAME.items() for w in words}


def clean_settings(b):
    out = dict(DEFAULTS)
    b = b if isinstance(b, dict) else {}
    if "enabled" in b:
        out["enabled"] = bool(b["enabled"])
    try:
        out["backfill_days"] = max(0, min(365, int(b.get("backfill_days", DEFAULTS["backfill_days"]))))
    except (TypeError, ValueError):
        pass
    return out


def canon(word):
    w = str(word or "").lower().strip(".,!?;:'\"()")
    if w in CANON:
        return CANON[w]
    if len(w) > 3 and w.endswith("s") and w[:-1] in CANON:
        return CANON[w[:-1]]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def words_of(text):
    return [w for w in re.findall(r"[a-z0-9][a-z0-9'-]*", str(text or "").lower())]


def query_words(text):
    return [canon(w) for w in words_of(text) if w not in STOP]


def _join(items):
    items = [i for i in items if i]
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _number(n):
    return {2: "Two", 3: "Three", 4: "Four"}.get(n, str(n))


# ---- what a recording shows -------------------------------------------------------------------

def blank_facts():
    return {"people": 0, "names": [], "stranger": False, "returning": False, "courier": False, "wear": None,
            "move": None, "parcel_left": False, "parcel_taken": False, "taken_by": [], "loiter": [],
            "crossed": [], "vehicles": [], "animals": [], "night": False, "person": False}


def read_seen(seen, car_names=()):
    """The notes made while recording, as facts. car_names: names of your cars (lower case)."""
    f = blank_facts()
    cars = {str(c).lower() for c in car_names}
    for raw in seen or []:
        label = str(raw or "").strip()
        low = label.lower()
        if not label or low.endswith("?"):
            continue          # "Sarah?" is a guess still being asked about
        if low == "stranger":
            f["stranger"] = f["person"] = True
        elif low == "returning stranger":
            f["returning"] = f["stranger"] = f["person"] = True
        elif low == "person":
            f["person"] = True
        elif low in ("vehicle", "unknown vehicle"):
            if not f["vehicles"]:
                f["vehicles"].append({"name": None, "parked": False})
        elif low == "parked vehicle":
            if f["vehicles"]:
                f["vehicles"][0]["parked"] = True
            else:
                f["vehicles"].append({"name": None, "parked": True})
        elif low == "parcel":
            f["parcel_left"] = True
        elif low.startswith("parcel taken"):
            f["parcel_taken"] = True
            m = re.match(r"parcel taken by (.+)$", label, re.I)
            if m:
                f["taken_by"] = [n.strip() for n in re.split(r",| and ", m.group(1)) if n.strip()]
        elif low.startswith("loitering by "):
            f["loiter"].append(label[len("loitering by "):])
            f["person"] = True
        elif low.startswith("crossed "):
            f["crossed"].append(label[len("crossed "):])
        elif low in cars:
            named = [v for v in f["vehicles"] if v["name"] is None]
            if named:
                named[0]["name"] = label
            else:
                f["vehicles"].append({"name": label, "parked": False})
        elif low not in SPECIAL:
            if label not in f["names"]:
                f["names"].append(label)
            f["person"] = True
    return f


def add_events(f, events):
    """Adds the smart alerts that belong to the recording."""
    for e in events:
        t = e.get("type")
        if t == "parcel_arrived":
            f["parcel_left"] = True
        elif t == "parcel_taken":
            f["parcel_taken"] = True
        elif t in ("stranger", "returning_stranger"):
            f["stranger"] = f["person"] = True
            if t == "returning_stranger":
                f["returning"] = True
        elif t in ("vehicle", "vehicle_parked") and not f["vehicles"]:
            f["vehicles"].append({"name": None, "parked": t == "vehicle_parked"})
        elif t == "vehicle_parked":
            f["vehicles"][0]["parked"] = True
    return f


def movement(boxes):
    """boxes: [(at, (x1, y1, x2, y2))] of the biggest person in each picture, in time order."""
    if len(boxes) < 2:
        return None
    (_, a), (_, b) = boxes[0], boxes[-1]
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    ratio = area_b / area_a
    if ratio >= TOWARDS:
        return "towards"
    if ratio <= AWAY:
        return "away"
    if abs((a[0] + a[2]) / 2 - (b[0] + b[2]) / 2) >= ACROSS:
        return "past"
    return None


def compose(f):
    """The caption from the facts, one sentence (two short ones at most)."""
    parts = []
    names = list(f["names"])
    people = max(int(f["people"] or 0), len(names), 1 if (f["person"] or f["parcel_left"] or f["parcel_taken"]) else 0)
    if people:
        if names:
            subj = _join(names)
            if people > len(names):
                subj += " and someone else" if people - len(names) == 1 else f" and {people - len(names)} others"
            plural = len(names) > 1 or people > len(names)
        else:
            plural = people > 1
            if f["returning"]:
                subj = "A returning stranger" if not plural else f"{_number(people)} people, one a returning stranger"
            elif f["parcel_left"] and not plural:
                subj = "A courier"
            elif f["stranger"]:
                subj = "A stranger" if not plural else f"{_number(people)} strangers"
            else:
                subj = "Someone" if not plural else f"{_number(people)} people"
            if not plural and f["wear"]:
                subj += f" in {f['wear']}"
        verbs = []
        move = f["move"]
        if move == "towards":
            verbs.append("walked up to the house")
        elif move == "away" and not f["parcel_left"]:
            verbs.append("walked away")
        elif move == "past" and not (f["parcel_left"] or f["parcel_taken"] or f["loiter"]):
            verbs.append("walked past")
        if f["parcel_left"]:
            verbs.append("left a parcel")
        if f["parcel_taken"]:
            if f["taken_by"]:
                verbs.append("took the parcel in")
            else:
                verbs.append("took the parcel")
        for a in f["loiter"][:2]:
            verbs.append(f"hung around by {a}")
        for ln in f["crossed"][:2]:
            verbs.append(f"crossed {ln}")
        if not verbs:
            verbs.append("came by")
        if move == "away" and f["parcel_left"]:
            verbs.append("walked away")
        parts.append(f"{subj} {_join(verbs[:3])}")
    for v in f["vehicles"][:2]:
        if v.get("name"):
            what = v["name"]
            parts.append(f"{what} {'parked' if v.get('parked') else 'arrived'}")
        else:
            desc = v.get("desc") or "vehicle"
            art = "an" if desc[:1] in "aeiou" else "a"
            verb = "parked outside" if v.get("parked") else "pulled up"
            parts.append(f"{art} {desc} {verb}")
    for a in f["animals"][:2]:
        art = "an" if a[:1] in "aeiou" else "a"
        parts.append(f"{art} {a} was about")
    if not parts:
        return "Movement in the dark, but nobody was seen" if f["night"] else "Movement, but nobody was seen"
    text = "; ".join(parts)
    text = text[0].upper() + text[1:]
    if len(text) > MAX_LEN:
        text = text[:MAX_LEN - 1].rsplit(" ", 1)[0] + "…"
    return text


def search_words(caption, f):
    """The words a caption can be found by: its own words plus what they mean."""
    out = {canon(w) for w in words_of(caption) if w not in STOP}
    if f.get("people") or f.get("person") or f.get("names") or f.get("parcel_left") or f.get("parcel_taken"):
        out.add("person")
    if f.get("parcel_left"):
        out.update({"parcel", "courier", "left"})
    if f.get("parcel_taken"):
        out.update({"parcel", "took"})
    if f.get("vehicles"):
        out.add("vehicle")
        for v in f["vehicles"]:
            out.update(canon(w) for w in words_of(v.get("desc") or v.get("name") or ""))
    if f.get("night"):
        out.add("night")
    if f.get("stranger"):
        out.add("stranger")
    if f.get("loiter"):
        out.add("loitering")
    if f.get("animals"):
        out.add("animal")
    for n in f.get("names") or []:
        out.update(canon(w) for w in words_of(n))
    out.discard("")
    return sorted(out)


# ---- the captioner ----------------------------------------------------------------------------

class Captioner:
    def __init__(self, hub):
        self.hub = hub
        self.config = hub.config
        self.config.data["captions"] = clean_settings(self.config.data.get("captions") or {})
        self._due = {}              # clip id -> [when (monotonic), tries]
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._events = None
        self._prompts = None        # {"colour": matrix, "clothes": ..., } from the CLIP text model
        self.done = 0
        self.last_error = ""

    @property
    def settings(self):
        return self.config.data["captions"]

    # ---- background ----

    def start(self):
        self._events = self.hub.events.subscribe()
        threading.Thread(target=self._work, name="captions", daemon=True).start()

    def stop(self):
        self._stop.set()
        if self._events is not None:
            self.hub.events.unsubscribe(self._events)

    def schedule(self, clip_id, delay=DELAY, tries=0):
        if not clip_id:
            return
        with self._lock:
            if clip_id not in self._due or delay == 0:
                self._due[clip_id] = [time.monotonic() + delay, tries]

    @property
    def pending(self):
        return len(self._due)

    def _drain_events(self):
        while self._events is not None:
            try:
                e = self._events.get_nowait()
            except queue.Empty:
                return
            t = e.get("type")
            if t == "clip_saved" and e.get("clip"):
                self.schedule(e["clip"])

    def _work(self):
        quiet.background_thread()
        if self._stop.wait(120):
            return
        next_backfill = 0.0
        while not self._stop.is_set():
            try:
                self._drain_events()
                if not self.settings["enabled"]:
                    self._stop.wait(30)
                    continue
                if time.monotonic() >= next_backfill:
                    self.backfill()
                    next_backfill = time.monotonic() + 6 * 3600
                job = self._next_due()
                if job is None:
                    self._stop.wait(3)
                    continue
                clip_id, tries = job
                if self._wait_for_search(clip_id) and tries < MAX_TRIES:
                    self.schedule(clip_id, RETRY, tries + 1)
                    continue
                try:
                    self.caption_clip(clip_id)
                except Exception as e:
                    log.warning("Couldn't caption %s: %s", clip_id, e)
                    self.last_error = str(e)
                self._stop.wait(0.2)
            except Exception:
                log.exception("Captions failed")
                self._stop.wait(30)

    def _next_due(self):
        now = time.monotonic()
        with self._lock:
            ready = [(when, cid) for cid, (when, _) in self._due.items() if when <= now]
            if not ready:
                return None
            ready.sort()
            cid = ready[0][1]
            _, tries = self._due.pop(cid)
            return cid, tries

    def _wait_for_search(self, clip_id):
        """True while search by description is still to look at this recording (its close-ups
        tell what people are wearing)."""
        s = getattr(self.hub, "search", None)
        try:
            return bool(s is not None and s.settings["enabled"] and s.available and not s.is_indexed(clip_id))
        except Exception:
            return False

    def backfill(self, today=None):
        """Captions recordings from the last few days that don't have one yet, newest first."""
        days = self.settings["backfill_days"]
        today = today or datetime.date.today()
        added = 0
        for d in self.hub.storage.days():
            if days and d["date"] < (today - datetime.timedelta(days=days)).isoformat():
                continue
            for c in self.hub.storage.clips(d["date"]):
                if c.get("caption_v") != VERSION:
                    self.schedule(c["id"], 0 if added < 2000 else 60)
                    added += 1
        if added:
            log.info("Captions: %d recording(s) to describe", added)
        return added

    # ---- one recording ----

    def _car_names(self):
        names = set(glance._car_names(self.hub))
        smart = getattr(self.hub, "smart", None)
        try:
            names |= {str(w.get("name") or "").lower() for w in smart.settings["vehicles"]["watch"]} - {""}
        except (AttributeError, KeyError, TypeError):
            pass
        return names

    def _events_for(self, clip):
        smart = getattr(self.hub, "smart", None)
        try:
            acts = [a for a in list(smart.activity) if isinstance(a, dict)]
        except (AttributeError, TypeError):
            return []
        day = str(clip.get("start") or "")[:10]
        out = []
        for a in acts:
            if a.get("clip") == clip["id"]:
                out.append(a)
            elif a.get("type") in ("parcel_arrived", "parcel_taken", "vehicle", "vehicle_parked") \
                    and str(a.get("time") or "").startswith(day) and not a.get("clip") \
                    and glance._clip_for(a, [clip], {}) is clip:
                out.append(a)
        return out

    def _items(self, clip_id):
        """The pictures and close-ups search took from the recording: [(kind, at, box, emb, crop)]."""
        s = getattr(self.hub, "search", None)
        if s is None:
            return []
        try:
            if not s.is_indexed(clip_id):
                return []
            import json
            with s._db_lock:
                rows = s.db().execute("SELECT kind, at, box, emb, crop FROM items WHERE clip=? ORDER BY at, id",
                                      (clip_id,)).fetchall()
            out = []
            for kind, at, box, emb, crop in rows:
                out.append((kind, float(at or 0), json.loads(box) if box else None,
                            np.frombuffer(emb, np.float16).astype(np.float32), crop))
            return out
        except Exception as e:
            log.debug("No search pictures for %s: %s", clip_id, e)
            return []

    def _prompt_rows(self):
        """Text rows for the questions asked of each close-up, made once."""
        if self._prompts is None:
            model = self.hub.search.model
            rows = {
                "colour": [model.text(f"a person wearing {c} clothes") for c in COLOURS],
                "clothes": [model.text(CLOTHES_PROMPTS[k]) for k in CLOTHES],
                "car_colour": [model.text(f"a {c} vehicle") for c in CAR_COLOURS],
                "vehicle": [model.text(VEHICLE_TYPES[k]) for k in VEHICLE_TYPES],
            }
            self._prompts = {k: np.stack(v) for k, v in rows.items()}
        return self._prompts

    @staticmethod
    def _vote(embs, rows):
        """Average share of the votes for each choice across the close-ups."""
        logits = LOGIT_SCALE * (np.asarray(embs, np.float32) @ rows.T)
        logits -= logits.max(axis=1, keepdims=True)
        p = np.exp(logits)
        p /= p.sum(axis=1, keepdims=True)
        return p.mean(axis=0)

    def describe_person(self, embs, night=False):
        """ "a red coat", "red", "a hoodie" or None, from person close-ups."""
        if not len(embs):
            return None
        rows = self._prompt_rows()
        clothes = list(CLOTHES)
        cv = self._vote(embs, rows["clothes"])
        ci = int(np.argmax(cv))
        garment = clothes[ci] if cv[ci] >= SURE["clothes"] else None
        if garment in ("hi-vis", "uniform"):
            return CLOTHES[garment]
        colour = None
        if not night:
            v = self._vote(embs, rows["colour"])
            i = int(np.argmax(v))
            if v[i] >= SURE["colour"]:
                colour = COLOURS[i]
        if colour and garment:
            return f"a {colour} {garment}"
        if colour:
            return colour
        return CLOTHES[garment] if garment else None

    def describe_vehicle(self, embs, night=False):
        """ "white van", "car" ... from vehicle close-ups."""
        if not len(embs):
            return None
        rows = self._prompt_rows()
        tv = self._vote(embs, rows["vehicle"])
        ti = int(np.argmax(tv))
        kind = list(VEHICLE_TYPES)[ti] if tv[ti] >= SURE["vehicle"] else "vehicle"
        if night:
            return kind
        cv = self._vote(embs, rows["car_colour"])
        i = int(np.argmax(cv))
        return f"{CAR_COLOURS[i]} {kind}" if cv[i] >= SURE["colour"] else kind

    @staticmethod
    def _is_night(crops):
        import cv2
        sats = []
        for c in crops[:4]:
            if not c:
                continue
            img = cv2.imdecode(np.frombuffer(c, np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                sats.append(float(cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 1].mean()))
        return bool(sats) and float(np.median(sats)) < NIGHT_SATURATION

    def facts_for(self, clip_id):
        meta = self.hub.storage.clip_meta(clip_id) or {}
        cam = clip_id.rsplit("_", 2)[0]
        clip = {"id": clip_id, "camera": cam, "start": meta.get("start") or "", "duration": meta.get("duration")}
        f = read_seen(meta.get("seen") or [], self._car_names())
        add_events(f, self._events_for(clip))
        if meta.get("person"):
            f["person"] = True
        items = self._items(clip_id)
        if items:
            f["night"] = self._is_night([it[4] for it in items])
            people = [it for it in items if it[0] == "person"]
            vehicles = [it for it in items if it[0] == "vehicle"]
            by_at = {}
            for kind, at, box, _, _ in people:
                if box:
                    by_at.setdefault(at, []).append(box)
            if f["person"] or f["names"]:
                f["people"] = max((len(b) for b in by_at.values()), default=0)
                biggest = [(at, max(bs, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))) for at, bs in sorted(by_at.items())]
                f["move"] = movement(biggest)
                if people and f["people"] <= 1 and not f["names"]:
                    f["wear"] = self._safe(self.describe_person, [p[3] for p in people], f["night"])
            if f["vehicles"] and vehicles and not f["vehicles"][0].get("name"):
                # The biggest vehicle close-ups: the one that stopped is usually the nearest.
                vehicles.sort(key=lambda it: -((it[2][2] - it[2][0]) * (it[2][3] - it[2][1])) if it[2] else 0)
                f["vehicles"][0]["desc"] = self._safe(self.describe_vehicle, [v[3] for v in vehicles[:3]], f["night"])
            for kind, *_ in items:
                if kind not in ("person", "vehicle", "scene") and kind not in f["animals"]:
                    f["animals"].append(kind)
        return f, meta

    def _safe(self, fn, embs, night):
        try:
            return fn(embs, night)
        except Exception as e:
            log.debug("Couldn't describe a close-up: %s", e)
            return None

    def caption_clip(self, clip_id):
        """Writes the caption into the recording's details and returns it (None if it's gone)."""
        if not self.hub.storage.clip_base(clip_id):
            return None
        f, meta = self.facts_for(clip_id)
        if meta.get("trigger") == "continued" and not (f["person"] or f["vehicles"] or f["parcel_left"]):
            text = "Still moving after the last recording"
        else:
            text = compose(f)
        words = search_words(text, f)
        if meta.get("ai_summary"):
            words = sorted(set(words) | {canon(w) for w in words_of(meta["ai_summary"]) if w not in STOP})
        if not self.hub.storage.update_meta(clip_id, {"caption": text, "caption_words": words, "caption_v": VERSION}):
            return None
        self.done += 1
        self.hub.events.publish({"type": "clip_captioned", "clip": clip_id, "camera": clip_id.rsplit("_", 2)[0],
                                 "caption": text})
        return text

    def status(self):
        return {"settings": self.settings, "pending": self.pending, "done": self.done, "last_error": self.last_error}


# ---- finding recordings by their captions ------------------------------------------------------

def find(hub, q, days=30, camera=None, limit=40, today=None):
    """Recordings whose caption (or AI description) has the words, best first."""
    want = list(dict.fromkeys(query_words(q)))
    if not want:
        return []
    today = today or datetime.date.today()
    since = (today - datetime.timedelta(days=int(days))).isoformat() if days else ""
    out = []
    for d in hub.storage.days(camera):
        if since and d["date"] < since:
            continue
        for c in hub.storage.clips(d["date"], camera):
            words = set(c.get("caption_words") or [])
            if not words and (c.get("caption") or c.get("summary")):
                words = {canon(w) for w in words_of(f"{c.get('caption', '')} {c.get('summary', '')}")}
            if not words:
                continue
            hits = sum(1 for w in want if w in words)
            if not hits:
                continue
            share = hits / len(want)
            if share < 1 and (len(want) < 2 or share < 0.6):
                continue
            out.append({"id": c["id"], "camera": c["camera"], "start": c["start"], "duration": c.get("duration"),
                        "person": bool(c.get("person")), "score": round(share, 3),
                        "match": "Description matches" if share == 1 else "Partly matches",
                        "item": None, "kind": "caption", "at": 0,
                        "caption": c.get("summary") or c.get("caption") or ""})
    out.sort(key=lambda r: r["start"], reverse=True)
    out.sort(key=lambda r: -r["score"])
    return out[:limit]


def find_all(hub, q, days=30, camera=None, limit=40, today=None):
    """Captions and search by description together: recordings whose caption says it first, then
    those that look like it (CLIP), then those whose caption partly says it. Returns
    (results, notes) where notes says what could be used."""
    caps = getattr(hub, "captions", None)
    search = getattr(hub, "search", None)
    by_caption = []
    if caps is not None and caps.settings["enabled"]:
        by_caption = find(hub, q, days, camera, limit, today)
    looks = []
    clip_on = bool(search is not None and (getattr(search, "settings", None) or {}).get("enabled", True)
                   and search.available)
    if clip_on:
        looks = search.search(q, days=days, camera=camera, limit=limit, today=today)
    full = [r for r in by_caption if r["score"] == 1]
    part = [r for r in by_caption if r["score"] < 1]
    seen = set()
    out = []
    for r in full + looks + part:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        if "caption" not in r:
            meta = hub.storage.clip_meta(r["id"]) or {}
            r["caption"] = meta.get("ai_summary") or meta.get("caption") or ""
        out.append(r)
    return out[:limit], {"captions": caps is not None and caps.settings["enabled"], "pictures": clip_on}


def add_routes(app, hub):
    from fastapi import Request

    @app.get("/api/captions/status")
    def captions_status():
        return hub.captions.status()

    @app.put("/api/captions/settings")
    async def put_caption_settings(request: Request):
        body = await request.json()
        merged = dict(hub.captions.settings)
        merged.update(body or {})
        hub.config.data["captions"] = clean_settings(merged)
        hub.config.save()
        return hub.config.data["captions"]

    @app.post("/api/captions/catch-up")
    def captions_catch_up():
        return {"queued": hub.captions.backfill()}

    @app.post("/api/clips/{clip_id}/caption")
    def caption_now(clip_id: str):
        from fastapi import HTTPException
        text = hub.captions.caption_clip(clip_id)
        if text is None:
            raise HTTPException(404, "Clip not found")
        return {"caption": text}
