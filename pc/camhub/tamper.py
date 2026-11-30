"""Camera tamper alerts: the picture goes black, is covered or blurred, or the camera is moved.

Once a second each camera's picture is shrunk and measured:
- how bright it is, and how much it varies (a hand, tape or a bag makes it all one colour)
- how much detail it has (edges): smeared lenses, spray, cling film and a knocked focus lose
  most of it
- its layout of edges, compared with the usual view in a 3 x 3 grid and as a whole slide:
  when the camera is turned or knocked, most of the grid stops matching at once.

What counts as usual is learnt by itself and kept up to date slowly, so dusk, shadows, rain and
the seasons don't set it off. Day (colour) and night (infrared, grey) are learnt separately,
because a camera's picture looks very different in each, and the moment it switches between
them is ignored.

Only a sudden change counts: the picture must have been fine moments before. A view that fades
(fog, a dirty lens over weeks, nightfall without infrared) never alerts. A change must also last
(20 seconds on Normal) so someone walking right past the lens doesn't count either.

When this PC turns or zooms the camera (by hand, a saved position, patrol or following
someone), checks pause, and afterwards the new view is learnt as the usual one.

When the camera has been moved, the new view becomes the usual one after the alert, so it
doesn't keep alerting. If it's turned back to where it was, that's noticed too.
"""
import collections
import threading

import cv2
import numpy as np

SAMPLE_EVERY = 1.0      # seconds between looks
WIDTH = 160             # pictures are measured at this width
WARMUP = 20             # looks in a row before a view counts as learnt
LEARN_RATE = 0.02       # how fast the usual view follows slow changes (per look)
SETTLE = 6.0            # seconds after the PC moves the camera (or day/night switches) before looking again
NIGHT_SATURATION = 14   # a picture with less colour than this is the camera's infrared night mode
RECENT = 25             # seconds of looks kept, to tell a sudden change from a slow one
GAP_RESET = 15.0        # no pictures for this long (camera offline): start the history afresh
MOVED_CLEAR = 600.0     # a "moved" alert is cleared after this long (the new view is usual by then)

# sensitivity: how long a change must last, how little detail counts as covered or blurred,
# how badly the layout must match to count as moved, and how many grid squares must disagree.
LEVELS = {
    "low":    {"hold": 45, "detail": 0.25, "match": 0.20, "tiles": 8, "shift": 0.07},
    "normal": {"hold": 20, "detail": 0.35, "match": 0.30, "tiles": 7, "shift": 0.05},
    "high":   {"hold": 10, "detail": 0.45, "match": 0.40, "tiles": 6, "shift": 0.035},
}
DETAIL_OK = 0.6         # detail back above this share of usual: the lens is clear again
SUDDEN = 0.7            # the picture had at least this share of its usual detail moments before

KINDS = {
    "dark": ("{cam}: picture went black",
             "The picture suddenly went black. Something may be covering the camera, or its "
             "night light (infrared) has stopped working."),
    "covered": ("{cam}: camera covered",
                "The picture suddenly turned into one flat colour, as if something is held "
                "over the lens or it has been taped or bagged."),
    "blurred": ("{cam}: picture blurred",
                "The picture suddenly lost its detail, as if the lens has been smeared, sprayed "
                "or covered with something see-through, or the focus was knocked."),
    "moved": ("{cam}: camera moved",
              "The camera's view suddenly changed. It may have been knocked or turned, or "
              "something large is blocking it. If you moved it yourself there's nothing to do: "
              "the new view counts as usual from now on."),
}
BACK = {
    "dark": ("{cam}: picture is back", "The picture can be seen properly again."),
    "covered": ("{cam}: camera uncovered", "The picture can be seen properly again."),
    "blurred": ("{cam}: picture clear again", "The picture is sharp again."),
    "moved": ("{cam}: camera back in place", "The camera is pointing where it usually does again."),
}


