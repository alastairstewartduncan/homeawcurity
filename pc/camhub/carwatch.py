"""Car security: watching over your own cars on the drive.

All on this PC, from the vehicles and people the camera already finds (smart.py):

- Your car is one you've marked as yours on the Smart tab (known by its look or its number
  plate), or any vehicle parked in a car spot you've drawn on the camera's picture.
- Lingering by your car: someone staying by it (walking round it, standing at a door, leaning
  on it) for longer than you choose (20 seconds unless you say otherwise). Walking past on the
  pavement doesn't count. Family stay quiet, as with other alerts about people.
- Your car moving: it shifts from where it was parked (being pushed, towed or lifted) or drives
  off. Before saying it has gone, the picture where it stood is checked against how it looked
  when it was last seen, so the car being hard to make out at night doesn't count as leaving.
  Quiet if family were recognised on this camera just before (they're driving it).

Both alert "at night or when nobody's home" unless you choose otherwise. Each is a
"car_security" smart alert (car_event: lingering, moved or left), with the photo and the
recording.
"""
import copy

import cv2
import numpy as np

DEFAULT_CAR_SECURITY = {
    "enabled": True,
    "lingering": True,
    "linger_seconds": 20,
    "moved": True,
    "when": "night_or_away",     # "night_or_away", "night", "away" or "always"
}
WHEN = ("night_or_away", "night", "away", "always")
GAP = 5.0               # seconds someone may be lost from view and still be lingering
LINGER_COOLDOWN = 300   # seconds before another lingering alert on the same camera
MOVED_COOLDOWN = 600    # seconds before another moved/left alert on the same camera
FAMILY_RECENT = 180     # family recognised this recently on the camera: they're using the car
NEAR_RECENT = 90        # someone by the car this recently is mentioned in the "left" alert
SHIFT = 0.55            # overlap with where it was parked below this is "moved"
SHIFT_LOOKS = 2         # looks in a row it must be out of place
SAME_LOOK = 0.55        # the spot still looks this much like the car: it hasn't gone
LOOK_SIZE = (40, 24)


def clean_settings(body, current=None):
    out = copy.deepcopy(DEFAULT_CAR_SECURITY)
    out.update(current or {})
    body = body if isinstance(body, dict) else {}
    for k in ("enabled", "lingering", "moved"):
        if k in body:
            out[k] = bool(body[k])
    if "linger_seconds" in body:
        try:
            out["linger_seconds"] = int(min(600, max(5, float(body["linger_seconds"]))))
        except (TypeError, ValueError):
            pass
    if body.get("when") in WHEN:
        out["when"] = body["when"]
    return out


def should_alert(when, night, away):
    if when == "always":
        return True
    if when == "night":
        return night
    if when == "away":
        return away
    return night or away


def bbox(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def near_car(person, car):
    """Someone close enough to touch it: their box overlaps the car, grown a little."""
    w, h = car[2] - car[0], car[3] - car[1]
    g = (car[0] - 0.25 * w, car[1] - 0.15 * h, car[2] + 0.25 * w, car[3] + 0.2 * h)
    return person[0] < g[2] and person[2] > g[0] and person[1] < g[3] and person[3] > g[1]


def spot_for(box, spots):
    """The car spot (drawn on the picture) this vehicle is parked in, if any."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    for s in spots:
        if s.get("kind") != "car":
            continue
        b = bbox(s["points"])
        if b[0] <= cx <= b[2] and b[1] <= cy <= b[3]:
            return s
    return None


def look(frame, box):
    """A small grey picture of the car, evened out so day and dusk compare fairly."""
    if frame is None:
        return None
    H, W = frame.shape[:2]
    x1, y1 = max(0, int(box[0] * W)), max(0, int(box[1] * H))
    x2, y2 = min(W, int(box[2] * W)), min(H, int(box[3] * H))
    if x2 - x1 < 6 or y2 - y1 < 6:
        return None
    crop = frame[y1:y2, x1:x2]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    small = cv2.resize(gray, LOOK_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)
    small -= small.mean()
    sd = float(small.std())
    return small / sd if sd > 1.0 else None


def likeness(a, b):
    """How alike two looks are (-1 to 1). A plain, even spot has no look: 0."""
    if a is None or b is None:
        return 0.0
    return float((a * b).mean())


def still_there(was, frame, box):
    return likeness(was, look(frame, box)) >= SAME_LOOK


class CarWatch:
    """For one camera. Keeps track of people by your cars and your cars' moves."""

    def __init__(self):
        self.linger = {}            # track id -> {"since", "last", "car", "done"}
        self.last_linger = -1e9
        self.last_moved = -1e9
        self.last_near = -1e9       # when someone was last by one of your cars
        self.last_family = (-1e9, None)

    def reset(self):
        self.linger.clear()

    def family_seen(self, now, name):
        self.last_family = (now, name)

    def family_recent(self, now):
        t, name = self.last_family
        return name if now - t < FAMILY_RECENT else None

    def people(self, now, people, cars, settings):
        """people: [(track id, box in the usual view)]. cars: [(box, name)] of your cars.
        Returns a finding {"track", "car", "seconds", "box"} once someone has lingered."""
        if not cars:
            self.linger.clear()
            return None
        found = None
        seen = set()
        for tid, box in people:
            car = next((name for c, name in cars if near_car(box, c)), None)
            if car is None:
                continue
            seen.add(tid)
            self.last_near = now
            st = self.linger.get(tid)
            if st is None or now - st["last"] > GAP:
                st = self.linger[tid] = {"since": now, "last": now, "car": car, "done": False}
            st["last"] = now
            secs = now - st["since"]
            if found is None and not st["done"] and settings.get("lingering") and \
                    secs >= settings.get("linger_seconds", 20) and now - self.last_linger >= LINGER_COOLDOWN:
                st["done"] = True
                self.last_linger = now
                found = {"track": tid, "car": st["car"], "seconds": secs, "box": box}
        for tid in [t for t, s in self.linger.items() if t not in seen and now - s["last"] > 30]:
            del self.linger[tid]
        return found

    def check_shift(self, p, box, now):
        """A parked car of yours seen again: has it moved from where it was parked?"""
        origin = p.get("origin")
        if origin is None:
            p["origin"] = box
            return False
        if iou(origin, box) < SHIFT:
            p["shifted"] = p.get("shifted", 0) + 1
        else:
            p["shifted"] = 0
        if p["shifted"] >= SHIFT_LOOKS and not p.get("moved_alerted"):
            p["moved_alerted"] = True
            return self._may_alert(now)
        return False

    def gone(self, p, now):
        """A parked car of yours has gone. True if that's worth an alert."""
        if p.get("moved_alerted"):
            return False
        p["moved_alerted"] = True
        return self._may_alert(now)

    def _may_alert(self, now):
        if now - self.last_moved < MOVED_COOLDOWN:
            return False
        self.last_moved = now
        return True


def words(kind, car, seconds=0, someone_near=False):
    """Title and message for a car security alert."""
    car = car or "your car"
    if kind == "lingering":
        return (f"someone hanging around {car}",
                f"Someone has been by {car} for {int(seconds)} s.")
    if kind == "moved":
        return (f"{car} is being moved",
                f"{car[0].upper() + car[1:]} has moved from where it was parked.")
    extra = " Someone was by it just before." if someone_near else ""
    return (f"{car} has gone", f"{car[0].upper() + car[1:]} has left the drive.{extra}")
