"""Smart alerts: strangers and family, your cars, parcels, lines and loitering.

Everything runs on this PC, on the pictures the recorder already looks at.

- Faces: when someone comes into view, the PC takes a full quality picture, finds faces and
  compares them with the family faces you've named. Family: no alert (a quiet "known_person"
  event). Anyone else: a "stranger" alert instead of the usual "person seen".
- Cars: a vehicle that stops in view is compared with the cars you've marked as yours.
  Not yours: a "vehicle_parked" alert once it has stayed parked for the minutes you choose
  (5 unless you say otherwise; 0 alerts as soon as it stops, as "vehicle"). Its number plate,
  once read, also counts: your own car's plate means it's yours.
- Number plates to watch for: plates you've named (a relative, a builder, a car that worries
  you). When one stops in view and its plate is read, a "plate_watch" alert (or a quiet event).
- Parcels (package watch): you draw the doorstep. After someone visits, if something new is
  left there, "parcel_arrived". If it then goes after another visit, "parcel_taken", with a
  picture of whoever was at the doorstep and their recording. Quiet if they were recognised as
  family; otherwise an alert (or only while nobody is home, if you choose). A waiting parcel is
  remembered over a restart of the PC.
- Lines: you draw a line, such as across the drive. Someone (or a car) crossing it alerts.
- Loitering: you draw an area, such as around the car. Someone staying there longer than the
  time you choose alerts.
- Bodies (bodies.py): family are also known by their build, height, clothes and walk, so from
  behind or in the dark. Learnt by itself whenever a face is recognised. A body match only
  ever stands in for "person seen, face not visible": a clear face it doesn't know still alerts.
- Visitor memory (visitors.py): someone you haven't named who keeps coming back (3 visits in 7
  days, unless you choose otherwise) is a "returning stranger", with their visits side by side.
- Same person across cameras: someone seen on one camera and then, a few minutes later, on
  another (the drive, then the Ring doorbell) is matched more loosely, since the timing fits,
  and counted as one visit. Stranger alerts say how often they've been this week and where
  else they were just seen (seen_before, seen_text), from visitor memory or the Who's been log.
- Your property: draw it per camera, and bodies and visitors are only learnt from people
  standing on it. People in privacy areas or ignore zones are never used.
- Sightings log (sightings.py): every person and number plate (plates.py) seen on your
  property, with the best picture and the clip, to search later. Needs the property drawn.
- Learning as you go (learning.py): a face close to someone you've named, but not certain,
  becomes a question on your phone ("Is this Sarah?") instead of a stranger alert, and your
  answer teaches it. Faces it's very sure of are learnt by itself. Several looks at the same
  person are also put together, which is surer than any single look.
- Sharper faces (faces.enhance): small, dark or grainy faces are enlarged, brightened and
  sharpened before matching, and the sharpest of the last few full quality pictures is used.
- Following and zooming (follow.py): a pan, tilt and zoom camera can follow someone across
  your property, and zoom in on a face too small to recognise. While it does, the rules here
  see where people stand in the camera's usual view (o["home"]), and lines, loitering areas,
  parcels and cars wait until it's back.

Events published (all carry smart: true, camera, camera_name, time, title, message, picture):
  stranger, returning_stranger (stranger: true, visitor, visits), known_person (recognised_by
  "face" or "body"), vehicle (known true/false), vehicle_parked (minutes, plate), plate_watch
  (plate, watch_name), parcel_arrived, parcel_taken (taken_by, taker_pic), loitering,
  line_crossed, who_is_this (question, person_name, question_pic: answer at
  /api/smart/questions/<question>), suspicious (behaviour: door_handle, peering, crouching_car,
  tools_night; tool; see behaviour.py), car_security (car_event: lingering, moved, left; car; see
  carwatch.py). Animals: wildlife.py ("animal" events).

Settings live in config.json under "smart"; named people and cars, and pictures, in the
"smart" folder next to config.json.
"""
import collections
import copy
import datetime
import json
import logging
import os
import queue
import re
import threading
import time

import cv2
import numpy as np

from . import behaviour as behavemod
from . import carwatch as carmod
from . import bodies as bodymod
from . import faces as facemod
from . import follow as followmod
from . import learning as learnmod
from . import nightvision
from . import plates as platemod
from .vehicleinfo import VehicleInfo, compact as vehicle_compact
from . import companies as companymod
from . import privacy
from . import secondlook as secondmod
from . import spotlight as spotmod
from . import tuning as tunemod
from . import sightings as logmod
from . import visitors as visitmod

log = logging.getLogger("camhub.smart")

DEFAULT_SMART = {
    "faces": {
        "enabled": False,
        "strictness": "normal",       # relaxed, normal, strict
        "no_face": "alert",           # when no face can be seen: "alert" (person seen) or "quiet"
        "wait_seconds": 12,           # how long to look for a face before deciding
        "only_unknown": True,         # lines and loitering stay quiet for family too
        "tuned": True,                # use matching levels tuned on your answers (tuning.py)
    },
    "vehicles": {
        "enabled": False,
        "strictness": "normal",
        "alert_known": False,         # also alert (quietly) when your own car arrives
        "parked_minutes": 5,          # unknown vehicle alerts wait until it has parked this long (0: at once)
        "watch": [],                  # number plates to watch for: {"id", "plate", "name", "alert"}
    },
    "parcels": {
        "taken": "always",            # "always": alert when a parcel is taken; "away": only when nobody is home
        "family_quiet": True,         # no alert when family were recognised taking it in
    },
    "bodies": {
        "enabled": False,             # also know family by build, height, clothes and walk
        "strictness": "normal",
    },
    "visitors": {
        "enabled": False,             # remember unknown visitors and flag returning strangers
        "visits": 3,                  # this many visits ...
        "days": 7,                    # ... within this many days makes a returning stranger
        "forget_days": 30,            # visitors not seen for this long are forgotten
        "strictness": "normal",
    },
    "log": dict(logmod.DEFAULT_LOG),  # log people and number plates seen on your property
    "learn": dict(learnmod.DEFAULT_LEARN),          # ask "Is this ...?" and learn from the answers
    "tracking": dict(followmod.DEFAULT_TRACKING),   # follow people and zoom in on faces
    "behaviour": dict(behavemod.DEFAULT_BEHAVIOUR),  # trying doors, peering in, crouching by cars, tools
    "car_security": dict(carmod.DEFAULT_CAR_SECURITY),  # people hanging around your car, your car moving
    "spotlight": dict(spotmod.DEFAULT_SPOTLIGHT),     # light on unknown people at night (spotlight.py)
    "second_opinion": dict(secondmod.DEFAULT_SECOND),  # AI looks at people it isn't sure about
    "cameras": {},                    # camera id -> {"parcel", "lines", "areas", "property"}
}
DEFAULT_CAMERA_SMART = {"parcel": {"enabled": False, "area": []}, "lines": [], "areas": [], "property": [],
                        "spots": []}
SECTIONS = ("faces", "vehicles", "parcels", "bodies", "visitors", "log", "learn", "tracking", "behaviour",
            "spotlight", "second_opinion", "car_security")

VISIT_GAP = 30          # seconds without a person before a visit is over
PEOPLE_NOW_SECONDS = 45  # someone seen this recently counts as "there now"
LOOK_EVERY = 1.5        # seconds between face checks during a visit (at least)
SURE_MARGIN = 0.08      # a face this far above the matching level is known even from a poor look
FACE_DUTY = 0.35        # face checks (full quality picture + finding faces) take at most this share
                        # of the time, so a slow PC isn't kept flat out while someone is about
TRACK_MEMORY = 15       # keep looking for people this long after the last one was seen
WHAT = ("person", "vehicle", "both")
PLATE_TRIES = 5         # looks at a stopped vehicle's number plate, until one is clear
PLATE_RETRY = 2.0       # seconds between them
PLATE_CLEAR = 0.8       # a reading this sure needs no more looks
PLATE_WATCH_SURE = 0.55 # a watched plate alerts once read at least this surely ...
PLATE_WATCH_SAME = 0.85 # ... and at least this alike (one misread character in seven)
PLATE_LOOKUP_SURE = 0.7 # a plate read at least this surely is looked up for its tax and MOT
PARK_CHECK = 5.0        # seconds between looks at a parked vehicle waiting for its alert
MAX_WATCH = 50
TAKER_KEEP = 180        # seconds the picture of someone at a waiting parcel is kept


# ---- settings --------------------------------------------------------------------------

