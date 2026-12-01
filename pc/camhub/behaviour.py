"""Spotting suspicious behaviour: someone trying a door handle, peering in a window, crouching
by a car, or carrying a tool or weapon at night.

All on this PC, from the people the camera already follows (smart.py's Tracker):

- Trying a door: someone standing at a door you've marked (Smart tab > Door), feet still,
  with their hands busy at it (the middle of their body changing from one look to the next)
  for a few seconds. A long stand at the door without hands moving doesn't count, so a
  visitor waiting for you to answer isn't flagged.
- Peering in a window: someone whose head is at a window you've marked, standing still for
  a few seconds. Walking past doesn't count.
- Crouching by a car: someone much shorter than they stood (or wider than tall), next to a
  vehicle (seen by the camera, or a car spot you've marked), for a few seconds.
- Carrying a tool at night: a closer look with the object model (objects.py) at anyone
  out in the dark finds a knife, a bat or a bar (taken for a bat), or scissors in their hands.

Family stay quiet (with "only alert for people it doesn't recognise"), like line and
loitering alerts. Each one is a "suspicious" smart alert (behaviour: door_handle, peering,
crouching_car, tools_night), with the photo and the recording.
"""
import copy
import queue
import threading

import cv2
import numpy as np

from . import objects as objmod

DEFAULT_BEHAVIOUR = {
    "enabled": True,
    "door_handle": True,
    "peering": True,
    "crouching": True,
    "tools": "night",           # "night", "always" or "off"
    "when": "always",           # "always", or "away": only while nobody's home
    "sensitivity": "normal",    # low, normal, high
}
# Seconds each must last, at normal sensitivity.
SECONDS = {"door_handle": 4.0, "peering": 6.0, "crouching_car": 4.0}
SCALE = {"low": 1.6, "normal": 1.0, "high": 0.6}
GAP = 3.0               # seconds a person may be lost from view without starting again
STILL = 0.06            # feet moving less than this (share of the picture) is standing still
HANDS = 9.0             # change in the middle of the body (0-255) that counts as hands moving
HANDS_LOOKS = 2         # looks with hands moving needed at a door
CROUCH = 0.68           # shorter than this share of their standing height is crouching
COOLDOWN = 90           # seconds before the same kind of alert again on the same camera
TOOL_EVERY = 2.5        # seconds between closer looks for tools
TOOL_LOOKS = 6          # closer looks per person
TOOL_SURE = 0.35
KINDS = ("door", "window", "car")
NAMES = {"door_handle": "trying a door", "peering": "looking in a window",
         "crouching_car": "crouching by a car", "tools_night": "carrying a tool"}


def clean_settings(body, current=None):
    out = copy.deepcopy(DEFAULT_BEHAVIOUR)
    out.update(current or {})
    body = body if isinstance(body, dict) else {}
    for k in ("enabled", "door_handle", "peering", "crouching"):
        if k in body:
            out[k] = bool(body[k])
    if body.get("tools") in ("night", "always", "off"):
        out["tools"] = body["tools"]
    if body.get("when") in ("always", "away"):
        out["when"] = body["when"]
    if body.get("sensitivity") in SCALE:
        out["sensitivity"] = body["sensitivity"]
    return out


def bbox(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def grow(b, left, top, right, bottom):
    w, h = b[2] - b[0], b[3] - b[1]
    return b[0] - w * left, b[1] - h * top, b[2] + w * right, b[3] + h * bottom


def within(b, p):
    return b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]


