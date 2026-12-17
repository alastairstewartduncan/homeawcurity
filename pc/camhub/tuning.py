"""Tuned on your own footage, and how often it gets people right.

Every answer you give about a person it saw is kept here as a labelled example:

- "Right person" / "Wrong person" on the review screen, and Yes / No on "Is this Sarah?",
  with how alike the face (or build and clothes) was to the person it was compared with.
- "Not a person" on the review screen: the camera, where in the picture, and how sure the
  person detector was. A shape in a hedge or a boat cover is then ignored in that spot.

From these it works out matching levels that suit your camera, your light and your family,
instead of the levels set on test videos:

- Faces and bodies: the matching level is moved (at most FACE_RANGE / BODY_RANGE either way)
  to where it would have got most of your answers right, counting a stranger taken for family
  as twice as bad as family taken for a stranger. Needs MIN_ANSWERS answers with at least
  MIN_EACH right and MIN_EACH wrong before it changes anything.
- Person detection: after MIN_NOT_PERSON "not a person" answers on a camera, the detector on
  that camera needs to be a little surer (at most PERSON_RANGE more), never so sure that people
  you said were real would have been missed. Each "not a person" also marks that spot: a
  doubtful "person" there doesn't count (a sure one still does).

Accuracy: right and wrong answers for the week, with your thumbs up and down on alerts, give
the weekly accuracy score on the Stats tab and in the Monday report.

Kept in smart/tuning.json next to config.json for ANSWER_DAYS days. Nothing leaves the PC.
"""
import datetime
import json
import logging
import math
import os
import threading
import time

log = logging.getLogger("camhub.tuning")

ANSWER_DAYS = 120
MAX_ANSWERS = 2000
MIN_ANSWERS = 6
MIN_EACH = 2
FACE_RANGE = (-0.06, 0.08)      # how far the face matching level may move
BODY_RANGE = (-0.05, 0.08)
FALSE_MATCH_COST = 2.0          # a stranger taken for family is worse than the other way round
MIN_NOT_PERSON = 3
PERSON_RANGE = 0.15
SPOT_DAYS = 60
MAX_SPOTS = 30                  # per camera
SPOT_SAME = 0.5                 # boxes this alike (overlap) are the same spot
SPOT_SURE = 0.25                # a person this much surer than the detector's level still counts in a spot
KINDS = ("face", "body", "person")


def _iou(a, b):
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    iw, ih = max(0.0, min(ax2, bx2) - max(ax1, bx1)), max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = iw * ih
    union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return inter / union if union > 0 else 0.0


def _box(v):
    try:
        b = tuple(float(x) for x in v)
    except (TypeError, ValueError):
        return None
    if len(b) != 4 or not all(0.0 <= x <= 1.0 for x in b) or b[2] <= b[0] or b[3] <= b[1]:
        return None
    return b


def best_level(rows, base, lo, hi):
    """The matching level near `base` (between base+lo and base+hi) that gets most of rows
    [(likeness, same person?)] right. None when there aren't enough answers of each kind."""
    rows = [(float(s), bool(ok)) for s, ok in rows if s is not None]
    yes = sum(1 for _, ok in rows if ok)
    no = len(rows) - yes
    if len(rows) < MIN_ANSWERS or yes < MIN_EACH or no < MIN_EACH:
        return None
    best, best_cost = base, None
    steps = int(round((hi - lo) / 0.005))
    for i in range(steps + 1):
        t = round(base + lo + i * 0.005, 4)
        cost = sum(FALSE_MATCH_COST for s, ok in rows if s >= t and not ok) + \
            sum(1.0 for s, ok in rows if s < t and ok)
        # Ties go to the level nearest the usual one.
        if best_cost is None or cost < best_cost - 1e-9 or (abs(cost - best_cost) < 1e-9 and abs(t - base) < abs(best - base)):
            best, best_cost = t, cost
    return round(best, 3)


