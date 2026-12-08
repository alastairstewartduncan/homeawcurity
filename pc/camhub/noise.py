"""Garden noise: how loud it is outside, in decibels, from the camera's microphone.

We listen all the time through the same sound feed the Listen button uses (audio.py), so the camera
isn't asked for a second one. The sound itself is never kept or written anywhere: each tenth of a
second is boiled down to one loudness number straight away and the samples are thrown away.

Loudness:
- Each 0.1 s gets a level in dBFS (decibels below the loudest sound the camera can send).
- Camera microphones aren't calibrated, so we add an "offset" to get an estimate in everyday
  decibels (dB). The default makes a still night read about 30-35 dB and a passing car about 65-70,
  which is roughly right for most camera microphones. You can match it to a sound meter app on a
  phone: stand by the camera, read the app, and type the number in (Settings on the Weather tab).
- Each minute keeps three numbers, like a proper sound meter's log:
    avg   the minute's average loudness (an energy average, "Leq", so short loud sounds count fully)
    bg    the background (the level it was louder than 90% of the time, "L90": traffic hum, wind)
    peak  the loudest tenth of a second in the minute.
- Each finished day is boiled down to one row kept for good: the day's average, daytime (07-23)
  and night (23-07) averages, the quietest background, the loudest moment and when, minutes that
  were loud (65 dB or more), each hour's average (for "the usual day"), and the day's loudest
  moments.

Kept on this PC only: stats/noise.db next to config.json. Minute rows are held in memory and
written twice an hour (the disk isn't touched otherwise), and kept for 400 days.

Settings in config.json under "noise": {"enabled": true, "camera": "" (the weather camera),
"offset": 100}.
"""
import datetime
import json
import logging
import math
import os
import queue
import sqlite3
import threading
import time

import numpy as np

log = logging.getLogger("camhub.noise")

FLUSH_SECONDS = 120     # saved to disk every 2 minutes, so a power cut or update loses little
KEEP_DAYS = 400
DEFAULTS = {"enabled": True, "camera": "", "offset": 100.0}
FLOOR_DBFS = -90.0          # silence (all zeros) reads as this, not minus infinity
LOUD = 65                   # dB: a minute this loud or louder counts as loud
DAY_FROM, NIGHT_FROM = 7, 23
NO_SOUND_WAIT = 45          # seconds with no sound before we stop and try again later
RETRY_SECONDS = 60
PEAKS_KEPT = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS minutes (t INTEGER PRIMARY KEY, avg REAL, bg REAL, peak REAL, camera TEXT);
CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, avg REAL, day_avg REAL, night_avg REAL, bg REAL,
  peak REAL, peak_at TEXT, loud INTEGER, minutes INTEGER, hours TEXT, peaks TEXT);
