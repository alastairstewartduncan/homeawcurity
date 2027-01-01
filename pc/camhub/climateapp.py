"""The Room Climate app (/climate): temperature and humidity around the house, as an app of its own.

It measures nothing itself. It brings together what the recorder already logs:
- rooms: the Zigbee sensors (rooms.py)
- the garden: a Sonoff switch with a sensor (climate.py)
- other places: Extra readings in °C that aren't a fridge, such as the garage (extras.py)
and works out a few things from them: which way each room is going, the chance of mould, whether
opening a window would help, and how each room has done over the last week or month.

Without any sensors yet, "example" shows the whole app with made-up readings. They live in memory
only, never mix with real ones, and the page says they are an example.

Mould: it grows where the air right against a cold wall is over about 80% humid. The coldest bit of
wall is taken to be a quarter of the way from the room's temperature to the outside one (the usual
figure for a corner that's just about well enough insulated), averaged over a day so that one shower doesn't count.
"""
import datetime
import math
import random
import re
import sqlite3
import threading
import time

from .beerfridge import FRIDGE_RE
from .climate import SCHEMA, graph
from .rooms import DEFAULTS as ROOM_DEFAULTS
from .rooms import feel

CELSIUS_RE = re.compile(r"^\s*(°|deg(rees)?)?\s*c(elsius)?\s*$", re.I)
OLD = 30 * 60               # a garden or garage reading older than this is out of date
WALL = 0.25                 # how far the coldest bit of wall is from inside towards outside
COMFY = ("comfortable",)
EXAMPLE_DAYS = 35


def _r(v, places=1):
    return None if v is None else round(float(v), places)


# ---- sums about damp air ------------------------------------------------------------------------

def vapour(temp):
    """The most water vapour air can hold, as a pressure in hPa (Magnus formula)."""
    return 6.112 * math.exp(17.62 * temp / (243.12 + temp))


def water(temp, hum):
    """Grams of water in a cubic metre of air."""
    return 216.7 * vapour(temp) * hum / 100 / (273.15 + temp)


def dew_point(temp, hum):
    """The temperature at which this air would start to leave water on a surface."""
    g = math.log(max(1.0, hum) / 100) + 17.62 * temp / (243.12 + temp)
    return 243.12 * g / (17.62 - g)


def mould(temp, hum, outside=None):
    """("low" | "watch" | "high", humidity against the coldest wall or None) from a day's averages."""
    if temp is None or hum is None:
        return None, None
    if outside is None or outside >= temp:
        return ("high" if hum >= 75 else "watch" if hum >= 65 else "low"), None
    wall = min(100.0, hum * vapour(temp) / vapour(temp - WALL * (temp - outside)))
    return ("high" if wall >= 80 else "watch" if wall >= 72 else "low"), round(wall)


def trend(points, what="temperature"):
    """How much it has changed over the last hour, or None."""
    pts = [p for p in points if p.get(what) is not None]
    if not pts:
        return None
    last = pts[-1]
    was = [p for p in pts if 2400 <= last["t"] - p["t"] <= 5400]
    if not was:
        return None
    return _r(last[what] - min(was, key=lambda p: abs(last["t"] - p["t"] - 3600))[what])


def _today(db, lock, device, now):
    day = datetime.datetime.combine(datetime.date.fromtimestamp(now), datetime.time()).timestamp()
    with lock:
        return db.execute("SELECT MIN(temperature), MAX(temperature) FROM climate WHERE device = ? AND t >= ?",
                          (device, int(day))).fetchone()


def _hourly(db, lock, device, since):
    with lock:
        return db.execute("SELECT (t / 3600) * 3600 AS h, AVG(temperature), AVG(humidity), MIN(temperature), "
                          "MAX(temperature) FROM climate WHERE device = ? AND t >= ? GROUP BY h ORDER BY h",
                          (device, since)).fetchall()


# ---- where the readings come from -----------------------------------------------------------------

