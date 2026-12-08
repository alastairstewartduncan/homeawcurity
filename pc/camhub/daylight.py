"""Daylight and weather log: hours of daylight and darkness each day, and sunshine, rain and snow,
as the camera saw them (the camera as a weather detector; the picture rules are in sky.py).

Once a minute we look at one camera's picture (the first camera, unless another is picked):
- if the camera's night vision is on (the picture is black and white) it's dark;
- if the picture is in colour but very dim (below "dark_level", 0-255), it's dark too;
- otherwise it's light.
A change only counts once it has lasted 5 minutes, so car headlights, a torch or the porch light
coming on for a moment don't turn night into day. The same look also notes sunshine, falling rain
or snow, and snow lying (sky.py), using the garden sensor's temperature to tell rain from snow.

Minutes the camera couldn't be seen (PC off, camera offline) are filled in from the sunrise and
sunset times for your postcode (Settings > Your area, area.py) when it's set, and marked as worked
out rather than seen. Without a postcode they are left as "not seen".

Kept on this PC only: stats/daylight.db next to config.json. One small row a minute is kept in
memory and written twice an hour; each finished day is also boiled down to one row (hours of light
and dark, when it got light and dark, and the day's light/dark stretches) and kept for good. The
minute rows are kept for 400 days.

Settings in config.json under "daylight": {"camera": "" (first camera), "dark_level": 35}.
"""
import datetime
import json
import logging
import os
import sqlite3
import threading
import time

from . import sky

log = logging.getLogger("camhub.daylight")

SAMPLE_SECONDS = 60
FLUSH_SECONDS = 120     # saved to disk every 2 minutes, so a power cut or update loses little
SETTLE = 5                 # readings (minutes) in a row before light/dark changes
KEEP_DAYS = 400            # minute rows; the day summaries are kept for good
DEFAULTS = {"camera": "", "dark_level": 35}

SCHEMA = """
CREATE TABLE IF NOT EXISTS minutes (t INTEGER PRIMARY KEY, light INTEGER NOT NULL, level INTEGER, camera TEXT,
  sun INTEGER, fall TEXT, lying INTEGER);
CREATE TABLE IF NOT EXISTS days (
  day TEXT PRIMARY KEY, light INTEGER, dark INTEGER, est_light INTEGER, est_dark INTEGER, unknown INTEGER,
  light_from TEXT, dark_from TEXT, sunrise TEXT, sunset TEXT, runs TEXT,
  sun INTEGER, rain INTEGER, snow INTEGER, lying INTEGER);
"""


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    if "camera" in body:
        out["camera"] = str(body.get("camera") or "")[:60]
    if "dark_level" in body:
        try:
            out["dark_level"] = int(max(5, min(120, float(body["dark_level"]))))
        except (TypeError, ValueError):
            raise ValueError("The darkness level must be a number")
    return out


def _hhmm(minute):
    return None if minute is None else f"{minute // 60:02d}:{minute % 60:02d}"


def _minute_of(dt):
    return None if dt is None else dt.hour * 60 + dt.minute


def _runs(text):
    try:
        d = json.loads(text or "{}")
    except ValueError:
        d = {}
    return {"runs": d.get("runs") or [], "wruns": d.get("wruns") or []}


def fmt_hours(minutes):
    h, m = divmod(int(round(minutes)), 60)
    return f"{h}h {m:02d}m"