"""

# Rough everyday comparisons, quietest first: (up to dB, word, like).
SCALE = [
    (30, "Silent", "a still night in the countryside"),
    (40, "Very quiet", "a quiet bedroom or a library"),
    (50, "Quiet", "a quiet street or light rain"),
    (60, "Moderate", "people talking or a busy office"),
    (70, "Busy", "a car going past or a hoover"),
    (80, "Loud", "a lawnmower or heavy traffic close by"),
    (90, "Very loud", "a leaf blower or a lorry"),
    (999, "Extremely loud", "a power tool or a car alarm close by"),
]


def describe(db):
    """(word, like) for a level in dB, or (None, None)."""
    if db is None:
        return None, None
    for top, word, like in SCALE:
        if db < top:
            return word, like
    return SCALE[-1][1], SCALE[-1][2]


def dbfs(samples):
    """Loudness of 16-bit samples (a numpy int16 array) in dBFS."""
    if samples is None or len(samples) == 0:
        return FLOOR_DBFS
    x = samples.astype(np.float64)
    x -= x.mean()                      # some microphones sit slightly off zero
    rms = math.sqrt(float(np.mean(x * x)))
    if rms <= 0:
        return FLOOR_DBFS
    return max(FLOOR_DBFS, 20 * math.log10(rms / 32768.0))


def energy_mean(levels):
    """The average of decibel levels the way a sound meter does it (by energy, "Leq")."""
    levels = [v for v in levels if v is not None]
    if not levels:
        return None
    return 10 * math.log10(sum(10 ** (v / 10) for v in levels) / len(levels))


def _r(v, n=1):
    return None if v is None else round(float(v), n)


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "camera" in body:
        out["camera"] = str(body.get("camera") or "")[:60]
    if "offset" in body:
        try:
            out["offset"] = round(max(40.0, min(160.0, float(body["offset"]))), 1)
        except (TypeError, ValueError):
            raise ValueError("The adjustment must be a number")
    return out


class NoiseLog:
    def __init__(self, hub, folder=None, clock=time.time, now=None):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.now = now or (lambda: datetime.datetime.fromtimestamp(self.clock()))
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self.config.data["noise"] = clean_settings({}, self.config.data.get("noise"))
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "noise.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._buffer = {}        # minute start -> (avg dBFS, bg dBFS, peak dBFS, camera); dBFS so a new offset applies
        self._minute = None      # minute being filled: start
        self._levels = []        # dBFS of each 0.1 s in it
        self._recent = []        # (t, dBFS) of the last few seconds, for the live meter
        self.camera_id = None
        self.listening = False
        self.problem = None
        self._stop = threading.Event()

    @property
    def settings(self):
        return self.config.data["noise"]

    def update_settings(self, body):
        body = dict(body)
        if body.get("reading") not in (None, ""):
            # "My sound meter says N dB right now": set the offset so we read the same.
            try:
                reading = float(body.pop("reading"))
            except (TypeError, ValueError):
                raise ValueError("The sound meter reading must be a number")
            if not 20 <= reading <= 130:
                raise ValueError("The sound meter reading should be between 20 and 130 dB")
            now = self.level_dbfs(5)
            if now is None:
                raise ValueError("Can't hear the camera right now, so there's nothing to match it to")
            body["offset"] = reading - now
        body.pop("reading", None)
        with self._lock:
            self.config.data["noise"] = clean_settings(body, self.settings)
            self.config.save()
        return self.settings

    def db_of(self, v):
        return None if v is None else v + float(self.settings["offset"])

    # ---- listening ------------------------------------------------------------------------

    def add_chunk(self, data, t=None):
        """0.1 s of 16-bit sound (bytes) heard at `t`."""
        t = self.clock() if t is None else t
        level = dbfs(np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2"))
        minute = int(t) // 60 * 60
        with self._lock:
            if self._minute is not None and minute != self._minute:
                self._close_minute()
            self._minute = minute
            self._levels.append(level)
            self._recent.append((t, level))
            cut = t - 10
            while self._recent and self._recent[0][0] < cut:
                self._recent.pop(0)
        return level

    def _close_minute(self):
        lv = self._levels
        if len(lv) >= 50:      # at least 5 seconds heard in that minute
            avg = energy_mean(lv)
            bg = float(np.percentile(lv, 10))
            self._buffer[self._minute] = (round(avg, 2), round(bg, 2), round(max(lv), 2), self.camera_id)
        self._levels = []

    def level_dbfs(self, seconds=2):
        """Average loudness of the last few seconds, in dBFS, or None if nothing heard lately."""
        with self._lock:
            now = self.clock()
            lv = [v for t, v in self._recent if now - t <= seconds]
        return energy_mean(lv) if len(lv) >= 3 else None

    def camera(self):
        cams = getattr(self.hub, "cameras", {}) or {}
        want = self.settings["camera"]
        if not want:
            dl = getattr(self.hub, "daylight", None)
            want = (dl.settings.get("camera") if dl is not None else "") or ""
        if want and want in cams:
            return want, cams[want]
        for cid, cam in cams.items():
            if getattr(cam, "audio", None) is not None:
                return cid, cam
        return None, None

    def _listen_once(self):
        """Listens until the sound stops, the camera changes or we're told to stop."""
        cid, cam = self.camera()
        if cam is None or getattr(cam, "audio", None) is None:
            self.problem = "No camera to listen to yet."
            return
        self.camera_id = cid
        q = cam.audio.subscribe()
        self.listening = True
        heard = self.clock()
        try:
            while not self._stop.is_set() and self.settings["enabled"]:
                try:
                    data = q.get(timeout=2)
                except queue.Empty:
                    data = b""
                if data is None:        # the camera's sound ended (camera restarted, network blip)
                    self.problem = cam.audio.problem or "The camera's sound stopped."
                    return
                if data:
                    self.add_chunk(data)
                    heard = self.clock()
                    self.problem = None
                elif self.clock() - heard > NO_SOUND_WAIT:
                    self.problem = cam.audio.problem or "No sound is coming from the camera."
                    return
                if self.camera()[0] != cid:
                    return
        finally:
            cam.audio.unsubscribe(q)
            self.listening = False

    # ---- storing --------------------------------------------------------------------------

    def flush(self):
        with self._lock:
            if self._minute is not None and int(self.clock()) // 60 * 60 > self._minute:
                self._close_minute()
                self._minute = None
            rows, self._buffer = self._buffer, {}
            if rows:
                self.db.executemany("INSERT OR REPLACE INTO minutes VALUES (?,?,?,?,?)",
                                    [(t,) + v for t, v in sorted(rows.items())])
            self.db.execute("DELETE FROM minutes WHERE t < ?", (int(self.clock()) - KEEP_DAYS * 86400,))
            self.db.commit()
            self._finish_days()

    def _rows(self, a, b):
        with self._lock:
            rows = self.db.execute("SELECT t, avg, bg, peak FROM minutes WHERE t >= ? AND t < ? ORDER BY t",
                                   (a, b)).fetchall()
            rows += [(t, v[0], v[1], v[2]) for t, v in self._buffer.items() if a <= t < b]
        return sorted(rows)

    @staticmethod
    def _bounds(day):
        start = datetime.datetime.combine(day, datetime.time())
        return int(start.timestamp()), int((start + datetime.timedelta(days=1)).timestamp())

    def summarise(self, day):
        """One day's noise, in dBFS (offset added when it's shown)."""
        a, b = self._bounds(day)
        rows = self._rows(a, b)
        if not rows:
            return None
        hours = [[] for _ in range(24)]
        daytime, night = [], []
        for t, avg, _bg, _pk in rows:
            hr = datetime.datetime.fromtimestamp(t).hour
            hours[hr].append(avg)
            (daytime if DAY_FROM <= hr < NIGHT_FROM else night).append(avg)
        hour_avg = [_r(energy_mean(h), 2) for h in hours]
        # Background: the quietest hour's usual background level (its median minute).
        bgs = [[] for _ in range(24)]
        for t, _a, bg, _p in rows:
            bgs[datetime.datetime.fromtimestamp(t).hour].append(bg)
        bg_hours = [float(np.median(b)) for b in bgs if b]
        # The day's loudest moments, at least 10 minutes apart.
        peaks = []
        for t, _a, _bg, pk in sorted(rows, key=lambda r: -r[3]):
            if all(abs(t - p[0]) >= 600 for p in peaks):
                peaks.append((t, pk))
            if len(peaks) >= PEAKS_KEPT:
                break
        top = peaks[0] if peaks else None
        return {"day": day.isoformat(), "avg": _r(energy_mean([r[1] for r in rows]), 2),
                "day_avg": _r(energy_mean(daytime), 2), "night_avg": _r(energy_mean(night), 2),
                "bg": _r(min(bg_hours), 2) if bg_hours else None,
                "peak": _r(top[1], 2) if top else None,
                "peak_at": datetime.datetime.fromtimestamp(top[0]).strftime("%H:%M") if top else None,
                "loud_raw": [r[1] for r in rows], "minutes": len(rows), "hours": hour_avg,
                "peaks": [[datetime.datetime.fromtimestamp(t).strftime("%H:%M"), _r(v, 2)] for t, v in peaks]}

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
                    if s:
                        self.db.execute("INSERT OR REPLACE INTO days VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                        (s["day"], s["avg"], s["day_avg"], s["night_avg"], s["bg"], s["peak"],
                                         s["peak_at"], 0, s["minutes"], json.dumps(s["hours"]),
                                         json.dumps({"peaks": s["peaks"], "raw": [round(v, 1) for v in s["loud_raw"]]},
                                                    separators=(",", ":"))))
                day += datetime.timedelta(days=1)
            self.db.commit()

    def _stored(self, since):
        with self._lock:
            rows = self.db.execute("SELECT * FROM days WHERE day >= ? ORDER BY day", (since.isoformat(),)).fetchall()
        out = {}
        for r in rows:
            try:
                extra = json.loads(r[10] or "{}")
                hours = json.loads(r[9] or "[]")
            except ValueError:
                extra, hours = {}, []
            out[r[0]] = {"day": r[0], "avg": r[1], "day_avg": r[2], "night_avg": r[3], "bg": r[4], "peak": r[5],
                         "peak_at": r[6], "minutes": r[8], "hours": hours, "peaks": extra.get("peaks") or [],
                         "loud_raw": extra.get("raw") or []}
        return out

    # ---- for the page ---------------------------------------------------------------------

    def _shown(self, s):
        """A day in dB (offset added), with loud minutes counted at today's offset."""
        if not s:
            return None
        o = float(self.settings["offset"])
        add = lambda v: None if v is None else round(v + o, 1)  # noqa: E731
        return {"day": s["day"], "avg": add(s["avg"]), "day_avg": add(s["day_avg"]),
                "night_avg": add(s["night_avg"]), "bg": add(s["bg"]), "peak": add(s["peak"]),
                "peak_at": s["peak_at"], "minutes": s["minutes"],
                "loud": sum(1 for v in s.get("loud_raw") or [] if v + o >= LOUD),
                "hours": [add(v) for v in s.get("hours") or []],
                "peaks": [[t, add(v)] for t, v in s.get("peaks") or []]}

    def now_reading(self):
        lvl = self.level_dbfs(2)
        db = _r(self.db_of(lvl))
        word, like = describe(db)
        return {"db": db, "word": word, "like": like, "listening": self.listening,
                "problem": None if self.listening else self.problem, "enabled": self.settings["enabled"],
                "camera": self.camera_id, "t": int(self.clock())}

    def today_minutes(self):
        """Today's minutes for the chart: [minute of day, avg, bg, peak] in dB."""
        now = self.now()
        a, _ = self._bounds(now.date())
        with self._lock:
            live = None
            if self._minute is not None and len(self._levels) >= 10:
                lv = self._levels
                live = (self._minute, energy_mean(lv), float(np.percentile(lv, 10)), max(lv))
        rows = self._rows(a, a + 86400) + ([live] if live and live[0] >= a else [])
        return [[int((t - a) // 60), _r(self.db_of(v)), _r(self.db_of(bg)), _r(self.db_of(pk))]
                for t, v, bg, pk in rows]

    def summary(self, days=30):
        days = max(1, min(400, int(days)))
        today = self.now().date()
        since = today - datetime.timedelta(days=days - 1)
        stored = self._stored(since)
        out_days = []
        first = self._first_day()
        if first is not None:
            day = max(since, first)
            while day < today:
                s = self._shown(stored.get(day.isoformat()) or self.summarise(day))
                if s:
                    out_days.append(s)
                day += datetime.timedelta(days=1)
        today_s = self._shown(self.summarise(today))
        with_today = out_days + ([today_s] if today_s else [])
        stats = None
        if with_today:
            o = float(self.settings["offset"])
            hours = []
            for h in range(24):
                vals = [d["hours"][h] - o for d in with_today if len(d["hours"]) == 24 and d["hours"][h] is not None]
                hours.append(_r(self.db_of(energy_mean(vals))))
            known = [(v, h) for h, v in enumerate(hours) if v is not None]
            loudest = max(with_today, key=lambda d: d["peak"] if d["peak"] is not None else -999)
            quiet = [d for d in with_today if d["bg"] is not None]
            quietest = min(quiet, key=lambda d: d["bg"]) if quiet else None
            busiest = [d for d in out_days if d["day_avg"] is not None]
            stats = {
                "avg": _r(self.db_of(energy_mean([d["avg"] - o for d in with_today if d["avg"] is not None]))),
                "day_avg": _r(self.db_of(energy_mean([d["day_avg"] - o for d in with_today if d["day_avg"] is not None]))),
                "night_avg": _r(self.db_of(energy_mean([d["night_avg"] - o for d in with_today if d["night_avg"] is not None]))),
                "loudest": {"day": loudest["day"], "db": loudest["peak"], "at": loudest["peak_at"]},
                "quietest": {"day": quietest["day"], "db": quietest["bg"]} if quietest else None,
                "busiest_day": (lambda d: {"day": d["day"], "db": d["day_avg"]})(max(busiest, key=lambda d: d["day_avg"])) if busiest else None,
                "loud_minutes": sum(d["loud"] for d in with_today),
                "hours": hours,
                "loudest_hour": max(known)[1] if known else None,
                "quietest_hour": min(known)[1] if known else None,
            }
        return {"settings": self.settings, "now": self.now_reading(), "today": today_s,
                "today_minutes": self.today_minutes(), "days": out_days, "stats": stats, "range": days,
                "loud_level": LOUD, "scale": [[t, w, like] for t, w, like in SCALE]}

    def line(self, day=None):
        """One sentence for summaries and the assistant about a day's noise (yesterday by default)."""
        day = day or (self.now().date() - datetime.timedelta(days=1))
        s = self._shown(self._stored(day).get(day.isoformat()) or self.summarise(day))
        if not s or s["avg"] is None:
            return ""
        word = (describe(s["day_avg"] if s["day_avg"] is not None else s["avg"])[0] or "").lower()
        out = f"garden noise averaged about {round(s['avg'])} dB ({word})"
        if s["peak"] is not None:
            out += f", loudest {round(s['peak'])} dB at {s['peak_at']}"
        return out

    # ---- running -------------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._loop, name="noise", daemon=True).start()
        threading.Thread(target=self._flusher, name="noise-flush", daemon=True).start()

    def stop(self):
        self._stop.set()
        try:
            self.flush()
        except sqlite3.Error:
            pass

    def _loop(self):
        if self._stop.wait(25):     # let the cameras connect first
            return
        while not self._stop.is_set():
            if self.settings["enabled"]:
                try:
                    self._listen_once()
                except Exception:
                    log.exception("Listening for garden noise failed")
                    self.problem = "Listening failed; trying again shortly."
            if self._stop.wait(5 if self.listening is False and self.problem is None else RETRY_SECONDS):
                return

    def _flusher(self):
        if self._stop.wait(30):
            return
        try:
            self._finish_days()
        except Exception:
            log.exception("Couldn't sum up the noise log")
        while not self._stop.wait(FLUSH_SECONDS):
            try:
                self.flush()
            except Exception:
                log.exception("Couldn't save the noise log")


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    nl = hub.noise

    @app.get("/api/noise")
    def get_noise(days: int = 30):
        return nl.summary(days)

    @app.get("/api/noise/now")
    def get_noise_now():
        return nl.now_reading()

    @app.put("/api/noise/settings")
    async def put_noise(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return nl.update_settings(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