class Live:
    """The house's own sensors."""

    def __init__(self, hub, clock):
        self.hub, self.clock = hub, clock
        self._view = None

    def _rooms(self):
        d = getattr(self.hub, "doors", None)
        return d.rooms if d is not None else None

    def _extras_db(self):
        """The Extra readings, seen as if they were a climate table (only on this connection)."""
        ex = self.hub.extras
        if self._view is not ex.db:
            with ex._lock:
                ex.db.execute("CREATE TEMP VIEW IF NOT EXISTS climate AS SELECT t, id AS device, v AS temperature, "
                              "NULL AS humidity, NULL AS switch FROM readings")
            self._view = ex.db
        return ex.db

    def places(self):
        now, out = self.clock(), []
        rooms = self._rooms()
        if rooms is not None:
            doors = rooms.doors
            low = doors.settings["low_battery"]
            for i in rooms.ids():
                st, cfg = doors.state.get(i) or {}, doors.sensor_cfg(i) or {}
                v = rooms.view(i)
                out.append({"id": i, "kind": "room", "name": doors.name_of(i), "named": bool(cfg.get("name")),
                            "alert": cfg.get("alert") != "never", "label": st.get("label") or st.get("model") or "",
                            "battery": st.get("battery"), "left": bool(st.get("left")),
                            "battery_low": bool(st["battery"] <= low if st.get("battery") is not None
                                                else st.get("battery_low")), **v})
        cl = getattr(self.hub, "climate", None)
        for g in (cl.current() if cl is not None else []):
            out.append({"id": "garden:" + g["id"], "kind": "garden", "name": g["name"], "t": g["t"],
                        "temperature": g["temperature"], "humidity": g["humidity"], "low": g["low"],
                        "high": g["high"], "stale": g["age"] > OLD})
        ex = getattr(self.hub, "extras", None)
        for r in (list(ex.readings) if ex is not None else []):
            last = (r.get("path") or "").split(".")[-1]
            if not CELSIUS_RE.match(r.get("unit") or "") or FRIDGE_RE.search(r.get("name") or "") or FRIDGE_RE.search(last):
                continue
            lt = ex.latest.get(r["id"]) or {}
            lo, hi = _today(self._extras_db(), ex._lock, r["id"], now)
            t = lt.get("t")
            out.append({"id": "extra:" + r["id"], "kind": "other", "name": r["name"], "t": t,
                        "temperature": _r(lt.get("value")), "humidity": None, "low": _r(lo), "high": _r(hi),
                        "stale": t is not None and now - t > OLD})
        return out

    def _where(self, pid):
        """(database, lock, rows not saved yet, id in it) for a place. KeyError if there's no such place."""
        kind, _, rest = pid.partition(":")
        cl, ex, rooms = getattr(self.hub, "climate", None), getattr(self.hub, "extras", None), self._rooms()
        if kind == "garden" and cl is not None and any(d["id"] == rest for d in cl.sensors()):
            return cl.db, cl._lock, cl._buffer, rest
        if kind == "extra" and ex is not None and any(r["id"] == rest for r in ex.readings):
            return self._extras_db(), ex._lock, [], rest
        if rooms is not None and pid in rooms.ids():
            return rooms.db, rooms._lock, rooms._buffer, pid
        raise KeyError(pid)

    def graph(self, pid, hours, end=None):
        db, lock, buf, dev = self._where(pid)
        with lock:
            buf = list(buf)
        return graph(db, lock, buf, int(self.clock()), dev, hours, end)

    def hourly(self, pid, since):
        db, lock, _, dev = self._where(pid)
        return _hourly(db, lock, dev, since)

    def settings(self):
        rooms = self._rooms()
        return dict(rooms.settings) if rooms is not None else dict(ROOM_DEFAULTS)

    def setup(self):
        d = getattr(self.hub, "doors", None)
        if d is None:
            return {"available": False}
        s = d.settings
        ids = set(s["sensors"])
        return {"available": True, "enabled": s["enabled"], "pretend": s["enabled"] and s["port"] == "demo",
                "radio": d.radio_status(),
                "stick": next((f["name"] for f in d.found if f["sure"] != "maybe"), None),
                "joining": [{"failed": bool(st.get("failed"))} for i, st in list(d.state.items())
                            if (st.get("joining") or st.get("failed")) and i not in ids]}