def overlaps(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def at_door(person, door):
    """Standing at the door: feet at its foot, and hands (the middle of the body) by it."""
    x1, y1, x2, y2 = person
    h = y2 - y1
    feet = ((x1 + x2) / 2, y2)
    zone = grow(door, 0.35, 0.0, 0.35, 0.45)
    hands = (x1, y1 + 0.35 * h, x2, y1 + 0.65 * h)
    return within(zone, feet) and overlaps(hands, grow(door, 0.25, 0.0, 0.25, 0.0))


def at_window(person, window):
    """Head at the window."""
    x1, y1, x2, y2 = person
    h = y2 - y1
    head = ((x1 + x2) / 2, y1 + 0.1 * h)
    return within(grow(window, 0.15, 0.25, 0.15, 0.35), head)


def by_vehicle(person, vehicle):
    return overlaps(person, grow(vehicle, 0.2, 0.1, 0.2, 0.15))


def band(gray, box):
    """The middle of a person's body (where their hands are), small and grey."""
    H, W = gray.shape[:2]
    x1, y1, x2, y2 = box
    h = y2 - y1
    a, b = int(x1 * W), int((y1 + 0.3 * h) * H)
    c, d = int(x2 * W), int((y1 + 0.7 * h) * H)
    if c - a < 4 or d - b < 4:
        return None
    return cv2.resize(gray[b:d, a:c], (24, 16), interpolation=cv2.INTER_AREA).astype(np.float32)


class BehaviourWatch:
    """For one camera. step() is given each look at the people in view."""

    def __init__(self, finder=None, threaded=True):
        self.finder = finder
        self.threaded = threaded
        self.people = {}            # track id -> state
        self.last_alert = {}        # behaviour -> time
        self._jobs = queue.Queue(maxsize=4)
        self._lock = threading.Lock()
        self._thread = None

    def reset(self):
        self.people.clear()

    def step(self, frame, now, people, vehicles, spots, settings, night):
        """people: [(track id, box in the usual view, box in the picture)]. vehicles: boxes in
        the usual view. spots: the camera's marked doors, windows and car spots. Returns
        findings: [{"behaviour", "track", "box", "spot", "seconds", "tool"}]."""
        if not settings.get("enabled") or frame is None:
            return []
        scale = SCALE.get(settings.get("sensitivity"), 1.0)
        doors = [(s, bbox(s["points"])) for s in spots if s["kind"] == "door"]
        windows = [(s, bbox(s["points"])) for s in spots if s["kind"] == "window"]
        cars = list(vehicles) + [bbox(s["points"]) for s in spots if s["kind"] == "car"]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        found = []
        seen = set()
        for tid, home, pic in people:
            seen.add(tid)
            st = self.people.get(tid)
            if st is None:
                st = self.people[tid] = {"tall": 0.0, "done": set(), "door": None, "window": None,
                                         "crouch": None, "band": None, "tool_looks": 0, "next_tool": 0.0,
                                         "tool": None}
            st["t"] = now
            w, h = home[2] - home[0], home[3] - home[1]
            feet = ((home[0] + home[2]) / 2, home[3])
            if h >= 1.6 * w:
                st["tall"] = max(st["tall"] * 0.98, h)
            # Hands moving: compare the middle of the body with the last look, when they stand still.
            cur = band(gray, pic)
            hands = False
            if cur is not None and st["band"] is not None and st.get("band_feet") is not None:
                fx, fy = st["band_feet"]
                if abs(fx - feet[0]) + abs(fy - feet[1]) < STILL * 0.5:
                    hands = float(np.abs(cur - st["band"]).mean()) >= HANDS
            st["band"], st["band_feet"] = cur, feet

            if settings.get("door_handle"):
                door = next((s for s, b in doors if at_door(home, b)), None)
                f = self._dwell(st, "door", door, now, feet, extra=hands)
                if f and f["seconds"] >= SECONDS["door_handle"] * scale and f["extra"] >= HANDS_LOOKS:
                    found += self._fire(st, "door_handle", tid, pic, door, f["seconds"], now)
            if settings.get("peering"):
                at_a_door = any(at_door(home, b) for _, b in doors)
                window = None if at_a_door else next((s for s, b in windows if at_window(home, b)), None)
                f = self._dwell(st, "window", window, now, feet)
                if f and f["seconds"] >= SECONDS["peering"] * scale:
                    found += self._fire(st, "peering", tid, pic, window, f["seconds"], now)
            if settings.get("crouching"):
                low = (st["tall"] > 0 and h < CROUCH * st["tall"]) or h < 1.05 * w
                car = next((c for c in cars if by_vehicle(home, c)), None) if low else None
                spot = next((s for s in spots if s["kind"] == "car" and car == bbox(s["points"])), None)
                f = self._dwell(st, "crouch", car, now, feet, still=0.12)
                if f and f["seconds"] >= SECONDS["crouching_car"] * scale:
                    found += self._fire(st, "crouching_car", tid, pic, spot, f["seconds"], now)
            tools = settings.get("tools", "night")
            if tools == "always" or (tools == "night" and night):
                self._look_for_tools(st, frame, pic, now)
                if st["tool"]:
                    found += self._fire(st, "tools_night", tid, pic, None, 0, now, tool=st["tool"])
        for tid in [t for t, s in self.people.items() if t not in seen and now - s["t"] > 30]:
            del self.people[tid]
        return found

    def _dwell(self, st, key, spot, now, feet, extra=False, still=STILL):
        """How long they've been at the spot standing still (gaps of up to GAP seconds allowed)."""
        d = st[key]
        if spot is None:
            if d is not None and now - d["last"] > GAP:
                st[key] = None
            return None
        sid = spot["id"] if isinstance(spot, dict) else "vehicle"
        if d is None or d["spot"] != sid or now - d["last"] > GAP or \
                abs(d["feet"][0] - feet[0]) + abs(d["feet"][1] - feet[1]) > still:
            d = st[key] = {"spot": sid, "since": now, "last": now, "feet": feet, "extra": 0}
        d["last"] = now
        d["extra"] += 1 if extra else 0
        return {"seconds": now - d["since"], "extra": d["extra"]}

    def _fire(self, st, kind, tid, box, spot, seconds, now, tool=None):
        if kind in st["done"] or now - self.last_alert.get(kind, -1e9) < COOLDOWN:
            return []
        st["done"].add(kind)
        self.last_alert[kind] = now
        return [{"behaviour": kind, "track": tid, "box": box, "spot": spot, "seconds": seconds, "tool": tool}]

    # ---- tools, with the object model, in the background ----

    def _look_for_tools(self, st, frame, box, now):
        if self.finder is None or st["tool"] or st["tool_looks"] >= TOOL_LOOKS or now < st["next_tool"]:
            return
        if not self.finder.available:
            return
        st["tool_looks"] += 1
        st["next_tool"] = now + TOOL_EVERY
        job = (st, frame.copy(), box)
        if not self.threaded:
            self._tool_job(*job)
            return
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="behaviour-tools", daemon=True)
                self._thread.start()
        try:
            self._jobs.put_nowait(job)
        except queue.Full:
            st["tool_looks"] -= 1

    def _work(self):
        while True:
            job = self._jobs.get()
            try:
                self._tool_job(*job)
            except Exception:
                pass

    def _tool_job(self, st, frame, box):
        reach = grow(box, 0.35, 0.05, 0.35, 0.05)
        for name, conf, b in self.finder.find_near(frame, box, pad=0.45, min_conf=TOOL_SURE, wanted=objmod.TOOLS):
            if overlaps(b, reach):
                st["tool"] = "bar or bat" if name == "baseball bat" else name
                return


def words(f, spot_name=None):
    """Title and message for a finding."""
    secs = int(f.get("seconds") or 0)
    spot = spot_name or (f["spot"]["name"] if f.get("spot") else None)
    k = f["behaviour"]
    if k == "door_handle":
        return "someone trying the door", f"Someone seemed to be trying the handle of {spot or 'the door'} ({secs} s)."
    if k == "peering":
        return "someone looking in a window", f"Someone stood looking in at {spot or 'a window'} for {secs} s."
    if k == "crouching_car":
        return "someone crouching by a car", f"Someone crouched down by {spot or 'a car'} for {secs} s."
    tool = f.get("tool") or "tool"
    article = "an" if tool[0] in "aeiou" else "a"
    return f"someone carrying {article} {tool}", f"Someone out in the dark seems to be carrying {article} {tool}."
