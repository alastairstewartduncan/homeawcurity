"""The Beer Fridge app: the most sophisticated fridge in Lancashire.

A page of its own (/fridge, installable on its own as a phone or PC app) built on the readings
the recorder already logs:
- the beer fridge and the garage, from Extra readings (extras.py, once a minute),
- the garden, from the Sonoff TH16 (climate.py),
- door openings and alerts, and the beer stock, from beerfridge.py.

What it works out here, with plain rules and nothing from outside:
- drinkability: how good each drink is at each temperature, the drink matrix, and which of the
  three "cellars" (fridge, garage, garden) suits each drink best right now,
- what to drink: the best few drinks for the fridge as it is, nudged by the garden weather,
- compressor cycles, read from the fridge's temperature: it falls while the compressor runs and
  creeps back up while it rests, so each fall is one run. Runs a day, minutes on and off, how much
  of the time it works (duty), and an estimate of the electricity,
- door statistics: by day, by hour of the week, records,
- history for a day, week, month or year for all three temperatures,
- the Lancashire Fridge Index (a score out of 1000), the fridge's mood, achievements, fun facts,
- notifications ("fridge_note" events): beers are ready after a restock, running low, the
  compressor working too hard, a new door record, beer o'clock, the garage colder than the fridge.

"Ask the fridge" (the bartender locked in the fridge) is in fridgebar.py.

Settings in config.json under "fridge_app" (see DEFAULTS).
"""
import collections
import datetime
import logging
import math
import os
import re
import sqlite3
import statistics
import threading
import time

from .beerfridge import STYLE

log = logging.getLogger("camhub.fridgeapp")

DEFAULTS = {
    "bartender": "Claire",
    "ai_source": "",
    "watts": 70,              # what the compressor draws while it runs
    "price": 24.5,            # pence a kWh
    "beer_oclock": True, "beer_oclock_day": 4, "beer_oclock_time": "17:00",
    "note_ready": True, "note_low": True, "note_hard_work": True, "note_door_record": True,
    "note_garage_tip": True,
    "fridge_lat": None, "fridge_lon": None,   # where the fridge is, for "distance to the fridge"
}
NOTE_KEYS = ("beer_oclock", "note_ready", "note_low", "note_hard_work", "note_door_record", "note_garage_tip")
CACHE_SECONDS = 120

# The drinks: key, name, emoji, best low, best high (°C), skill (fridgebar.SKILLS), glass.
DRINKS = [
    ("lager", "Lager", "🍺", 3, 5, "lager", "a tall lager glass"),
    ("pilsner", "Pilsner", "🍺", 4, 6, "lager", "a pilsner flute"),
    ("wheat", "Wheat beer", "🌾", 5, 8, "lager", "a weizen glass"),
    ("alcohol_free", "Alcohol-free beer", "🚗", 3, 6, "soft", "whatever's clean"),
    ("cider", "Cider", "🍏", 4, 7, "cider", "a pint glass"),
    ("golden", "Golden ale", "🌟", 6, 9, "ale", "a nonic pint"),
    ("pale", "Pale ale", "🍻", 7, 10, "hoppy", "a nonic pint"),
    ("ipa", "IPA", "🌿", 7, 10, "hoppy", "a tulip glass"),
    ("sour", "Sour", "🍋", 5, 8, "hoppy", "a tulip glass"),
    ("amber", "Amber ale", "🟠", 9, 12, "ale", "a pint glass"),
    ("bitter", "Best bitter", "🏴", 10, 13, "ale", "a dimpled tankard"),
    ("stout", "Stout", "⚫", 9, 13, "stout", "a tulip pint"),
    ("porter", "Porter", "🟤", 10, 13, "stout", "a pint glass"),
    ("strong", "Strong ale", "💪", 12, 15, "stout", "a snifter"),
    ("white_wine", "White wine", "🥂", 7, 10, "wine", "a white wine glass"),
    ("rose", "Rosé", "🌸", 8, 11, "wine", "a wine glass"),
    ("red_wine", "Red wine", "🍷", 14, 18, "wine", "a big-bowled glass"),
    ("fizz", "Prosecco / fizz", "🍾", 6, 8, "fizz", "a flute"),
    ("gin_tonic", "Gin & tonic", "🍸", 1, 4, "spirits", "a copa glass with ice"),
    ("whisky", "Whisky", "🥃", 15, 20, "spirits", "a Glencairn"),
    ("cola", "Cola & soft drinks", "🥤", 2, 5, "soft", "a tumbler with ice"),
]
DRINK = {d[0]: {"key": d[0], "name": d[1], "emoji": d[2], "lo": d[3], "hi": d[4], "skill": d[5], "glass": d[6]}
         for d in DRINKS}
MATRIX_TEMPS = list(range(-2, 21))
RIGHT_RANGE = (1.0, 8.0)

WORDS = [(90, "Perfect"), (75, "Lovely"), (55, "Drinkable"), (35, "Meh"), (15, "Grim"), (0, "Criminal")]
QUIPS = {
    "Perfect": ["Chef's kiss.", "Pour it slowly and tell nobody.", "This is what the fridge lives for."],
    "Lovely": ["Very nearly perfect. The fridge is quietly proud.", "Go on then.", "Spot on, near enough."],
    "Drinkable": ["It'll do, as they say in Wigan.", "Not its finest hour, but drinkable.", "Fine. Just fine."],
    "Meh": ["Like a handshake with a wet hand.", "The bartender raises one eyebrow.", "Passable, if you're desperate."],
    "Grim": ["Grim. Proper grim.", "This would get you thrown out of a Bolton pub.", "Leave it a while."],
    "Criminal": ["Crimes against beer.", "Somebody call Lancashire Constabulary.", "Absolutely not."],
}

MOODS = [
    # (test, mood, emoji, line)
    ("door", "Shivering (and warming up)", "😱", "The door's open! Every second costs a degree. SHUT IT."),
    ("cold", "Frozen solid", "🥶", "It's so cold in here the bartender's eyelashes have icicles. Beer can burst below -2°C."),
    ("warm", "Sweating", "🥵", "Too warm. The cans are sweating and so is the bartender."),
    ("opening", "Flustered", "😳", "Someone's just been in. Give it ten minutes to calm down."),
    ("perfect", "Smug", "😎", "Bang on temperature. Smug as a pigeon on a chippy roof."),
    ("chilly", "Brisk", "🧊", "Brisk in here. Lagers love it; the stout's sulking."),
    ("mild", "Content", "🙂", "Ticking over nicely, like a Lancashire mill."),
    ("unknown", "Asleep", "😴", "No reading from the fridge just now. Is the sensor plugged in?"),
]

INDEX_TITLES = [(900, "Lord Lieutenant of Lancashire Chill"), (800, "Grand Duke of Cold"),
                (650, "Champion of the Red Rose"), (500, "A Decent Northern Fridge"), (350, "A Bit Nesh"),
                (0, "Southern Softie")]


def _r(v, places=1):
    return None if v is None else round(float(v), places)


