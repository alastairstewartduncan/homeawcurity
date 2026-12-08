"""The Weather tab: temperature over the long run, with trends and records, plus the daylight,
sunshine, rain and snow log from the camera (daylight.py, sky.py).

Garden temperature comes from the Sonoff sensors (climate.py), which keeps every 5-minute reading
for 400 days. Here each finished day is boiled down to one row per sensor (low, high, average,
humidity, and when the low and high were) in stats/weather.db, kept for good, so the graphs,
trends and records go back as far as the log does.
"""
import datetime
import logging
import os
import sqlite3
import threading

log = logging.getLogger("camhub.weather")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tdays (
  day TEXT NOT NULL, device TEXT NOT NULL, low REAL, high REAL, avg REAL, hum REAL,
  low_at TEXT, high_at TEXT, n INTEGER, PRIMARY KEY (day, device));
"""
FROST = 0.0


def _r(v, places=1):
    return None if v is None else round(float(v), places)


def _bounds(day):
    a = datetime.datetime.combine(day, datetime.time())
    return int(a.timestamp()), int((a + datetime.timedelta(days=1)).timestamp())


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def slope_per_week(points):
    """Least-squares slope of [(day number, value)], in units per week. None for under 5 points."""
    pts = [(x, y) for x, y in points if y is not None]
    if len(pts) < 5:
        return None
    n = len(pts)
    mx = sum(x for x, _ in pts) / n
    my = sum(y for _, y in pts) / n
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    if sxx == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in pts) / sxx * 7


class Weather:
    def __init__(self, hub, folder=None, now=None):
        self.hub = hub
        self.config = hub.config
        self.now = now or datetime.datetime.now
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "weather.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()

    def start(self):
        """Sums up each finished day into the kept-for-good table, even when nobody looks."""
        self._stop = threading.Event()

        def loop():
            while not self._stop.wait(3600 if getattr(self, "_ran", False) else 120):
                self._ran = True
                try:
                    self.finish_days()
                except Exception:
                    log.exception("Couldn't sum up the temperature log")
        threading.Thread(target=loop, name="weather-days", daemon=True).start()

    def stop(self):
        if getattr(self, "_stop", None) is not None:
            self._stop.set()

    def history_csv(self):
        """Every day of every log, one row a day, for a spreadsheet."""
        import csv
        import io
        dl = getattr(self.hub, "daylight", None)
        nl = getattr(self.hub, "noise", None)
        ex = getattr(self.hub, "extras", None)
        try:
            self.finish_days()
        except Exception:
            pass
        by = {}
        sensors = self.sensors()
        for s in sensors:
            for d in self._stored(s["id"]):
                by.setdefault(d["day"], {})[s["name"]] = d
        light = {}
        if dl is not None:
            first = dl._first_day()
            if first is not None:
                light = dl._stored(first)
        noise = {}
        if nl is not None:
            first = nl._first_day()
            if first is not None:
                noise = {k: nl._shown(v) for k, v in nl._stored(first).items()}
        extra = {}
        names = []
        if ex is not None:
            for r in ex.readings:
                names.append(r["name"])
                for d in ex.days(r["id"], 100000):
                    extra.setdefault(d["day"], {})[r["name"]] = d
        days = sorted(set(by) | set(light) | set(noise) | set(extra))
        out = io.StringIO()
        w = csv.writer(out)
        head = ["day"]
        for s in sensors:
            n = s["name"]
            head += [f"{n} low °C", f"{n} high °C", f"{n} average °C", f"{n} humidity %", f"{n} low at", f"{n} high at"]
        head += ["daylight minutes", "dark minutes", "sunrise", "sunset", "sunshine minutes", "rain minutes", "snow minutes",
                 "snow lying minutes", "noise average dB", "noise daytime dB", "noise night dB", "noise loudest dB"]
        for n in names:
            head += [f"{n} low", f"{n} high", f"{n} average"]
        w.writerow(head)
        for day in days:
            row = [day]
            for s in sensors:
                d = by.get(day, {}).get(s["name"]) or {}
                row += [d.get("low"), d.get("high"), d.get("avg"), d.get("hum"), d.get("low_at"), d.get("high_at")]
            L = light.get(day) or {}
            row += [(L.get("light") or 0) + (L.get("est_light") or 0) if L else None,
                    (L.get("dark") or 0) + (L.get("est_dark") or 0) if L else None,
                    L.get("sunrise"), L.get("sunset"), L.get("sun"), L.get("rain"), L.get("snow"), L.get("lying")]
            N = noise.get(day) or {}
            row += [N.get("avg"), N.get("day_avg"), N.get("night_avg"), N.get("peak")]
            for n in names:
                d = extra.get(day, {}).get(n) or {}
                row += [d.get("low"), d.get("high"), d.get("avg")]
            w.writerow(["" if v is None else v for v in row])
        return out.getvalue()

    @property
    def climate(self):
        return getattr(self.hub, "climate", None)

    def sensors(self):
        cl = self.climate
        out = [{"id": d["id"], "name": d.get("name") or "Sonoff"} for d in (cl.sensors() if cl else [])]
        with self._lock:
            known = {r[0] for r in self.db.execute("SELECT DISTINCT device FROM tdays")}
        for dev in sorted(known - {d["id"] for d in out}):
            out.append({"id": dev, "name": "Old sensor"})
        return out

    # ---- boiling the readings down -------------------------------------------------------

    def _readings(self, device, day):
        cl = self.climate
        if cl is None:
            return []
        a, b = _bounds(day)
        with cl._lock:
            rows = cl.db.execute("SELECT t, temperature, humidity FROM climate WHERE device = ? AND t >= ? AND t < ? "
                                 "ORDER BY t", (device, a, b)).fetchall()
            rows += [(r[0], r[2], r[3]) for r in cl._buffer if r[1] == device and a <= r[0] < b]
        return sorted(rows)

    def day_of(self, device, day):
        rows = self._readings(device, day)
        temps = [(t, v) for t, v, _ in rows if v is not None]
        if not temps:
            return None
        lo = min(temps, key=lambda x: x[1])
        hi = max(temps, key=lambda x: x[1])
        hhmm = lambda t: datetime.datetime.fromtimestamp(t).strftime("%H:%M")  # noqa: E731
        return {"day": day.isoformat(), "low": _r(lo[1]), "high": _r(hi[1]),
                "avg": _r(_mean(v for _, v in temps)), "hum": _r(_mean(h for _, _, h in rows), 0),
                "low_at": hhmm(lo[0]), "high_at": hhmm(hi[0]), "n": len(temps)}

    def finish_days(self):
        """Stores each finished day once (from the first reading climate.py still has)."""
        cl = self.climate
        if cl is None:
            return
        today = self.now().date()
        for dev in [d["id"] for d in cl.sensors()]:
            with cl._lock:
                r = cl.db.execute("SELECT MIN(t) FROM climate WHERE device = ?", (dev,)).fetchone()
            if not r or r[0] is None:
                continue
            with self._lock:
                done = {x[0] for x in self.db.execute("SELECT day FROM tdays WHERE device = ?", (dev,))}
            day = datetime.datetime.fromtimestamp(r[0]).date()
            while day < today:
                if day.isoformat() not in done:
                    s = self.day_of(dev, day)
                    if s is not None:
                        with self._lock:
                            self.db.execute("INSERT OR REPLACE INTO tdays VALUES (?,?,?,?,?,?,?,?,?)",
                                            (s["day"], dev, s["low"], s["high"], s["avg"], s["hum"],
                                             s["low_at"], s["high_at"], s["n"]))
                day += datetime.timedelta(days=1)
            with self._lock:
                self.db.commit()

    def _stored(self, device, since=None):
        q = "SELECT day, low, high, avg, hum, low_at, high_at, n FROM tdays WHERE device = ?"
        args = [device]
        if since is not None:
            q += " AND day >= ?"
            args.append(since.isoformat())
        with self._lock:
            rows = self.db.execute(q + " ORDER BY day", args).fetchall()
        return [{"day": r[0], "low": r[1], "high": r[2], "avg": r[3], "hum": r[4], "low_at": r[5],
                 "high_at": r[6], "n": r[7]} for r in rows]

    # ---- trends and records ----------------------------------------------------------------

    def records(self, alldays):
        if not alldays:
            return None
        hi = max(alldays, key=lambda d: d["high"])
        lo = min(alldays, key=lambda d: d["low"])
        warm = max(alldays, key=lambda d: d["avg"])
        cold = min(alldays, key=lambda d: d["avg"])
        run = best = 0
        best_end = None
        prev = None
        for d in alldays:
            day = datetime.date.fromisoformat(d["day"])
            frosty = d["low"] is not None and d["low"] < FROST
            if frosty and prev is not None and (day - prev).days == 1 and run:
                run += 1
            else:
                run = 1 if frosty else 0
            if run > best:
                best, best_end = run, d["day"]
            prev = day
        return {"highest": {"value": hi["high"], "day": hi["day"], "at": hi["high_at"]},
                "lowest": {"value": lo["low"], "day": lo["day"], "at": lo["low_at"]},
                "warmest_day": {"value": warm["avg"], "day": warm["day"]},
                "coldest_day": {"value": cold["avg"], "day": cold["day"]},
                "frost_days": sum(1 for d in alldays if d["low"] is not None and d["low"] < FROST),
                "longest_frost": {"days": best, "ending": best_end},
                "since": alldays[0]["day"], "days": len(alldays)}

    def trend(self, alldays, today):
        by = {d["day"]: d for d in alldays}

        def avg_between(a, b):      # days a..b-1 back from today
            xs = [by.get((today - datetime.timedelta(days=i)).isoformat(), {}).get("avg") for i in range(a, b)]
            return _mean(xs)
        week, last_week = avg_between(0, 7), avg_between(7, 14)
        month, last_month = avg_between(0, 30), avg_between(30, 60)
        year_ago = avg_between(365, 372)
        recent = [d for d in alldays if (today - datetime.date.fromisoformat(d["day"])).days < 30]
        slope = slope_per_week([((datetime.date.fromisoformat(d["day"]) - today).days, d["avg"]) for d in recent])
        return {"week": _r(week), "last_week": _r(last_week),
                "week_change": _r(week - last_week) if week is not None and last_week is not None else None,
                "month": _r(month), "last_month": _r(last_month),
                "month_change": _r(month - last_month) if month is not None and last_month is not None else None,
                "year_ago": _r(year_ago),
                "vs_year_ago": _r(week - year_ago) if week is not None and year_ago is not None else None,
                "per_week": _r(slope, 2)}

    def months(self, alldays):
        out = {}
        for d in alldays:
            m = out.setdefault(d["day"][:7], {"month": d["day"][:7], "lows": [], "highs": [], "avgs": []})
            m["lows"].append(d["low"])
            m["highs"].append(d["high"])
            m["avgs"].append(d["avg"])
        return [{"month": m["month"], "low": _r(min(m["lows"])), "high": _r(max(m["highs"])),
                 "avg": _r(_mean(m["avgs"])), "frost_days": sum(1 for x in m["lows"] if x < FROST),
                 "days": len(m["avgs"])} for m in out.values()]

    def temperature(self, days=30, device=None):
        days = max(1, min(800, int(days)))
        try:
            self.finish_days()
        except Exception:
            log.exception("Couldn't sum up the temperature log")
        sensors = self.sensors()
        if not sensors:
            return {"sensors": [], "device": None}
        device = device if device in {s["id"] for s in sensors} else sensors[0]["id"]
        today = self.now().date()
        alldays = [d for d in self._stored(device) if d["low"] is not None]
        t = self.day_of(device, today)
        with_today = alldays + ([t] if t else [])
        since = (today - datetime.timedelta(days=days - 1)).isoformat()
        latest = (getattr(self.climate, "latest", {}) or {}).get(device)
        return {"sensors": sensors, "device": device, "range": days,
                "now": latest, "today": t,
                "days": [d for d in with_today if d["day"] >= since],
                "records": self.records(with_today), "trend": self.trend(with_today, today),
                "months": self.months(with_today)}

    def summary(self, days=30, device=None):
        dl = getattr(self.hub, "daylight", None)
        nl = getattr(self.hub, "noise", None)
        return {"temperature": self.temperature(days, device),
                "daylight": dl.summary(days) if dl is not None else None,
                "noise": nl.summary(days) if nl is not None else None}


    def now_brief(self):
        """Weather at a glance for the phone's home screen widget: the garden temperature now and
        today's low/high, what the camera sees (sunny, raining...), today's sunshine and rain,
        sunrise and sunset, gusts and any Met Office warning. `lines` is ready to show."""
        out = {}
        cl = self.climate
        try:
            cur = cl.current() if cl is not None else []
        except Exception:
            cur = []
        if cur:
            c = cur[0]
            out.update({k: c.get(k) for k in ("name", "temperature", "humidity", "low", "high", "frosty")})
        dl = getattr(self.hub, "daylight", None)
        if dl is not None:
            try:
                latest = dl.latest or {}
                if dl.state is not None:
                    from . import sky
                    out["sky"] = sky.describe(dl.state, latest.get("sun"), latest.get("falling"),
                                              latest.get("snow_lying"))
                now = dl.now()
                t = dl.summarise(now.date(), upto=now.hour * 60 + now.minute)
                out.update({"sun_min": t["sun"], "rain_min": t["rain"], "snow_min": t["snow"],
                            "sunrise": t["sunrise"], "sunset": t["sunset"]})
            except Exception as err:
                log.debug("No daylight for the widget: %s", err)
        area = getattr(self.hub, "area", None)
        if area is not None:
            try:
                wind = area.wind_now()
                if wind.get("gust") is not None:
                    out["gust"] = round(wind["gust"])
                ws = area.current_warnings()
                if ws:
                    w = ws[0]
                    out["warning"] = f"{(w.get('level') or '').title()} warning: {w.get('what') or 'weather'}".strip()
                ft = area.frost_tonight()
                if ft and ft.get("low") is not None and ft["low"] < 1:
                    out["frost_tonight"] = {"low": _r(ft["low"]), "at": ft.get("at")}
            except Exception as err:
                log.debug("No area weather for the widget: %s", err)
        out["lines"] = brief_lines(out)
        return out


    def widget(self):
        """Everything the phone's weather widget draws: the brief above, plus the last 24 hours of
        garden temperature, the last 7 days' lows and highs, and today's light/dark and
        sunshine/rain/snow stretches (minutes of the day)."""
        out = self.now_brief()
        cl = self.climate
        sensors = self.sensors()
        if cl is not None and sensors:
            dev = sensors[0]["id"]
            try:
                pts = cl.history(dev, 24)["points"]
                out["graph"] = [[p["t"], p["temperature"]] for p in pts if p.get("temperature") is not None]
            except Exception as err:
                log.debug("No temperature graph for the widget: %s", err)
            try:
                t = self.temperature(7, dev)
                out["week"] = [{"day": d["day"], "low": d["low"], "high": d["high"]} for d in t.get("days", [])]
                tr = t.get("trend") or {}
                if tr.get("week_change") is not None:
                    out["week_change"] = tr["week_change"]
            except Exception as err:
                log.debug("No week for the widget: %s", err)
        dl = getattr(self.hub, "daylight", None)
        if dl is not None:
            try:
                now = dl.now()
                t = dl.summarise(now.date(), upto=now.hour * 60 + now.minute)
                out["runs"] = [[a, b, c] for a, b, c in t["runs"]]
                out["wruns"] = [[a, b, c] for a, b, c in t["wruns"]]
                out["daylight_min"] = t["light"] + t["est_light"]
                out["minute"] = now.hour * 60 + now.minute
            except Exception as err:
                log.debug("No daylight strip for the widget: %s", err)
        # Daylight: when it got light and dark today (seen by the camera), and light now.
        if dl is not None:
            try:
                now = dl.now()
                t = dl.summarise(now.date(), upto=now.hour * 60 + now.minute)
                y = dl.summarise(now.date() - datetime.timedelta(days=1))
                out["light"] = {"now": dl.state, "since": dl.since, "light_from": t["light_from"],
                                "dark_from": t["dark_from"],
                                "yesterday": y["light"] + y["est_light"] if y else None}
            except Exception as err:
                log.debug("No light for the widget: %s", err)
        # Garden noise from the camera's microphone.
        nz = getattr(self.hub, "noise", None)
        if nz is not None:
            try:
                n = nz.now_reading()
                today = nz._shown(nz.summarise(self.now().date())) or {}
                out["noise"] = {"db": n.get("db"), "word": n.get("word"), "listening": n.get("listening"),
                                "avg": today.get("avg"), "bg": today.get("bg"), "peak": today.get("peak"),
                                "peak_at": today.get("peak_at"), "loud": today.get("loud"),
                                "hours": today.get("hours") or []}
            except Exception as err:
                log.debug("No noise for the widget: %s", err)
        if self.now is not None:
            out["updated"] = self.now().strftime("%H:%M")
        return out


def _hm(minutes):
    h, m = divmod(int(minutes or 0), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def brief_lines(b):
    """Two short lines for the widget."""
    one = []
    if b.get("sky"):
        one.append(b["sky"])
    if b.get("low") is not None and b.get("high") is not None:
        one.append(f"{b['low']:.1f}° to {b['high']:.1f}° today")
    if b.get("humidity") is not None:
        one.append(f"{b['humidity']:.0f}% humid")
    if b.get("gust") is not None:
        one.append(f"gusts {b['gust']} mph")
    two = []
    if b.get("sun_min"):
        two.append(f"Sun {_hm(b['sun_min'])}")
    if b.get("rain_min"):
        two.append(f"Rain {_hm(b['rain_min'])}")
    if b.get("snow_min"):
        two.append(f"Snow {_hm(b['snow_min'])}")
    if b.get("sunrise") and b.get("sunset"):
        two.append(f"Sunrise {b['sunrise']}, sunset {b['sunset']}")
    if b.get("frost_tonight"):
        f = b["frost_tonight"]
        two.append(f"Frost tonight, {f['low']:.0f}°" + (f" at {f['at']}" if f.get("at") else ""))
    return [x for x in (" · ".join(one), " · ".join(two)) if x]


def add_routes(app, hub):
    w = hub.weather

    @app.get("/api/weather/now")
    def get_weather_now():
        return w.now_brief()

    @app.get("/api/weather/widget")
    def get_weather_widget():
        return w.widget()

    @app.get("/api/weather")
    def get_weather(days: int = 30, device: str = ""):
        return w.summary(days, device or None)

    @app.get("/api/weather/history.csv")
    def weather_csv():
        from fastapi.responses import Response
        return Response(w.history_csv(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="weather-history.csv"'})