def measure(frame):
    """The numbers one look is judged on, from a BGR picture."""
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (WIDTH, max(1, int(h * WIDTH / w))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    sat = float(cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1].mean())
    g = cv2.GaussianBlur(gray, (3, 3), 0).astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    grad = cv2.magnitude(gx, gy)
    # Fine detail, from a picture twice the size: blurring loses this first.
    fine = cv2.resize(frame, (WIDTH * 2, max(1, int(h * WIDTH * 2 / w))), interpolation=cv2.INTER_AREA)
    fine = cv2.GaussianBlur(cv2.cvtColor(fine, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    detail = float(np.abs(cv2.Laplacian(fine, cv2.CV_32F, ksize=3)).mean())
    return {"bright": float(gray.mean()), "spread": float(gray.std()), "detail": detail,
            "night": sat < NIGHT_SATURATION, "grad": grad, "gray": g}


def _ncc(a, b):
    a = a - a.mean()
    b = b - b.mean()
    d = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / d) if d > 1e-6 else 0.0


def layout_match(grad, ref):
    """(whole-picture likeness, likeness of each square of a 3 x 3 grid), from -1 to 1."""
    h, w = grad.shape
    tiles = []
    for i in range(3):
        for j in range(3):
            ys, ye = h * i // 3, h * (i + 1) // 3
            xs, xe = w * j // 3, w * (j + 1) // 3
            tiles.append(_ncc(grad[ys:ye, xs:xe], ref[ys:ye, xs:xe]))
    return _ncc(grad, ref), tiles


def slide(gray, ref_gray):
    """How far the picture has slid compared with the usual one, as a share of its width, and
    how sure that is (0 to 1)."""
    win = cv2.createHanningWindow(gray.shape[::-1], cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(ref_gray.astype(np.float32), gray.astype(np.float32), win)
    return float(np.hypot(dx, dy)) / gray.shape[1], float(resp)


class View:
    """The usual look of the camera in one mode (day or night)."""

    def __init__(self, m):
        self.grad = m["grad"].copy()
        self.gray = m["gray"].copy()
        self.detail = m["detail"]
        self.looks = 1

    @property
    def ready(self):
        return self.looks >= WARMUP

    def learn(self, m, rate=LEARN_RATE):
        r = max(rate, 1.0 / (self.looks + 1))     # learn quickly at first
        self.grad = self.grad * (1 - r) + m["grad"] * r
        self.gray = self.gray * (1 - r) + m["gray"] * r
        self.detail = self.detail * (1 - r) + m["detail"] * r
        self.looks += 1


class TamperWatch:
    """Watches one camera's picture. Call feed() with each picture; it returns a change when an
    alert starts or ends: {"state": "problem" or "ok", "kind", "before", "after"} (pictures)."""

    def __init__(self, sensitivity="normal", clock=None):
        self.sensitivity = sensitivity if sensitivity in LEVELS else "normal"
        self.enabled = True
        self._lock = threading.Lock()
        self.views = {}             # "day"/"night" -> View
        self.old_views = None       # the usual views from before the camera was moved
        self.problem = None         # the kind of alert going now
        self.problem_since = 0.0
        self.candidate = None       # (kind, since): something's wrong but not for long enough yet
        self.good = None            # the newest picture that looked usual (for the alert)
        self.recent = collections.deque()   # (time, detail share, layout ok)
        self.last_look = -1e9
        self.paused_until = -1e9
        self.mode = None
        self.ok_since = None
        self.back_count = 0

    @property
    def level(self):
        return LEVELS[self.sensitivity]

    def pause(self, now):
        """The PC is moving the camera: stop looking, and learn the view afresh afterwards.
        Returns {"state": "cleared", "kind"} if an alert going on no longer means anything."""
        with self._lock:
            self.paused_until = max(self.paused_until, now + SETTLE)
            self.candidate = None
            self.recent.clear()
            self.views, self.old_views = {}, None
            self.ok_since, self.back_count = None, 0
            gone, self.problem = self.problem, None
        return {"state": "cleared", "kind": gone, "before": None, "after": None} if gone else None

    def reset(self):
        with self._lock:
            self.views, self.old_views = {}, None
            self.problem, self.candidate, self.good = None, None, None
            self.recent.clear()

    def status(self):
        with self._lock:
            v = self.views.get(self.mode or "day")
            return {"problem": self.problem, "mode": self.mode, "learnt": bool(v and v.ready),
                    "sensitivity": self.sensitivity}

    def feed(self, frame, now):
        if now - self.last_look < SAMPLE_EVERY or frame is None or frame.size == 0:
            return None
        if now - self.last_look > GAP_RESET:
            self.recent.clear()
            self.candidate = None
        self.last_look = now
        if now < self.paused_until:
            return None
        m = measure(frame)
        with self._lock:
            return self._look(m, frame, now)

    # ---- one look ----

    def _look(self, m, frame, now):
        mode = "night" if m["night"] else "day"
        if self.mode is not None and mode != self.mode:
            # Day/night switch: the picture changes completely for a moment, so wait. (Covering
            # the lens often makes the camera switch too: what was seen before is kept.)
            self.mode = mode
            self.paused_until = now + SETTLE
            return None
        self.mode = mode
        lv = self.level
        view = self.views.get(mode)
        ready = [v for v in self.views.values() if v.ready]
        ref = view if view is not None and view.ready else (ready[0] if ready else None)
        black = m["bright"] < 18 and m["spread"] < 12
        flat = m["spread"] < 10
        share = m["detail"] / max(ref.detail, 1e-3) if ref is not None else 1.0
        lens = black or (ref is not None and share < lv["detail"])
        if view is None and not lens:
            if not flat:
                self.views[mode] = View(m)      # the first look in this mode
            return None
        moved = False
        whole = 1.0
        if view is not None and view.ready and not lens:
            whole, tiles = layout_match(m["grad"], view.grad)
            off = sum(1 for t in tiles if t < lv["match"])
            shift, sure = slide(m["gray"], view.gray)
            moved = off >= lv["tiles"] or (shift >= lv["shift"] and sure > 0.15 and whole < 0.8)
        while self.recent and now - self.recent[0][0] > RECENT:
            self.recent.popleft()
        before = list(self.recent)
        self.recent.append((now, share, not moved))
        if view is not None and not view.ready:
            if not lens and not flat:
                view.learn(m)
            if not lens:
                return None

        kind = None
        if lens:
            kind = "dark" if black else "covered" if flat else "blurred"
        elif moved:
            kind = "moved"

        if self.problem is not None:
            return self._while_problem(kind, m, frame, now, view, share)

        if kind is None:
            self.candidate = None
            if view.ready or not flat:
                view.learn(m)
            self.good = frame.copy()
            self._back_to_old(m, now)
            return None
        if self.candidate is None:
            # Only a sudden change counts: just before, the picture looked usual.
            fine = [s for t, s, ok in before if ok and s >= SUDDEN]
            if not fine:
                return None
            self.candidate = (kind, now)
            return None
        ckind, since = self.candidate
        if kind != ckind and {kind, ckind} <= {"dark", "covered", "blurred"}:
            ckind = kind        # e.g. a hand coming over the lens: blurred, then covered
            self.candidate = (kind, since)
        elif kind != ckind:
            self.candidate = (kind, now)
            return None
        if now - since < lv["hold"]:
            return None
        self.candidate = None
        self.problem, self.problem_since = ckind, now
        self.ok_since = None
        change = {"state": "problem", "kind": ckind, "before": self.good, "after": frame}
        if ckind == "moved" and view is not None:
            # Learn the new view, but remember the old one in case it's turned back.
            self.old_views = self.views
            self.views = {mode: View(m)}
        return change

    def _while_problem(self, kind, m, frame, now, view, share):
        if self.problem == "moved":
            if kind is None and view is not None:
                view.learn(m)
                self.good = frame.copy()
            if self._back_to_old(m, now):
                self.problem = None
                return {"state": "ok", "kind": "moved", "before": None, "after": frame}
            if now - self.problem_since >= MOVED_CLEAR:
                self.problem = None
                self.old_views = None
                return {"state": "cleared", "kind": "moved", "before": None, "after": None}
            return None
        # Covered, blurred or black: over once the picture has its detail back for a while.
        if kind is None and share >= DETAIL_OK:
            if self.ok_since is None:
                self.ok_since = now
            if now - self.ok_since >= 8:
                gone = self.problem
                self.problem, self.ok_since = None, None
                self.good = frame.copy()
                return {"state": "ok", "kind": gone, "before": None, "after": frame}
        else:
            self.ok_since = None
        return None

    def _back_to_old(self, m, now):
        """After the camera was moved: is it pointing where it used to again?"""
        if not self.old_views:
            return False
        old = self.old_views.get(self.mode)
        if old is None or not old.ready:
            return False
        _, tiles = layout_match(m["grad"], old.grad)
        if sum(1 for t in tiles if t >= self.level["match"] + 0.2) >= 7:
            self.back_count += 1
        else:
            self.back_count = 0
        if self.back_count >= 5:
            self.views, self.old_views, self.back_count = self.old_views, None, 0
            return True
        return False


def before_after(before, after, max_w=1280):
    """One picture: the usual view on the left, now on the right, labelled. JPEG bytes."""
    imgs = [x for x in (before, after) if x is not None]
    if not imgs:
        return None
    h = min(480, max(i.shape[0] for i in imgs))
    out = []
    for img, label in ((before, "Before"), (after, "Now")):
        if img is None:
            continue
        s = cv2.resize(img, (max(1, int(img.shape[1] * h / img.shape[0])), h), interpolation=cv2.INTER_AREA)
        if len(imgs) == 2:
            cv2.rectangle(s, (0, 0), (110, 34), (0, 0, 0), -1)
            cv2.putText(s, label, (8, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)
        out.append(s)
    pic = np.hstack(out) if len(out) == 2 else out[0]
    if pic.shape[1] > max_w:
        pic = cv2.resize(pic, (max_w, int(pic.shape[0] * max_w / pic.shape[1])), interpolation=cv2.INTER_AREA)
    ok, enc = cv2.imencode(".jpg", pic, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return enc.tobytes() if ok else None