class Example:
    """Five weeks of made-up readings for a made-up house in winter."""

    #        id, name, temperature, swing with the heating, humidity, when it's extra steamy
    ROOMS = [("ex1", "Living room", 19.6, 1.9, 50, ()), ("ex2", "Kitchen", 18.8, 1.5, 56, (8, 18)),
             ("ex3", "Main bedroom", 17.6, 1.4, 60, (2, 4, 6)), ("ex4", "Bathroom", 18.6, 1.8, 66, (7, 21)),
             ("ex5", "Hall", 16.2, 1.2, 57, ())]

    def __init__(self, now):
        self.now = int(now)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript(SCHEMA)
        rnd, rows = random.Random(4), []
        start = self.now - EXAMPLE_DAYS * 86400
        wander = 0.0
        for t in range(start + (self.now - start) % 600, self.now + 1, 600):
            d = datetime.datetime.fromtimestamp(t)
            h = d.hour + d.minute / 60
            if d.hour == 0 and d.minute < 10:
                wander = max(-3, min(3, wander + rnd.uniform(-1.6, 1.6)))
            out = 5 + wander + 2.6 * math.cos((h - 14) / 24 * 2 * math.pi)
            rows.append((t, "garden", out + rnd.uniform(-.1, .1), max(60, min(97, 88 - 3 * (out - 5))), None))
            rows.append((t, "garage", 8.5 + wander * .5 + math.cos((h - 17) / 24 * 2 * math.pi), None, None))
            warm = max(math.exp(-((h - 8.5) / 1.9) ** 2), math.exp(-((h - 20) / 3) ** 2))
            for i, (rid, _, base, swing, hum, steam) in enumerate(self.ROOMS):
                temp = base + swing * (warm - .45) + wander * .12 + rnd.uniform(-.06, .06)
                wet = sum(math.exp(-((h - s) / .9) ** 2) for s in steam)
                rows.append((t, rid, temp, min(95, hum + wet * 13 - warm * 3 + rnd.uniform(-.6, .6)), None))
        self.db.executemany("INSERT INTO climate VALUES (?,?,?,?,?)", rows)
        self.db.commit()

    def places(self):
        out = []
        for pid, name, kind in ([(r[0], r[1], "room") for r in self.ROOMS] +
                                [("garden", "Garden", "garden"), ("garage", "Garage", "other")]):
            with self._lock:
                t, temp, hum = self.db.execute("SELECT t, temperature, humidity FROM climate WHERE device = ? "
                                               "ORDER BY t DESC LIMIT 1", (pid,)).fetchone()
            lo, hi = _today(self.db, self._lock, pid, self.now)
            p = {"id": pid, "kind": kind, "name": name, "t": t, "temperature": temp, "humidity": hum,
                 "low": lo, "high": hi, "stale": False}
            if kind == "room":
                p.update(named=True, alert=True, battery=12 if pid == "ex5" else 96, battery_low=pid == "ex5",
                         label="Example sensor", left=False, feel=feel(temp, hum))
            out.append(p)
        return out

    def _check(self, pid):
        if pid not in ("garden", "garage") and pid not in [r[0] for r in self.ROOMS]:
            raise KeyError(pid)

    def graph(self, pid, hours, end=None):
        self._check(pid)
        return graph(self.db, self._lock, [], self.now, pid, hours, end)

    def hourly(self, pid, since):
        self._check(pid)
        return _hourly(self.db, self._lock, pid, since)

    def settings(self):
        return dict(ROOM_DEFAULTS)

    def setup(self):
        return {"available": True, "enabled": True, "pretend": False, "radio": {}, "stick": None, "joining": []}


# ---- the app ----------------------------------------------------------------------------------------

