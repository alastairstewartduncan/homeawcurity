"""Bin day: a nudge the evening before if the bins haven't been put out.

You say which bins there are, a day each one is next collected and how often (every 1 to 4
weeks). The evening before (and again later on, and on the morning itself, if you like) a camera
looks at the spot you've drawn:
- "kerb": where the bins stand when they're out for collection. Bins there means they're out;
- "home": where the bins usually live. No bins there means they're out.
If they aren't out, or it can't tell, a "bins_not_out" alert goes to the phones, and an Echo can
say it too (a Voice Monkey announce link from Smart home). If they are, nothing is sent. Once
nudged, it looks again every few minutes so the reminder clears itself when they go out.
Without a camera spot it's a plain reminder.

Telling whether bins are there, on this PC with the model that finds recordings by description
(search.py):
- until it's been shown both, the close-up is compared with words ("a wheelie bin", "an empty
  driveway"), and it only answers when that's clear;
- "Bins are there" / "No bins there" on the card teaches it your own spot, by day and by night,
  and from then on the close-up is compared with those pictures.
It can't tell one bin from another, so the reminder names the right one.

A collection can be moved to another day or skipped (bank holidays, Christmas).

Settings (config.json "bins"): see DEFAULTS. What's happened (bins/state.json) and the taught
pictures (bins/examples.json) are kept next to config.json.
"""
import datetime
import json
import logging
import os
import re
import secrets
import threading
import types

import cv2
import numpy as np

from .carwatch import likeness, look
from .nightvision import is_night

log = logging.getLogger("camhub.bins")

COLOURS = ("black", "grey", "green", "blue", "brown", "red", "purple", "yellow", "burgundy", "white")
DEFAULTS = {"enabled": False, "bins": [], "moves": {}, "camera": "", "area": [], "where": "kerb",
            "evening": True, "evening_time": "19:00", "late": True, "late_time": "21:00",
            "morning": False, "morning_time": "06:45", "speaker": ""}
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
MAX_BINS = 8
CHECK_EVERY = 30
LOOK_AGAIN = 600        # seconds between looks once a nudge has gone out
GRACE = datetime.timedelta(hours=2)     # a reminder missed by more than this (PC off) is dropped
COLLECTED_BY = 12       # on the day itself, stop looking after this hour
KEEP_EXAMPLES = 20      # taught pictures of each kind
MARGIN = 0.015          # how much more alike one kind must be than the other (cosine)
LOOK_MARGIN = 0.1       # the same for the plain look, without the model
SURE = 0.8              # how clear the words must be before anything has been taught
WITH_BINS = ("a wheelie bin", "wheelie bins on the pavement", "rubbish bins")
WITHOUT = ("an empty pavement", "an empty driveway", "a garden path", "a parked car", "a road", "a wall")


