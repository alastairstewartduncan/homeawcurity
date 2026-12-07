"""The camera as a weather detector: what the picture says about the sky and the ground.

Everything here works on two pictures from the camera taken about half a second apart, on this PC.
Nothing is sent anywhere. These are rules of thumb, tuned to be cautious (better to miss a shower
than to call rain that isn't there):

- Light or dark: night vision on (black and white picture), or a very dim colour picture, is dark.
- Sunshine: a bright colour picture with hard shadows. Sunlight makes a big gap between the
  brightest and darkest parts of the picture; under cloud the picture is flat.
- Falling rain or snow: lots of tiny specks that are in one picture and not the other, spread all
  over the picture (at night the camera's infrared lights up raindrops and flakes). Big moving
  things (people, cars, branches) aren't specks. Each camera learns how many specks it usually
  sees (sensor noise, insects), and only well above that counts.
  Rain or snow? The garden sensor's temperature (or the forecast's) decides: 1°C or below is snow.
- Snow lying: much more of the lower part of the picture is white than usual, in daylight, when
  it's cold.
"""
import collections

import cv2
import numpy as np

from .nightmode import is_black_and_white

WIDTH = 480                 # pictures are shrunk to this width first
SPECK_MIN_AREA, SPECK_MAX_AREA = 2, 40
BIG_AREA = 400              # a moving thing this big (in shrunk pixels) is not weather
GRID = (4, 3)               # specks must turn up in most of these 12 parts of the picture
SNOW_AT = 1.0               # °C: at or below this, falling specks are snow


def _small(frame):
    h, w = frame.shape[:2]
    if w <= WIDTH:
        return frame
    return cv2.resize(frame, (WIDTH, max(1, int(h * WIDTH / w))), interpolation=cv2.INTER_AREA)


def _grey(frame):
    return frame if frame.ndim == 2 else cv2.cvtColor(frame[:, :, :3], cv2.COLOR_BGR2GRAY)


def brightness(frame):
    """How bright the picture is, 0 (black) to 255 (white)."""
    if frame is None or getattr(frame, "ndim", 0) not in (2, 3):
        return None
    return float(_grey(_small(frame)).mean())


def look(frame):
    """Brightness, black-and-white, contrast, colour and whiteness of one picture."""
    small = _small(frame)
    grey = _grey(small)
    p5, p95 = np.percentile(grey, (5, 95))
    out = {"level": float(grey.mean()), "spread": float(p95 - p5), "bw": bool(is_black_and_white(frame)),
           "saturation": 0.0, "white": 0.0}
    if small.ndim == 3 and not out["bw"]:
        hsv = cv2.cvtColor(small[:, :, :3], cv2.COLOR_BGR2HSV)
        out["saturation"] = float(hsv[:, :, 1].mean())
        low = hsv[hsv.shape[0] // 3:]
        out["white"] = float(((low[:, :, 2] > 170) & (low[:, :, 1] < 35)).mean())
    return out


def specks(a, b):
    """(how many tiny moving specks, how many of the 12 parts of the picture they're in, any big
    movement?) between two pictures taken a moment apart."""
    ga, gb = _grey(_small(a)), _grey(_small(b))
    if ga.shape != gb.shape:
        return 0, 0, False
    ga = cv2.GaussianBlur(ga, (3, 3), 0)
    gb = cv2.GaussianBlur(gb, (3, 3), 0)
    diff = cv2.absdiff(ga, gb)
    _, mask = cv2.threshold(diff, 18, 255, cv2.THRESH_BINARY)
    n, _, st, cent = cv2.connectedComponentsWithStats(mask, connectivity=8)
    h, w = mask.shape
    count, big, cells = 0, False, set()
    for i in range(1, n):
        area = st[i, cv2.CC_STAT_AREA]
        if area >= BIG_AREA:
            big = True
        elif SPECK_MIN_AREA <= area <= SPECK_MAX_AREA:
            count += 1
            cx, cy = cent[i]
            cells.add((min(GRID[0] - 1, int(cx * GRID[0] / w)), min(GRID[1] - 1, int(cy * GRID[1] / h))))
    return count, len(cells), big


class SkyWatch:
    """Turns readings into steady answers: sunny, falling rain or snow, snow lying.
    Each needs 3 of the last 5 minutes to agree, so one odd picture doesn't change anything."""

    def __init__(self):
        self.usual_specks = {True: collections.deque(maxlen=240), False: collections.deque(maxlen=240)}
        self.usual_white = collections.deque(maxlen=1200)
        self.recent = collections.defaultdict(lambda: collections.deque(maxlen=5))
        self.last = {}

    def _steady(self, key, value):
        r = self.recent[key]
        r.append(bool(value))
        return sum(r) >= 3

    def _usual(self, light):
        q = self.usual_specks[light]
        return float(np.median(q)) if len(q) >= 10 else None

    def judge(self, frames, light, temperature=None, humidity=None):
        """frames: two pictures a moment apart (the second may be None). Returns
        {"sun": bool|None, "falling": "rain"|"snow"|None, "snow_lying": bool, ...readings}."""
        a = frames[0]
        b = frames[1] if len(frames) > 1 else None
        L = look(a)
        out = dict(L)
        # Sunshine: only in a colour picture in daylight.
        sunny_now = light and not L["bw"] and L["level"] >= 100 and L["spread"] >= 140 and L["saturation"] >= 35
        out["sun"] = self._steady("sun", sunny_now) if light else None

        # Falling rain or snow.
        falling_now = False
        if b is not None:
            n, cells, big = specks(a, b)
            out.update(specks=n, cells=cells, big=big)
            usual = self._usual(light)
            out["usual_specks"] = usual
            if usual is not None:
                falling_now = (n >= max(25, 4 * usual + 10) and cells >= 8 and not big)
            # Learn what's usual from quiet moments only, so a long downpour doesn't become "usual".
            if not big and not falling_now:
                self.usual_specks[light].append(n)
            if humidity is not None and humidity < 65:
                falling_now = False      # too dry for rain: insects or dust in the infrared
        falling = self._steady("fall", falling_now)
        cold = temperature is not None and temperature <= SNOW_AT
        out["falling"] = ("snow" if cold else "rain") if falling else None

        # Snow on the ground: much whiter than usual, by day, when it's cold enough.
        lying_now = False
        if light and not L["bw"]:
            usual_w = float(np.median(self.usual_white)) if len(self.usual_white) >= 30 else None
            out["usual_white"] = usual_w
            if usual_w is not None:
                lying_now = (L["white"] >= max(0.3, usual_w + 0.2) and (temperature is None or temperature <= 4))
            if not lying_now:
                self.usual_white.append(L["white"])
        out["snow_lying"] = self._steady("lying", lying_now) if light else bool(self.last.get("snow_lying"))
        self.last = out
        return out


def describe(light, sun, falling, snow_lying):
    """A word or two for the picture now."""
    if falling == "snow":
        return "Snowing"
    if falling == "rain":
        return "Raining"
    if snow_lying:
        return "Snow on the ground"
    if light is None:
        return "Not seen"
    if not light:
        return "Dark"
    return "Sunny" if sun else "Cloudy"