def _names(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


class ClimateApp:
    def __init__(self, hub, clock=time.time):
        self.hub, self.clock = hub, clock
        self.live = Live(hub, clock)
        self._example = None
        self._lock = threading.Lock()

    def source(self, example=False):
        if not example:
            return self.live
        with self._lock:
            if self._example is None or not 0 <= self.clock() - self._example.now < 600:
                self._example = Example(self.clock())
            return self._example

    def summary(self, example=False):
        src, now = self.source(example), int(self.clock())
        places = src.places()
        day = {p["id"]: src.graph(p["id"], 24)["points"] for p in places}
        out = next((p for p in places if p["kind"] == "garden" and not p["stale"]), None)
        out_avg = _mean(x["temperature"] for x in day[out["id"]]) if out else None
        for p in places:
            pts = day[p["id"]]
            p["temperature"], p["low"], p["high"] = _r(p["temperature"]), _r(p["low"]), _r(p["high"])
            p["humidity"] = _r(p["humidity"], 0)
            p["trend"] = None if p["stale"] else trend(pts)
            step = max(1, len(pts) // 72)
            p["day"] = [[x["t"], x["temperature"]] for x in pts[::-1][::step][::-1]]
            if p["temperature"] is not None and p["humidity"] is not None:
                p["dew"] = _r(dew_point(p["temperature"], p["humidity"]))
            if p["kind"] == "room" and not p["stale"]:
                p["mould"], p["wall"] = mould(_mean(x["temperature"] for x in pts), _mean(x["humidity"] for x in pts), out_avg)
        order = {"room": 0, "other": 1, "garden": 2}
        places.sort(key=lambda p: (order[p["kind"]], p["name"].lower()))
        return {"now": now, "example": example, "places": places, "house": self._house(places),
                "notes": self._notes(places, out, src.settings()), "settings": src.settings(), "setup": src.setup()}

    @staticmethod
    def _house(places):
        rooms = [p for p in places if p["kind"] == "room" and not p["stale"] and p["temperature"] is not None]
        if not rooms:
            return None
        by = sorted(rooms, key=lambda p: p["temperature"])
        t, hum = _mean(p["temperature"] for p in rooms), _mean(p["humidity"] for p in rooms)
        return {"temperature": _r(t), "humidity": _r(hum, 0), "feel": feel(t, hum), "rooms": len(rooms),
                "warmest": {"name": by[-1]["name"], "temperature": by[-1]["temperature"]},
                "coolest": {"name": by[0]["name"], "temperature": by[0]["temperature"]}}

    @staticmethod
    def _notes(places, out, settings):
        """What's worth knowing or doing now, most pressing first."""
        notes = []
        rooms = [p for p in places if p["kind"] == "room"]
        fresh = [p for p in rooms if not p["stale"] and p["temperature"] is not None]

        def add(level, icon, title, text):
            notes.append({"level": level, "icon": icon, "title": title, "text": text})
        for p in fresh:
            if p["alert"] and settings["cold_alert"] and p["temperature"] < settings["cold_below"]:
                add("bad", "cold", f"{p['name']} is cold: {p['temperature']:.1f}°C",
                    f"Below your {settings['cold_below']:g}°C alert level.")
        risky = [p for p in fresh if p.get("mould") == "high"]
        if risky:
            add("bad", "damp", f"Mould could grow in the {_names([p['name'].lower() for p in risky])}",
                "Over the last day the air has been damp enough for it on the coldest bits of wall. Air the room "
                "after showers and cooking, and keep some warmth in it.")
        # Would a window help? Compares how much water is in the air inside and out, not the percentages.
        if out and out["temperature"] is not None:
            if out["humidity"] is not None:
                outside = water(out["temperature"], out["humidity"])
                damp = [p for p in fresh if (p["humidity"] or 0) >= 62]
                dry = [p for p in damp if water(p["temperature"], p["humidity"]) - outside >= 1]
                wet = [p for p in damp if water(p["temperature"], p["humidity"]) <= outside]
                if dry:
                    add("tip", "window", f"Open a window in the {_names([p['name'].lower() for p in dry])}",
                        "Ten minutes would dry it out: the air outside holds less water than the air in there.")
                elif wet:
                    add("tip", "window", "Keep the windows shut for now",
                        "The air outside holds more water than the air inside, so opening up would make it damper.")
            hot = [p for p in fresh if p["temperature"] >= 25]
            if hot and out["temperature"] <= min(p["temperature"] for p in hot) - 2:
                add("tip", "window", "Cooler outside than in", f"It's {out['temperature']:.1f}°C outside. Open up to cool the house down.")
            elif hot and out["temperature"] > max(p["temperature"] for p in hot):
                add("tip", "window", "Hotter outside than in", "Keep windows and curtains shut to keep the heat out.")
        flat = [p["name"] for p in rooms if p["battery_low"]]
        if flat:
            add("warn", "battery", f"Battery low: {_names(flat)}", "Change it soon, or the readings will stop.")
        lost = [p["name"] for p in places if p["stale"]]
        if lost:
            add("warn", "quiet", f"Not heard from lately: {_names(lost)}",
                "The last reading is old. The battery may be flat, or it may be out of range.")
        rank = {"bad": 0, "warn": 1, "tip": 2}
        return sorted(notes, key=lambda n: rank[n["level"]])

    def history(self, hours=24, end=0, example=False):
        """Every place over the same stretch of time, for the graphs."""
        src, now = self.source(example), int(self.clock())
        hours = max(1, min(24 * 366, int(hours)))
        end = None if not end or int(end) >= now - 60 else max(hours * 3600, int(end))
        places, first = [], None
        for p in src.places():
            g = src.graph(p["id"], hours, end)
            if g["first"] is not None:
                first = g["first"] if first is None else min(first, g["first"])
            places.append({"id": p["id"], "name": p["name"], "kind": p["kind"], "min": g["min"], "max": g["max"],
                           "points": [[x["t"], x["temperature"], x["humidity"], x.get("lo"), x.get("hi")] for x in g["points"]]})
        return {"places": places, "hours": hours, "end": end or now, "live": end is None, "first": first,
                "daily": hours > 24 * 32}

    def insights(self, days=7, example=False):
        """How each room has done over the last days: averages, comfort, damp, and its usual day."""
        src, days = self.source(example), max(1, min(365, int(days)))
        since = int(self.clock()) - days * 86400
        out = []
        for p in src.places():
            rows = [r for r in src.hourly(p["id"], since) if r[1] is not None]
            if not rows:
                continue
            n = len(rows)
            by_hour, nights = [[] for _ in range(24)], {}
            for t, temp, hum, lo, hi in rows:
                d = datetime.datetime.fromtimestamp(t)
                by_hour[d.hour].append(temp)
                if d.hour == 23:
                    nights.setdefault(d.date() + datetime.timedelta(days=1), [None, []])[0] = temp
                elif d.hour < 7:
                    nights.setdefault(d.date(), [None, []])[1].append(temp)
            drops = [a - min(b) for a, b in nights.values() if a is not None and len(b) >= 5]
            low, high = min(rows, key=lambda r: r[3]), max(rows, key=lambda r: r[4])
            hums = [r[2] for r in rows if r[2] is not None]
            out.append({"id": p["id"], "name": p["name"], "kind": p["kind"], "hours": n,
                        "avg": _r(_mean(r[1] for r in rows)), "humidity": _r(_mean(hums), 0),
                        "low": {"t": low[0], "v": _r(low[3])}, "high": {"t": high[0], "v": _r(high[4])},
                        "comfy": round(100 * sum(feel(r[1], r[2]) in COMFY for r in rows) / n),
                        "chilly": round(100 * sum(r[1] < 18 for r in rows) / n),
                        "damp": round(100 * sum(h > 70 for h in hums) / len(hums)) if hums else None,
                        "overnight": _r(_mean(drops)) if drops else None,
                        "day": [_r(_mean(v)) for v in by_hour]})
        order = {"room": 0, "other": 1, "garden": 2}
        out.sort(key=lambda p: (order[p["kind"]], p["name"].lower()))
        return {"days": days, "places": out}


def add_routes(app, hub):
    from fastapi import HTTPException

    c = hub.climate_app

    @app.get("/api/climateapp")
    def get_summary(example: bool = False):
        return c.summary(example)

    @app.get("/api/climateapp/history")
    def get_history(hours: int = 24, end: int = 0, example: bool = False):
        try:
            return c.history(hours, end, example)
        except (ValueError, OverflowError, OSError):
            raise HTTPException(400, "Unknown dates")

    @app.get("/api/climateapp/insights")
    def get_insights(days: int = 7, example: bool = False):
        return c.insights(days, example)