def _num(v, lo, hi, default, kind=float):
    try:
        v = kind(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _point(p):
    try:
        x, y = float(p[0]), float(p[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return [round(max(0.0, min(1.0, x)), 4), round(max(0.0, min(1.0, y)), 4)]


def _points(pts):
    out = [q for q in (_point(p) for p in (pts or [])) if q is not None]
    return out if len(out) >= 3 else []


def _name(v, default):
    v = re.sub(r"\s+", " ", str(v or "")).strip()[:40]
    return v or default


def _rule_id(v, prefix, i):
    v = str(v or "")
    return v if re.fullmatch(r"[\w-]{1,40}", v) else f"{prefix}{i + 1}"


def clean_camera(body):
    """Checks one camera's parcel area, lines and loitering areas from the viewer."""
    body = body if isinstance(body, dict) else {}
    parcel = body.get("parcel") if isinstance(body.get("parcel"), dict) else {}
    out = {"parcel": {"enabled": bool(parcel.get("enabled")), "area": _points(parcel.get("area"))},
           "lines": [], "areas": [], "property": _points(body.get("property"))}
    if not out["parcel"]["area"]:
        out["parcel"]["enabled"] = False
    for i, ln in enumerate(body.get("lines") or []):
        if not isinstance(ln, dict):
            continue
        a, b = _point(ln.get("a")), _point(ln.get("b"))
        if a is None or b is None or abs(a[0] - b[0]) + abs(a[1] - b[1]) < 0.02:
            continue
        out["lines"].append({
            "id": _rule_id(ln.get("id"), "line", i), "name": _name(ln.get("name"), f"Line {i + 1}"),
            "a": a, "b": b,
            "direction": ln.get("direction") if ln.get("direction") in ("both", "arrow") else "both",
            "what": ln.get("what") if ln.get("what") in WHAT else "person",
            "enabled": ln.get("enabled", True) is not False,
        })
    for i, ar in enumerate(body.get("areas") or []):
        if not isinstance(ar, dict):
            continue
        pts = _points(ar.get("points"))
        if not pts:
            continue
        out["areas"].append({
            "id": _rule_id(ar.get("id"), "area", i), "name": _name(ar.get("name"), f"Area {i + 1}"),
            "points": pts, "seconds": int(_num(ar.get("seconds"), 5, 3600, 30, int)),
            "what": ar.get("what") if ar.get("what") in WHAT else "person",
            "enabled": ar.get("enabled", True) is not False,
        })
    # Doors, windows and car spots, for spotting suspicious behaviour (behaviour.py).
    out["spots"] = []
    for i, sp in enumerate(body.get("spots") or []):
        if not isinstance(sp, dict) or sp.get("kind") not in behavemod.KINDS:
            continue
        pts = _points(sp.get("points"))
        if not pts:
            continue
        words = {"door": "Door", "window": "Window", "car": "Car"}[sp["kind"]]
        out["spots"].append({"id": _rule_id(sp.get("id"), "spot", i), "kind": sp["kind"], "points": pts,
                             "name": _name(sp.get("name"), f"{words} {i + 1}")})
    if len({r["id"] for r in out["spots"]}) != len(out["spots"]):
        for i, r in enumerate(out["spots"]):
            r["id"] = f"spot{i + 1}"
    ids = [r["id"] for r in out["lines"] + out["areas"]]
    if len(ids) != len(set(ids)):
        for i, r in enumerate(out["lines"]):
            r["id"] = f"line{i + 1}"
        for i, r in enumerate(out["areas"]):
            r["id"] = f"area{i + 1}"
    return out


def clean_watch(rows):
    """Checks the number plates to watch for from the viewer."""
    out, seen = [], set()
    for i, r in enumerate(rows if isinstance(rows, list) else []):
        if not isinstance(r, dict):
            continue
        plate = platemod.clean(r.get("plate"))[:10]
        if len(plate) < 2 or plate in seen:
            continue
        seen.add(plate)
        out.append({"id": _rule_id(r.get("id"), "plate", i), "plate": plate,
                    "name": _name(r.get("name"), platemod.pretty(plate)),
                    "alert": r.get("alert", True) is not False})
        if len(out) >= MAX_WATCH:
            break
    ids = [r["id"] for r in out]
    if len(ids) != len(set(ids)):
        for i, r in enumerate(out):
            r["id"] = f"plate{i + 1}"
    return out


def clean_settings(body, current):
    """Checks the face, car and parcel settings from the viewer, keeping what isn't given."""
    out = copy.deepcopy(current)
    body = body if isinstance(body, dict) else {}
    f = body.get("faces")
    if isinstance(f, dict):
        if "enabled" in f:
            out["faces"]["enabled"] = bool(f["enabled"])
        if f.get("strictness") in facemod.FACE_MATCH:
            out["faces"]["strictness"] = f["strictness"]
        if f.get("no_face") in ("alert", "quiet"):
            out["faces"]["no_face"] = f["no_face"]
        if "wait_seconds" in f:
            out["faces"]["wait_seconds"] = int(_num(f["wait_seconds"], 3, 60, 12, int))
        if "only_unknown" in f:
            out["faces"]["only_unknown"] = bool(f["only_unknown"])
        if "tuned" in f:
            out["faces"]["tuned"] = bool(f["tuned"])
    v = body.get("vehicles")
    if isinstance(v, dict):
        if "enabled" in v:
            out["vehicles"]["enabled"] = bool(v["enabled"])
        if v.get("strictness") in facemod.CAR_MATCH:
            out["vehicles"]["strictness"] = v["strictness"]
        if "alert_known" in v:
            out["vehicles"]["alert_known"] = bool(v["alert_known"])
        if "parked_minutes" in v:
            out["vehicles"]["parked_minutes"] = int(_num(v["parked_minutes"], 0, 240, 5, int))
        if "watch" in v:
            out["vehicles"]["watch"] = clean_watch(v["watch"])
    p = body.get("parcels")
    if isinstance(p, dict):
        if p.get("taken") in ("away", "always"):
            out["parcels"]["taken"] = p["taken"]
        if "family_quiet" in p:
            out["parcels"]["family_quiet"] = bool(p["family_quiet"])
    b = body.get("bodies")
    if isinstance(b, dict):
        if "enabled" in b:
            out["bodies"]["enabled"] = bool(b["enabled"])
        if b.get("strictness") in bodymod.BODY_MATCH:
            out["bodies"]["strictness"] = b["strictness"]
    vi = body.get("visitors")
    if isinstance(vi, dict):
        if "enabled" in vi:
            out["visitors"]["enabled"] = bool(vi["enabled"])
        if vi.get("strictness") in bodymod.VISITOR_BODY:
            out["visitors"]["strictness"] = vi["strictness"]
        for k, lo, hi, d in (("visits", 2, 20, 3), ("days", 1, 60, 7), ("forget_days", 1, 365, 30)):
            if k in vi:
                out["visitors"][k] = int(_num(vi[k], lo, hi, d, int))
        out["visitors"]["forget_days"] = max(out["visitors"]["forget_days"], out["visitors"]["days"])
    if isinstance(body.get("log"), dict):
        out["log"] = logmod.clean_settings(body["log"], out.get("log"))
    if isinstance(body.get("learn"), dict):
        out["learn"] = learnmod.clean_learn(body["learn"], out.get("learn"))
    if isinstance(body.get("tracking"), dict):
        out["tracking"] = followmod.clean_tracking(body["tracking"], out.get("tracking"))
    if isinstance(body.get("behaviour"), dict):
        out["behaviour"] = behavemod.clean_settings(body["behaviour"], out.get("behaviour"))
    if isinstance(body.get("car_security"), dict):
        out["car_security"] = carmod.clean_settings(body["car_security"], out.get("car_security"))
    if isinstance(body.get("spotlight"), dict):
        out["spotlight"] = spotmod.clean(body["spotlight"], out.get("spotlight"))
    if isinstance(body.get("second_opinion"), dict):
        out["second_opinion"] = secondmod.clean(body["second_opinion"], out.get("second_opinion"))
    return out


def nightvision_is_night(frame):
    """The camera's infrared (black and white) night picture."""
    from .wildlife import is_night
    return is_night(frame)


# ---- geometry --------------------------------------------------------------------------

def side(a, b, p):
    """Which side of the line a->b the point p is on: > 0 is the side the arrow points to."""
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def crossing(a, b, p, q):
    """Did moving from p to q cross the line a-b? 1 in the arrow's direction, -1 against it,
    0 not at all."""
    s1, s2 = side(a, b, p), side(a, b, q)
    if s1 == 0 or s2 == 0 or (s1 > 0) == (s2 > 0):
        return 0
    t1, t2 = side(p, q, a), side(p, q, b)
    if (t1 > 0) == (t2 > 0) and t1 != 0 and t2 != 0:
        return 0
    return 1 if s1 < 0 < s2 else -1


def inside(points, p):
    pts = np.array(points, np.float32)
    return len(pts) >= 3 and cv2.pointPolygonTest(pts, (float(p[0]), float(p[1])), False) >= 0


def home_box(o):
    """Where something is in the camera's usual view (the same as its box unless the camera
    has turned by itself to follow someone)."""
    return o.get("home") or o["box"]


def feet(box):
    """Where a person (or vehicle) stands: the bottom middle of its box."""
    x1, y1, x2, y2 = box
    return ((x1 + x2) / 2, y2)


def iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def kind_matches(what, kind):
    return what == "both" or what == kind


class Tracker:
    """Follows people and vehicles from one look to the next, by where they stand."""

    def __init__(self, max_gap=4.0, max_jump=0.22):
        self.max_gap = max_gap
        self.max_jump = max_jump
        self.tracks = []
        self._next = 1

    def update(self, objects, now):
        """Returns [(track, previous point)] for tracks that moved on from an earlier look."""
        self.tracks = [t for t in self.tracks if now - t["t"] <= self.max_gap]
        moved = []
        free = list(self.tracks)
        for o in sorted(objects, key=lambda o: -o["conf"]):
            hb = home_box(o)
            p = feet(hb)
            best, best_d = None, None
            for t in free:
                if t["kind"] != o["kind"]:
                    continue
                d = ((t["p"][0] - p[0]) ** 2 + (t["p"][1] - p[1]) ** 2) ** 0.5
                allowed = self.max_jump * max(1.0, now - t["t"])
                if d <= allowed and (best_d is None or d < best_d):
                    best, best_d = t, d
            if best is None:
                t = {"id": self._next, "kind": o["kind"], "p": p, "t": now, "born": now, "box": o["box"],
                     "crossed": set(), "pace": None}
                self._next += 1
                self.tracks.append(t)
            else:
                free.remove(best)
                prev, dt = best["p"], now - best["t"]
                tall = hb[3] - hb[1]
                if dt > 0 and tall > 0.05:
                    # Walking pace in body lengths a second (standing still doesn't count).
                    pace = ((p[0] - prev[0]) ** 2 + (p[1] - prev[1]) ** 2) ** 0.5 / dt / tall
                    if 0.15 < pace < 4:
                        best["pace"] = pace if best.get("pace") is None else 0.7 * best["pace"] + 0.3 * pace
                best.update(p=p, t=now, box=o["box"])
                moved.append((best, prev))
        return moved

    def reset(self):
        self.tracks = []

    def recent(self, now, seconds):
        return any(now - t["t"] <= seconds for t in self.tracks)

    def track_of(self, box):
        return next((t for t in self.tracks if t["box"] is box), None)


# ---- parcels ---------------------------------------------------------------------------

class ParcelWatch:
    """Notices something new left on the doorstep after a visit, and it going again.

    Works on a small grey copy of the doorstep area. Changes only count once the doorstep has
    been still for a few seconds after someone was there, so shadows, rain and people walking
    past don't count.
    """

    WIDTH = 160
    CHANGE = 0.9        # how different a pixel must be (after evening out the brightness)
    MIN_BLOB = 0.025    # share of the doorstep a parcel must cover
    STEP = 1.0          # look once a second

    def __init__(self):
        self.reset()

    def reset(self):
        self.state = "learning"     # learning, empty, parcel
        self.base = None            # the doorstep when empty
        self.ref = None             # the doorstep with the parcel
        self.blob = None            # where the parcel is
        self.since = None           # wall clock time the parcel arrived
        self.picture = None         # picture name of the parcel arrival
        self.visit = False
        self.confirm = 0
        self.prev = None
        self.calm_since = None
        self.odd_since = None
        self.last_step = 0.0
        self._key = None
        self._mask = None

    def _prepare(self, frame, area):
        H, W = frame.shape[:2]
        pts = np.array([[x * W, y * H] for x, y in area], np.float32)
        x, y, w, h = cv2.boundingRect(pts)
        x, y = max(0, x), max(0, y)
        w, h = min(W - x, w), min(H - y, h)
        if w < 4 or h < 4:
            return None
        crop = frame[y:y + h, x:x + w]
        scale = self.WIDTH / w
        size = (self.WIDTH, max(4, int(h * scale)))
        key = (frame.shape, json.dumps(area))
        if key != self._key:
            # A new doorstep area (or picture size): start again.
            last_step = self.last_step
            self.reset()
            self.last_step = last_step
            mask = np.zeros((size[1], size[0]), np.uint8)
            cv2.fillPoly(mask, [((pts - [x, y]) * scale).astype(np.int32)], 255)
            self._key, self._mask = key, mask > 0
        gray = cv2.cvtColor(cv2.resize(crop, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5, 5), 0).astype(np.float32)
        vals = gray[self._mask]
        if vals.size < 16:
            return None
        return (gray - float(vals.mean())) / max(8.0, float(vals.std()))

    def _changed(self, a, b):
        """Pixels that differ, cleaned of speckles, inside the doorstep."""
        d = (np.abs(a - b) > self.CHANGE).astype(np.uint8)
        d = cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        d = cv2.morphologyEx(d, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        return (d > 0) & self._mask

    def _largest(self, changed):
        n, labels, stats, _ = cv2.connectedComponentsWithStats(changed.astype(np.uint8), 8)
        if n <= 1:
            return None, 0.0
        i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        blob = labels == i
        return blob, float(blob.sum()) / max(1, int(self._mask.sum()))

    def step(self, frame, now, area, person_near):
        """Looks at the doorstep. Returns "arrived", "taken" or None."""
        if person_near:
            self.visit = True
            self.calm_since = None
        if now - self.last_step < self.STEP:
            return None
        self.last_step = now
        cur = self._prepare(frame, area)
        if cur is None:
            return None
        moving = self.prev is not None and float(np.abs(cur - self.prev)[self._mask].mean()) > 0.3
        self.prev = cur
        if person_near or moving:
            self.calm_since = None
            return None
        if self.calm_since is None:
            self.calm_since = now
        calm = now - self.calm_since
        area_px = max(1, int(self._mask.sum()))

        if self.state == "learning" or self.base is None:
            if calm >= 4:
                self.base = cur.copy()
                if self.state == "learning":
                    self.state = "empty"
                if self.ref is None:
                    self.ref = cur.copy()
                self.visit = False
            return None
        if calm < 3:
            return None

        if self.state == "empty":
            changed = self._changed(self.base, cur)
            frac = float(changed.sum()) / area_px
            blob, blob_frac = self._largest(changed)
            if self.visit and frac < 0.6 and blob_frac >= self.MIN_BLOB:
                self.confirm += 1
                if self.confirm >= 3:
                    self.state, self.ref, self.blob = "parcel", cur.copy(), blob
                    self.visit, self.confirm = False, 0
                    return "arrived"
                return None
            self.confirm = 0
            if self.visit and calm >= 8:
                self.visit = False  # someone came and went, and nothing was left
            if not self.visit:
                self._drift(frac, cur, now)
            return None

        # A parcel is waiting.
        changed = self._changed(self.ref, cur)
        frac = float(changed.sum()) / area_px
        in_blob = float((changed & self.blob).sum()) / max(1, int(self.blob.sum()))
        if self.visit and frac < 0.6 and in_blob >= 0.5:
            self.confirm += 1
            if self.confirm < 3:
                return None
            self.confirm, self.visit = 0, False
            vs_base = self._changed(self.base, cur)
            left = float((vs_base & self.blob).sum()) / max(1, int(self.blob.sum()))
            if left < 0.35:
                self.state, self.blob, self.since, self.picture = "empty", None, None, None
                self.base = cur.copy()
                self.ref = cur.copy()
                return "taken"
            # Something is still there (moved, or another one added): keep watching that.
            blob, blob_frac = self._largest(vs_base)
            self.ref = cur.copy()
            if blob is not None and blob_frac >= self.MIN_BLOB:
                self.blob = blob
            return None
        self.confirm = 0
        if self.visit and calm >= 8:
            self.visit = False
        if not self.visit and frac < 0.15:
            # Follow slow changes in the light, on the parcel and around it.
            self.ref = 0.9 * self.ref + 0.1 * cur
            outside = self._mask & ~self.blob
            self.base[outside] = 0.9 * self.base[outside] + 0.1 * cur[outside]
        return None

    def _drift(self, frac, cur, now):
        if frac < 0.15:
            self.base = 0.95 * self.base + 0.05 * cur
            self.odd_since = None
        else:
            # A big change nobody explains (a car parked in front, the camera moved, the
            # light changed sharply): accept it after a while.
            self.odd_since = self.odd_since or now
            if now - self.odd_since > 600:
                self.base, self.odd_since = cur.copy(), None

    def clear(self):
        """The user says the doorstep is clear: learn it afresh."""
        self.reset()

    def status(self):
        return {"state": self.state, "since": self.since, "picture": self.picture}

    # A parcel waiting on the doorstep is remembered when the PC restarts (or updates), so
    # it still alerts if it's taken afterwards.

    def save(self, path):
        if self.state != "parcel" or self.base is None or self.ref is None or self.blob is None:
            self.forget(path)
            return
        try:
            with open(path + ".tmp", "wb") as f:
                np.savez_compressed(f, base=self.base, ref=self.ref, blob=self.blob, mask=self._mask)
            os.replace(path + ".tmp", path)
            with open(path + ".json.tmp", "w", encoding="utf-8") as f:
                json.dump({"shape": list(self._key[0]), "area": self._key[1], "since": self.since,
                           "picture": self.picture}, f)
            os.replace(path + ".json.tmp", path + ".json")
        except (OSError, ValueError, TypeError):
            log.exception("Couldn't remember the parcel on the doorstep")

    @staticmethod
    def forget(path):
        for p in (path, path + ".json"):
            try:
                os.remove(p)
            except OSError:
                pass

    def load(self, path):
        """True if a waiting parcel was remembered."""
        try:
            with open(path + ".json", encoding="utf-8") as f:
                meta = json.load(f)
            with np.load(path) as z:
                base, ref, blob, mask = z["base"], z["ref"], z["blob"].astype(bool), z["mask"].astype(bool)
        except (OSError, ValueError, KeyError):
            return False
        if not (base.shape == ref.shape == blob.shape == mask.shape):
            return False
        self.reset()
        self.state, self.base, self.ref, self.blob, self._mask = "parcel", base, ref, blob, mask
        self._key = (tuple(meta.get("shape") or ()), meta.get("area"))
        self.since, self.picture = meta.get("since"), meta.get("picture")
        return True


# ---- one camera ------------------------------------------------------------------------

class CameraWatcher:
    """The smart rules for one camera. Fed by the camera's analyser with each picture it looks
    at, and with people and vehicles whenever it looked for them."""

    def __init__(self, hub, cam):
        self.hub = hub
        self.cam = cam
        self.id = cam.id
        self._lock = threading.RLock()
        self.tracker = Tracker()
        self.loiter = {}            # area id -> {"since", "last", "alerted"}
        self.line_last = {}         # line id -> time of last alert
        self.visit = None
        self._visits = 0
        self.parked = []            # vehicles standing still: {"box", "sig", "last", "misses"}
        self.candidates = []        # vehicles that might be stopping
        self.departed = collections.deque(maxlen=10)
        # Looks still to take at vehicles already there when watching starts (or the camera
        # stops turning): those count as parked, not arriving.
        self.survey = 0
        self._vehicles_on = False
        self.parcel = ParcelWatch()
        self.taker = None           # who was last at the doorstep while a parcel waited
        self._parcel_saved = 0.0
        self._park_check = 0.0
        self._parcel_path = os.path.join(hub.folder, f"parcel-{re.sub(r'[^A-Za-z0-9_-]', '_', str(cam.id))}.npz")
        if self.parcel.load(self._parcel_path):
            log.info("[%s] A parcel is still waiting on the doorstep", self.id)
        self.last_people = 0.0
        self.last_people_boxes = []
        self.last_counted = 0.0     # when someone who counts (moving, not a fixture) was last in view
        self.frame = None
        self.was_turning = False
        # Line and loitering alerts about people, waiting to know who they are (only_unknown):
        # {"tracks", "send", "until"}
        self.held = []
        self.now = 0.0
        # Suspicious behaviour: trying doors, peering in, crouching by cars, tools (behaviour.py).
        self.behaviour = behavemod.BehaviourWatch(getattr(hub, "objects", None), threaded=hub.threaded)
        # Car security: people hanging around your car, your car moving (carwatch.py).
        self.carwatch = carmod.CarWatch()

    @property
    def name(self):
        return self.cam.cfg.get("name") or self.id

    @property
    def rules(self):
        return self.hub.camera_settings(self.id)

    # ---- what the camera asks ----

    def wants_detection(self, now):
        with self._lock:
            if self.tracker.recent(now, TRACK_MEMORY):
                return True
            if any(s.get("since") is not None for s in self.loiter.values()):
                return True
            if self.visit is not None and now - self.visit["last"] < VISIT_GAP:
                return True
            if self.candidates or self.survey > 0:
                return True
            # A parked vehicle waiting for its alert, or its number plate still to read: look
            # every few seconds even if nothing moves.
            return now >= self._park_check and any(self._pending(p) for p in self.parked)

    def detect_interval(self):
        r = self.rules
        return 0.5 if any(ln["enabled"] for ln in r["lines"]) else 1.0

    # ---- each picture ----

    def on_frame(self, frame, now, moving, objects, turning, follow=False):
        """follow: the camera is turning by itself to follow someone (follow.py). Faces are still
        checked; lines, areas, parcels and cars wait until it's back where it was."""
        with self._lock:
            self.frame = frame
            self.now = now
            if follow:
                if objects is not None:
                    people = [o for o in objects if o["kind"] == "person"]
                    if people:
                        self.last_people = now
                    self.tracker.update(people, now)
                    counted = [o for o in people if not o["ignored"]]
                    if counted:
                        self.last_counted = now
                        self._visit_seen(frame, now, counted, self.rules, follow=True)
                self._check_visit(now)
                return
            if turning:
                if not self.was_turning:
                    self._camera_turned()
                self.was_turning = True
                return
            self.was_turning = False
            vs = self.hub.settings["vehicles"]
            on = bool(vs["enabled"]) or bool(vs["watch"]) or self.hub.log_plates_on() or \
                self.hub.car_security_on(self.rules)
            if on and not self._vehicles_on:
                self.survey = 3
            self._vehicles_on = on
            rules = self.rules
            if objects is not None:
                self._on_objects(frame, now, objects, rules)
            self._check_visit(now)
            p = rules["parcel"]
            if p["enabled"] and p["area"]:
                near = self._person_near(p["area"], now)
                if near and self.parcel.state == "parcel":
                    self._note_taker(frame, now, p["area"])
                result = self.parcel.step(frame, now, p["area"], near)
                if result:
                    self._parcel_event(result, frame, p["area"], now)
                elif self.parcel.state == "parcel" and now - self._parcel_saved > 600:
                    self._parcel_saved = now
                    self.parcel.save(self._parcel_path)   # keep the remembered doorstep fresh

    def _camera_turned(self):
        self.survey = 3
        self.hub.heights_for(self.id).clear()   # people look a different size from a new view
        self.tracker.reset()
        self.loiter.clear()
        self.parked.clear()
        self.candidates.clear()
        self.parcel.visit = False
        self.parcel.calm_since = None
        self.behaviour.reset()
        self.carwatch.reset()

    def _person_near(self, area, now):
        if now - self.last_people > 6:
            return False
        xs, ys = [p[0] for p in area], [p[1] for p in area]
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        mx, my = (x2 - x1) * 0.5, (y2 - y1) * 0.5
        near = (x1 - mx, y1 - my, x2 + mx, y2 + my)
        return any(b[0] < near[2] and b[2] > near[0] and b[1] < near[3] and b[3] > near[1]
                   for b in self.last_people_boxes)

    def _on_objects(self, frame, now, objects, rules):
        people = [o for o in objects if o["kind"] == "person"]
        vehicles = [o for o in objects if o["kind"] == "vehicle"]
        if people:
            self.last_people = now
            self.last_people_boxes = [o["box"] for o in people]
        moved = self.tracker.update(objects, now)

        for t, prev in moved:
            for ln in rules["lines"]:
                if not ln["enabled"] or not kind_matches(ln["what"], t["kind"]):
                    continue
                if ln["id"] in t["crossed"]:
                    continue
                c = crossing(ln["a"], ln["b"], prev, t["p"])
                if c == 0 or (ln["direction"] == "arrow" and c != 1):
                    continue
                t["crossed"].add(ln["id"])
                if now - self.line_last.get(ln["id"], 0) < 8:
                    continue
                self.line_last[ln["id"]] = now
                self._line_event(ln, t, frame)

        for ar in rules["areas"]:
            if not ar["enabled"]:
                continue
            st = self.loiter.setdefault(ar["id"], {"since": None, "last": 0.0, "alerted": False})
            here = [o for o in objects if kind_matches(ar["what"], o["kind"]) and inside(ar["points"], feet(o["box"]))]
            if here:
                if st["since"] is None:
                    st["since"], st["alerted"] = now, False
                st["last"] = now
                if not st["alerted"] and now - st["since"] >= ar["seconds"]:
                    st["alerted"] = True
                    self._loiter_event(ar, here, now - st["since"], frame)
            elif st["since"] is not None and now - st["last"] > 10:
                st["since"], st["alerted"] = None, False
        known = {a["id"] for a in rules["areas"]}
        for k in list(self.loiter):
            if k not in known:
                del self.loiter[k]

        counted = [o for o in people if not o["ignored"]]
        if counted:
            self.last_counted = now
            self._visit_seen(frame, now, counted, rules)
        self._behaviour(frame, now, counted, vehicles, rules)
        if self._vehicles_on:
            self._vehicles(frame, now, [o for o in vehicles if not o["ignored"]])
            self._car_lingering(frame, now, counted)

    # ---- faces, bodies and visitors ----

    def look_now(self):
        """The camera has just zoomed in on someone: check their face straight away."""
        with self._lock:
            if self.visit is not None:
                self.visit["next_look"] = 0.0

    def wants_face_zoom(self, box, zoomed=False):
        """Would zooming in on this person help? Yes while faces are being looked for (to
        recognise family, or for a clear photo in the Who's been log), nobody in this visit has
        been recognised, no clear face has been seen yet, and the face has been looked for at
        least once (zoomed: whether to stay zoomed in)."""
        if not self.hub.faces_on() or not (self.hub.store.has_people or self.hub.log_people_on()):
            return False
        with self._lock:
            v = self.visit
            if v is None or v["known"]:
                return False
            if v["max_face"] >= facemod.GOOD_FACE_PX:
                return False
            if any(tr.get("unknown_faces", 0) >= 2 for tr in v["tracks"].values()):
                return False     # clearly a stranger already
            return zoomed or v["looks"] >= 1

    def _may_learn(self, box, rules):
        """Bodies and visitors are only learnt from people standing on your property (when
        you've drawn it), and never from people in a privacy area."""
        f = feet(box)
        if rules.get("property") and not inside(rules["property"], f):
            return False
        for m in privacy.settings_of(self.cam.cfg)["masks"]:
            if inside(m.get("points") or [], f):
                return False
        return True

    def _may_log(self, box, rules):
        """The sightings log is stricter: only on your property once you've drawn it, so
        nobody passing in the street is logged."""
        return bool(rules.get("property")) and self._may_learn(box, rules)

    def _visit_seen(self, frame, now, people, rules, follow=False):
        if not self.hub.faces_on():
            return
        v = self.visit
        if v is None or now - v["last"] > VISIT_GAP:
            self._end_visit()
            self._visits += 1
            wait = self.hub.settings["faces"]["wait_seconds"]
            v = self.visit = {"id": self._visits, "start": now, "last": now, "deadline": now + wait,
                              "next_look": now, "known": {}, "unknown": 0, "faces": 0, "best": None,
                              "decided": False, "stranger_sent": False, "frame": None, "boxes": [],
                              "tracks": {}, "on_property": set(), "clip": None, "returning": None,
                              "loggable": set(), "when": datetime.datetime.now().isoformat(timespec="seconds"),
                              "looks": 0, "max_face": 0.0, "asked": set(),
                              "key": f"{self.id}:{datetime.datetime.now():%Y%m%d%H%M%S}:{self._visits}"}
        v["last"] = now
        clip = getattr(self.cam, "clip", None)
        if clip is not None and v["clip"] is None:
            v["clip"] = clip.clip_id
        v["frame"], v["boxes"] = frame, [o["box"] for o in people]
        if now < v["next_look"]:
            return
        heights = self.hub.heights_for(self.id)
        logging_on = self.hub.log_people_on()
        looks = []
        for o in people:
            t = self.tracker.track_of(o["box"])
            tid = t["id"] if t else None
            hb = home_box(o)
            ok = self._may_learn(hb, rules)
            if ok:
                if not follow:      # sizes mean nothing while the camera turns and zooms
                    heights.add(o["box"])
                v["on_property"].add(tid)
            if logging_on and self._may_log(hb, rules):
                v["loggable"].add(tid)
            tr = self._vtrack(v, tid)
            tr["box"] = hb
            if o.get("conf") is not None:
                tr["conf"] = max(tr.get("conf") or 0.0, float(o["conf"]))
            looks.append({"box": o["box"], "track": tid, "body": ok,
                          "pace": t.get("pace") if t else None,
                          "height": heights.ratio(o["box"]) if ok and not follow else None})
        if self._spotlight(v, frame, now, people, rules):
            v["next_look"] = now + spotmod.SETTLE   # look again once the light is on
            return
        if self.hub.look_for_faces(self, v["id"], frame, looks):
            v["next_look"] = now + max(LOOK_EVERY, (getattr(self.hub, "face_cost", 0.0) or 0.0) / FACE_DUTY)

    def _spotlight(self, v, frame, now, people, rules):
        """At night, a light on someone it doesn't know who has come close (spotlight.py), so
        the next look gets a clear colour picture of their face. Once per visit."""
        sp = self.hub.spotlight
        if v.get("lit") or not sp.settings.get("enabled"):
            return False
        unknown_only = sp.settings.get("unknown_only", True)
        night = None
        for o in people:
            hb = home_box(o)
            if rules.get("property") and not inside(rules["property"], feet(hb)):
                continue
            t = self.tracker.track_of(o["box"])
            tr = v["tracks"].get(t["id"] if t else None) or {}
            if unknown_only and (tr.get("known") or v["known"]):
                continue
            if night is None:
                night = nightvision_is_night(frame)
            if sp.wanted(self.id, o["box"], night, now):
                v["lit"] = True
                sp.light(self.cam)
                self.cam.add_seen("Spotlight")
                return True
        return False

    @staticmethod
    def _vtrack(v, tid):
        return v["tracks"].setdefault(tid, {"known": None, "by": None, "person_id": None, "unknown_faces": 0,
                                            "faces": [], "face": None, "bodies": [], "votes": {}, "learnt": 0,
                                            "looks": [], "unsure": None, "auto_learnt": False,
                                            "best": [], "maybe": None, "agree": {}, "box": None, "conf": None})

    def on_faces(self, visit_id, found, picture, bodies=()):
        """Called from the face worker with the faces (and bodies) it found in one look."""
        with self._lock:
            v = self.visit
            if v is None or v["id"] != visit_id:
                return
            v["looks"] += 1
            if picture is not None:
                v["picture"] = picture
            store = self.hub.store
            threshold = self.hub.face_threshold()
            learn = self.hub.settings.get("learn") or learnmod.DEFAULT_LEARN
            for f in found:
                if f["size"] < (facemod.MIN_ENHANCED_PX if f.get("enhanced") else facemod.MIN_FACE_PX):
                    continue
                if f.get("quality") is None:
                    f["quality"] = facemod.quality(f)
                qual = f["quality"]
                tr = self._vtrack(v, f.get("track"))
                v["faces"] += 1
                if f["score"] >= 0.8 and not f.get("enhanced"):
                    v["max_face"] = max(v["max_face"], f["size"])
                close, likeness = store.closest_face(f["feature"])
                if f["score"] >= 0.8 and f.get("track") is not None:
                    # Put several looks at the same person together: surer than any one look.
                    tr["looks"] = (tr["looks"] + [facemod.unit(f["feature"])])[-6:]
                    if len(tr["looks"]) >= 2 and likeness < threshold:
                        both, b_like = store.closest_face(facemod.unit(np.mean(tr["looks"], axis=0)))
                        if both is not None and b_like > likeness:
                            close, likeness = both, b_like
                # The best looks at this person in the whole visit, for deciding on at the end.
                if f["score"] >= 0.6:
                    tr["best"] = sorted(tr["best"] + [dict(f, picture=picture)],
                                        key=lambda x: -x["quality"])[:3]
                person = close if close is not None and likeness >= threshold else None
                if f["score"] >= 0.85 and (tr["face"] is None or qual > tr["face"].get("quality", 0)):
                    tr["face"] = f      # the best picture of their face, for the sightings log
                if person is not None:
                    tr["agree"][person["id"]] = tr["agree"].get(person["id"], 0) + 1
                    if (qual < facemod.GOOD_QUALITY and likeness < threshold + SURE_MARGIN
                            and tr["agree"][person["id"]] < 2):
                        # A poor look that only just matches: wait for a better one, or a second
                        # look that agrees, before saying who it is.
                        if tr["maybe"] is None or likeness > tr["maybe"]["likeness"]:
                            tr["maybe"] = {"person": person, "likeness": likeness, "face": f, "picture": picture}
                        continue
                    self._recognised(v, tr, person, likeness, f, picture, learn, threshold)
                    continue
                if f["score"] < 0.85:
                    continue
                if (learn.get("ask") and close is not None and not tr["unknown_faces"]
                        and likeness >= threshold - learnmod.UNSURE_MARGIN):
                    # Close to someone you've named, but not close enough to be sure: ask.
                    if tr["unsure"] is None or likeness > tr["unsure"]["likeness"]:
                        tr["unsure"] = {"person": close, "likeness": likeness, "face": f, "picture": picture}
                    continue
                if qual < facemod.POOR_QUALITY:
                    continue    # too poor a look to call them a stranger: decided at the end
                self._unknown_face(v, tr, f, picture)
            for tid, obs in bodies or ():
                if obs is None:
                    continue
                tr = self._vtrack(v, tid)
                tr["bodies"] = (tr["bodies"] + [obs])[-6:]
                if obs.get("feature") is None:
                    obs["learnt"] = True    # only a picture (for the log): nothing to learn or match
                    continue
                self._body_check(v, tr, obs, picture)
            for tr in v["tracks"].values():
                self._learn(tr)
            if not v["stranger_sent"] and v["best"] is not None:
                sure = v["best"].get("quality", 0) >= facemod.GOOD_QUALITY or v["best"]["size"] >= facemod.GOOD_FACE_PX * 1.4
                if v["unknown"] >= 2 and (sure or v["unknown"] >= 3) and not self._maybe_family(v):
                    self._stranger_event(v, confirmed=True)

    @staticmethod
    def _maybe_family(v):
        """Someone in the visit may yet turn out to be family (a poor look that matched)."""
        return any(tr["maybe"] is not None and not tr["known"] for tr in v["tracks"].values())

    def _recognised(self, v, tr, person, likeness, f, picture, learn, threshold):
        store = self.hub.store
        tr["known"], tr["by"], tr["person_id"] = person["name"], "face", person["id"]
        tr["unsure"] = tr["maybe"] = None
        tr["likeness"] = likeness
        first = person["name"] not in v["known"]
        v["known"][person["name"]] = likeness
        if first:
            self._known_event(person["name"], with_inset(picture, f.get("crop")))
        if learn.get("auto") and not tr["auto_learnt"]:
            tr["auto_learnt"] = learnmod.auto_learn(store, person, f["feature"], likeness, threshold, f)

    def _unknown_face(self, v, tr, f, picture):
        v["unknown"] += 1
        tr["unknown_faces"] += 1
        if len(tr["faces"]) < 4:
            tr["faces"].append(f["feature"])
        if tr["by"] == "body" and tr["unknown_faces"] >= 2:
            tr["known"] = tr["by"] = tr["person_id"] = None  # a clear face says it's someone else
        best = v["best"]
        if best is None or f.get("quality", 0) > best.get("quality", 0):
            v["best"] = dict(f, picture=picture)

    def _decide(self, v):
        """The wait is over: anyone still undecided is decided on from the best looks at their
        face in the whole visit (the sharpest, biggest, most front-on), not the first one."""
        store = self.hub.store
        threshold = self.hub.face_threshold()
        learn = self.hub.settings.get("learn") or learnmod.DEFAULT_LEARN
        for tr in v["tracks"].values():
            if tr["known"] and tr["by"] == "face":
                continue
            m = tr.get("maybe")
            if m is not None and not tr["unknown_faces"]:
                self._recognised(v, tr, m["person"], m["likeness"], m["face"], m["picture"], learn, threshold)
                continue
            if tr["unknown_faces"] or tr["unsure"] or not tr["best"]:
                continue
            # Only poor looks: put the best two together.
            top = tr["best"][:2]
            feat = facemod.unit(np.mean([facemod.unit(x["feature"]) for x in top], axis=0))
            close, likeness = store.closest_face(feat)
            f = top[0]
            if close is not None and likeness >= threshold:
                self._recognised(v, tr, close, likeness, f, f["picture"], learn, threshold)
            elif (learn.get("ask") and close is not None and f["score"] >= 0.85
                  and likeness >= threshold - learnmod.UNSURE_MARGIN):
                tr["unsure"] = {"person": close, "likeness": likeness, "face": f, "picture": f["picture"]}
            elif f["score"] >= 0.85 and not tr["known"]:
                self._unknown_face(v, tr, f, f["picture"])

    def _learn(self, tr):
        """A face was recognised: keep a couple of pictures of that person's build and clothes
        from this visit, so they can be known from behind next time."""
        if tr["by"] != "face" or not self.hub.bodies_on():
            return
        for obs in tr["bodies"]:
            if tr["learnt"] >= 2:
                break
            if obs.get("learnt"):
                continue
            obs["learnt"] = True
            if self.hub.store.add_body(tr["person_id"], obs):
                tr["learnt"] += 1

    def _body_check(self, v, tr, obs, picture):
        """No face (yet): is this someone in the family, going by build, height and clothes?
        Needs two looks that agree, or one very close one."""
        if not self.hub.bodies_on() or tr["known"] or tr["unknown_faces"]:
            return
        thr = self.hub.body_threshold()
        person, score, _ = self.hub.store.match_body(obs, thr)
        if person is None:
            return
        votes = tr["votes"]
        votes[person["id"]] = votes.get(person["id"], 0) + 1
        if votes[person["id"]] < 2 and score < thr + bodymod.BODY_SURE:
            return
        tr["known"], tr["by"], tr["person_id"] = person["name"], "body", person["id"]
        if person["name"] not in v["known"]:
            v["known"][person["name"]] = score
            self._known_event(person["name"], with_inset(picture, obs.get("head")), by="body")

    def _check_visit(self, now):
        v = self.visit
        self._release(now)
        if v is None:
            return
        if not v["decided"] and now >= v["deadline"]:
            v["decided"] = True
            self._decide(v)
            if not v["stranger_sent"]:
                if v["unknown"] >= 1:
                    self._stranger_event(v, confirmed=True)
                elif self._ask(v):
                    pass        # "Is this ...?" instead of a stranger alert
                elif not v["known"]:
                    # No face seen. A returning stranger alerts even when "person seen" doesn't.
                    if self.hub.settings["faces"]["no_face"] == "alert" or self._returning(v):
                        self._stranger_event(v, confirmed=False)
        if now - v["last"] > VISIT_GAP:
            self._end_visit()

    def _ask(self, v):
        """Asks "Is this ...?" about each person in the visit whose face was close to someone
        you've named but not certain. True if anyone was asked about."""
        asked = False
        for tr in v["tracks"].values():
            u = tr.get("unsure")
            if not u or tr["known"] or tr["unknown_faces"]:
                continue
            person, f = u["person"], u["face"]
            asked = True
            if person["id"] in v["asked"]:
                continue
            v["asked"].add(person["id"])
            q = self.hub.questions.ask(person, u["likeness"], f["feature"], f.get("crop"), self.id, self.name, v["clip"])
            if q is None:
                continue    # the same question is already waiting for an answer
            name = person["name"]
            self.cam.add_seen(f"{name}?")
            self.hub.publish(self, "who_is_this", f"{self.name}: is this {name}?",
                             f"Someone who looks like {name} is here, but it isn't sure. "
                             "Answer Yes or No and it will learn.", u["picture"],
                             {"question": q["id"], "person_name": name, "person": True,
                              "question_pic": f"/api/smart/pics/{q['pic']}"})
            self.hub.second.ask({"close": f.get("crop"), "picture": u["picture"], "refs": self.hub.face_refs(person),
                                 "person_name": name, "camera": self.id, "camera_name": self.name,
                                 "question": q["id"]})
        return asked

    def _sightings(self, v):
        """What was seen of each person in this visit who wasn't recognised, for visitor memory.
        Only people on your property (and not in a privacy area)."""
        out = []
        for tid, tr in v["tracks"].items():
            if tr["known"] or tid not in v["on_property"]:
                continue
            bodies = [b for b in tr["bodies"] if b.get("feature") is not None]
            if not tr["faces"] and not bodies:
                continue
            big = max(bodies, key=lambda b: len(b.get("crop") or b""), default=None)
            head = max((b["head"] for b in tr["bodies"] if b.get("head")), key=len, default=None)
            out.append({"track": tid, "faces": list(tr["faces"]), "bodies": bodies,
                        "face_crop": tr["face"]["crop"] if tr["face"] else None,
                        "body_crop": big.get("crop") if big else None, "head_crop": head,
                        "camera": self.id, "camera_name": self.name, "clip": v["clip"], "time": v["when"]})
        return out

    def _returning(self, v):
        """(visitor, visits) if someone in this visit has been here often enough lately."""
        if not self.hub.visitors_on():
            return None
        if v.get("returning"):
            return v["returning"]
        vs = self.hub.settings["visitors"]
        best = None
        for s in self._sightings(v):
            vis = self.hub.visitors.match(s, vs["strictness"], v["when"])
            if vis is None or vis.get("regular"):
                continue
            n = self.hub.visitors.visits_within(vis, vs["days"])
            if not _same_visit(vis, v["key"], self.id, v["when"]):
                n += 1
            if n >= vs["visits"] and (best is None or n > best[1]):
                best = (vis, n)
        v["returning"] = best
        return best

    def _seen_before(self, v):
        """What's known of an unrecognised person in this visit from other visits: {"times":
        visits this week counting this one, "cameras": where else they've been seen, "elsewhere":
        (camera name, minutes ago) when they were just on another camera, "label"}, or None."""
        best = None
        for s in self._sightings(v):
            info = self.hub.seen_before(s, v["key"])
            if info and (best is None or info["times"] > best["times"]):
                best = info
        return best

    def _end_visit(self):
        v, self.visit = self.visit, None
        if v is None:
            return
        visitors = {}
        if self.hub.visitors_on():
            vs = self.hub.settings["visitors"]
            for s in self._sightings(v):
                try:
                    vis, _ = self.hub.visitors.record(s, vs["strictness"], v["key"], v["when"])
                    visitors[s["track"]] = vis
                except OSError:
                    log.exception("Could not remember a visitor")
        if self.hub.log_people_on():
            self._log_people(v, visitors)
        self.hub.visit_ended(self.id)
        if v.get("saved") or v["best"] is None:
            return
        self._save_face(v)

    def _log_people(self, v, visitors):
        """One sightings log entry for each person in the visit who stood on your property."""
        for tid, tr in v["tracks"].items():
            if tid not in v["loggable"]:
                continue
            face = tr["face"]
            shots = [b for b in tr["bodies"] if b.get("crop")]
            big = max(shots, key=lambda b: len(b["crop"]), default=None)
            head = max((b["head"] for b in tr["bodies"] if b.get("head")), key=len, default=None)
            feats = [b for b in shots if b.get("feature") is not None]
            body = max(feats, key=lambda b: len(b["crop"]), default=None)
            if face is None and big is None:
                continue
            vis = visitors.get(tid)
            s = {"time": v["when"], "camera": self.id, "camera_name": self.name, "clip": v["clip"],
                 "visit": v["key"], "person_id": tr["person_id"] if tr["known"] else None,
                 "person_name": tr["known"], "by": tr["by"],
                 "visitor_id": vis["id"] if vis else None,
                 "visitor_label": (vis.get("label") or None) if vis else None,
                 "face": face["feature"] if face else None, "face_crop": face["crop"] if face else None,
                 "face_size": face["size"] if face else 0,
                 "body": body["feature"] if body else None, "body_crop": big["crop"] if big else None,
                 "head_crop": head, "clothes": body.get("clothes") if body else None, "night": bool(body.get("night")) if body else False,
                 "box": tr.get("box"), "conf": tr.get("conf")}
            self.hub.log.submit(self.hub.log.add_person, s)

    def _save_face(self, v):
        b = v["best"]
        v["saved"] = True
        self.hub.store.add_seen("face", self.id, self.name, b["crop"], feature=b["feature"])

    def _stranger_event(self, v, confirmed):
        v["stranger_sent"] = True
        v["decided"] = True
        b = v["best"]
        picture = b["picture"] if b else None
        if picture is None:
            picture = v.get("picture")      # the last full quality look
        if picture is None and v["frame"] is not None:
            picture = draw(v["frame"], boxes=v["boxes"])
        close = b.get("crop") if b else None
        if close is None:
            heads = [o["head"] for tr in v["tracks"].values() for o in tr["bodies"] if o.get("head")]
            close = max(heads, key=len, default=None)
        picture = with_inset(picture, close)
        if confirmed and b is not None and not v.get("saved"):
            self._save_face(v)
        extra = {"stranger": True, "person": True, "unconfirmed": not confirmed,
                 "known_people": sorted(v["known"])}
        ret = self._returning(v)
        if ret:
            vis, n = ret
            days = self.hub.settings["visitors"]["days"]
            who = vis.get("label") or "Someone you haven't named"
            how = "" if confirmed else ", going by their build, height and clothes"
            self.cam.add_seen("Returning stranger")
            extra.update(returning=True, visitor=vis["id"], visits=n)
            sent = {}
            self.hub.publish(self, "returning_stranger", f"{self.name}: returning stranger",
                             f"{who} has been here {n} times in the last {days} days{how}. "
                             "Tap to see their visits.", picture, extra, sent=sent)
            self._describe(close, picture, sent)
            return
        if confirmed:
            title, msg = f"{self.name}: unknown visitor", "Someone it doesn't recognise is here. Tap to watch."
        else:
            title, msg = f"{self.name}: person seen", "Their face couldn't be seen, so it may be family. Tap to watch."
        try:
            seen = self._seen_before(v)
        except Exception:
            log.exception("Couldn't check whether this person has been before")
            seen = None
        if seen:
            msg = f"{msg[:-len(' Tap to watch.')]} {seen_text(seen)} Tap to watch."
            extra.update(seen_times=seen["times"], seen_cameras=seen["cameras"])
            if seen.get("visitor"):
                extra["visitor"] = seen["visitor"]
            if seen.get("group"):
                extra["log_group"] = seen["group"]
        self.cam.add_seen("Stranger" if confirmed else "Person")
        sent = {}
        self.hub.publish(self, "stranger", title, msg, picture, extra, sent=sent)
        self._describe(close, picture, sent)

    def _describe(self, close, picture, sent):
        """The AI's description of someone it doesn't know, when the second opinion is on."""
        if close and self.hub.second.on:
            self.hub.second.ask({"close": close, "picture": picture, "camera": self.id, "camera_name": self.name,
                                 "event": {k: sent.get(k) for k in ("time", "camera", "camera_name", "title",
                                                                    "clip", "picture")}})

    def _known_event(self, name, picture, by="face"):
        self.cam.add_seen(name)
        self.carwatch.family_seen(self.now, name)
        msg = f"{name} was recognised." if by == "face" else \
            f"{name} was recognised by their build, height and clothes (face not seen)."
        self.hub.publish(self, "known_person", f"{self.name}: {name}", msg, picture,
                         {"person_name": name, "alert": False, "recognised_by": by})

    # ---- vehicles ----

    def _vehicles(self, frame, now, vehicles):
        if self.survey > 0:
            self.survey -= 1
            for o in vehicles:
                if not any(iou(p["box"], o["box"]) >= 0.4 for p in self.parked):
                    sig = facemod.vehicle_signature(frame, o["box"])
                    p = {"box": o["box"], "sig": sig, "last": now, "misses": 0}
                    self._mark_mine(p, frame, sig)
                    self.parked.append(p)
            self.candidates.clear()
            return
        matched = set()
        for o in vehicles:
            box = o["box"]
            p = next((p for p in self.parked if iou(p["box"], box) >= 0.4), None)
            if p is not None:
                p["last"], p["misses"], p["box"] = now, 0, box
                matched.add(id(p))
                if p.get("mine"):
                    self._mine_seen(p, frame, now, box)
                lg = p.get("log")
                if lg and not lg["read"] and lg["tries"] < PLATE_TRIES and now >= lg["next"]:
                    self._read_plate(lg, frame, box, now)
                self._check_parked(p, frame, now)
                continue
            c = next((c for c in self.candidates if iou(c["box"], box) >= 0.3), None)
            if c is None:
                self.candidates.append({"box": box, "prev": box, "first": now, "last": now, "hits": 1})
            else:
                c["prev"], c["box"], c["last"] = c["box"], box, now
                c["hits"] += 1
                if c["hits"] == 2 and self.hub.vehicle_pass_listeners:
                    # Its colours and a picture, in case it drives past without stopping.
                    c["sig"] = facemod.vehicle_signature(frame, box)
                    c["crop"] = facemod.box_crop(frame, box)
        for p in list(self.parked):
            if id(p) in matched:
                continue
            p["misses"] += 1
            if p["misses"] >= 4 and now - p["last"] >= 8:
                if p.get("mine") and not self._mine_gone(p, frame, now):
                    continue    # still there: only hard to make out
                self.parked.remove(p)
                self.departed.append({"box": p["box"], "sig": p["sig"], "time": now, "was": p})
        for c in list(self.candidates):
            if now - c["last"] > 6:
                self.candidates.remove(c)  # drove past
                if c.get("sig") is not None:
                    self.hub.vehicle_passed(self, c)
                continue
            still = iou(c["prev"], c["box"]) >= 0.6
            if c["hits"] >= 3 and now - c["first"] >= 2.5 and still:
                self.candidates.remove(c)
                self._vehicle_stopped(frame, now, c["box"])
        if any(self._pending(p) for p in self.parked):
            self._park_check = now + PARK_CHECK

    def _pending(self, p):
        """Is there still something to do for this parked vehicle?"""
        lg = p.get("log")
        if lg and not lg["read"] and lg["tries"] < PLATE_TRIES:
            return True
        return bool(p.get("unknown")) and not p.get("alerted") and p.get("wait", 0) > 0

    def _vehicle_stopped(self, frame, now, box):
        sig = facemod.vehicle_signature(frame, box)
        parked = {"box": box, "sig": sig, "last": now, "misses": 0, "since": now}
        self.parked.append(parked)
        for d in list(self.departed):
            if now - d["time"] < 900 and iou(d["box"], box) >= 0.3 and facemod.vehicle_likeness(d["sig"], sig) >= 0.8:
                # The same vehicle, lost for a moment: carry on where it was.
                was = d.get("was") or {}
                for k in ("since", "unknown", "alerted", "wait", "log", "plate", "plate_sure", "ours", "watched",
                          "looked", "info", "mine", "origin", "look", "look_night", "moved_alerted"):
                    if k in was:
                        parked[k] = was[k]
                self.departed.remove(d)
                return
        vs = self.hub.settings["vehicles"]
        car, likeness = self.hub.store.match_car(sig, facemod.CAR_MATCH[vs["strictness"]])
        self._mark_mine(parked, frame, sig, car)
        logging = self.hub.log_plates_on() and self._may_log(box, self.rules)
        if logging or vs["watch"] or (vs["enabled"] and car is None and vs["parked_minutes"] > 0):
            self._log_vehicle(parked, frame, now, box, car, logging)
        if not vs["enabled"]:
            self.cam.add_seen("Vehicle")   # so the recording shows up under Cars
            return      # only logging number plates, not alerting
        if car is not None:
            self.cam.add_seen(car["name"])
            self.hub.publish_photo(self, "vehicle", f"{self.name}: {car['name']} is here",
                                   f"{car['name']} arrived.", frame, {"boxes": [box]},
                                   {"known": True, "vehicle": car["name"], "alert": bool(vs["alert_known"])})
            return
        self.cam.add_seen("Unknown vehicle")
        self.hub.store.add_seen("vehicle", self.id, self.name, facemod.box_crop(frame, box), sig=sig)
        wait = vs["parked_minutes"]
        parked["unknown"] = True
        parked["wait"] = wait * 60
        clip = getattr(self.cam, "clip", None)
        parked["clip"] = clip.clip_id if clip is not None else None
        extra = {"known": False}
        if wait > 0:
            # Only an alert if it stays: delivery vans and drop-offs come and go.
            extra["alert"] = False
            msg = (f"A vehicle you haven't marked as yours has stopped. You'll get an alert if it's still "
                   f"there in {wait} min.")
        else:
            msg = "A vehicle you haven't marked as yours has stopped. Tap to watch."
        self.hub.publish_photo(self, "vehicle", f"{self.name}: unknown vehicle", msg, frame,
                               {"boxes": [box]}, extra)

    def _check_parked(self, p, frame, now):
        if not p.get("unknown") or p.get("alerted") or p.get("wait", 0) <= 0:
            return
        if now - p["since"] < p["wait"]:
            return
        p["alerted"] = True
        vs = self.hub.settings["vehicles"]
        if not vs["enabled"] or p.get("ours"):
            return
        mins = int(round((now - p["since"]) / 60))
        plate = platemod.pretty(p["plate"]) if p.get("plate") else None
        self.cam.add_seen("Parked vehicle")
        extra = {"known": False, "minutes": mins, "plate": plate}
        if p.get("clip"):
            extra["clip"] = p["clip"]
        info = self._vehicle_info(p)
        if info:
            extra["vehicle_info"] = info
        van = p.get("van")
        if van:
            extra["van"] = van
        self.hub.publish_photo(self, "vehicle_parked", f"{self.name}: unknown vehicle parked",
                               f"A vehicle you haven't marked as yours{f' ({plate})' if plate else ''} has been "
                               f"parked for {mins} min.{self._info_words(info)}{companymod.alert_words(van)} "
                               f"Tap to watch.", frame,
                               {"boxes": [p["box"]]}, extra)

    # ---- car tax and MOT (vehicleinfo.py) ----

    def _look_up(self, p, plate, sure):
        """A plate read clearly enough is looked up with the DVLA (and DVSA) in the background,
        so its tax and MOT are ready for the alert. Not for your own cars."""
        vi = self.hub.vehicle_info
        if sure < PLATE_LOOKUP_SURE or p.get("ours") or p.get("looked") == plate or not vi.on():
            return
        p["looked"] = plate

        def got(info, p=p, plate=plate):
            if p.get("looked") == plate and info and info.get("found"):
                p["info"] = vehicle_compact(info)
        vi.lookup_async(plate, got)

    def _vehicle_info(self, p):
        if p.get("info"):
            return p["info"]
        if p.get("plate") and self.hub.vehicle_info.on() and p.get("plate_sure", 0) >= PLATE_LOOKUP_SURE:
            return vehicle_compact(self.hub.vehicle_info.cached(p["plate"]))
        return None

    @staticmethod
    def _info_words(info):
        """' Silver Ford Focus, 2019. Not taxed.' for the alert's message."""
        if not info or not info.get("summary"):
            return ""
        warn = info.get("warnings") or []
        return (" ⚠ " + ", ".join(warn) + "." if warn else "") + " " + info["summary"]

    def on_van(self, lg, entry):
        """The writing on a parked vehicle was read and its business name checked (background)."""
        with self._lock:
            p = next((x for x in self.parked if x.get("log") is lg), None)
            if p is not None and entry:
                p["van"] = companymod.compact(entry)

    def on_plate(self, lg, plate, sure):
        """A number plate was read for a parked vehicle (from the plate reader's thread)."""
        with self._lock:
            p = next((x for x in self.parked if x.get("log") is lg), None)
            if p is None:
                p = next((d["was"] for d in self.departed if (d.get("was") or {}).get("log") is lg), None)
            if p is None or sure <= p.get("plate_sure", 0):
                return
            p["plate"], p["plate_sure"] = plate, sure
            if sure < PLATE_WATCH_SURE:
                return
            for c in self.hub.store.public()["cars"]:
                if c.get("plate") and platemod.similar(c["plate"], plate) >= PLATE_WATCH_SAME:
                    p["ours"] = True    # your own car, going by its plate
                    if not p.get("mine"):
                        p["mine"] = c.get("name") or "your car"
                        if self.frame is not None:
                            self._mine_seen(p, self.frame, self.now, p["box"])
            self._look_up(p, plate, sure)
            vs = self.hub.settings["vehicles"]
            if p.get("watched"):
                return
            w = next((w for w in vs["watch"] if platemod.similar(w["plate"], plate) >= PLATE_WATCH_SAME), None)
            if w is None:
                return
            p["watched"] = True
            self.cam.add_seen(w["name"])
            nice = platemod.pretty(w["plate"])
            extra = {"plate": nice, "watch_name": w["name"], "watch": w["id"], "alert": bool(w["alert"])}
            if p.get("clip"):
                extra["clip"] = p["clip"]
            info = self._vehicle_info(p)
            if info:
                extra["vehicle_info"] = info
            self.hub.publish_photo(self, "plate_watch", f"{self.name}: {w['name']} is here",
                                   f"{w['name']} ({nice}) has arrived.{self._info_words(info)} Tap to watch.",
                                   self.frame if self.frame is not None else np.zeros((8, 8, 3), np.uint8),
                                   {"boxes": [p["box"]]}, extra)

    def _log_vehicle(self, parked, frame, now, box, car, logging=True):
        """A sightings log entry for a vehicle that stopped on your property (logging); its
        number plate is read in the background, a few times until it's clear. Without logging,
        the plate is only read for alerts (watched plates, your own car) and not kept."""
        lg = {"id": facemod.new_id("s_") if logging else None, "read": False, "tries": 0, "next": now}
        parked["log"] = lg
        if logging:
            clip = getattr(self.cam, "clip", None)
            s = {"id": lg["id"], "time": datetime.datetime.now().isoformat(timespec="seconds"), "camera": self.id,
                 "camera_name": self.name, "clip": clip.clip_id if clip is not None else None,
                 "crop": facemod.box_crop(frame, box, max_side=480),
                 "car_id": car["id"] if car else None, "car_name": car["name"] if car else None}
            self.hub.log.submit(self.hub.log.add_vehicle, s)
        self._read_plate(lg, frame, box, now)

    def _read_plate(self, lg, frame, box, now):
        lg["tries"] += 1
        lg["next"] = now + PLATE_RETRY
        if self.hub.plates.available:
            self.hub.log.submit(self.hub.read_plate, self, lg, frame, box)

    # ---- lines, areas and parcels ----

    def _line_event(self, ln, track, frame):
        person = track["kind"] == "person"
        self.cam.add_seen(f"Crossed {ln['name']}")

        def send(family=None):
            who = family_words(family) if family else "Someone" if person else "A vehicle"
            extra = {"rule": ln["name"], "what": track["kind"], "person": person}
            if family:
                extra.update(alert=False, family=True, known_people=family)
            self.hub.publish_photo(self, "line_crossed", f"{self.name}: {ln['name']}",
                                   f"{who} crossed {ln['name']}.", frame, {"boxes": [track["box"]], "line": ln}, extra)
        self._person_rule([track["id"]] if person else None, send)

    def _loiter_event(self, ar, objs, seconds, frame):
        kind = "person" if any(o["kind"] == "person" for o in objs) else "vehicle"
        self.cam.add_seen(f"Loitering by {ar['name']}")

        def send(family=None):
            who = family_words(family) if family else "Someone" if kind == "person" else "A vehicle"
            extra = {"rule": ar["name"], "what": kind, "seconds": int(seconds), "person": kind == "person"}
            if family:
                extra.update(alert=False, family=True, known_people=family)
            self.hub.publish_photo(self, "loitering", f"{self.name}: loitering by {ar['name']}",
                                   f"{who} has been by {ar['name']} for {fmt_secs(seconds)}.", frame,
                                   {"boxes": [o["box"] for o in objs], "area": ar["points"]}, extra)
        tracks = None
        if kind == "person" and all(o["kind"] == "person" for o in objs):
            tracks = [t["id"] if t else None for t in (self.tracker.track_of(o["box"]) for o in objs)]
        self._person_rule(tracks, send)

    # ---- car security (carwatch.py) ----

    def _mark_mine(self, p, frame, sig, car=None):
        """Is this parked vehicle one of yours: marked as yours, or in a car spot you drew?"""
        if not self.hub.car_security_on(self.rules):
            return
        if car is None:
            try:
                car = self.hub.store.match_car(sig, facemod.CAR_MATCH[self.hub.settings["vehicles"]["strictness"]])[0]
            except Exception:
                car = None
        spot = carmod.spot_for(p["box"], self.rules.get("spots") or [])
        name = car["name"] if car else (spot["name"] if spot else None)
        if name:
            p["mine"] = name
            self._mine_seen(p, frame, self.now, p["box"])

    def _mine_seen(self, p, frame, now, box):
        night = nightvision_is_night(frame)
        lk = carmod.look(frame, box)
        if lk is not None:
            p["look"], p["look_night"] = lk, night
        cs = self.hub.settings["car_security"]
        if self.carwatch.check_shift(p, box, now) and cs["enabled"] and cs["moved"]:
            self._car_event("moved", p, frame, now)

    def _mine_gone(self, p, frame, now):
        """Your car hasn't been found for a few looks. Has it really gone? False if the spot
        still looks like it did (it's only hard to make out), so it stays parked."""
        night = nightvision_is_night(frame)
        if p.get("look") is not None and p.get("look_night") != night:
            # The picture has switched to or from night vision since it was last seen, so the
            # old look can't be compared. Take a new one: it was there a moment ago.
            p["look"], p["look_night"] = carmod.look(frame, p["box"]), night
            p["misses"], p["last"] = 0, now
            return False
        if p.get("look") is not None and carmod.still_there(p["look"], frame, p["box"]):
            p["misses"], p["last"] = 0, now
            return False
        cs = self.hub.settings["car_security"]
        if cs["enabled"] and cs["moved"] and self.carwatch.gone(p, now):
            self._car_event("left", p, frame, now)
        return True

    def _car_night(self, frame):
        return nightvision_is_night(frame) or not 6 <= datetime.datetime.now().hour < 22

    def _car_lingering(self, frame, now, people):
        cs = self.hub.settings["car_security"]
        if not cs["enabled"] or not cs["lingering"]:
            return
        cars = [(p["box"], p["mine"]) for p in self.parked if p.get("mine")]
        if not cars and not people:
            return
        tracked = []
        for o in people:
            t = self.tracker.track_of(o["box"])
            if t is not None:
                tracked.append((t["id"], home_box(o), o["box"]))
        homes = [(tid, hb) for tid, hb, _ in tracked]
        f = self.carwatch.people(now, homes, cars, cs)
        if f is None:
            return
        if not carmod.should_alert(cs["when"], self._car_night(frame), self.hub.nobody_home()):
            return
        f["pic"] = next((b for tid, _, b in tracked if tid == f["track"]), f["box"])
        self._car_event("lingering", f, frame, now)

    def _car_event(self, kind, f, frame, now):
        """kind: lingering (f from CarWatch.people) or moved / left (f: the parked car)."""
        cs = self.hub.settings["car_security"]
        car = f.get("car") if kind == "lingering" else f.get("mine")
        near = kind == "left" and now - self.carwatch.last_near < carmod.NEAR_RECENT
        title, message = carmod.words(kind, car, f.get("seconds", 0), near)
        self.cam.add_seen("Car security")
        try:
            if getattr(self.cam, "clip", None) is None and hasattr(self.cam, "record_for"):
                self.cam.record_for(60, trigger="car_security")
        except Exception:
            log.exception("[%s] Couldn't start recording", self.id)
        box = f.get("pic") or f.get("box")
        extra = {"car_event": kind, "car": car, "vehicle": car}
        if kind == "lingering":
            extra.update(person=True, what="person", seconds=int(f["seconds"]))

            def send(family=None):
                e = dict(extra)
                msg = message
                if family:
                    who = family_words(family)
                    msg = message.replace("Someone", who, 1) if who else message
                    e.update(alert=False, family=True, known_people=family)
                self.hub.publish_photo(self, "car_security", f"{self.name}: {title}", msg, frame,
                                       {"boxes": [box]}, e)
            self._person_rule([f["track"]], send)
            return
        family = self.carwatch.family_recent(now)
        wanted = carmod.should_alert(cs["when"], self._car_night(frame), self.hub.nobody_home())
        if family:
            extra.update(alert=False, family=True, known_people=[family])
            message += f" {family} was seen just before, so it's probably them."
        elif not wanted:
            extra["alert"] = False
        self.hub.publish_photo(self, "car_security", f"{self.name}: {title}", message, frame,
                               {"boxes": [box]}, extra)

    # ---- suspicious behaviour ----

    def _behaviour(self, frame, now, people, vehicles, rules):
        settings = self.hub.settings["behaviour"]
        if not settings["enabled"]:
            return
        tracked = []
        for o in people:
            t = self.tracker.track_of(o["box"])
            if t is not None:
                tracked.append((t["id"], home_box(o), o["box"]))
        if not tracked:
            return
        cars = [home_box(o) for o in vehicles] + [p["box"] for p in self.parked]
        night = nightvision_is_night(frame) or not 6 <= datetime.datetime.now().hour < 21
        for f in self.behaviour.step(frame, now, tracked, cars, rules.get("spots") or [], settings, night):
            self._suspicious_event(f, frame, now)

    def _suspicious_event(self, f, frame, now):
        title, message = behavemod.words(f)
        self.cam.add_seen(title[0].upper() + title[1:])
        try:
            if getattr(self.cam, "clip", None) is None and hasattr(self.cam, "record_for"):
                self.cam.record_for(60, trigger="suspicious")
        except Exception:
            log.exception("[%s] Couldn't start recording", self.id)
        away_only = self.hub.settings["behaviour"]["when"] == "away"

        def send(family=None):
            extra = {"behaviour": f["behaviour"], "person": True, "what": "person",
                     "rule": f["spot"]["name"] if f.get("spot") else None, "seconds": int(f["seconds"])}
            if f.get("tool"):
                extra["tool"] = f["tool"]
            who = family_words(family) if family else None
            msg = message.replace("Someone", who, 1) if who else message
            if family:
                extra.update(alert=False, family=True, known_people=family)
            elif away_only and self.hub.someone_home():
                extra["alert"] = False
            self.hub.publish_photo(self, "suspicious", f"{self.name}: {title}", msg, frame,
                                   {"boxes": [f["box"]]}, extra)
        self._person_rule([f["track"]], send)

    # ---- family stay quiet (faces.only_unknown) ----

    def _person_rule(self, tracks, send):
        """A line or loitering alert about people. With "only alert for people it doesn't
        recognise" on, it waits for the face check: family is quiet, anyone else alerts."""
        if not tracks or None in tracks or not self.hub.only_unknown():
            send()
            return
        wait = self.hub.settings["faces"]["wait_seconds"] + 3
        self.held.append({"tracks": tracks, "send": send, "until": self.now + wait})
        self._release(self.now)

    def _release(self, now):
        """Sends the held line and loitering alerts whose people are known (quietly), or are
        clearly not family, or have waited long enough."""
        if not self.held:
            return
        v = self.visit
        keep = []
        for h in self.held:
            trs = [v["tracks"].get(t) if v is not None else None for t in h["tracks"]]
            names = [tr["known"] if tr else None for tr in trs]
            if all(names):
                h["send"](sorted(set(names)))
            elif any(tr and tr["unknown_faces"] for tr in trs) or (v is not None and v["decided"]) \
                    or now >= h["until"]:
                h["send"]()
            else:
                keep.append(h)
        self.held = keep

    def _note_taker(self, frame, now, area):
        """Someone is at the doorstep while a parcel waits: keep a picture of them, in case they
        take it. The person closest to the doorstep, and their recording."""
        boxes = self.last_people_boxes
        if not boxes or now - self.last_people > 2:
            return
        cx = sum(p[0] for p in area) / len(area)
        cy = sum(p[1] for p in area) / len(area)
        box = min(boxes, key=lambda b: ((b[0] + b[2]) / 2 - cx) ** 2 + (b[3] - cy) ** 2)
        clip = getattr(self.cam, "clip", None)
        t = self.taker
        if t is None or now - t["last"] > 60:
            t = self.taker = {"first": now, "frame": None, "box": None, "size": 0.0, "clip": None}
        t["last"] = now
        if clip is not None and t["clip"] is None:
            t["clip"] = clip.clip_id
        size = (box[2] - box[0]) * (box[3] - box[1])
        # Keep the biggest (closest, clearest) look at them, but always a recent one.
        if t["frame"] is None or size >= t["size"] * 0.8 or now - t["at"] > 20:
            t.update(frame=frame.copy(), box=box, size=size, at=now)

    def _who_took(self, since):
        """Family recognised in the visit when the parcel went: their names, and the best close
        up of the person (a face, else a head, else nothing)."""
        v = self.visit
        if v is None or v["last"] < since - 5:
            return [], None
        names = sorted(v["known"])
        close = None
        if names:
            faces = [tr["face"] for tr in v["tracks"].values() if tr.get("face") and tr.get("known")]
            if faces:
                close = max(faces, key=lambda f: f["size"])["crop"]
        if close is None and v.get("best"):
            close = v["best"]["crop"]
        if close is None:
            faces = [tr["face"] for tr in v["tracks"].values() if tr.get("face")]
            if faces:
                close = max(faces, key=lambda f: f["size"])["crop"]
        if close is None:
            heads = [o["head"] for tr in v["tracks"].values() for o in tr["bodies"] if o.get("head")]
            close = max(heads, key=len, default=None)
        return names, close

    def _parcel_event(self, result, frame, area, now=None):
        if result == "arrived":
            self.cam.add_seen("Parcel")
            self.parcel.since = datetime.datetime.now().isoformat(timespec="seconds")
            self.taker = None
            parcel, path = self.parcel, self._parcel_path

            def saved(name):
                parcel.picture = name
                parcel.save(path)

            parcel.save(path)
            message, extra = "Something was left on the doorstep. Tap to see.", {}
            # Which order it probably is, from your delivery emails (mailorders.py), when turned on.
            orders = getattr(getattr(self.hub, "hub", None), "mail_orders", None)
            guess = orders.for_alert() if orders is not None else None
            if guess:
                message = f"{guess['text']} Tap to see."
                extra = {"order": guess, "order_text": guess["text"]}
            self.hub.publish_photo(self, "parcel_arrived", f"{self.name}: parcel delivered",
                                   message, frame, {"area": area}, extra, on_done=saved)
            return
        ParcelWatch.forget(self._parcel_path)
        ps = self.hub.settings["parcels"]
        away = not self.hub.someone_home()
        t, self.taker = self.taker, None
        if t is not None and now is not None and now - t["last"] > TAKER_KEEP:
            t = None
        names, close = self._who_took(t["first"] if t else (now or 0))
        family = bool(names) and ps["family_quiet"]
        if t is not None and t["frame"] is not None:
            picture = draw(t["frame"], boxes=[t["box"]], area=area)
            if close is None:
                close = facemod.box_crop(t["frame"], t["box"], max_side=480)
        else:
            picture = draw(frame, area=area)
        taker_pic = self.hub.store.put_pic(close, "e") if close else None
        extra = {"away": away, "person": True, "taken_by": names[0] if names else None,
                 "taken_by_family": bool(names),
                 "taker_pic": f"/api/smart/pics/{taker_pic}" if taker_pic else None}
        if t is not None and t.get("clip"):
            extra["clip"] = t["clip"]
        who = " and ".join(names)
        if names:
            title = f"{self.name}: {who} took the parcel in"
            msg = f"{who} picked up the parcel from the doorstep."
        elif away:
            title = f"{self.name}: parcel taken"
            msg = "The parcel on the doorstep was taken while nobody was home. Tap to see who."
        else:
            title = f"{self.name}: parcel taken"
            msg = "The parcel on the doorstep was taken by someone who wasn't recognised. Tap to see who."
        extra["alert"] = not family and (ps["taken"] == "always" or away)
        self.cam.add_seen(f"Parcel taken by {who}" if names else "Parcel taken")
        self.hub.publish(self, "parcel_taken", title, msg, with_inset(picture, close), extra)

    def parcel_status(self):
        with self._lock:
            return self.parcel.status()

    def people_now(self, now=None):
        """Is someone in view right now? {"seconds": since they were last seen, "names": who
        they are, if recognised} or None (for Ask Alexa's "is anyone outside?")."""
        now = time.monotonic() if now is None else now
        with self._lock:
            if not self.last_counted or now - self.last_counted > PEOPLE_NOW_SECONDS:
                return None
            v = self.visit
            names = sorted(v["known"]) if v is not None and now - v["last"] <= PEOPLE_NOW_SECONDS else []
            return {"seconds": max(0.0, now - self.last_counted), "names": names}

    def clear_parcel(self):
        with self._lock:
            self.parcel.clear()
            self.taker = None
            ParcelWatch.forget(self._parcel_path)


def family_words(names):
    names = list(names or [])
    if not names:
        return "Someone"
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _same_visit(vis, key, camera, when):
    """True when this visitor's latest visit already includes this one: the same visit key, or
    the same walk just seen on another camera (which will be added to it, not counted again)."""
    return visitmod.one_walk(vis["visits"][-1] if vis.get("visits") else None, key, camera, when)


def seen_text(seen):
    """'Seen 3 times this week, also on Front Door.' for an alert."""
    if not seen:
        return ""
    n = seen.get("times") or 0
    who = seen.get("label")
    parts = []
    if n >= 2:
        parts.append(f"{who + ' has been' if who else 'Seen'} {'twice' if n == 2 else f'{n} times'} this week")
    elif who:
        parts.append(f"Looks like {who}")
    el = seen.get("elsewhere")
    if el:
        cam, mins = el
        parts.append(f"{'also ' if parts else 'Also '}on {cam} {'just now' if mins < 1 else f'{mins} min ago'}")
    else:
        others = [c for c in seen.get("cameras") or [] if c != seen.get("here")]
        if others and n >= 2:
            parts.append(f"also seen on {', '.join(others[:2])}")
    if not parts:
        return ""
    return ", ".join(parts) + "."


def fmt_secs(s):
    s = int(s)
    if s < 90:
        return f"{s} seconds"
    return f"{round(s / 60)} minutes"


def draw(frame, boxes=(), line=None, area=None, max_w=1600):
    """A copy of the picture with what was seen marked on it, as a JPEG."""
    if frame is None:
        return None
    img = frame.copy()
    h, w = img.shape[:2]
    s = min(1.0, max_w / w)
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)))
        h, w = img.shape[:2]
    t = max(2, w // 400)
    if area:
        pts = np.array([[int(x * w), int(y * h)] for x, y in area], np.int32)
        cv2.polylines(img, [pts], True, (255, 180, 60), t)
    if line:
        a = (int(line["a"][0] * w), int(line["a"][1] * h))
        b = (int(line["b"][0] * w), int(line["b"][1] * h))
        cv2.line(img, a, b, (255, 180, 60), t)
    for x1, y1, x2, y2 in boxes or []:
        cv2.rectangle(img, (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h)), (0, 200, 255), t)
    return facemod.jpeg(img, 88)


def with_inset(picture_jpeg, inset_jpeg, share=0.42):
    """The alert picture with a close-up (their face, or head and shoulders) in the top right
    corner, so a phone notification shows who it is and not just a small figure in a big view."""
    if not picture_jpeg or not inset_jpeg:
        return picture_jpeg
    img = facemod.decode_image(picture_jpeg)
    face = facemod.decode_image(inset_jpeg)
    if img is None or face is None:
        return picture_jpeg
    h, w = img.shape[:2]
    side = int(h * share)
    if side < 32:
        return picture_jpeg
    fh, fw = face.shape[:2]
    s = side / max(fh, fw)
    face = cv2.resize(face, (max(1, int(fw * s)), max(1, int(fh * s))),
                      interpolation=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA)
    fh, fw = face.shape[:2]
    m, t = max(6, w // 160), max(2, w // 400)
    x, y = w - fw - m, m
    cv2.rectangle(img, (x - t, y - t), (x + fw + t - 1, y + fh + t - 1), (255, 255, 255), -1)
    img[y:y + fh, x:x + fw] = face
    return facemod.jpeg(img, 90) or picture_jpeg


# ---- the whole PC ----------------------------------------------------------------------

class SmartHub:
    ACTIVITY_KEEP = 150

    def __init__(self, hub, engine=None, start_worker=True, body_engine=None, plate_reader=None):
        self.hub = hub
        self.config = hub.config
        self.events = hub.events
        self.threaded = start_worker
        # A closer look at animals and at what people carry (objects.py), loaded when first used.
        from . import objects as objmod
        self.objects = objmod.shared()
        folder = os.path.join(os.path.dirname(self.config.path), "smart")
        self.folder = folder
        self.store = facemod.KnownStore(folder)
        self.engine = engine if engine is not None else facemod.FaceEngine()
        self.body_engine = body_engine if body_engine is not None else bodymod.BodyEngine()
        self.visitors = visitmod.VisitorStore(folder, self.store)
        self.questions = learnmod.QuestionStore(folder, self.store)
        # Matching levels tuned on your own answers, and the weekly accuracy score (tuning.py).
        self.tuning = tunemod.Tuning(folder)
        self.questions.on_answer = self._question_answered
        self.plates = plate_reader if plate_reader is not None else platemod.PlateReader()
        self.log = logmod.SightingLog(folder, self.store, threaded=start_worker)
        # Car tax and MOT for plates read (vehicleinfo.py): off until a DVLA key is entered.
        self.vehicle_info = VehicleInfo(self.config, folder, threaded=start_worker)
        # Business names on vans, checked on Companies House (companies.py): off until a key.
        self.companies = companymod.Companies(self.config, folder)
        self.van_reader = None
        self._heights_path = os.path.join(folder, "heights.json")
        self.heights = {}
        try:
            with open(self._heights_path, encoding="utf-8") as f:
                self.heights = {k: bodymod.HeightModel(v) for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError):
            pass
        self._last_tidy = 0.0
        self._lock = threading.RLock()
        self.watchers = {}
        self.activity = collections.deque(maxlen=self.ACTIVITY_KEEP)
        # Called with (watcher, sig, crop, plate, known) when a vehicle drives past without
        # stopping (routine.py looks for the same one passing again and again).
        self.vehicle_pass_listeners = []
        self._log_path = os.path.join(folder, "activity.jsonl")
        self._load_activity()
        self._ensure_section()
        # A light on unknown people at night, and the AI's second opinion (spotlight.py, secondlook.py).
        self.spotlight = spotmod.Spotlight(self)
        self.second = secondmod.SecondOpinion(self, threaded=start_worker)
        self._jobs = queue.Queue(maxsize=3)
        self.face_cost = 0.0    # seconds a face check usually takes on this PC (smoothed)
        self._photo_jobs = queue.Queue(maxsize=10)
        self._photo_thread = None
        if start_worker:
            threading.Thread(target=self._work, name="smart-faces", daemon=True).start()
            # After an update to a better face model: the family's saved faces are worked out
            # again with it (a few seconds), so they're still known.
            threading.Thread(target=self._upgrade_faces, name="smart-face-upgrade", daemon=True).start()
        else:
            self._upgrade_faces()

    def _upgrade_faces(self):
        try:
            self.store.upgrade_faces(self.engine)
        except Exception:
            log.exception("Couldn't work out the saved faces again with the new face model")
        try:
            self.store.tag_faces()
        except Exception:
            log.exception("Couldn't sort the saved faces by light and angle")

    # ---- settings ----

    def _ensure_section(self):
        cur = self.config.data.get("smart")
        cur = cur if isinstance(cur, dict) else {}
        merged = copy.deepcopy(DEFAULT_SMART)
        for k in SECTIONS:
            if isinstance(cur.get(k), dict):
                merged = clean_settings({k: cur[k]}, merged)
        cams = cur.get("cameras") if isinstance(cur.get("cameras"), dict) else {}
        merged["cameras"] = {str(k): clean_camera(v) for k, v in cams.items()}
        self.config.data["smart"] = merged
        self.log.days = merged["log"]["days"]

    @property
    def settings(self):
        return self.config.data["smart"]

    def camera_settings(self, cam_id):
        return self.settings["cameras"].get(cam_id) or DEFAULT_CAMERA_SMART

    def update_settings(self, body):
        with self._lock:
            new = clean_settings(body, self.settings)
            self.config.data["smart"] = new
            self.config.save()
            if new["log"]["days"] < self.log.days:
                self.log.submit(self.log.tidy, new["log"]["days"])
            self.log.days = new["log"]["days"]
            return new

    def update_camera(self, cam_id, body):
        with self._lock:
            cleaned = clean_camera(body)
            self.settings["cameras"][cam_id] = cleaned
            self.config.save()
            return cleaned

    def faces_on(self):
        return bool(self.settings["faces"]["enabled"]) and self.engine.available

    def bodies_on(self):
        """Knowing family by build, height and clothes. Builds on face recognition, which is
        how it learns who is who."""
        return self.faces_on() and bool(self.settings["bodies"]["enabled"]) and self.body_engine.available

    def only_unknown(self):
        """Line and loitering alerts about people wait for the face check, and stay quiet for
        family, like the "person seen" alert does."""
        return self.faces_on() and bool(self.settings["faces"].get("only_unknown", True)) \
            and self.store.has_people

    def family_in_picture(self, jpeg):
        """The name of someone in the family whose face is clear in this picture, or None.
        Used for the Ring doorbell's own motion alerts."""
        if not jpeg or not self.only_unknown():
            return None
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        f = self.engine.largest_face(img)
        if f is None or f["size"] < facemod.MIN_FACE_PX or f.get("score", 1) < 0.85:
            return None
        who, _ = self.store.match_face(f["feature"], self.face_threshold())
        return who["name"] if who else None

    def seen_before(self, sighting, key=None):
        """Has this unrecognised person been before? Uses visitor memory when it's on, otherwise
        the Who's been log. sighting: {"faces", "bodies", "camera", "camera_name", "time"}.
        Returns {"times" (this week, counting this visit), "cameras", "elsewhere", "label",
        "visitor" or "group", "here"} when they have been seen before, else None."""
        when = sighting.get("time") or datetime.datetime.now().isoformat(timespec="seconds")
        cam = sighting.get("camera")
        if self.visitors_on():
            vis = self.visitors.match(sighting, self.settings["visitors"]["strictness"], when)
            if vis is None or not vis.get("visits"):
                return None
            n = self.visitors.visits_within(vis, 7)
            if not _same_visit(vis, key, cam, when):
                n += 1
            return {"times": n, "cameras": self.visitors.cameras(vis), "label": vis.get("label") or None,
                    "elsewhere": self.visitors.seen_elsewhere(vis, cam, when), "visitor": vis["id"],
                    "here": sighting.get("camera_name")}
        if self.log_people_on():
            face = (sighting.get("faces") or [None])[0]
            b = next((x for x in sighting.get("bodies") or [] if x.get("feature") is not None), None)
            grp = self.log.find_person(face, b["feature"] if b else None, b.get("clothes") if b else None,
                                       bool(b.get("night")) if b else False, when, cam)
            if not grp:
                return None
            n, cams = self.log.seen_lately(grp, 7)
            last = self.log.search(group=grp, limit=1)
            elsewhere = None
            if last and bodymod.handover(last[0]["time"], last[0]["camera"], when, cam):
                a = datetime.datetime.fromisoformat(last[0]["time"])
                b2 = datetime.datetime.fromisoformat(when)
                elsewhere = (last[0]["camera_name"] or "another camera", max(0, round((b2 - a).total_seconds() / 60)))
            else:
                n += 1      # this visit isn't in the log yet
            name = self.log.who_name(grp)
            return {"times": n, "cameras": cams, "label": name, "elsewhere": elsewhere, "group": grp,
                    "here": sighting.get("camera_name")}
        return None

    def ring_look(self, jpeg, camera, camera_name, when, key):
        """Who is in a Ring doorbell picture: {"family": name} for family (by face), or for anyone
        else {"sighting": what was seen, "seen": seen_before(...), "visitor": remembered visitor}.
        Someone not recognised is remembered as a visitor (when visitor memory is on), so the same
        stranger is matched between the doorbell and the other cameras, and across days.
        None when nobody can be made out, or faces are off."""
        if not jpeg or not self.faces_on():
            return None
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        when = when.isoformat(timespec="seconds") if hasattr(when, "isoformat") else str(when)
        s = {"faces": [], "bodies": [], "camera": camera, "camera_name": camera_name, "time": when, "clip": None}
        f = self.engine.largest_face(img) if self.engine.available else None
        if f is not None and f["size"] >= facemod.MIN_FACE_PX * 0.8:
            who, _ = self.store.match_face(f["feature"], self.face_threshold())
            if who is not None:
                return {"family": who.get("name"), "person_id": who["id"], "face": f}
            s["faces"].append(f["feature"])
            s["face_crop"] = f["crop"]
        box = None
        detector = getattr(self.hub, "detector", None)
        if self.body_engine.available and getattr(detector, "available", False):
            people = [o for o in detector.detect_objects(img, 0.5, 0.35) if o[0] == "person"]
            if people:
                _, _, box = max(people, key=lambda o: (o[2][2] - o[2][0]) * (o[2][3] - o[2][1]))
                obs = self.body_engine.describe(img, box)
                if obs is not None:
                    s["bodies"].append({"feature": obs["feature"], "clothes": obs.get("clothes"),
                                        "night": bool(obs.get("night"))})
                    s["body_crop"] = obs.get("crop")
                    s["head_crop"] = obs.get("head")
        if not s["faces"] and not s["bodies"]:
            return None
        out = {"sighting": s, "face": f, "box": box, "seen": None, "visitor": None}
        try:
            out["seen"] = self.seen_before(s, key)
            if self.visitors_on():
                vis, _ = self.visitors.record(s, self.settings["visitors"]["strictness"], key, when)
                out["visitor"] = vis
        except Exception:
            log.exception("Couldn't match the doorbell visitor with earlier visits")
        return out

    def visitors_on(self):
        return self.faces_on() and bool(self.settings["visitors"]["enabled"])

    def log_people_on(self):
        """Logging people seen. Builds on face recognition, which follows each visit."""
        return self.faces_on() and bool(self.settings["log"]["people"])

    def plates_in_clip(self, clip_id, most=3):
        """Number plates read in a recording: from its alerts and from the Who's been log."""
        out = []
        with self._lock:
            acts = [a for a in self.activity if a.get("clip") == clip_id and a.get("plate")]
        for a in acts:
            out.append(a["plate"])
        try:
            for e in self.log.for_clips([clip_id]):
                if e.get("plate") and (e.get("plate_sure") or 1) >= PLATE_LOOKUP_SURE:
                    out.append(e["plate"])
        except Exception:
            log.exception("Couldn't read the Who's been log for a recording")
        seen, plates = set(), []
        for x in out:
            c = platemod.clean(x)
            if len(c) >= 2 and c not in seen:
                seen.add(c)
                plates.append(c)
        return plates[:most]

    def log_plates_on(self):
        return bool(self.settings["log"]["plates"])

    def read_plate(self, watcher, lg, frame, box):
        """Reads a stopped vehicle's number plate from a full quality picture (background job).
        In the dark, the last few pictures are lined up and averaged first: the vehicle is
        standing still, so its plate stays put while the grain changes (nightvision.stack)."""
        img = watcher.cam.hires_frame() if hasattr(watcher.cam, "hires_frame") else None
        if img is None:
            img = frame
        elif hasattr(watcher.cam, "hires_burst") and (nightvision.is_night(img) or nightvision.is_dark(img)):
            stacked = nightvision.stack(watcher.cam.hires_burst())
            if stacked is not None and stacked.shape == img.shape:
                img = stacked
        H, W = img.shape[:2]
        x1, y1, x2, y2 = box
        pw, ph = (x2 - x1) * 0.1, (y2 - y1) * 0.1
        a, b = int(max(0.0, x1 - pw) * W), int(max(0.0, y1 - ph) * H)
        c, d = int(min(1.0, x2 + pw) * W), int(min(1.0, y2 + ph) * H)
        if c - a < 32 or d - b < 32:
            return
        crop = img[b:d, a:c]
        found = self.plates.read(crop)
        self._read_van(watcher, lg, crop, found)
        if not found:
            return
        if lg.get("id"):
            px1, py1, px2, py2 = (int(v) for v in found["box"])
            mx, my = int((px2 - px1) * 0.15), int((py2 - py1) * 0.4)
            plate_img = crop[max(0, py1 - my):py2 + my, max(0, px1 - mx):px2 + mx]
            cars = [c for c in self.store.public()["cars"] if c.get("plate")]
            self.log.set_plate(lg["id"], found["plate"], found["sure"],
                               facemod.jpeg(plate_img, 90) if plate_img.size else None, cars)
        if found["sure"] >= PLATE_CLEAR:
            lg["read"] = True
        watcher.on_plate(lg, platemod.clean(found["plate"]), float(found["sure"]))

    def _read_van(self, watcher, lg, crop, found):
        """The writing on a stopped vehicle (a van's business name, phone, website), read once on
        this PC; the name is checked on Companies House (companies.py)."""
        if lg.get("van_done") or not self.companies.reading_vans():
            return
        lg["van_tries"] = lg.get("van_tries", 0) + 1
        lg["van_done"] = lg["van_tries"] >= 3
        try:
            if self.van_reader is None:
                self.van_reader = companymod.VanReader(self.plates)
            lines = self.van_reader.read(crop)
            if not lines:
                return
            lg["van_done"] = True
            clip = getattr(watcher.cam, "clip", None)
            entry = self.companies.van_seen(lines, plate=platemod.clean(found["plate"]) if found else None,
                                            clip=clip.clip_id if clip is not None else None,
                                            sighting=lg.get("id"), camera=watcher.id)
            if entry:
                watcher.on_van(lg, entry)
        except Exception:
            log.exception("Couldn't read the writing on a vehicle")

    # ---- heights and tidying ----

    def heights_for(self, cam_id):
        m = self.heights.get(cam_id)
        if m is None:
            m = self.heights[cam_id] = bodymod.HeightModel()
        return m

    def visit_ended(self, cam_id):
        try:
            with open(self._heights_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({k: m.data() for k, m in self.heights.items()}, f)
            os.replace(self._heights_path + ".tmp", self._heights_path)
        except (OSError, RuntimeError):   # RuntimeError: another camera added a height meanwhile
            pass
        now = datetime.datetime.now().timestamp()
        if now - self._last_tidy > 3600:
            self._last_tidy = now
            self.visitors.forget_old(self.settings["visitors"]["forget_days"])

    def nobody_home(self):
        """Known to be empty: set to Away, or every phone sharing its location is out. Not
        when no phone has been set up, since then nobody can tell."""
        pr = getattr(self.hub, "presence", None)
        try:
            st = pr.state() if pr is not None else None
        except Exception:
            return False
        return bool(st) and st["where"] == "away" and (st["mode"] == "away" or bool(st.get("phones")))

    def car_security_on(self, rules):
        """Watching over your cars: on, and you have a car marked as yours or a car spot drawn."""
        cs = self.settings.get("car_security") or {}
        if not cs.get("enabled") or not (cs.get("lingering") or cs.get("moved")):
            return False
        if any(s.get("kind") == "car" for s in (rules or {}).get("spots") or []):
            return True
        try:
            return bool(self.store.known["cars"])
        except Exception:
            return False

    def someone_home(self):
        pr = getattr(self.hub, "presence", None)
        try:
            return pr is not None and pr.state()["where"] == "home"
        except Exception:
            return False

    # ---- cameras ----

    def watcher(self, cam):
        w = CameraWatcher(self, cam)
        self.watchers[cam.id] = w
        try:
            cam.tuning = self.tuning     # learnt "not a person" spots and detector level
        except AttributeError:
            pass
        return w

    # ---- matching levels, tuned on your answers (tuning.py) ----

    def face_threshold(self):
        base = facemod.FACE_MATCH.get(self.settings["faces"].get("strictness"), facemod.FACE_MATCH["normal"])
        if not self.settings["faces"].get("tuned", True):
            return base
        return round(base + self.tuning.face_offset(base), 3)

    def body_threshold(self):
        base = bodymod.BODY_MATCH.get(self.settings["bodies"].get("strictness"), bodymod.BODY_MATCH["normal"])
        if not self.settings["faces"].get("tuned", True):
            return base
        return round(base + self.tuning.body_offset(base), 3)

    # ---- events ----

    def vehicle_passed(self, watcher, c):
        """A vehicle drove past without stopping: tell anything listening (not your own cars)."""
        try:
            known = self.store.match_car(c["sig"], facemod.CAR_MATCH[self.settings["vehicles"]["strictness"]])[0]
        except Exception:
            known = None
        for fn in list(self.vehicle_pass_listeners):
            try:
                fn(watcher, c["sig"], c.get("crop"), None, known is not None)
            except Exception:
                log.exception("Vehicle pass listener failed")

    def tag_event(self, event):
        """While faces are being recognised, the ordinary "person seen" alert waits for the face
        check, which sends "stranger" instead (or nothing for family)."""
        if not self.faces_on():
            return event
        t = event.get("type")
        if (t == "person" or (t == "clip_started" and event.get("person"))) and "alert" not in event:
            event["alert"] = False
            event["held"] = "face check"
        return event

    def publish(self, watcher, kind, title, message, picture_jpeg, extra, sent=None):
        """sent: a dict the event is copied into (to find it again later)."""
        name = self.store.put_pic(picture_jpeg, "e") if picture_jpeg else None
        event = {"type": kind, "smart": True, "camera": watcher.id, "camera_name": watcher.name,
                 "time": datetime.datetime.now().isoformat(timespec="seconds"),
                 "title": title, "message": message,
                 "picture": f"/api/smart/pics/{name}" if name else None}
        clip = getattr(watcher.cam, "clip", None)
        if clip is not None:
            event["clip"] = clip.clip_id
        event.update(extra or {})
        log.info("[%s] %s", watcher.id, title)
        self.events.publish(event)
        self.remember(event)
        self.store.prune_event_pics()
        if sent is not None:
            sent.update(event)
        return name

    # ---- answers that teach it, and the AI's second opinion ----

    def _question_answered(self, q, answer, target_id=None):
        """An "Is this ...?" answer is also an example for tuning the face matching level."""
        try:
            self.tuning.record("face", answer == "yes", score=q.get("likeness"), camera=q.get("camera"),
                               source="question")
            like = q.get("target_like")
            if answer == "other" and like is not None and like > -1:
                self.tuning.record("face", True, score=like, camera=q.get("camera"), source="question")
        except (OSError, ValueError):
            log.exception("Couldn't keep that answer for tuning")

    # ---- the review screen: right person, wrong person, not a person ----

    def review(self, days=7):
        items, n = self.log.to_review(days)
        return {"items": items, "waiting": n, "people": [{"id": p["id"], "name": p["name"]} for p in self.store.known["people"]],
                "tuning": self.tuning_status()}

    def tuning_status(self):
        fb = facemod.FACE_MATCH.get(self.settings["faces"].get("strictness"), facemod.FACE_MATCH["normal"])
        bb = bodymod.BODY_MATCH.get(self.settings["bodies"].get("strictness"), bodymod.BODY_MATCH["normal"])
        st = self.tuning.status(fb, bb, list(self.hub.cameras))
        st["on"] = bool(self.settings["faces"].get("tuned", True))
        for cam_id, c in st["cameras"].items():
            cam = self.hub.cameras.get(cam_id)
            base = float(((getattr(cam, "cfg", None) or {}).get("motion") or {}).get("person_confidence", 0.5))
            c["name"] = (getattr(cam, "cfg", None) or {}).get("name") or cam_id
            c["extra_sure"] = round(self.tuning.person_level(cam_id, base) - base, 3)
        return st

    def review_answer(self, sid, answer, target_id=None, name=None):
        """answer: "right" (it got them right), "wrong" (it was target_id, a new person called
        name, or a stranger when neither is given) or "not_person". Teaches recognition and
        tunes the matching levels. Returns a sentence saying what was learnt."""
        if answer not in ("right", "wrong", "not_person"):
            raise ValueError("Answer right, wrong or not_person")
        e = self.log.raw(sid)
        if e is None:
            raise KeyError("That sighting has gone")
        store, t = self.store, self.tuning
        cam, box, conf = e.get("camera"), e.get("box"), e.get("conf")
        if answer == "not_person":
            t.record("person", False, camera=cam, conf=conf, box=box)
            self.log.delete(sid)
            where = "there" if box else "on that camera"
            return f"Thanks. Shapes like that {where} won't count as a person now."
        t.record("person", True, camera=cam, conf=conf, box=box)
        face, body = e.get("face"), e.get("body")
        grp = e.get("grp") or ""
        said_id = grp[2:] if grp.startswith("p:") else None
        said = store.find_person(said_id) if said_id else None
        pic = self.log.pic_bytes(e.get("pic")) if face is not None else None
        obs = {"feature": body, "clothes": e.get("clothes"), "night": bool(e.get("night"))} if body is not None else None
        look = {"night": bool(e.get("night"))} if e.get("night") is not None else None

        def face_like(p):
            feats = [f["feature"] for f in p.get("faces") or []]
            return facemod.best_like(feats, facemod.unit(face)) if feats and face is not None else None

        def body_like(p):
            samples = store.body_samples(p)
            return bodymod.likeness(obs, samples) if samples and obs is not None else None

        def learn(p):
            if face is not None:
                like = face_like(p)
                if like is not None and like > -1:
                    t.record("face", True, score=like, camera=cam)
                if like is None or like < learnmod.AUTO_NEW or store.lacks(p, look):
                    store.add_face(p["id"], face, pic, look=look)
            elif obs is not None:
                like = body_like(p)
                if like is not None:
                    t.record("body", True, score=like, camera=cam)
                store.add_body(p["id"], dict(obs))

        if answer == "right":
            if said is not None:
                learn(said)
                self.log.mark_reviewed(sid, "right")
                return f"Thanks. That was {said['name']}, and it will know them even better now."
            if face is not None:
                close, like = store.closest_face(face)
                if close is not None and like > -1:
                    t.record("face", False, score=like, camera=cam)
            elif obs is not None and store.has_bodies:
                _, like, _ = store.match_body(obs, 2.0)
                t.record("body", False, score=like, camera=cam)
            self.log.mark_reviewed(sid, "right")
            return "Thanks. Noted that it was right not to take them for family."
        # Wrong: it was someone else.
        if said is not None:
            if face is not None:
                like = face_like(said)
                if like is not None and like > -1:
                    t.record("face", False, score=like, camera=cam)
                store.add_not_face(said["id"], face)
            elif obs is not None:
                like = body_like(said)
                if like is not None:
                    t.record("body", False, score=like, camera=cam)
        target = None
        if target_id:
            target = store.find_person(target_id)
            if target is None:
                raise KeyError("Not found")
        elif name:
            target = store.add_person(name)
        if target is not None:
            learn(target)
            self.log.mark_reviewed(sid, "wrong", person_id=target["id"], person_name=target["name"])
            return f"Thanks. That was {target['name']}: it will know them from this from now on."
        self.log.mark_reviewed(sid, "stranger")
        who = said["name"] if said else "family"
        return f"Thanks. Someone like this won't be taken for {who} again."

    def face_refs(self, person, most=2):
        """Up to `most` of a person's own face photos (the ones you added first), as JPEG bytes."""
        out = []
        faces = sorted(person.get("faces") or [], key=lambda f: bool(f.get("auto")))
        for f in faces:
            path = self.store.pic_path(f.get("pic"))
            if not path:
                continue
            try:
                with open(path, "rb") as fh:
                    out.append(fh.read())
            except OSError:
                continue
            if len(out) >= most:
                break
        return out

    def second_opinion_done(self, job, out):
        """The AI's answer: shown with the question, and added to the alert as a quiet update."""
        if job.get("question"):
            self.questions.set_ai(job["question"], out)
        ev = job.get("event")
        desc = out.get("description")
        if ev and desc:
            with self._lock:
                for rec in self.activity:
                    if rec.get("time") == ev.get("time") and rec.get("camera") == ev.get("camera") \
                            and rec.get("title") == ev.get("title"):
                        rec["ai"] = desc
            name = ev.get("camera_name") or ev.get("camera")
            self.events.publish({"type": "person_described", "smart": True, "alert": False, "quiet": True,
                                 "camera": ev.get("camera"), "camera_name": name,
                                 "time": datetime.datetime.now().isoformat(timespec="seconds"),
                                 "title": f"{name}: {desc}", "message": f"AI second opinion on \"{ev.get('title')}\".",
                                 "about": ev.get("title"), "about_time": ev.get("time"),
                                 "clip": ev.get("clip"), "picture": ev.get("picture"), "description": desc})

    def remember(self, event):
        """Lists an alert under Recent smart alerts (and in the alert log)."""
        rec = {k: event.get(k) for k in ("type", "camera", "camera_name", "time", "title", "message",
                                          "picture", "clip", "alert", "rule", "person", "hour", "kind",
                                          "vehicle_ref", "plate")}
        rec = {k: v for k, v in rec.items() if v is not None or k in ("picture", "clip", "alert")}
        with self._lock:
            self.activity.appendleft(rec)
            try:
                with open(self._log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
            except OSError:
                pass

    def dismiss_activity(self, time, camera, title, undo=False):
        """Swiped away (or brought back) under Recent smart alerts. The alert stays in the log,
        and in the alert history other parts use, just not in the list."""
        found = 0
        with self._lock:
            for rec in self.activity:
                if rec.get("time") == time and rec.get("camera") == camera and rec.get("title") == title:
                    if undo:
                        rec.pop("dismissed", None)
                    else:
                        rec["dismissed"] = True
                    found += 1
            if not found:
                raise KeyError("No such alert")
            try:
                lines = [json.dumps(r) + "\n" for r in reversed(self.activity)]
                tmp = self._log_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.writelines(lines)
                os.replace(tmp, self._log_path)
            except OSError:
                pass
        return found

    def dismiss_all_activity(self):
        """Clear the whole list in one go."""
        with self._lock:
            n = 0
            for rec in self.activity:
                if not rec.get("dismissed"):
                    rec["dismissed"] = True
                    n += 1
            try:
                tmp = self._log_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.writelines(json.dumps(r) + "\n" for r in reversed(self.activity))
                os.replace(tmp, self._log_path)
            except OSError:
                pass
        return n

    def publish_photo(self, watcher, kind, title, message, frame, marks, extra, on_done=None):
        """publish, with the alert picture drawn (marks: draw's boxes/line/area) on a full quality
        photo from the camera's main stream rather than the small stream used for detection.
        That takes a moment, so it's done in the background, in order; detection never waits.
        Without the main stream (or in tests), the small picture is used straight away."""
        cam = watcher.cam
        if not getattr(cam, "stream_online", False) or not hasattr(cam, "hires_frame"):
            name = self.publish(watcher, kind, title, message, draw(frame, **marks), extra)
            if on_done is not None:
                on_done(name)
            return
        job = (watcher, kind, title, message, frame, marks, extra, on_done)
        with self._lock:
            if self._photo_thread is None or not self._photo_thread.is_alive():
                self._photo_thread = threading.Thread(target=self._photo_work, name="smart-photos", daemon=True)
                self._photo_thread.start()
        try:
            self._photo_jobs.put_nowait(job)
        except queue.Full:
            self._photo_job(*job, hires=False)

    def _photo_work(self):
        while True:
            job = self._photo_jobs.get()
            try:
                self._photo_job(*job)
            except Exception:
                log.exception("Couldn't send an alert with its photo")

    def _photo_job(self, watcher, kind, title, message, frame, marks, extra, on_done, hires=True):
        img = None
        if hires:
            try:
                img = watcher.cam.hires_frame(sharpest=True)
            except Exception:
                log.exception("Couldn't take a full quality photo")
        name = self.publish(watcher, kind, title, message, draw(img if img is not None else frame, **marks), extra)
        if on_done is not None:
            on_done(name)

    def _load_activity(self):
        try:
            with open(self._log_path, encoding="utf-8") as f:
                lines = f.readlines()[-self.ACTIVITY_KEEP:]
        except OSError:
            return
        for ln in lines:
            try:
                self.activity.appendleft(json.loads(ln))
            except ValueError:
                pass
        try:
            with open(self._log_path, "w", encoding="utf-8") as f:
                f.writelines(lines)
        except OSError:
            pass

    # ---- face checks, one at a time in the background ----

    def look_for_faces(self, watcher, visit_id, frame, looks):
        """looks: one per person, {"box", "track", "body" (may learn their body), "height",
        "pace"} (or just boxes)."""
        try:
            self._jobs.put_nowait((watcher, visit_id, frame, list(looks)))
            return True
        except queue.Full:
            return False

    def _work(self):
        while True:
            job = self._jobs.get()
            t0 = time.monotonic()
            try:
                self.run_face_job(*job)
            except Exception:
                log.exception("Face check failed")
            took = time.monotonic() - t0
            self.face_cost = took if not self.face_cost else self.face_cost * 0.7 + took * 0.3

    def run_face_job(self, watcher, visit_id, frame, looks):
        looks = [lk if isinstance(lk, dict) else {"box": lk, "track": None, "body": False} for lk in looks]
        boxes = [lk["box"] for lk in looks]
        img = None
        if hasattr(watcher.cam, "hires_frame"):
            img = watcher.cam.hires_frame(sharpest=True)
        if img is None:
            img = frame
        H, W = img.shape[:2]
        if img is not frame:
            # The full quality picture is a moment newer (or older) than the one the people were
            # found in, and people walk: find them again in it, so the crops are of them and not
            # of the hedge they were in front of a second ago.
            looks = self._realign(watcher, img, looks)
            boxes = [lk["box"] for lk in looks]
        found = []
        bodies = []
        logging_on = self.log_people_on()
        want_bodies = (self.bodies_on() or self.visitors_on() or logging_on) and self.body_engine.available
        for lk in looks:
            x1, y1, x2, y2 = lk["box"]
            if lk.get("body") and (want_bodies or logging_on) and not lk.get("lost"):
                obs = self.body_engine.describe(img, lk["box"]) if want_bodies else None
                if obs is None and logging_on:
                    # No body model (or too small to describe): still keep a picture for the log.
                    crop = bodymod.person_crop(img, lk["box"])
                    if crop is not None:
                        obs = {"feature": None, "clothes": None, "night": facemod.is_night(crop),
                               "crop": bodymod.small_jpeg(crop), "head": bodymod.head_crop(img, lk["box"])}
                if obs is not None:
                    obs["height"], obs["pace"] = lk.get("height"), lk.get("pace")
                    bodies.append((lk.get("track"), obs))
            # The head is in the top part of the person. Allow for a little movement since.
            bw, bh = x2 - x1, y2 - y1
            a, b = max(0.0, x1 - bw * 0.15), max(0.0, y1 - bh * 0.1)
            c, d = min(1.0, x2 + bw * 0.15), min(1.0, y1 + bh * 0.65)
            px1, py1, px2, py2 = int(a * W), int(b * H), int(c * W), int(d * H)
            if px2 - px1 < 16 or py2 - py1 < 16:
                continue
            head = img[py1:py2, px1:px2]
            got = self.engine.faces(head)
            sharpen = getattr(self.engine, "faces_sharpened", None)
            if sharpen is not None and (not any(f["size"] >= facemod.GOOD_FACE_PX for f in got)
                                        or nightvision.is_dark(head)):
                # Small, dark or grainy: try again on an enhanced copy, and keep what's better.
                better = sharpen(head)
                if better and (not got or max(f["score"] for f in better) > max(f["score"] for f in got)):
                    got = better
            for f in got:
                fx, fy, fw, fh = f["box"]
                f["box"] = (fx + px1, fy + py1, fw, fh)
                f["track"] = lk.get("track")
                found.append(f)
        picture = draw(img, boxes=[(f["box"][0] / W, f["box"][1] / H, (f["box"][0] + f["box"][2]) / W,
                                    (f["box"][1] + f["box"][3]) / H) for f in found] or boxes)
        watcher.on_faces(visit_id, found, picture, bodies)

    @staticmethod
    def _realign(watcher, img, looks):
        """Each person's box moved to where they are in img (the full quality picture). A box
        nobody can be matched to is marked "lost": no body or head picture is kept from it."""
        det = getattr(watcher.cam, "detector", None)
        if det is None or not getattr(det, "available", False):
            return looks
        try:
            seen = [b for k, c, b in det.detect_objects(img, 0.4, 0.99) if k == "person"]
        except Exception:
            log.exception("Couldn't look for people in the full quality picture")
            return looks
        out, used = [], set()
        for lk in looks:
            x1, y1, x2, y2 = lk["box"]
            cx, cy, h = (x1 + x2) / 2, (y1 + y2) / 2, max(0.05, y2 - y1)
            best, best_d = None, None
            for i, b in enumerate(seen):
                if i in used:
                    continue
                d = (((b[0] + b[2]) / 2 - cx) ** 2 + ((b[1] + b[3]) / 2 - cy) ** 2) ** 0.5
                if d <= max(0.12, h * 0.8) and (best_d is None or d < best_d):
                    best, best_d = i, d
            if best is None:
                out.append(dict(lk, lost=True))
            else:
                used.add(best)
                out.append(dict(lk, box=tuple(seen[best])))
        return out

    # ---- enrolling from photos and the live picture ----

    def add_photo(self, person_id, data):
        img = facemod.decode_image(data)
        if img is None:
            raise ValueError("That file isn't a picture this PC can read")
        if not self.engine.available:
            raise ValueError("Face recognition isn't installed on this PC. Reinstall A.S.D Home Security.")
        face = self.engine.largest_face(img)
        if face is None or face["size"] < facemod.MIN_FACE_PX:
            raise ValueError("No clear face found in that picture. Try one where the face is larger and facing the camera.")
        f = self.store.add_face(person_id, face["feature"], face["crop"], look=facemod.face_look(face, img))
        if f is None:
            raise KeyError("Not found")
        return f

    def add_face_from_live(self, person_id, cam_id):
        """A face photo of someone standing in front of the camera now (the full 5MP picture),
        so the photo set has faces as this camera sees them, by day and at night."""
        if self.store.find_person(person_id) is None:
            raise KeyError("Not found")
        cam = self.hub.cameras.get(cam_id)
        if cam is None:
            raise KeyError("No such camera")
        if not self.engine.available:
            raise ValueError("Face recognition isn't installed on this PC. Reinstall A.S.D Home Security.")
        img = cam.hires_frame(sharpest=True) if hasattr(cam, "hires_frame") else None
        if img is None:
            w = self.watchers.get(cam_id)
            img = w.frame if w is not None else None
        if img is None:
            raise ValueError("The camera's picture isn't ready yet")
        face = self.engine.largest_face(img)
        if face is None or face["size"] < facemod.MIN_FACE_PX:
            raise ValueError("No face is clear enough in the camera's picture right now. Stand a little "
                             "closer, facing the camera, and try again.")
        look = facemod.face_look(face, img)
        f = self.store.add_face(person_id, face["feature"], face["crop"], look=look)
        if f is None:
            raise KeyError("Not found")
        return f

    def add_car_from_live(self, car_id, cam_id):
        cam = self.hub.cameras.get(cam_id)
        if cam is None:
            raise KeyError("No such camera")
        w = self.watchers.get(cam_id)
        frame = w.frame if w is not None else None
        if frame is None:
            raise ValueError("The camera's picture isn't ready yet")
        found = [o for o in cam.detector.detect_objects(frame, 0.9, 0.35) if o[0] == "vehicle"]
        if not found:
            raise ValueError("No vehicle can be seen in the live picture right now")
        _, _, box = max(found, key=lambda o: (o[2][2] - o[2][0]) * (o[2][3] - o[2][1]))
        sig = facemod.vehicle_signature(frame, box)
        s = self.store.add_car_sample(car_id, sig, facemod.box_crop(frame, box))
        if s is None:
            raise KeyError("Not found")
        return s

    # ---- for the viewer ----

    def _light_devices(self):
        links = getattr(self.hub, "home_links", None)
        if links is None:
            return []
        return [{"id": d.get("id"), "name": d.get("name") or d.get("kind"), "kind": d.get("kind")}
                for d in links.data.get("devices") or [] if d.get("kind") in ("sonoff", "hue", "home_assistant", "tapo")]

    def _ai_sources(self):
        runner = getattr(self.hub, "agents", None)
        if runner is None:
            return []
        return [{"id": x["id"], "name": x.get("name") or x["id"]} for x in runner.section.get("sources") or []]

    def test_spotlight(self, cam_id):
        cam = self.hub.cameras.get(cam_id)
        if cam is None:
            raise KeyError("No such camera")
        self.spotlight.light(cam, reason="Try it now", test=True).join(15)
        r = self.spotlight.last_result or {}
        if not r.get("ok"):
            raise ValueError(r.get("said") or "It didn't work")
        return r

    def state(self):
        cams = {}
        for cam_id, cam in self.hub.cameras.items():
            w = self.watchers.get(cam_id)
            ptz = getattr(cam, "ptz", None)
            fol = getattr(cam, "follower", None)
            cams[cam_id] = {"name": cam.cfg.get("name") or cam_id, **copy.deepcopy(self.camera_settings(cam_id)),
                            "parcel_status": w.parcel_status() if w else None,
                            "ptz": bool(ptz is not None and ptz.available),
                            "zoom": bool(ptz is not None and ptz.available and getattr(ptz, "zoom", False)),
                            "following": fol.status() if fol is not None and ptz is not None else None}
        return {
            "settings": {k: v for k, v in copy.deepcopy(self.settings).items() if k != "cameras"},
            "faces_available": self.engine.available,
            "bodies_available": self.body_engine.available,
            "visitors": self.visitors.public(self.settings["visitors"]["days"]),
            "plates_available": self.plates.available,
            # Which models are doing the recognising (shown in Settings, checked by the build).
            "models": {"faces": getattr(self.engine, "name", None) if self.engine.available else None,
                       "plates": getattr(self.plates, "name", None) if self.plates.available else None},
            "questions": self.questions.public(),
            "review_waiting": self.log.to_review()[1] if self.log_people_on() else 0,
            "tuning": self.tuning_status(),
            "spotlight_result": self.spotlight.last_result,
            "light_devices": self._light_devices(),
            "ai_sources": self._ai_sources(),
            "log_stats": self.log.stats(),
            "detector_available": bool(getattr(self.hub.detector, "available", False)),
            "cameras": cams,
            **self.store.public(),
            "activity": [a for a in self.activity if not a.get("dismissed")][:60],
        }