class Tuning:
    def __init__(self, folder, clock=time.time):
        self.folder = folder
        self.clock = clock
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, "tuning.json")
        self._lock = threading.RLock()
        self._cache = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
            if not isinstance(self.data, dict):
                raise ValueError
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("answers", [])
        self.data.setdefault("spots", {})

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, self.path)

    # ---- answers ----

    def record(self, kind, ok, score=None, camera=None, source="review", conf=None, box=None):
        """One answer. kind: "face" (score: face likeness), "body" (build and clothes
        likeness) or "person" (ok False: it wasn't a person; conf, box: what the detector said)."""
        if kind not in KINDS:
            raise ValueError("kind must be face, body or person")
        a = {"at": self.clock(), "kind": kind, "ok": bool(ok), "source": source}
        if score is not None:
            a["score"] = round(float(score), 4)
        if camera:
            a["camera"] = str(camera)
        if conf is not None:
            a["conf"] = round(float(conf), 3)
        box = _box(box) if box is not None else None
        with self._lock:
            self.data["answers"].append(a)
            cutoff = self.clock() - ANSWER_DAYS * 86400
            self.data["answers"] = [x for x in self.data["answers"] if x["at"] >= cutoff][-MAX_ANSWERS:]
            if kind == "person" and camera and box is not None:
                self._spot(str(camera), box, keep=not ok)
            self._cache.clear()
            self._save()
        return a

    def _spot(self, camera, box, keep):
        spots = self.data["spots"].setdefault(camera, [])
        cutoff = self.clock() - SPOT_DAYS * 86400
        spots[:] = [s for s in spots if s["at"] >= cutoff and _iou(s["box"], box) < SPOT_SAME]
        if keep:
            spots.append({"box": [round(v, 4) for v in box], "at": self.clock()})
            del spots[:-MAX_SPOTS]

    def forget(self):
        """Starts again from the levels set on test videos."""
        with self._lock:
            self.data = {"answers": [], "spots": {}}
            self._cache.clear()
            self._save()

    # ---- the tuned levels ----

    def _rows(self, kind):
        return [(a.get("score"), a["ok"]) for a in self.data["answers"]
                if a["kind"] == kind and a.get("score") is not None]

    def _level(self, kind, base, rng):
        key = (kind, round(base, 4))
        with self._lock:
            if key not in self._cache:
                self._cache[key] = best_level(self._rows(kind), base, *rng)
            return self._cache[key]

    def face_offset(self, base):
        """How far to move the face matching level `base` (0 until there are enough answers)."""
        t = self._level("face", base, FACE_RANGE)
        return 0.0 if t is None else round(t - base, 3)

    def body_offset(self, base):
        t = self._level("body", base, BODY_RANGE)
        return 0.0 if t is None else round(t - base, 3)

    def person_level(self, camera, base):
        """How sure the person detector must be on this camera (base: its usual level)."""
        key = ("person", camera, round(base, 4))
        hit = self._cache.get(key)
        if hit is None:
            hit = self._cache[key] = self._person_level(camera, base)
        return hit

    def _person_level(self, camera, base):
        with self._lock:
            rows = [a for a in self.data["answers"] if a["kind"] == "person" and a.get("camera") == camera
                    and a.get("conf") is not None]
        wrong = [a["conf"] for a in rows if not a["ok"]]
        if len(wrong) < MIN_NOT_PERSON:
            return base
        right = [a["conf"] for a in rows if a["ok"]]
        # Just above most of the shapes that weren't people (the surest one may be a fluke) ...
        wrong.sort()
        want = wrong[max(0, math.ceil(len(wrong) * 0.75) - 1)] + 0.02
        # ... but never so high that people you said were real would have been missed.
        if right:
            want = min(want, min(right) - 0.01)
        return round(max(base, min(base + PERSON_RANGE, want)), 3)

    def in_false_spot(self, camera, box, conf, level):
        """True for a doubtful "person" where you've said there was nobody."""
        spots = self.data["spots"].get(camera)
        if not spots or conf >= level + SPOT_SURE:
            return False
        return any(_iou(s["box"], box) >= SPOT_SAME for s in spots)

    def status(self, face_base, body_base, cameras=()):
        with self._lock:
            n = {k: sum(1 for a in self.data["answers"] if a["kind"] == k) for k in KINDS}
            spots = {c: len(v) for c, v in self.data["spots"].items()}
        return {"answers": n,
                "face": {"offset": self.face_offset(face_base), "needs": max(0, MIN_ANSWERS - n["face"])},
                "body": {"offset": self.body_offset(body_base), "needs": max(0, MIN_ANSWERS - n["body"])},
                "cameras": {c: {"spots": spots.get(c, 0)} for c in cameras}}

    # ---- accuracy ----

    def accuracy(self, start, end, votes=()):
        """Right and wrong between two times (seconds): {"people": {"right", "wrong"},
        "detection": {...}, "alerts": {...}, "score": percent or None}. votes: thumbs
        [{"at", "vote"}] from feedback.py."""
        with self._lock:
            rows = [a for a in self.data["answers"] if start <= a["at"] < end]
        out = {"people": {"right": 0, "wrong": 0}, "detection": {"right": 0, "wrong": 0},
               "alerts": {"right": 0, "wrong": 0}}
        for a in rows:
            part = out["detection"] if a["kind"] == "person" else out["people"]
            part["right" if a["ok"] else "wrong"] += 1
            if a["kind"] != "person":
                # Someone recognised (right or wrong) was also a real person.
                out["detection"]["right"] += 1
        for v in votes or ():
            if start <= float(v.get("at") or 0) < end:
                out["alerts"]["right" if v.get("vote") == "up" else "wrong"] += 1
        for part in out.values():
            total = part["right"] + part["wrong"]
            part["percent"] = round(100 * part["right"] / total) if total else None
        right = sum(p["right"] for p in out.values())
        total = right + sum(p["wrong"] for p in out.values())
        out["checked"] = total
        out["score"] = round(100 * right / total) if total else None
        return out

    def weekly(self, votes=(), today=None):
        """This week (the last 7 days) and the 7 days before, for the Stats tab."""
        today = today or datetime.date.today()
        end = datetime.datetime.combine(today + datetime.timedelta(days=1), datetime.time()).timestamp()
        week = 7 * 86400
        this = self.accuracy(end - week, end, votes)
        before = self.accuracy(end - 2 * week, end - week, votes)
        days = []
        for i in range(6, -1, -1):
            d = today - datetime.timedelta(days=i)
            a = datetime.datetime.combine(d, datetime.time()).timestamp()
            r = self.accuracy(a, a + 86400, votes)
            days.append({"day": d.isoformat(), "score": r["score"], "checked": r["checked"]})
        return {"this": this, "before": before, "days": days}