def _date(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def clean_settings(b, current=None):
    out = json.loads(json.dumps(DEFAULTS))
    out.update(current or {})
    b = b if isinstance(b, dict) else {}
    for k in ("enabled", "evening", "late", "morning"):
        if k in b:
            out[k] = bool(b[k])
    for k in ("evening_time", "late_time", "morning_time"):
        t = str(b.get(k) or "").strip()
        if TIME_RE.match(t):
            h, m = t.split(":")
            out[k] = f"{int(h):02d}:{m}"
    if b.get("where") in ("kerb", "home"):
        out["where"] = b["where"]
    for k in ("camera", "speaker"):
        if k in b:
            out[k] = str(b[k] or "")[:80]
    if "area" in b:
        a = b["area"]
        try:
            x1, y1, x2, y2 = (max(0.0, min(1.0, float(v))) for v in a)
            x1, x2, y1, y2 = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
            out["area"] = [round(v, 4) for v in (x1, y1, x2, y2)] if x2 - x1 >= 0.01 and y2 - y1 >= 0.01 else []
        except (TypeError, ValueError):
            out["area"] = []
    if isinstance(b.get("bins"), list):
        bins = []
        for x in b["bins"][:MAX_BINS]:
            if not isinstance(x, dict) or _date(x.get("next")) is None:
                continue
            colour = x.get("colour") if x.get("colour") in COLOURS else "black"
            try:
                every = max(1, min(4, int(x.get("every") or 1)))
            except (TypeError, ValueError):
                every = 1
            bins.append({"id": re.sub(r"[^\w-]", "", str(x.get("id") or ""))[:24] or secrets.token_hex(4),
                         "name": " ".join(str(x.get("name") or "").split())[:40] or f"{colour.capitalize()} bin",
                         "colour": colour, "next": _date(x["next"]).isoformat(), "every": every})
        out["bins"] = bins
    if isinstance(b.get("moves"), dict):
        moves = {}
        for k, v in list(b["moves"].items())[:60]:
            a, z = _date(k), _date(v) if v else None
            if a is not None and (z is not None or not v) and a != z:
                moves[a.isoformat()] = z.isoformat() if z else ""       # "" = no collection
        out["moves"] = moves
    return out


def cam_name(cam):
    return getattr(cam, "name", None) or (getattr(cam, "cfg", None) or {}).get("name") or ""


# ---- the calendar ----

def collections(settings, start, days):
    """[{"date", "usual", "bins"}] from start for so many days, soonest first. "usual" is the
    day it would be without being moved. Two collections landing on one day are kept apart."""
    end = start + datetime.timedelta(days=days)
    margin = datetime.timedelta(days=14)      # one moved into the window from just outside it
    by_day = {}
    for b in settings["bins"]:
        first, step = _date(b["next"]), 7 * b["every"]
        lo = start - margin
        d = lo + datetime.timedelta(days=(first - lo).days % step)
        while d <= end + margin:
            by_day.setdefault(d, []).append(b)
            d += datetime.timedelta(days=step)
    out = []
    for usual, bins in by_day.items():
        to = settings["moves"].get(usual.isoformat())
        day = usual if to is None else _date(to)
        if day is None:
            continue
        if start <= day <= end:
            out.append({"date": day, "usual": usual, "bins": bins})
    return sorted(out, key=lambda c: (c["date"], c["usual"]))


def join(names):
    names = list(dict.fromkeys(names))
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def day_words(day, today):
    n = (day - today).days
    if n in (0, 1):
        return ("today", "tomorrow")[n]
    return day.strftime("%A") if 1 < n < 7 else f"{day.strftime('%A')} {day.day} {day.strftime('%B')}"


# ---- telling whether there are bins in a close-up ----

def judge(sims):
    """(present, how sure 0-1) from likenesses {"bins": best, "none": best, "margin": m}."""
    gap = sims["bins"] - sims["none"]
    if abs(gap) < sims["margin"]:
        return None, 0.0
    return gap > 0, min(1.0, abs(gap) / (4 * sims["margin"]))


class Bins:
    def __init__(self, hub, now=None):
        self.hub = hub
        self.config = hub.config
        self.now = now or datetime.datetime.now
        self.config.data["bins"] = clean_settings(self.config.data.get("bins"))
        self.folder = os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "bins")
        os.makedirs(self.folder, exist_ok=True)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._words = None
        self._last_features = self._last_frame = None
        self.state = self._read("state.json", {})
        for k in ("done", "sent"):
            if not isinstance(self.state.get(k), dict):
                self.state[k] = {}
        ex = self._read("examples.json", [])
        self.examples = [e for e in ex if isinstance(e, dict) and "present" in e] if isinstance(ex, list) else []
        self.last = None            # the last look at the spot
        self._looked = None
        self.voice_error = ""

    @property
    def settings(self):
        return self.config.data["bins"]

    def _read(self, name, default):
        try:
            with open(os.path.join(self.folder, name), encoding="utf-8") as f:
                v = json.load(f)
            return v if isinstance(v, type(default)) else default
        except (OSError, ValueError):
            return default

    def _write(self, name, data):
        path = os.path.join(self.folder, name)
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(path + ".tmp", path)
        except OSError:
            log.exception("Couldn't save %s", name)

    def _save_state(self):
        cut = (self.now().date() - datetime.timedelta(days=60)).isoformat()
        for k in ("done", "sent"):
            self.state[k] = {d: v for d, v in self.state[k].items() if d >= cut}
        self._write("state.json", self.state)

    def update(self, body):
        with self._lock:
            old = self.settings
            new = clean_settings(body, old)
            if (new["camera"], new["area"]) != (old["camera"], old["area"]):
                self.examples = []      # pictures of a different spot teach nothing
                self._write("examples.json", self.examples)
                self.last = None
            self.config.data["bins"] = new
            self.config.save()
        return new

    # ---- looking ----

    def _camera(self):
        s = self.settings
        return getattr(self.hub, "cameras", {}).get(s["camera"]) if s["camera"] and s["area"] else None

    def _frame(self, cam):
        """The picture now, or (None, why not)."""
        view = getattr(cam, "view", None)
        if view is not None and getattr(view, "active", False):
            return None, "The camera is turned away from its usual view."
        img = None
        try:
            img = cam.hires_frame(sharpest=True)
        except Exception:
            log.exception("Couldn't take a full quality picture for bin day")
        if img is None:
            data = cam.latest_jpeg()[0]
            img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        return (img, "") if img is not None else (None, "The camera has no picture.")

    def _model(self):
        m = getattr(getattr(self.hub, "search", None), "model", None)
        return m if m is not None and m.available else None

    def _features(self, crop):
        out = {"night": bool(is_night(crop)), "look": None, "emb": None}
        lk = look(crop, (0, 0, 1, 1))
        if lk is not None:
            out["look"] = [round(float(v), 3) for v in lk.ravel()]
        m = self._model()
        if m is not None:
            try:
                out["emb"] = [round(float(v), 5) for v in m.images([crop])[0]]
            except Exception:
                log.exception("Couldn't compare the bins picture")
        return out

    def _taught(self, f):
        """What the taught pictures say: (present, sure), or None when there aren't both kinds."""
        for field, margin in (("emb", MARGIN), ("look", LOOK_MARGIN)):
            if not f.get(field):
                continue
            mine = np.float32(f[field])
            for pool in ([e for e in self.examples if e.get("night") == f["night"]], self.examples):
                best = {}
                for e in pool:
                    if e.get(field) and len(e[field]) == len(mine):
                        v = np.float32(e[field])
                        sim = float(mine @ v) if field == "emb" else likeness(mine, v)
                        best[e["present"]] = max(best.get(e["present"], -1.0), sim)
                if len(best) == 2:
                    return judge({"bins": best[True], "none": best[False], "margin": margin})
        return None

    def _by_words(self, f):
        m = self._model()
        if m is None or not f.get("emb"):
            return None, 0.0
        try:
            if self._words is None:
                self._words = np.stack([m.text(w) for w in WITH_BINS + WITHOUT])
        except Exception:
            log.exception("Couldn't compare the bins picture with words")
            return None, 0.0
        sims = 100.0 * (self._words @ np.float32(f["emb"]))
        p = np.exp(sims - sims.max())
        p = float(p[:len(WITH_BINS)].sum() / p.sum())
        if p >= SURE:
            return True, p
        return (False, 1 - p) if p <= 1 - SURE else (None, 0.0)

    def look_now(self):
        """Looks at the spot. {"present", "out" (None = can't tell), "sure", "why", "time"},
        or None without a camera spot. The close-up is kept as bins/last.jpg."""
        cam = self._camera()
        if cam is None:
            return None
        s = self.settings
        res = {"present": None, "out": None, "sure": 0.0, "why": "", "how": "",
               "time": self.now().isoformat(timespec="seconds"), "picture": False}
        frame, why = self._frame(cam)
        f = None
        if frame is None:
            res["why"] = why
        else:
            h, w = frame.shape[:2]
            x1, y1, x2, y2 = s["area"]
            crop = frame[int(y1 * h):max(int(y1 * h) + 2, int(y2 * h)), int(x1 * w):max(int(x1 * w) + 2, int(x2 * w))]
            f = self._features(crop)
            got = self._taught(f)
            res["how"] = "taught" if got is not None else "words"
            res["present"], res["sure"] = got if got is not None else self._by_words(f)
            res["night"] = f["night"]
            if res["present"] is None:
                res["why"] = "It can't tell from the picture." if got is not None or self._model() is not None \
                    else "It needs showing first: once with the bins there and once without."
            else:
                res["out"] = res["present"] if s["where"] == "kerb" else not res["present"]
            res["picture"] = self._keep_picture(crop)
        with self._lock:
            self.last = res
            self._last_features = f
            self._last_frame = frame
            self._looked = self.now()
        self._note_out(res)
        return res

    def _keep_picture(self, crop):
        h, w = crop.shape[:2]
        if w > 640:
            crop = cv2.resize(crop, (640, max(1, round(h * 640 / w))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            return False
        path = os.path.join(self.folder, "last.jpg")
        try:
            with open(path + ".tmp", "wb") as fh:
                fh.write(buf.tobytes())
            os.replace(path + ".tmp", path)
            return True
        except OSError:
            log.exception("Couldn't keep the bins picture")
            return False

    def teach(self, present):
        """You say whether bins are in the spot, in the picture it last took."""
        with self._lock:
            f = self._last_features
            if self.last is None or f is None:
                raise ValueError("There's no picture to learn from yet. Press Look now first.")
            t = self.last["time"]
            self.examples = [e for e in self.examples if e.get("t") != t]    # changed your mind
            self.examples.append({"t": t, "present": bool(present), **f})
            for kind in (True, False):
                same = [e for e in self.examples if e["present"] is kind]
                for old in same[:-KEEP_EXAMPLES]:
                    self.examples.remove(old)
            self._write("examples.json", self.examples)
            self.last.update(present=bool(present), sure=1.0, why="", how="you",
                             out=bool(present) if self.settings["where"] == "kerb" else not present)
        self._note_out(self.last)
        return self.last

    # ---- reminders ----

    def start(self):
        threading.Thread(target=self._work, name="bins", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _work(self):
        while not self._stop.wait(CHECK_EVERY):
            try:
                self.check()
            except Exception:
                log.exception("Bin day check failed")

    def due(self, now=None):
        """Collections it's time to think about: tomorrow's, and this morning's."""
        now = now or self.now()
        return [c for c in collections(self.settings, now.date(), 1)
                if c["date"] > now.date() or now.hour < COLLECTED_BY]

    def _slots(self, day):
        s = self.settings
        before = day - datetime.timedelta(days=1)
        for key, d in (("evening", before), ("late", before), ("morning", day)):
            if s[key]:
                h, m = (int(x) for x in s[key + "_time"].split(":"))
                yield key, datetime.datetime.combine(d, datetime.time(h, m))

    def is_done(self, day):
        return day.isoformat() in self.state["done"]

    def mark(self, day, out, how="you"):
        with self._lock:
            key = day.isoformat()
            if out:
                self.state["done"][key] = {"how": how, "at": self.now().isoformat(timespec="seconds")}
            else:
                self.state["done"].pop(key, None)
            self._save_state()

    def _note_out(self, res):
        """Bins seen out: any collection that's been nudged about, or is due, is sorted."""
        if not res or res.get("out") is not True:
            return
        for c in self.due():
            if not self.is_done(c["date"]) and self._started(c["date"]):
                self.mark(c["date"], True, how=res.get("how") if res.get("how") == "you" else "camera")

    def _started(self, day):
        """Has the first reminder time for this collection come? Before that, bins at the kerb
        could be left over from the last one."""
        times = [t for _, t in self._slots(day)]
        return bool(times) and self.now() >= min(times)

    def check(self):
        """Sends the reminders that are due. Returns what was sent."""
        s = self.settings
        if not s["enabled"] or not s["bins"]:
            return []
        now = self.now()
        by_day = {}
        for c in self.due(now):
            by_day.setdefault(c["date"], []).extend(c["bins"])
        sent = []
        res, looked = None, False
        for day, bins in by_day.items():
            if self.is_done(day):
                continue
            had = self.state["sent"].get(day.isoformat(), [])
            slots = [k for k, t in self._slots(day) if t <= now < t + GRACE and k not in had]
            again = had and (self._looked is None or (now - self._looked).total_seconds() >= LOOK_AGAIN)
            if not slots and not again:
                continue
            if not looked:
                res, looked = self.look_now(), True
            if self.is_done(day) or not slots:
                continue
            with self._lock:
                self.state["sent"][day.isoformat()] = had + slots
                self._save_state()
            sent.append(self._nudge(day, bins, res, now))
        return sent

    def words(self, day, bins, res, now):
        names = [b["name"] for b in bins]
        what = join(names)
        many = len(set(names)) > 1
        title = f"Bin day {day_words(day, now.date())}: put the {what} out"
        msg = f"{what[0].upper() + what[1:]} {'are' if many else 'is'} collected {day_words(day, now.date())}."
        if res is not None:
            if res["out"] is False:
                msg += " The camera can't see any bins out yet." if self.settings["where"] == "kerb" \
                    else " The camera can still see the bins in their usual place."
            else:
                msg += " The camera can't tell whether they're out."
        return title, msg

    def _nudge(self, day, bins, res, now):
        title, msg = self.words(day, bins, res, now)
        cam = self._camera()
        s = self.settings
        w = types.SimpleNamespace(id=cam.id if cam is not None else None, name=cam_name(cam) or "Bin day", cam=cam)
        picture = None
        frame = self._last_frame if res is not None else None
        if frame is not None:
            from .smart import draw
            x1, y1, x2, y2 = s["area"]
            picture = draw(frame, area=[[x1, y1], [x2, y1], [x2, y2], [x1, y2]])
        self.hub.smart.publish(w, "bins_not_out", title, msg, picture,
                               {"alert": True, "open": "smart=bins", "date": day.isoformat(),
                                "seen": None if res is None else res["out"], "clip": None})
        if s["speaker"]:
            threading.Thread(target=self._speak, args=(f"{title}. {msg}",), name="bins-speak", daemon=True).start()
        return {"date": day.isoformat(), "title": title, "message": msg}

    def _speak(self, text):
        try:
            self.say(text)
            self.voice_error = ""
        except Exception as e:
            self.voice_error = str(e) or "The Echo didn't answer"
            log.warning("Couldn't say the bin reminder: %s", e)

    def say(self, text):
        al = getattr(self.hub, "alexa", None)
        if al is None or not self.settings["speaker"]:
            raise ValueError("Pick an Echo first.")
        return al.say(self.settings["speaker"], text)

    # ---- for the viewer, the home screen and Alexa ----

    def overview(self):
        now = self.now()
        al = getattr(self.hub, "alexa", None)
        try:
            speakers = al.speakers() if al is not None else []
        except Exception:
            speakers = []
        nxt = []
        s = self.settings
        for c in collections(s, now.date(), 42):
            done = self.state["done"].get(c["date"].isoformat())
            nxt.append({"date": c["date"].isoformat(), "usual": c["usual"].isoformat(),
                        "words": day_words(c["date"], now.date()), "done": done,
                        "bins": [{"name": b["name"], "colour": b["colour"]} for b in c["bins"]]})
        skipped = [d for d, to in s["moves"].items() if not to and d >= now.date().isoformat()]
        count = {k: sum(1 for e in self.examples if e["present"] is v) for k, v in (("bins", True), ("none", False))}
        return {"settings": s, "next": nxt, "skipped": sorted(skipped), "last": self.last, "taught": count,
                "colours": list(COLOURS), "speakers": speakers, "voice_error": self.voice_error,
                "cameras": [{"id": i, "name": cam_name(c) or i} for i, c in getattr(self.hub, "cameras", {}).items()]}

    def hint(self):
        """A line for the home screen the day before (and the morning of) a collection."""
        if not self.settings["enabled"]:
            return ""
        now = self.now()
        due = [c for c in self.due(now) if not self.is_done(c["date"])]
        if not due:
            return ""
        day = due[0]["date"]
        names = join([b["name"] for c in due if c["date"] == day for b in c["bins"]])
        return f"Bin day {day_words(day, now.date())}: {names}."

    def waiting(self):
        """The collection still needing its bins out, once it's been nudged about, or None."""
        if not self.settings["enabled"]:
            return None
        now = self.now()
        for c in self.due(now):
            if self.state["sent"].get(c["date"].isoformat()) and not self.is_done(c["date"]):
                return dict(c, names=join([b["name"] for b in c["bins"]]), words=day_words(c["date"], now.date()),
                            since=self._first_time(c["date"]))
        return None

    def _first_time(self, day):
        times = [t for _, t in self._slots(day)]
        return (min(times) if times else self.now()).isoformat(timespec="seconds")

    def answer(self):
        """ "What bin is it this week?" """
        now = self.now()
        s = self.settings
        if not s["bins"]:
            return "I don't know your bin days yet. Add them in the Smart tab, under Bin day."
        nxt = [c for c in collections(s, now.date(), 42) if c["date"] > now.date() or now.hour < COLLECTED_BY]
        if not nxt:
            return "There are no bin collections in the next six weeks."
        day = nxt[0]["date"]
        names = [b["name"] for c in nxt if c["date"] == day for b in c["bins"]]
        what = join(names)
        text = f"The next bin day is {day_words(day, now.date())}: {what}."
        if any(c["usual"] != day for c in nxt if c["date"] == day):
            text += " That's been moved from the usual day."
        if self.is_done(day):
            text += " The bins are already out."
        return text


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse

    b = hub.bins

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    @app.get("/api/bins")
    def get_bins():
        return b.overview()

    @app.put("/api/bins")
    async def put_bins(request: Request):
        b.update(await body_of(request))
        return b.overview()

    @app.post("/api/bins/look")
    async def look_at_bins():
        if await asyncio.to_thread(b.look_now) is None:
            raise HTTPException(400, "Pick a camera and draw where the bins stand first.")
        return b.overview()

    @app.post("/api/bins/teach")
    async def teach_bins(request: Request):
        """{"present": true|false}: whether bins are in the picture it last took."""
        body = await body_of(request)
        if not isinstance(body.get("present"), bool):
            raise HTTPException(400, "Say whether the bins are there")
        try:
            b.teach(body["present"])
        except ValueError as e:
            raise HTTPException(400, str(e))
        return b.overview()

    @app.post("/api/bins/done")
    async def bins_done(request: Request):
        """{"date": "2026-12-29", "out": true}"""
        body = await body_of(request)
        day = _date(body.get("date"))
        if day is None:
            raise HTTPException(400, "Which day?")
        b.mark(day, bool(body.get("out", True)))
        return b.overview()

    @app.post("/api/bins/say")
    async def say_bins():
        try:
            await asyncio.to_thread(b.say, b.answer())
        except Exception as e:
            raise HTTPException(400, str(e) or "The Echo didn't answer")
        return {"ok": True}

    @app.get("/api/bins/last.jpg")
    def last_picture():
        p = os.path.join(b.folder, "last.jpg")
        if not os.path.isfile(p):
            raise HTTPException(404)
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