class Daylight:
    def __init__(self, hub, folder=None, clock=time.time, now=None):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.now = now or (lambda: datetime.datetime.fromtimestamp(self.clock()))
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self.config.data["daylight"] = clean_settings({}, self.config.data.get("daylight"))
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "daylight.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._buffer = {}          # minute start (epoch) -> (light, level, camera, sun, fall, lying), not written yet
        self.state = None          # True light, False dark, None not known yet
        self.since = None          # when it last changed (epoch)
        self._pending = None       # (reading that disagrees with state, how many in a row)
        self.latest = None         # {"t", "level", "bw", "camera", "sun", "falling", "snow_lying", ...}
        self.sky = sky.SkyWatch()
        self._stop = threading.Event()

    @property
    def settings(self):
        return self.config.data["daylight"]

    def update_settings(self, body):
        with self._lock:
            self.config.data["daylight"] = clean_settings(body, self.settings)
            self.config.save()
        return self.settings

    # ---- looking at the picture -----------------------------------------------------------

    def camera(self):
        """The camera to look at: the one picked, or the first one that's online."""
        cams = getattr(self.hub, "cameras", {}) or {}
        want = self.settings["camera"]
        if want and want in cams:
            return want, cams[want]
        for cid, cam in cams.items():
            try:
                if cam.status().get("online"):
                    return cid, cam
            except Exception:
                continue
        return None, None

    def _frame(self, cam):
        return cam.raw_frame() if hasattr(cam, "raw_frame") else getattr(cam, "_raw", None)

    def outdoor(self):
        """(temperature, humidity) outside now: the garden sensor, else the forecast. Either may be None."""
        temp = hum = None
        cl = getattr(self.hub, "climate", None)
        latest = [v for v in (getattr(cl, "latest", None) or {}).values()
                  if v.get("t") and self.clock() - v["t"] < 3600]
        if latest:
            best = max(latest, key=lambda v: v["t"])
            temp, hum = best.get("temperature"), best.get("humidity")
        if temp is None:
            area = getattr(self.hub, "area", None)
            try:
                h = area._hour_now() if area is not None and area.located() else None
                temp = h.get("temp") if h else None
            except Exception:
                temp = None
        return temp, hum

    def reading(self):
        """(light?, brightness, camera id, sky judgement) now, or None if no camera can be seen."""
        cid, cam = self.camera()
        if cam is None:
            return None
        try:
            if not cam.status().get("online"):
                return None
            a = self._frame(cam)
            if a is None or getattr(a, "ndim", 0) not in (2, 3):
                return None
            # A second picture a moment later, to see falling rain or snow.
            self._stop.wait(0.6)
            b = self._frame(cam)
            if b is a or getattr(b, "shape", None) != a.shape:
                b = None
        except Exception:
            return None
        level = sky.brightness(a)
        bw = bool(sky.is_black_and_white(a))
        light = (not bw) and level >= self.settings["dark_level"]
        temp, hum = self.outdoor()
        try:
            j = self.sky.judge([a, b], light, temp, hum)
        except Exception:
            log.exception("Couldn't read the sky")
            j = {}
        self.latest = {"t": int(self.clock()), "level": round(level), "bw": bw, "camera": cid,
                       "sun": j.get("sun"), "falling": j.get("falling"), "snow_lying": bool(j.get("snow_lying")),
                       "temperature": temp, "humidity": hum, "specks": j.get("specks")}
        return light, level, cid, j

    def sample(self, reading=None):
        r = reading if reading is not None else self.reading()
        if r is None:
            return None
        light, level, cid = r[:3]
        j = r[3] if len(r) > 3 else {}
        now = int(self.clock())
        with self._lock:
            if self.state is None:
                self.state, self.since, self._pending = light, now, None
            elif light != self.state:
                n = (self._pending[1] + 1) if self._pending and self._pending[0] == light else 1
                self._pending = (light, n)
                if n >= SETTLE:
                    # It changed when the first of these readings came in.
                    self.state, self.since, self._pending = light, now - (SETTLE - 1) * SAMPLE_SECONDS, None
                    for t in list(self._buffer):
                        if t >= self.since - 30:
                            self._buffer[t] = (int(light),) + self._buffer[t][1:]
                    self._fix_written(self.since, light)
            else:
                self._pending = None
            sun = j.get("sun")
            self._buffer[now // 60 * 60] = (int(self.state), int(round(level)), cid,
                                            None if sun is None or not self.state else int(bool(sun)),
                                            j.get("falling"), int(bool(j.get("snow_lying"))))
        return self.state

    def _fix_written(self, since, light):
        """A change found after rows went to disk: put those last few minutes right too."""
        try:
            self.db.execute("UPDATE minutes SET light = ? WHERE t >= ?", (int(light), since // 60 * 60))
        except sqlite3.Error:
            pass

    def flush(self):
        with self._lock:
            rows, self._buffer = self._buffer, {}
            if rows:
                self.db.executemany("INSERT OR REPLACE INTO minutes VALUES (?,?,?,?,?,?,?)",
                                    [(t,) + v for t, v in sorted(rows.items())])
            self.db.execute("DELETE FROM minutes WHERE t < ?", (int(self.clock()) - KEEP_DAYS * 86400,))
            self.db.commit()
            self._finish_days()

    # ---- boiling a day down ---------------------------------------------------------------

    def _day_bounds(self, day):
        start = datetime.datetime.combine(day, datetime.time())
        end = start + datetime.timedelta(days=1)
        return int(start.timestamp()), int(end.timestamp())

    def _sun(self, day):
        """(dawn, sunrise, sunset, dusk) as minutes of the day, or None without a postcode."""
        area = getattr(self.hub, "area", None)
        try:
            if area is None or not area.located():
                return None
            from .area import sun_times

            t = sun_times(day, *area.spot())
        except Exception:
            return None
        return tuple(_minute_of(t[k]) for k in ("dawn", "sunrise", "sunset", "dusk"))

    def summarise(self, day, upto=None):
        """Light and dark on `day` (a date). `upto` (minute of the day) stops at now for today."""
        a, b = self._day_bounds(day)
        with self._lock:
            rows = self.db.execute("SELECT t, light, sun, fall, lying FROM minutes WHERE t >= ? AND t < ?",
                                   (a, b)).fetchall()
            rows += [(t, v[0], v[3], v[4], v[5]) for t, v in self._buffer.items() if a <= t < b]
        n = 1440 if upto is None else max(0, min(1440, upto))
        seen = [None] * 1440
        wx = [""] * 1440         # per minute: "s" sunshine, "r" rain, "w" snow falling, "o" snow lying
        for t, light, sun, fall, lying in rows:
            # Minutes counted from local midnight; a clock change day is 23 or 25 hours long.
            m = int((t - a) // 60)
            if 0 <= m < 1440:
                seen[m] = bool(light)
                wx[m] = ("w" if fall == "snow" else "r" if fall == "rain" else "s" if sun else "") + ("o" if lying else "")
        sun = self._sun(day)
        cells = []       # per minute: "L", "D", "l" (worked out light), "d" (worked out dark), "?" (not seen)
        for m in range(n):
            s = seen[m]
            if s is not None:
                cells.append("L" if s else "D")
            elif sun and sun[0] is not None and sun[3] is not None:
                cells.append("l" if sun[0] <= m < sun[3] else "d")
            else:
                cells.append("?")
        runs = []
        for m, c in enumerate(cells):
            if runs and runs[-1][2] == c:
                runs[-1][1] = m + 1
            else:
                runs.append([m, m + 1, c])
        # Weather stretches, for the day's strip: sunshine, rain, snow.
        wruns = []
        for m in range(n):
            c = wx[m][:1] if wx[m][:1] in ("s", "r", "w") else ""
            if wruns and wruns[-1][2] == c and wruns[-1][1] == m:
                wruns[-1][1] = m + 1
            elif c:
                wruns.append([m, m + 1, c])
        light_from = dark_from = None
        prev = None
        for m, c in enumerate(cells):
            if c in "LD":
                if prev == "D" and c == "L" and light_from is None:
                    light_from = m
                if prev == "L" and c == "D":
                    dark_from = m
                prev = c
        return {
            "day": day.isoformat(),
            "light": cells.count("L"), "dark": cells.count("D"),
            "est_light": cells.count("l"), "est_dark": cells.count("d"), "unknown": cells.count("?"),
            "light_from": _hhmm(light_from), "dark_from": _hhmm(dark_from),
            "sunrise": _hhmm(sun[1]) if sun else None, "sunset": _hhmm(sun[2]) if sun else None,
            "runs": runs, "wruns": wruns,
            "sun": sum(1 for x in wx[:n] if x.startswith("s")),
            "rain": sum(1 for x in wx[:n] if x.startswith("r")),
            "snow": sum(1 for x in wx[:n] if x.startswith("w")),
            "lying": sum(1 for x in wx[:n] if "o" in x),
        }

    def _first_day(self):
        with self._lock:
            r = self.db.execute("SELECT MIN(t) FROM minutes").fetchone()
            d = self.db.execute("SELECT MIN(day) FROM days").fetchone()
        firsts = []
        if r and r[0] is not None:
            firsts.append(datetime.datetime.fromtimestamp(r[0]).date())
        if d and d[0]:
            firsts.append(datetime.date.fromisoformat(d[0]))
        if self._buffer:
            firsts.append(datetime.datetime.fromtimestamp(min(self._buffer)).date())
        return min(firsts) if firsts else None

    def _finish_days(self):
        """Boils each finished day down to one row, once, so the log outlives the minute rows."""
        first = self._first_day()
        if first is None:
            return
        today = self.now().date()
        with self._lock:
            done = {r[0] for r in self.db.execute("SELECT day FROM days")}
            day = first
            while day < today:
                if day.isoformat() not in done:
                    s = self.summarise(day)
                    self.db.execute("INSERT OR REPLACE INTO days VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                    (s["day"], s["light"], s["dark"], s["est_light"], s["est_dark"], s["unknown"],
                                     s["light_from"], s["dark_from"], s["sunrise"], s["sunset"],
                                     json.dumps({"runs": s["runs"], "wruns": s["wruns"]}, separators=(",", ":")),
                                     s["sun"], s["rain"], s["snow"], s["lying"]))
                day += datetime.timedelta(days=1)
            self.db.commit()

    def _stored(self, since):
        with self._lock:
            rows = self.db.execute("SELECT * FROM days WHERE day >= ? ORDER BY day", (since.isoformat(),)).fetchall()
        out = {}
        for r in rows:
            out[r[0]] = {"day": r[0], "light": r[1], "dark": r[2], "est_light": r[3], "est_dark": r[4],
                         "unknown": r[5], "light_from": r[6], "dark_from": r[7], "sunrise": r[8], "sunset": r[9],
                         **_runs(r[10]), "sun": r[11] or 0, "rain": r[12] or 0, "snow": r[13] or 0,
                         "lying": r[14] or 0}
        return out

    # ---- for the page ---------------------------------------------------------------------

    def summary(self, days=30):
        days = max(1, min(400, int(days)))
        now = self.now()
        today = now.date()
        first = self._first_day()
        since = today - datetime.timedelta(days=days - 1)
        stored = self._stored(since)
        out_days = []
        if first is not None:
            day = max(since, first)
            while day < today:
                s = stored.get(day.isoformat()) or self.summarise(day)
                out_days.append(s)
                day += datetime.timedelta(days=1)
        today_s = self.summarise(today, upto=now.hour * 60 + now.minute) if first is not None else None
        sun_today = self._sun(today)
        full = [d for d in out_days if d["unknown"] < 60]
        stats = None
        if full:
            lit = [(d["light"] + d["est_light"], d["day"]) for d in full]
            stats = {"average_light": round(sum(x for x, _ in lit) / len(lit)),
                     "longest": max(lit), "shortest": min(lit)}
            stats = {"average_light": stats["average_light"],
                     "longest": {"day": stats["longest"][1], "light": stats["longest"][0]},
                     "shortest": {"day": stats["shortest"][1], "light": stats["shortest"][0]}}
        if out_days:
            stats = stats or {}
            stats.update({"sun": sum(d["sun"] for d in out_days), "rain": sum(d["rain"] for d in out_days),
                          "snow": sum(d["snow"] for d in out_days),
                          "rain_days": sum(1 for d in out_days if d["rain"] >= 10),
                          "snow_days": sum(1 for d in out_days if d["snow"] >= 10 or d["lying"] >= 60),
                          "sunny_days": sum(1 for d in out_days if d["sun"] >= 120)})
        cams = [{"id": cid, "name": (c.status().get("name") if hasattr(c, "status") else cid) or cid}
                for cid, c in (getattr(self.hub, "cameras", {}) or {}).items()]
        return {
            "settings": self.settings, "cameras": cams, "range": days,
            "now": {"light": self.state, "since": self.since, "latest": self.latest,
                    "words": sky.describe(self.state, (self.latest or {}).get("sun"), (self.latest or {}).get("falling"),
                                          (self.latest or {}).get("snow_lying"))},
            "today": today_s, "days": out_days, "stats": stats,
            "located": sun_today is not None,
            "sun_today": ({"sunrise": _hhmm(sun_today[1]), "sunset": _hhmm(sun_today[2]),
                           "length": (sun_today[2] - sun_today[1]) if None not in sun_today[1:3] else None}
                          if sun_today else None),
        }

    def line(self, day=None):
        """One sentence for summaries and the assistant: yesterday's (or `day`'s) light and dark."""
        day = day or (self.now().date() - datetime.timedelta(days=1))
        s = self._stored(day).get(day.isoformat()) or self.summarise(day)
        light, dark = s["light"] + s["est_light"], s["dark"] + s["est_dark"]
        if light + dark == 0:
            return ""
        return f"{fmt_hours(light)} of daylight and {fmt_hours(dark)} of darkness"

    # ---- running -------------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._loop, name="daylight", daemon=True).start()

    def stop(self):
        self._stop.set()
        try:
            self.flush()
        except sqlite3.Error:
            pass

    def _loop(self):
        last_flush = time.monotonic()
        if self._stop.wait(20):
            return
        try:
            self._finish_days()
        except Exception:
            log.exception("Couldn't sum up the daylight log")
        while True:
            try:
                self.sample()
                if time.monotonic() - last_flush >= FLUSH_SECONDS:
                    last_flush = time.monotonic()
                    self.flush()
            except Exception:
                log.exception("Daylight reading failed")
            if self._stop.wait(SAMPLE_SECONDS):
                return


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    dl = hub.daylight

    @app.get("/api/daylight")
    def get_daylight(days: int = 30):
        return dl.summary(days)

    @app.put("/api/daylight/settings")
    async def put_daylight(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return dl.update_settings(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