def score(temp, lo, hi):
    """How good a drink is at a temperature, 0-100: 100 in the middle of its best range, 90 at the
    edges, then losing 12 a degree outside it."""
    if temp is None:
        return None
    mid = (lo + hi) / 2
    half = max(0.5, (hi - lo) / 2)
    if lo <= temp <= hi:
        return int(round(100 - 10 * abs(temp - mid) / half))
    off = lo - temp if temp < lo else temp - hi
    return int(max(0, round(90 - 12 * off)))


def words_for(s):
    if s is None:
        return "Unknown"
    return next(w for lim, w in WORDS if s >= lim)


def quip(s, seed=0):
    w = words_for(s)
    opts = QUIPS.get(w) or [""]
    return opts[seed % len(opts)]


def why(temp, d):
    if temp is None:
        return ""
    if temp < d["lo"]:
        return f"{d['lo'] - temp:.1f}°C too cold: the flavour's numbed"
    if temp > d["hi"]:
        return f"{temp - d['hi']:.1f}°C too warm" + (": bathwater territory" if temp - d["hi"] > 4 else "")
    return "right in its sweet spot"


def stock_drink_key(style):
    """The drink a beer stock style counts as (beerfridge.STYLE keys)."""
    if style in DRINK:
        return style
    return {"other": "lager"}.get(style, "lager")


def matrix(cellars):
    """Every drink's score at every temperature from -2 to 20°C, and where the cellars are now."""
    rows = []
    for d in DRINKS:
        k = d[0]
        rows.append({"key": k, "name": d[1], "emoji": d[2], "lo": d[3], "hi": d[4],
                     "scores": [score(t, d[3], d[4]) for t in MATRIX_TEMPS],
                     "now": {c: score(v, d[3], d[4]) for c, v in cellars.items() if v is not None}})
    return {"temps": MATRIX_TEMPS, "rows": rows, "cellars": {c: _r(v) for c, v in cellars.items()}}


def best_cellars(cellars):
    """For each drink, which of fridge, garage and garden suits it best right now."""
    out = []
    have = {c: v for c, v in cellars.items() if v is not None}
    if not have:
        return out
    names = {"fridge": "the fridge", "garage": "the garage", "garden": "the garden"}
    for d in DRINKS:
        k = d[0]
        scored = sorted(((score(v, d[3], d[4]), c) for c, v in have.items()), reverse=True)
        s, c = scored[0]
        line = f"{names[c].capitalize()} ({have[c]:.1f}°C)"
        if c != "fridge" and "fridge" in have and s - score(have["fridge"], d[3], d[4]) >= 10:
            line += " beats the fridge"
        out.append({"key": k, "name": d[1], "emoji": d[2], "cellar": c, "score": s, "words": words_for(s), "line": line})
    return out


def recommend(fridge, garden=None, stock=(), n=4, seed=0):
    """The best drinks for the fridge as it is: stocked beers first, nudged by the garden weather."""
    if fridge is None:
        return []
    stocked = collections.Counter()
    names = collections.defaultdict(list)
    for b in stock or ():
        k = stock_drink_key(b.get("style"))
        stocked[k] += int(b.get("count") or 0)
        names[k].append(b.get("name"))
    out = []
    for d in DRINKS:
        k = d[0]
        s = score(fridge, d[3], d[4])
        bonus = 0
        if garden is not None:
            if garden >= 20 and k in ("lager", "pilsner", "cider", "wheat", "gin_tonic", "rose", "fizz", "sour"):
                bonus += 8
            elif garden <= 6 and k in ("stout", "porter", "strong", "red_wine", "whisky", "bitter"):
                bonus += 8
        if stocked.get(k):
            bonus += 25
        out.append({"key": k, "name": d[1], "emoji": d[2], "score": s, "rank": s + bonus, "words": words_for(s),
                    "why": why(fridge, DRINK[k]), "glass": d[6], "in_stock": stocked.get(k, 0),
                    "beers": names.get(k, [])[:3], "quip": quip(s, seed + len(k))})
    out.sort(key=lambda x: -x["rank"])
    return out[:n]


def drinkability(fridge, stock=()):
    """The headline number: how drinkable what's in the fridge is now (by bottle), or a lager."""
    if fridge is None:
        return None
    tot, n = 0, 0
    for b in stock or ():
        c = int(b.get("count") or 0)
        d = DRINK[stock_drink_key(b.get("style"))]
        tot += score(fridge, d["lo"], d["hi"]) * c
        n += c
    s = round(tot / n) if n else score(fridge, DRINK["lager"]["lo"], DRINK["lager"]["hi"])
    return {"score": s, "words": words_for(s), "quip": quip(s, int(fridge * 10)), "by_stock": bool(n)}


def hot_drinks(garden):
    if garden is None or garden > 5:
        return None
    return {"title": "Too cold out for beer in the garden?",
            "drinks": ["Mulled wine", "Hot toddy", "Irish coffee", "Hot chocolate with a splash of rum",
                       "Imperial stout by the fire"],
            "text": f"It's {garden:.1f}°C in the garden. The bartender recommends something hot, and a coat."}


# ---- compressor cycles ----------------------------------------------------------------------

GAP = 12 * 60          # a longer gap between readings breaks the trace
TURN = 0.25            # °C either way before a fall or a rise counts
MIN_RUN = 3 * 60       # a fall shorter than this isn't a compressor run
MIN_DROP = 0.4
DOOR_RATE = 0.5 / 60   # °C a second: warming faster than this is the door, not the compressor resting


def cycles(points):
    """Compressor runs from fridge readings [(t, v)], oldest first. Each run is one fall in
    temperature from a peak to a trough: {"start", "end", "on" (seconds), "off" (seconds resting
    after it, None for the last), "top", "bottom", "door" (the rise before it was the door)}."""
    pts = []
    for i, (t, v) in enumerate(points):
        if v is None:
            continue
        w = [p[1] for p in points[max(0, i - 1):i + 2] if p[1] is not None and abs(p[0] - t) <= 150]
        pts.append((t, sum(w) / len(w)))
    runs = []
    if len(pts) < 3:
        return runs
    seg_start = 0
    for i in range(1, len(pts) + 1):
        if i == len(pts) or pts[i][0] - pts[i - 1][0] > GAP:
            runs += _cycles_in(pts[seg_start:i])
            seg_start = i
    return runs


def _cycles_in(pts):
    if len(pts) < 3:
        return []
    ext = []            # turning points: (index, "peak" | "trough")
    direction = None
    hi_i = lo_i = 0
    for i in range(1, len(pts)):
        v = pts[i][1]
        if pts[i][1] > pts[hi_i][1]:
            hi_i = i
        if pts[i][1] < pts[lo_i][1]:
            lo_i = i
        if direction != "down" and pts[hi_i][1] - v >= TURN:
            ext.append((hi_i, "peak"))
            direction = "down"
            lo_i = i
        elif direction != "up" and v - pts[lo_i][1] >= TURN:
            ext.append((lo_i, "trough"))
            direction = "up"
            hi_i = i
    runs = []
    for j, (i, kind) in enumerate(ext):
        if kind != "peak" or j + 1 >= len(ext):
            continue
        k = ext[j + 1][0]
        t0, v0 = pts[i]
        t1, v1 = pts[k]
        if t1 - t0 < MIN_RUN or v0 - v1 < MIN_DROP:
            continue
        door = False
        if j > 0 and ext[j - 1][1] == "trough":
            tp, vp = pts[ext[j - 1][0]]
            if t0 > tp and (v0 - vp) / (t0 - tp) >= DOOR_RATE:
                door = True
        runs.append({"start": int(t0), "end": int(t1), "on": int(t1 - t0), "off": None,
                     "top": _r(v0, 2), "bottom": _r(v1, 2), "door": door})
    for a, b in zip(runs, runs[1:]):
        a["off"] = b["start"] - a["end"]
    return runs


def cycle_stats(runs, span, watts=70, price=24.5):
    """Totals for a list of runs over `span` seconds of readings."""
    if not runs:
        return {"runs": 0, "on_minutes": 0, "avg_on": None, "avg_off": None, "duty": None, "longest": None,
                "kwh": 0.0, "cost": 0.0, "per_hour": None}
    on = sum(r["on"] for r in runs)
    offs = [r["off"] for r in runs if r["off"] is not None and r["off"] < 6 * 3600]
    kwh = on / 3600 * watts / 1000
    return {"runs": len(runs), "on_minutes": round(on / 60), "avg_on": round(on / len(runs) / 60, 1),
            "avg_off": round(sum(offs) / len(offs) / 60, 1) if offs else None,
            "duty": round(100 * on / span) if span > 0 else None,
            "longest": max(runs, key=lambda r: r["on"]),
            "kwh": round(kwh, 3), "cost": round(kwh * price, 1),
            "per_hour": round(len(runs) / (span / 3600), 2) if span > 0 else None}


def _day_bounds(day):
    a = int(datetime.datetime.combine(day, datetime.time()).timestamp())
    b = int(datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time()).timestamp())
    return a, b


class FridgeApp:
    def __init__(self, hub, folder=None, clock=time.time):
        self.hub = hub
        self.clock = clock
        cfg = hub.config.data.setdefault("fridge_app", {})
        for k, v in DEFAULTS.items():
            cfg.setdefault(k, v)
        # The bartender started out as Barry. Saved settings move to the new name once; anyone who
        # picks Barry again after that keeps it.
        if not cfg.get("bartender_renamed"):
            cfg["bartender_renamed"] = True
            if cfg["bartender"] == "Barry":
                cfg["bartender"] = DEFAULTS["bartender"]
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(hub.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "fridgeapp.db"), check_same_thread=False)
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS cycle_days (day TEXT PRIMARY KEY, runs INTEGER, on_s INTEGER, span INTEGER, "
            "longest INTEGER, door_runs INTEGER, avg_off REAL);"
            "CREATE TABLE IF NOT EXISTS notes (t INTEGER NOT NULL, kind TEXT NOT NULL, title TEXT, message TEXT);"
            "CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, t INTEGER);")
        self.db.commit()
        self._cache = {}
        self._stop = threading.Event()

    # ---- settings -------------------------------------------------------------------------

    @property
    def cfg(self):
        return self.hub.config.data["fridge_app"]

    def update_settings(self, body):
        out = dict(self.cfg)
        for k in NOTE_KEYS:
            if k in body:
                out[k] = bool(body[k])
        if "bartender" in body:
            name = re.sub(r"[^\w '\-]", "", str(body["bartender"] or ""))[:24].strip()
            out["bartender"] = name or DEFAULTS["bartender"]
        if "ai_source" in body:
            out["ai_source"] = str(body["ai_source"] or "")[:40]
        for k, lo, hi in (("watts", 10, 500), ("price", 1, 200)):
            if k in body:
                try:
                    out[k] = round(max(lo, min(hi, float(body[k]))), 1)
                except (TypeError, ValueError):
                    raise ValueError("Watts and price must be numbers")
        if "beer_oclock_day" in body:
            try:
                out["beer_oclock_day"] = max(0, min(6, int(body["beer_oclock_day"])))
            except (TypeError, ValueError):
                raise ValueError("Pick a day")
        if "beer_oclock_time" in body:
            t = str(body["beer_oclock_time"] or "")
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                raise ValueError("Give the time like 17:00")
            out["beer_oclock_time"] = t
        if "fridge_lat" in body or "fridge_lon" in body:
            la, lo = body.get("fridge_lat"), body.get("fridge_lon")
            if la is None or lo is None:
                out["fridge_lat"] = out["fridge_lon"] = None
            else:
                try:
                    la, lo = float(la), float(lo)
                except (TypeError, ValueError):
                    raise ValueError("That isn't a place")
                if not (-90 <= la <= 90 and -180 <= lo <= 180):
                    raise ValueError("That isn't a place")
                out["fridge_lat"], out["fridge_lon"] = round(la, 6), round(lo, 6)
        self.hub.config.data["fridge_app"] = out
        self.hub.config.save()
        self._cache.clear()
        return out

    def where(self):
        """Where the fridge is, for the phone's "distance to the fridge": set in the app, else the
        postcode in Settings > Your area (the phone falls back to its own home spot first)."""
        c = self.cfg
        if c.get("fridge_lat") is not None and c.get("fridge_lon") is not None:
            return {"lat": c["fridge_lat"], "lon": c["fridge_lon"], "source": "set"}
        area = getattr(self.hub, "area", None)
        try:
            a = area.settings if area is not None else {}
            if a.get("lat") is not None and a.get("lon") is not None:
                return {"lat": a["lat"], "lon": a["lon"], "source": "postcode", "place": a.get("postcode") or ""}
        except Exception:
            pass
        return None

    # ---- where the readings are ---------------------------------------------------------

    @property
    def bf(self):
        return getattr(self.hub, "beer_fridge", None)

    @property
    def ex(self):
        return getattr(self.hub, "extras", None)

    def _rid(self, which):
        bf = self.bf
        r = bf.reading(which) if bf is not None else None
        return r["id"] if r else None

    def _garden_dev(self):
        cl = getattr(self.hub, "climate", None)
        if cl is None:
            return None
        try:
            sens = cl.sensors()
        except Exception:
            return None
        return sens[0]["id"] if sens else None

    def now_temps(self):
        out = {"fridge": None, "garage": None, "garden": None}
        ex = self.ex
        for which in ("fridge", "garage"):
            rid = self._rid(which)
            if rid and ex is not None:
                out[which] = (ex.latest.get(rid) or {}).get("value")
                if out[which] is None:
                    with ex._lock:
                        row = ex.db.execute("SELECT v FROM readings WHERE id = ? AND t >= ? ORDER BY t DESC LIMIT 1",
                                            (rid, int(self.clock()) - 1800)).fetchone()
                    out[which] = row[0] if row else None
        cl = getattr(self.hub, "climate", None)
        if cl is not None:
            try:
                cur = cl.current()
                if cur:
                    out["garden"] = cur[0].get("temperature")
            except Exception:
                log.debug("No garden temperature", exc_info=True)
        return {k: _r(v, 2) for k, v in out.items()}

    def _points(self, which, a, b):
        """Raw (t, v) readings between two times."""
        if which == "garden":
            cl = getattr(self.hub, "climate", None)
            dev = self._garden_dev()
            if cl is None or dev is None:
                return []
            with cl._lock:
                rows = cl.db.execute("SELECT t, temperature FROM climate WHERE device = ? AND t >= ? AND t < ? "
                                     "AND temperature IS NOT NULL ORDER BY t", (dev, a, b)).fetchall()
                rows += [(r[0], r[2]) for r in cl._buffer if r[1] == dev and a <= r[0] < b and r[2] is not None]
            return sorted(rows)
        rid = self._rid(which)
        ex = self.ex
        if not rid or ex is None:
            return []
        with ex._lock:
            return ex.db.execute("SELECT t, v FROM readings WHERE id = ? AND t >= ? AND t < ? ORDER BY t",
                                 (rid, a, b)).fetchall()

    def _buckets(self, which, a, b, step):
        """Averages, lows and highs per `step` seconds (or per local day when step is "day")."""
        if which == "garden":
            cl = getattr(self.hub, "climate", None)
            dev = self._garden_dev()
            if cl is None or dev is None:
                return []
            db, lock, sql = cl.db, cl._lock, ("FROM climate WHERE device = ? AND t >= ? AND t < ? "
                                              "AND temperature IS NOT NULL", "temperature")
            key = dev
        else:
            rid = self._rid(which)
            ex = self.ex
            if not rid or ex is None:
                return []
            db, lock, sql = ex.db, ex._lock, ("FROM readings WHERE id = ? AND t >= ? AND t < ?", "v")
            key = rid
        col = sql[1]
        if step == "day":
            q = (f"SELECT date(t, 'unixepoch', 'localtime') AS d, AVG({col}), MIN({col}), MAX({col}), MIN(t) "
                 f"{sql[0]} GROUP BY d ORDER BY d")
        else:
            q = f"SELECT (t / {int(step)}) * {int(step)} AS d, AVG({col}), MIN({col}), MAX({col}), MIN(t) {sql[0]} GROUP BY d ORDER BY d"
        with lock:
            rows = db.execute(q, (key, a, b)).fetchall()
        out = []
        for d, avg, lo, hi, t0 in rows:
            t = int(datetime.datetime.combine(datetime.date.fromisoformat(d), datetime.time(12)).timestamp()) \
                if step == "day" else int(d) + int(step) // 2
            out.append({"t": t, "avg": _r(avg), "lo": _r(lo), "hi": _r(hi)})
        return out

    # ---- compressor -----------------------------------------------------------------------

    def runs_between(self, a, b):
        pts = self._points("fridge", a - 1800, b)
        return [r for r in cycles(pts) if a <= r["start"] < b]

    def _span(self, a, b):
        """Seconds of fridge readings actually logged between two times (gaps don't count)."""
        pts = self._points("fridge", a, b)
        tot = 0
        for (t0, _), (t1, _) in zip(pts, pts[1:]):
            if t1 - t0 <= GAP:
                tot += t1 - t0
        return tot

    def fill_cycle_days(self, back=400):
        """Works out (once) each finished day's compressor runs, so a year loads quickly."""
        if not self._rid("fridge"):
            return 0
        today = datetime.date.fromtimestamp(self.clock())
        with self._lock:
            done = {r[0] for r in self.db.execute("SELECT day FROM cycle_days")}
        ex = self.ex
        with ex._lock:
            first = ex.db.execute("SELECT MIN(t) FROM readings WHERE id = ?", (self._rid("fridge"),)).fetchone()[0]
        if first is None:
            return 0
        start = max(today - datetime.timedelta(days=back), datetime.date.fromtimestamp(first))
        n = 0
        d = start
        while d < today:
            iso = d.isoformat()
            if iso not in done:
                a, b = _day_bounds(d)
                runs = self.runs_between(a, b)
                span = self._span(a, b)
                offs = [r["off"] for r in runs if r["off"] is not None and r["off"] < 6 * 3600]
                with self._lock:
                    self.db.execute("INSERT OR REPLACE INTO cycle_days VALUES (?,?,?,?,?,?,?)",
                                    (iso, len(runs), sum(r["on"] for r in runs), span,
                                     max((r["on"] for r in runs), default=0), sum(1 for r in runs if r["door"]),
                                     sum(offs) / len(offs) if offs else None))
                    self.db.commit()
                n += 1
            d += datetime.timedelta(days=1)
        return n

    def compressor(self, days=30):
        now = int(self.clock())
        s = self.cfg
        last24 = self.runs_between(now - 86400, now)
        span24 = self._span(now - 86400, now)
        today = datetime.date.fromtimestamp(now)
        ta, _ = _day_bounds(today)
        t_runs = [r for r in last24 if r["start"] >= ta]
        six = [r for r in last24 if r["start"] >= now - 6 * 3600]
        with self._lock:
            rows = self.db.execute("SELECT day, runs, on_s, span, longest, door_runs, avg_off FROM cycle_days "
                                   "WHERE day >= ? ORDER BY day",
                                   ((today - datetime.timedelta(days=max(1, days) - 1)).isoformat(),)).fetchall()
            allrows = self.db.execute("SELECT day, runs, on_s, span, longest FROM cycle_days").fetchall()
        per_day = [{"day": d, "runs": n, "on_minutes": round(on / 60), "duty": round(100 * on / sp) if sp else None,
                    "longest": round(lg / 60) if lg else 0, "door_runs": dr, "avg_off": _r(ao / 60) if ao else None,
                    "kwh": round(on / 3600 * s["watts"] / 1000, 3)} for d, n, on, sp, lg, dr, ao in rows]
        tspan = self._span(ta, now)
        tst = cycle_stats(t_runs, tspan, s["watts"], s["price"])
        per_day.append({"day": today.isoformat(), "runs": tst["runs"], "on_minutes": tst["on_minutes"],
                        "duty": tst["duty"], "longest": round(tst["longest"]["on"] / 60) if tst["longest"] else 0,
                        "door_runs": sum(1 for r in t_runs if r["door"]), "avg_off": tst["avg_off"], "kwh": tst["kwh"],
                        "today": True})
        hist = collections.Counter()
        for r in last24:
            hist[min(60, int(r["on"] // 300) * 5)] += 1
        by_hour = collections.Counter()
        for r in last24:
            by_hour[datetime.datetime.fromtimestamp(r["start"]).hour] += 1
        on_all = sum(r[2] for r in allrows) + sum(r["on"] for r in t_runs)
        total_kwh = on_all / 3600 * s["watts"] / 1000
        year = (today - datetime.timedelta(days=365)).isoformat()
        year_on = sum(r[2] for r in allrows if r[0] >= year) + sum(r["on"] for r in t_runs)
        month = today.replace(day=1).isoformat()
        month_on = sum(r[2] for r in allrows if r[0] >= month) + sum(r["on"] for r in t_runs)
        record = max(allrows, key=lambda r: r[4], default=None)
        st6 = cycle_stats(six, self._span(now - 6 * 3600, now), s["watts"], s["price"])
        verdict = self._compressor_verdict(cycle_stats(last24, span24, s["watts"], s["price"]))
        return {"last24": cycle_stats(last24, span24, s["watts"], s["price"]), "six_hours": st6,
                "today": tst, "runs": [{k: r[k] for k in ("start", "end", "on", "off", "top", "bottom", "door")}
                                       for r in last24],
                "per_day": per_day, "run_lengths": [[k, hist[k]] for k in range(0, 65, 5)],
                "by_hour": [by_hour.get(h, 0) for h in range(24)],
                "total": {"hours": round(on_all / 3600, 1), "kwh": round(total_kwh, 2),
                          "cost": round(total_kwh * s["price"] / 100, 2), "runs": sum(r[1] for r in allrows) + len(t_runs)},
                "year": {"hours": round(year_on / 3600, 1), "kwh": round(year_on / 3600 * s["watts"] / 1000, 1),
                         "cost": round(year_on / 3600 * s["watts"] / 1000 * s["price"] / 100, 2)},
                "month": {"hours": round(month_on / 3600, 1), "kwh": round(month_on / 3600 * s["watts"] / 1000, 2),
                          "cost": round(month_on / 3600 * s["watts"] / 1000 * s["price"] / 100, 2)},
                "record_run": {"day": record[0], "minutes": round(record[4] / 60)} if record and record[4] else None,
                "verdict": verdict, "watts": s["watts"], "price": s["price"]}

    @staticmethod
    def _compressor_verdict(st):
        d = st.get("duty")
        if d is None or not st.get("runs"):
            return {"level": "unknown", "text": "Not enough readings yet to spot the compressor. Give it a few hours."}
        if d >= 85:
            return {"level": "bad", "text": f"Working flat out ({d}% of the time). Door seal? Too much warm beer at once? "
                                           "Or it's just very warm in the garage."}
        if d >= 65:
            return {"level": "warn", "text": f"Working hard: on {d}% of the time. It's earning its keep."}
        if st.get("avg_on") is not None and st["avg_on"] < 4 and st["runs"] > 30:
            return {"level": "warn", "text": "Lots of very short runs (short-cycling). The thermostat might be twitchy."}
        if d <= 15:
            return {"level": "good", "text": f"Barely breaking a sweat: on {d}% of the time. The garage is helping."}
        return {"level": "good", "text": f"Healthy rhythm: {st['runs']} runs in a day, on about {d}% of the time."}

    # ---- door -----------------------------------------------------------------------------

    def doors(self, days=365, until=None):
        """Door openings, as they stand now, or as they stood at `until` (the public page shows them
        a week behind, publicfridge.py)."""
        bf = self.bf
        if bf is None:
            return None
        now = self.clock() if until is None else until
        top = int(now) + 1
        today = datetime.date.fromtimestamp(now)
        start = today - datetime.timedelta(days=days - 1)
        a = int(datetime.datetime.combine(start, datetime.time()).timestamp())
        with bf._lock:
            opens = [t for (t,) in bf.db.execute("SELECT t FROM events WHERE kind = 'opened' AND t >= ? AND t < ? ORDER BY t", (a, top))]
            shuts = bf.db.execute("SELECT t, minutes FROM events WHERE kind = 'shut' AND t >= ? AND t < ? ORDER BY t", (a, top)).fetchall()
            total = bf.db.execute("SELECT COUNT(*), MIN(t) FROM events WHERE kind = 'opened' AND t < ?", (top,)).fetchone()
        by_day = collections.Counter(datetime.date.fromtimestamp(t).isoformat() for t in opens)
        grid = [[0] * 24 for _ in range(7)]
        h90 = now - 90 * 86400
        for t in opens:
            if t >= h90:
                dt = datetime.datetime.fromtimestamp(t)
                grid[dt.weekday()][dt.hour] += 1
        series = [[(start + datetime.timedelta(days=i)).isoformat(), by_day.get((start + datetime.timedelta(days=i)).isoformat(), 0)]
                  for i in range(days)]
        month_start = today.replace(day=1).isoformat()
        year_start = today.replace(month=1, day=1).isoformat()
        week = sum(n for _, n in series[-7:])
        prev_week = sum(n for _, n in series[-14:-7])
        best = max(by_day.items(), key=lambda kv: kv[1]) if by_day else None
        hours = [sum(grid[d][h] for d in range(7)) for h in range(24)]
        wdays = [sum(grid[d]) for d in range(7)]
        busiest_hour = max(range(24), key=lambda h: hours[h]) if any(hours) else None
        busiest_day = max(range(7), key=lambda d: wdays[d]) if any(wdays) else None
        mins = [m for _, m in shuts if m is not None]
        logged_days = max(1, (today - datetime.date.fromtimestamp(total[1])).days + 1) if total[1] else 1
        month_by = collections.Counter(d[:7] for d in by_day)
        return {"today": by_day.get(today.isoformat(), 0), "week": week, "prev_week": prev_week,
                "month": sum(n for d, n in by_day.items() if d >= month_start),
                "year": sum(n for d, n in by_day.items() if d >= year_start),
                "all_time": total[0] or 0, "per_day_avg": round((total[0] or 0) / logged_days, 1),
                "by_day": series[-60:], "by_month": [[m, month_by[m]] for m in sorted(month_by)][-12:],
                "grid": grid, "hours": hours, "weekdays": wdays,
                "busiest_hour": busiest_hour, "busiest_day": busiest_day,
                "record": {"day": best[0], "count": best[1]} if best else None,
                "last": opens[-1] if opens else None,
                "avg_open_minutes": _r(sum(mins) / len(mins)) if mins else None,
                "longest_open": _r(max(mins)) if mins else None,
                "night_raids": sum(1 for t in opens if datetime.datetime.fromtimestamp(t).hour < 5 and t >= now - 30 * 86400),
                "personality": self._door_personality(busiest_hour, busiest_day, week, prev_week)}

    @staticmethod
    def _door_personality(hour, day, week, prev):
        if hour is None:
            return "The door's a mystery. Nobody's been in yet (or the sensor hasn't noticed)."
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        when = ("a midnight raider" if hour < 5 else "an early bird (beer for breakfast?)" if hour < 11 else
                "a lunchtime sipper" if hour < 16 else "a teatime regular" if hour < 20 else "an evening connoisseur")
        trend = ""
        if prev:
            if week > prev * 1.3:
                trend = f" Up {round(100 * (week - prev) / prev)}% on last week. Steady on."
            elif week < prev * 0.7:
                trend = " Quieter than last week. Dry January come early?"
        return f"Your household is {when}, busiest on {days[day]}s around {hour:02d}:00.{trend}"

    # ---- history ----------------------------------------------------------------------------

    def _keep(self, key, value, most=60):
        """Remembers a worked-out answer, dropping the oldest ones so the memory stays small."""
        with self._lock:
            self._cache[key] = value
            while len(self._cache) > most:
                self._cache.pop(next(iter(self._cache)))
        return value

    def history(self, period="day", offset=0, doors_until=None):
        """A day, week, month or year. With `doors_until`, door openings and drinks taken out after that
        time are left out, and "doors_hidden" says so when that's any of the period."""
        period = period if period in ("day", "week", "month", "year") else "day"
        offset = max(-3650, min(0, int(offset)))
        now = datetime.datetime.fromtimestamp(self.clock())
        today = now.date()
        if period == "day":
            d = today + datetime.timedelta(days=offset)
            a, b = _day_bounds(d)
            step, label = 600, d.strftime("%A %-d %B %Y") if os.name != "nt" else d.strftime("%A %d %B %Y")
        elif period == "week":
            end = today + datetime.timedelta(days=7 * offset)
            start = end - datetime.timedelta(days=6)
            a, _ = _day_bounds(start)
            _, b = _day_bounds(end)
            step, label = 3600, f"{start.strftime('%d %b')} to {end.strftime('%d %b %Y')}"
        elif period == "month":
            y, m = today.year, today.month + offset
            while m < 1:
                y, m = y - 1, m + 12
            start = datetime.date(y, m, 1)
            nxt = datetime.date(y + (m == 12), 1 if m == 12 else m + 1, 1)
            a, _ = _day_bounds(start)
            b, _ = _day_bounds(nxt)
            step, label = "day", start.strftime("%B %Y")
        else:
            y = today.year + offset
            a, _ = _day_bounds(datetime.date(y, 1, 1))
            b, _ = _day_bounds(datetime.date(y + 1, 1, 1))
            step, label = "day", str(y)
        key = ("hist", period, offset, doors_until is not None, int(self.clock() // CACHE_SECONDS))
        hit = self._cache.get(key)
        if hit:
            return hit
        b_eff = min(b, int(self.clock()) + 1)
        series = {w: self._buckets(w, a, b_eff, step) for w in ("fridge", "garage", "garden")}
        stats = {}
        for w, pts in series.items():
            vals = [p["avg"] for p in pts if p["avg"] is not None]
            if vals:
                lo = min(pts, key=lambda p: p["lo"] if p["lo"] is not None else 999)
                hi = max(pts, key=lambda p: p["hi"] if p["hi"] is not None else -999)
                stats[w] = {"avg": _r(sum(vals) / len(vals)), "low": lo["lo"], "low_t": lo["t"], "high": hi["hi"],
                            "high_t": hi["t"], "spread": _r(statistics.pstdev(vals), 2) if len(vals) > 1 else 0}
        fr = self._points("fridge", a, b_eff) if period in ("day", "week") else None
        inr = None
        if fr:
            inr = round(100 * sum(1 for _, v in fr if RIGHT_RANGE[0] <= v <= RIGHT_RANGE[1]) / len(fr))
        elif series["fridge"]:
            pts = [p for p in series["fridge"] if p["avg"] is not None]
            inr = round(100 * sum(1 for p in pts if RIGHT_RANGE[0] <= p["avg"] <= RIGHT_RANGE[1]) / len(pts)) if pts else None
        # Door openings and compressor runs in the period
        door_b = b if doors_until is None else max(a, min(b, int(doors_until)))
        doors = collections.Counter()
        bf = self.bf
        if bf is not None:
            with bf._lock:
                for (t,) in bf.db.execute("SELECT t FROM events WHERE kind = 'opened' AND t >= ? AND t < ?", (a, door_b)):
                    doors[self._bucket_key(t, step)] += 1
        if period in ("day", "week"):
            runs = self.runs_between(a, b_eff)
            comp = collections.Counter(self._bucket_key(r["start"], step) for r in runs)
            span = self._span(a, b_eff)
            cst = cycle_stats(runs, span, self.cfg["watts"], self.cfg["price"])
            cst.pop("longest", None)
            run_marks = [[r["start"], r["end"]] for r in runs] if period == "day" else []
        else:
            with self._lock:
                rows = self.db.execute("SELECT day, runs, on_s, span FROM cycle_days WHERE day >= ? AND day < ?",
                                       (datetime.date.fromtimestamp(a).isoformat(), datetime.date.fromtimestamp(b).isoformat())).fetchall()
            comp = collections.Counter({self._bucket_key(_day_bounds(datetime.date.fromisoformat(d))[0] + 43200, step): n
                                        for d, n, _, _ in rows})
            on = sum(r[2] for r in rows)
            span = sum(r[3] for r in rows)
            kwh = on / 3600 * self.cfg["watts"] / 1000
            cst = {"runs": sum(r[1] for r in rows), "on_minutes": round(on / 60), "duty": round(100 * on / span) if span else None,
                   "kwh": round(kwh, 2), "cost": round(kwh * self.cfg["price"], 1)}
            run_marks = []
        drunk = 0
        if bf is not None:
            with bf._lock:
                drunk = -(bf.db.execute("SELECT SUM(delta) FROM moves WHERE delta < 0 AND t >= ? AND t < ?",
                                        (a, door_b)).fetchone()[0] or 0)
        out = {"period": period, "offset": offset, "label": label, "from": a, "to": b, "step": step,
               "series": series, "stats": stats, "in_range_pct": inr,
               "doors": sorted([[k, v] for k, v in doors.items()]), "doors_total": sum(doors.values()),
               "compressor": cst, "compressor_by": sorted([[k, v] for k, v in comp.items()]), "run_marks": run_marks,
               "drunk": drunk, "doors_hidden": door_b < b_eff, "has_older": self._has_older(a)}
        return self._keep(key, out)

    @staticmethod
    def _bucket_key(t, step):
        if step == "day":
            d = datetime.date.fromtimestamp(t)
            return int(datetime.datetime.combine(d, datetime.time(12)).timestamp())
        return (int(t) // step) * step + step // 2

    def _has_older(self, a):
        ex = self.ex
        rid = self._rid("fridge")
        if ex is None or not rid:
            return False
        with ex._lock:
            first = ex.db.execute("SELECT MIN(t) FROM readings WHERE id = ?", (rid,)).fetchone()[0]
        return bool(first and first < a)

    # ---- the whole picture ------------------------------------------------------------------

    def mood(self, fridge, state):
        state = state or {}
        if fridge is None:
            k = "unknown"
        elif state.get("door"):
            k = "door"
        elif state.get("cold"):
            k = "cold"
        elif state.get("warm"):
            k = "warm"
        elif state.get("opening"):
            k = "opening"
        elif 2.5 <= fridge <= 6:
            k = "perfect"
        elif fridge < 2.5:
            k = "chilly"
        else:
            k = "mild"
        m = next(x for x in MOODS if x[0] == k)
        return {"key": k, "mood": m[1], "emoji": m[2], "line": m[3]}

    def index(self, in_range, spread, doors_today, doors_avg, duty):
        """The Lancashire Fridge Index: 1000 for a fridge that's always right, steady, left alone
        and runs its compressor about a third of the time."""
        parts = {}
        parts["in_range"] = round(4 * (in_range if in_range is not None else 50))
        parts["steady"] = round(200 * max(0.0, 1 - (spread if spread is not None else 1.0) / 2.0))
        if doors_avg:
            ratio = doors_today / max(1.0, doors_avg)
            parts["door"] = round(200 * max(0.0, min(1.0, 1.25 - ratio / 2)))
        else:
            parts["door"] = 150 if not doors_today else 120
        if duty is None:
            parts["efficiency"] = 120
        else:
            parts["efficiency"] = round(200 * max(0.0, 1 - abs(duty - 35) / 55))
        total = max(0, min(1000, sum(parts.values())))
        title = next(t for lim, t in INDEX_TITLES if total >= lim)
        return {"score": total, "title": title, "parts": parts}

    def achievements(self, temps, doors, comp, stock_n, low, idx, in_range):
        f = temps.get("fridge")
        rec = doors.get("record") if doors else None
        got = [
            ("iron", "Iron Curtain", "🚪", "No door openings yet today", bool(doors) and doors["today"] == 0 and
             datetime.datetime.fromtimestamp(self.clock()).hour >= 12),
            ("rush", "Rush Hour", "🏃", "20 or more openings in a day", bool(rec and rec["count"] >= 20)),
            ("cool", "Cool Customer", "😎", "In the right range all day", in_range == 100),
            ("arctic", "Arctic Monkey", "🐒", "Fridge at 1°C or colder", f is not None and f <= 1),
            ("owl", "Night Owl", "🦉", "A door opening between midnight and 5am this month",
             bool(doors) and doors.get("night_raids", 0) > 0),
            ("stocked", "Fully Stocked", "📦", "24 or more drinks in", stock_n >= 24),
            ("last", "Last Orders", "🔔", "Nearly out of beer", 0 < stock_n <= low),
            ("dry", "Bone Dry", "🏜️", "Nothing left in the fridge", stock_n == 0),
            ("marathon", "Marathon Compressor", "🏃‍♂️", "A compressor run over an hour",
             bool(comp and comp.get("record_run") and comp["record_run"]["minutes"] >= 60)),
            ("gold", "Red Rose Gold", "🌹", "Lancashire Fridge Index over 900", bool(idx and idx["score"] >= 900)),
            ("garage", "Northern Climate", "🌧️", "The garage is colder than the fridge",
             f is not None and temps.get("garage") is not None and temps["garage"] < f),
            ("thousand", "Door Millionaire", "🚪", "1,000 door openings all-time", bool(doors) and doors["all_time"] >= 1000),
        ]
        return [{"key": k, "name": n, "emoji": e, "text": t, "got": bool(g)} for k, n, e, t, g in got]

    def facts(self, temps, doors, comp, stock):
        out = []
        f, g, gd = temps.get("fridge"), temps.get("garage"), temps.get("garden")
        if doors and doors.get("year"):
            per = doors["year"] / max(1, datetime.date.fromtimestamp(self.clock()).timetuple().tm_yday)
            out.append(f"Door opened {doors['year']:,} times this year: {per:.1f} a day.")
        if doors and doors.get("record"):
            rd = datetime.date.fromisoformat(doors['record']['day'])
            out.append(f"Door record: {doors['record']['count']} openings on {rd.strftime('%A')} {rd.day} {rd.strftime('%B %Y')}.")
        if comp and comp.get("month", {}).get("hours"):
            m = comp["month"]
            out.append(f"Compressor has run {m['hours']} hours this month: about £{m['cost']:.2f} of electricity.")
        if comp and comp.get("total", {}).get("runs"):
            out.append(f"{comp['total']['runs']:,} compressor runs since records began.")
        if f is not None and g is not None:
            diff = g - f
            out.append(f"The garage is {abs(diff):.1f}°C {'warmer' if diff > 0 else 'colder'} than the fridge.")
        if gd is not None and f is not None:
            if gd < f:
                out.append(f"The garden ({gd:.1f}°C) is colder than the fridge. Lancashire: nature's beer fridge.")
            else:
                out.append(f"The fridge is {gd - f:.1f}°C colder than the garden.")
        if stock:
            n = sum(b["count"] for b in stock)
            out.append(f"{n} drinks in stock across {len(stock)} kinds.")
        if doors and doors.get("busiest_hour") is not None:
            out.append(f"Thirstiest hour: {doors['busiest_hour']:02d}:00.")
        out.append("Certified the most sophisticated fridge in Lancashire (by the fridge).")
        return out

    def summary(self):
        key = ("sum", int(self.clock() // 20))
        hit = self._cache.get(key)
        if hit:
            return hit
        bf = self.bf
        temps = self.now_temps()
        stock = bf.stock() if bf is not None else []
        fblock = None
        if bf is not None:
            try:
                fblock = bf._block("fridge", 30)
            except Exception:
                log.exception("Fridge block")
        state = dict((fblock or {}).get("state") or {})
        state["opening"] = bool((fblock or {}).get("opening_now"))
        try:
            doors = self.doors()
        except Exception:
            log.exception("Door stats")
            doors = None
        try:
            comp = self.compressor(30)
        except Exception:
            log.exception("Compressor stats")
            comp = None
        now = int(self.clock())
        h24 = {w: self._buckets(w, now - 86400, now + 1, 600) for w in ("fridge", "garage", "garden")}
        vals = [p["avg"] for p in h24["fridge"] if p["avg"] is not None]
        spread = statistics.pstdev(vals) if len(vals) > 1 else None
        in_range = (fblock or {}).get("in_range_pct")
        idx = self.index(in_range, spread, (doors or {}).get("today", 0), (doors or {}).get("per_day_avg"),
                         ((comp or {}).get("last24") or {}).get("duty"))
        seed = int(datetime.date.fromtimestamp(now).strftime("%j"))
        n_stock = sum(b["count"] for b in stock)
        low = (bf.cfg.get("low_stock", 2) if bf is not None else 2)
        today_rows = {}
        for w in ("fridge", "garage", "garden"):
            pts = [p for p in h24[w] if p["avg"] is not None]
            if pts:
                today_rows[w] = {"low": min(p["lo"] for p in pts), "high": max(p["hi"] for p in pts)}
        out = {
            "name": "A.S.D Beer Fridge", "bartender": self.cfg["bartender"], "now": now,
            "temps": temps, "range24": today_rows, "h24": h24, "state": state,
            "has": {"fridge": self._rid("fridge") is not None, "garage": self._rid("garage") is not None,
                    "garden": self._garden_dev() is not None},
            "drinkability": drinkability(temps["fridge"], stock),
            "mood": self.mood(temps["fridge"], state),
            "recommend": recommend(temps["fridge"], temps["garden"], stock, 4, seed),
            "best_cellars": best_cellars(temps),
            "matrix": matrix(temps),
            "hot": hot_drinks(temps["garden"]),
            "in_range_pct": in_range, "index": idx,
            "doors": doors, "compressor": {k: v for k, v in (comp or {}).items() if k != "runs"} if comp else None,
            "compressor_runs": (comp or {}).get("runs") or [],
            "stock": stock, "stock_total": n_stock, "drunk_week": sum(d["count"] for d in bf.drunk(7)) if bf else 0,
            "drunk": bf.drunk(30) if bf else [],
            "alerts": bf.alerts_log(30) if bf else [], "notes": self.notes_log(30),
            "pint": bf.pint() if bf else None,
            "records": (fblock or {}).get("records") or {},
            "where": self.where(),
            "settings": dict(self.cfg), "fridge_settings": dict(bf.cfg) if bf else {},
            "styles": [{"key": k, "name": v["name"]} for k, v in STYLE.items()],
            "readings": [{"id": r["id"], "name": r["name"]} for r in (self.ex.readings if self.ex is not None else [])],
        }
        out["achievements"] = self.achievements(temps, doors, comp, n_stock, low, idx, in_range)
        out["facts"] = self.facts(temps, doors, comp, stock)
        return self._keep(key, out)

    def drinkability_now(self, temps=None, stock=None):
        temps = temps or self.now_temps()
        bf = self.bf
        return drinkability(temps.get("fridge"), stock if stock is not None else (bf.stock() if bf else []))

    def widget(self):
        """What the phone widget draws: drinkability, the three temperatures, doors and the index."""
        s = self.summary()
        rec = (s.get("recommend") or [None])[0]
        return {"temps": s["temps"], "drinkability": s["drinkability"], "mood": s["mood"],
                "doors_today": (s.get("doors") or {}).get("today"), "index": s["index"],
                "duty": ((s.get("compressor") or {}).get("last24") or {}).get("duty"),
                "runs24": ((s.get("compressor") or {}).get("last24") or {}).get("runs"),
                "best": rec, "stock_total": s["stock_total"],
                "fridge24": [[p["t"], p["avg"]] for p in s["h24"]["fridge"]],
                "updated": datetime.datetime.fromtimestamp(self.clock()).strftime("%H:%M")}

    # ---- notifications ----------------------------------------------------------------------

    def notes_log(self, limit=30):
        with self._lock:
            rows = self.db.execute("SELECT t, kind, title, message FROM notes ORDER BY t DESC LIMIT ?", (limit,)).fetchall()
        return [{"t": t, "kind": k, "title": ti, "message": m} for t, k, ti, m in rows]

    def _sent(self, key):
        with self._lock:
            r = self.db.execute("SELECT t FROM sent WHERE key = ?", (key,)).fetchone()
        return r[0] if r else None

    def note(self, kind, key, title, message):
        """Sends a fridge notification once per key."""
        if self._sent(key):
            return False
        now = int(self.clock())
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO sent VALUES (?,?)", (key, now))
            self.db.execute("INSERT INTO notes VALUES (?,?,?,?)", (now, kind, title, message))
            self.db.execute("DELETE FROM notes WHERE t < ?", (now - 365 * 86400,))
            self.db.commit()
        try:
            self.hub.events.publish({"type": "fridge_note", "kind": kind, "title": title, "message": message})
        except Exception:
            log.exception("Couldn't send the fridge notification")
        return True

    def tick(self):
        """Checked every minute: the fun (and useful) notifications."""
        s = self.cfg
        bf = self.bf
        if bf is None:
            return
        now = int(self.clock())
        dt = datetime.datetime.fromtimestamp(now)
        day = dt.date().isoformat()
        temps = self.now_temps()
        f = temps["fridge"]
        stock = bf.stock()
        total = sum(b["count"] for b in stock)
        name = s["bartender"]
        # Beer o'clock
        if s.get("beer_oclock") and dt.weekday() == s["beer_oclock_day"]:
            hh, mm = map(int, s["beer_oclock_time"].split(":"))
            if (dt.hour, dt.minute) >= (hh, mm) and dt.hour < hh + 2:
                rec = recommend(f, temps["garden"], stock, 1)
                pick = f" Tonight's pick: {rec[0]['name']} ({rec[0]['words'].lower()} at {f:.1f}°C)." if rec and f is not None else ""
                days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
                self.note("beer_oclock", f"oclock:{day}", f"🍺 It's beer o'clock",
                          f"It's {days[dt.weekday()]}. {name} has polished a glass.{pick}")
        # Beers are ready after a restock
        if s.get("note_ready") and f is not None:
            with bf._lock:
                row = bf.db.execute("SELECT MAX(t) FROM moves WHERE delta > 0 AND t >= ?", (now - 6 * 3600,)).fetchone()
            added = row[0] if row else None
            if added and now - added >= 20 * 60:
                kinds = {stock_drink_key(b["style"]) for b in stock if b["count"] > 0} or {"lager"}
                if all(score(f, DRINK[k]["lo"], DRINK[k]["hi"]) >= 75 for k in kinds):
                    mins = round((now - added) / 60)
                    self.note("ready", f"ready:{added}", "❄️ The beers are ready",
                              f"The new stock has chilled to {f:.1f}°C in {mins} minutes. {name} says: pour away.")
        # Running low
        low = bf.cfg.get("low_stock", 2)
        if s.get("note_low"):
            if 0 < total <= low or (total == 0 and stock is not None and self._had_stock()):
                with bf._lock:
                    last_add = bf.db.execute("SELECT MAX(t) FROM moves WHERE delta > 0").fetchone()[0] or 0
                self.note("low", f"low:{last_add}", "🔔 Last orders",
                          "The fridge is empty. This is a crisis." if total == 0 else
                          f"Only {total} drink{'s' if total != 1 else ''} left. Time for a trip to the shop.")
        # Compressor working too hard
        if s.get("note_hard_work"):
            runs = self.runs_between(now - 6 * 3600, now)
            span = self._span(now - 6 * 3600, now)
            st = cycle_stats(runs, span)
            if span >= 5 * 3600 and (st["duty"] or 0) >= 85:
                self.note("hard_work", f"hard:{day}", "🔧 The compressor is working flat out",
                          f"It's been running {st['duty']}% of the last 6 hours. Check the door seal and that "
                          "nothing's blocking the vents.")
        # Door record
        if s.get("note_door_record"):
            d = self.doors(400) or {}
            today_n = d.get("today", 0)
            with bf._lock:
                rows = bf.db.execute("SELECT date(t, 'unixepoch', 'localtime') AS d, COUNT(*) FROM events WHERE kind = 'opened' "
                                     "AND d < ? GROUP BY d ORDER BY 2 DESC LIMIT 1", (day,)).fetchone()
            prev = rows[1] if rows else 0
            if prev >= 5 and today_n > prev:
                self.note("door_record", f"record:{day}", "🏆 New door record!",
                          f"{today_n} openings today beats the old record of {prev}. Is there a party?")
        # The garage is colder than the fridge
        if s.get("note_garage_tip") and temps["garage"] is not None and f is not None and temps["garage"] < f - 0.5 \
                and temps["garage"] > -1:
            self.note("garage_tip", f"garage:{day}", "🥶 The garage is colder than the fridge",
                      f"Garage {temps['garage']:.1f}°C, fridge {f:.1f}°C. Lancashire's doing the fridge's job for free.")

    def _had_stock(self):
        bf = self.bf
        with bf._lock:
            return bool(bf.db.execute("SELECT 1 FROM moves LIMIT 1").fetchone())

    # ---- running ----------------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._loop, name="fridgeapp", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        last_fill = 0
        while not self._stop.wait(60):
            try:
                if time.time() - last_fill > 3600:
                    last_fill = time.time()
                    self.fill_cycle_days()
                self.tick()
            except Exception:
                log.exception("Fridge app")


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    fa = hub.fridge_app

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    @app.get("/api/fridgeapp")
    def get_summary():
        return fa.summary()

    @app.get("/api/fridgeapp/history")
    def get_history(period: str = "day", offset: int = 0):
        return fa.history(period, offset)

    @app.get("/api/fridgeapp/compressor")
    def get_compressor(days: int = 30):
        return fa.compressor(max(1, min(400, days)))

    @app.get("/api/fridgeapp/doors")
    def get_doors(days: int = 365):
        return fa.doors(max(7, min(800, days)))

    @app.get("/api/fridgeapp/widget")
    def get_widget():
        return fa.widget()

    @app.put("/api/fridgeapp/settings")
    async def put_settings(request: Request):
        try:
            return fa.update_settings(await body_of(request))
        except ValueError as e:
            raise HTTPException(400, str(e))
