"""The beer fridge and the garage: alerts, graphs and records, and what's in the fridge.

The temperatures come from Extra readings (extras.py), which reads them once a minute. This
watches the fridge's readings as they arrive and warns, as a health alert (so it reaches the
phones, and a smart home rule can announce it on Alexa):
- the fridge is too warm (above "warm_above" for "warm_minutes"),
- the door looks left open: a sudden rise (a fridge only warms that fast with the door open)
  that hasn't come back down after "door_minutes",
- the fridge is cold enough to freeze the beer,
- the garage is near freezing (off unless you turn it on).
Every quick rise is counted as the door being opened, so the page can say how often it was.

What's in the fridge (the beer stock) is a short list of beers with how many are left, kept in
stats/fridge.db along with every one taken out or put in. Ask Alexa reads it out ("what beer
have I got?") and pint.py picks a Pint of the day from it for the weather website.

Settings in config.json under "beer_fridge" (see DEFAULTS). "fridge" and "garage" pick the extra
readings by id; left blank, they're found by name (fridge|beer|keg and garage|shed|workshop).
"""
import collections
import datetime
import logging
import os
import re
import secrets
import sqlite3
import threading
import time

log = logging.getLogger("camhub.beerfridge")

DEFAULTS = {
    "fridge": "", "garage": "",
    "warm_alert": True, "warm_above": 8.0, "warm_minutes": 20,
    "door_alert": True, "door_jump": 2.0, "door_minutes": 5,
    "cold_alert": True, "cold_below": -1.0,
    "garage_alert": False, "garage_below": 1.0,
    "pint_on_website": True, "stock_on_website": False,
    "low_stock": 2,
}
OPEN_JUMP = 1.0          # °C within RISE_SECONDS that counts as the door being opened
RISE_SECONDS = 240
SETTLED = 0.5            # back within this of where it was before = door shut again
GIVE_UP = 45 * 60        # a rise that never alerted and never came back: stop watching it
WINDOW = 3600
RIGHT_RANGE = (1.0, 8.0) # a beer fridge is doing its job in here
MAX_BEERS = 60
FRIDGE_RE = re.compile(r"fridge|beer|keg|cellar", re.I)
GARAGE_RE = re.compile(r"garage|shed|workshop", re.I)

# Beer styles: (key, name, best serving temperature low-high °C, glass)
STYLES = [
    ("lager", "Lager", 3, 5, "a tall lager glass"),
    ("pilsner", "Pilsner", 4, 6, "a pilsner flute"),
    ("wheat", "Wheat beer", 5, 8, "a tall weizen glass"),
    ("cider", "Cider", 4, 7, "a pint glass over ice if it's hot"),
    ("golden", "Golden ale", 6, 9, "a nonic pint glass"),
    ("pale", "Pale ale", 7, 10, "a nonic pint glass"),
    ("ipa", "IPA", 7, 10, "a tulip glass"),
    ("sour", "Sour", 5, 8, "a tulip glass"),
    ("amber", "Amber or red ale", 9, 12, "a pint glass"),
    ("bitter", "Bitter", 10, 13, "a dimpled tankard"),
    ("stout", "Stout", 9, 13, "a tulip pint glass"),
    ("porter", "Porter", 10, 13, "a pint glass"),
    ("strong", "Strong ale", 12, 15, "a snifter"),
    ("alcohol_free", "Alcohol-free", 3, 6, "whatever's clean"),
    ("other", "Other", 5, 9, "a pint glass"),
]
STYLE = {k: {"key": k, "name": n, "lo": lo, "hi": hi, "glass": g} for k, n, lo, hi, g in STYLES}


def guess_style(name):
    n = (name or "").lower()
    for pat, k in ((r"\bipa\b|india pale", "ipa"), (r"stout|guinness", "stout"), (r"porter", "porter"),
                   (r"pils", "pilsner"), (r"weiss|weizen|wheat|witbier|blanc", "wheat"),
                   (r"cider|strongbow|thatchers|aspall|rekorderlig|kopparberg", "cider"),
                   (r"bitter|london pride|doom bar|tribute|spitfire", "bitter"), (r"pale ale|\bpale\b|\bapa\b", "pale"),
                   (r"golden|summer", "golden"), (r"sour|gose|lambic", "sour"), (r"amber|red ale|ruby", "amber"),
                   (r"barley wine|old ale|strong|tripel|quad", "strong"), (r"0\.0|alcohol.free|\baf\b|zero", "alcohol_free"),
                   (r"lager|hells|helles|peroni|stella|corona|madri|camden|carling|heineken|moretti|asahi|san miguel", "lager")):
        if re.search(pat, n):
            return k
    return "other"


def _r(v, places=1):
    return None if v is None else round(float(v), places)


def clean_settings(body, current):
    out = dict(current)
    for k in ("warm_alert", "door_alert", "cold_alert", "garage_alert", "pint_on_website", "stock_on_website"):
        if k in body:
            out[k] = bool(body[k])
    for k, lo, hi in (("warm_above", 0, 25), ("door_jump", 0.5, 10), ("cold_below", -15, 5), ("garage_below", -20, 15)):
        if k in body:
            try:
                out[k] = round(max(lo, min(hi, float(body[k]))), 1)
            except (TypeError, ValueError):
                raise ValueError("Temperatures must be numbers")
    for k, lo, hi in (("warm_minutes", 1, 600), ("door_minutes", 1, 120), ("low_stock", 0, 48)):
        if k in body:
            try:
                out[k] = int(max(lo, min(hi, int(float(body[k])))))
            except (TypeError, ValueError):
                raise ValueError("Minutes must be a whole number")
    for k in ("fridge", "garage"):
        if k in body:
            out[k] = str(body[k] or "")[:20]
    return out


class Watch:
    """Watches one stream of fridge readings for warm spells, cold snaps and the door left open.
    It only works things out; the caller raises and clears the alerts it reports."""

    def __init__(self):
        self.samples = collections.deque()
        self.rise = None              # {"at", "base", "peak", "alerted"}
        self.warm_since = None
        self.flags = {"door": False, "warm": False, "cold": False}
        self.last_t = 0

    def add(self, t, v, s):
        """One reading; returns a list of (what, state, info): what in door/warm/cold/opened,
        state True (started) or False (over)."""
        out = []
        if t <= self.last_t:
            return out
        self.last_t = t
        prev = [x for x in self.samples if x[0] >= t - WINDOW]
        self.samples = collections.deque(prev)
        self.samples.append((t, v))

        # The door: a quick rise is an opening; one that stays up is the door left open.
        if self.rise is None:
            recent = [pv for pt, pv in prev if pt >= t - RISE_SECONDS]
            if recent and v - min(recent) >= OPEN_JUMP:
                before = [pv for pt, pv in prev if pt >= t - 1800] or recent
                self.rise = {"at": t, "base": min(before), "peak": v, "alerted": False}
                out.append(("opened", True, {"base": min(before), "temp": v}))
        else:
            r = self.rise
            r["peak"] = max(r["peak"], v)
            if v <= r["base"] + SETTLED:
                if r["alerted"]:
                    self.flags["door"] = False
                    out.append(("door", False, {"minutes": round((t - r["at"]) / 60), "temp": v}))
                out.append(("shut", True, {"minutes": round((t - r["at"]) / 60), "peak": r["peak"], "base": r["base"]}))
                self.rise = None
            elif (not r["alerted"] and s.get("door_alert", True) and t - r["at"] >= s["door_minutes"] * 60
                  and v >= r["base"] + s["door_jump"]):
                r["alerted"] = True
                self.flags["door"] = True
                out.append(("door", True, {"minutes": round((t - r["at"]) / 60), "temp": v, "base": r["base"]}))
            elif not r["alerted"] and t - r["at"] > GIVE_UP:
                self.rise = None

        # Too warm for a while.
        if v >= s["warm_above"]:
            self.warm_since = self.warm_since or t
            if not self.flags["warm"] and s.get("warm_alert", True) and t - self.warm_since >= s["warm_minutes"] * 60:
                self.flags["warm"] = True
                out.append(("warm", True, {"temp": v, "minutes": round((t - self.warm_since) / 60)}))
        else:
            self.warm_since = None
            if self.flags["warm"] and v <= s["warm_above"] - 1:
                self.flags["warm"] = False
                out.append(("warm", False, {"temp": v}))

        # Cold enough to freeze the beer: two readings in a row, so one odd reading doesn't count.
        lows = [pv for pt, pv in list(self.samples)[-2:]]
        if not self.flags["cold"] and s.get("cold_alert", True) and len(lows) == 2 and max(lows) <= s["cold_below"]:
            self.flags["cold"] = True
            out.append(("cold", True, {"temp": v}))
        elif self.flags["cold"] and v >= s["cold_below"] + 1:
            self.flags["cold"] = False
            out.append(("cold", False, {"temp": v}))
        return out


class BeerFridge:
    def __init__(self, hub, folder=None, clock=time.time):
        self.hub = hub
        self.clock = clock
        cfg = hub.config.data.setdefault("beer_fridge", {})
        for k, v in DEFAULTS.items():
            cfg.setdefault(k, v)
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(hub.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "fridge.db"), check_same_thread=False)
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS stock (id TEXT PRIMARY KEY, name TEXT NOT NULL, style TEXT, abv REAL, "
            "count INTEGER NOT NULL DEFAULT 0, added INTEGER, updated INTEGER);"
            "CREATE TABLE IF NOT EXISTS moves (t INTEGER NOT NULL, id TEXT, name TEXT, delta INTEGER);"
            "CREATE TABLE IF NOT EXISTS events (t INTEGER NOT NULL, kind TEXT NOT NULL, temp REAL, base REAL, minutes REAL);"
            "CREATE INDEX IF NOT EXISTS events_t ON events (t);")
        self.db.commit()
        self.fridge_watch = Watch()
        self.garage_cold = False
        self._stop = threading.Event()
        self._primed = False

    @property
    def cfg(self):
        return self.hub.config.data["beer_fridge"]

    def update_settings(self, body):
        self.hub.config.data["beer_fridge"] = clean_settings(body, self.cfg)
        self.hub.config.save()
        return self.cfg

    # ---- which readings ---------------------------------------------------------------

    def _extras(self):
        return getattr(self.hub, "extras", None)

    def reading(self, which):
        """The extra reading (its settings dict) used for the fridge or the garage."""
        ex = self._extras()
        if ex is None:
            return None
        want = self.cfg.get(which) or ""
        rs = list(ex.readings)
        if want:
            for r in rs:
                if r["id"] == want:
                    return r
        pat = FRIDGE_RE if which == "fridge" else GARAGE_RE
        for r in rs:
            if pat.search(r.get("name") or ""):
                return r
        # Named something else, but reading a garage (or fridge) number, like "current.garage".
        other = GARAGE_RE if which == "fridge" else FRIDGE_RE
        for r in rs:
            last = (r.get("path") or "").split(".")[-1]
            if pat.search(last) and not other.search(r.get("name") or ""):
                return r
        return None

    # ---- watching ------------------------------------------------------------------------

    def _prime(self, rid):
        """After a restart, the last hour from the log, so a door already open is still noticed."""
        ex = self._extras()
        since = int(self.clock()) - WINDOW
        with ex._lock:
            rows = ex.db.execute("SELECT t, v FROM readings WHERE id = ? AND t >= ? ORDER BY t", (rid, since)).fetchall()
        quiet = {"door_alert": False, "warm_alert": False, "cold_alert": False, **{k: self.cfg[k] for k in (
            "door_jump", "door_minutes", "warm_above", "warm_minutes", "cold_below")}}
        for t, v in rows[:-1]:
            self.fridge_watch.add(t, v, quiet)
        self.fridge_watch.flags = {"door": False, "warm": False, "cold": False}
        if self.fridge_watch.rise:
            self.fridge_watch.rise["alerted"] = False

    def check(self):
        ex = self._extras()
        if ex is None:
            return
        fr = self.reading("fridge")
        if fr is not None:
            if not self._primed:
                self._primed = True
                try:
                    self._prime(fr["id"])
                except Exception:
                    log.exception("Couldn't read back the fridge log")
            lt = ex.latest.get(fr["id"]) or {}
            if lt.get("value") is not None:
                for what, on, info in self.fridge_watch.add(int(lt["t"]), float(lt["value"]), self.cfg):
                    self._report(fr["name"], what, on, info, int(lt["t"]))
        ga = self.reading("garage")
        if ga is not None:
            lt = ex.latest.get(ga["id"]) or {}
            v = lt.get("value")
            if v is not None:
                self._garage(ga["name"], float(v))

    def _health(self):
        return getattr(self.hub, "health", None)

    def _event(self, what, name, temp, title):
        try:
            self.hub.events.publish({"type": "fridge", "what": what, "camera_name": name, "temperature": temp,
                                     "title": title})
        except Exception:
            log.exception("Couldn't send the fridge event")

    def _log(self, t, kind, info):
        with self._lock:
            self.db.execute("INSERT INTO events VALUES (?,?,?,?,?)",
                            (t, kind, info.get("temp", info.get("peak")), info.get("base"), info.get("minutes")))
            self.db.commit()

    def _report(self, name, what, on, info, t):
        health = self._health()
        temp = info.get("temp")
        if what == "opened":
            self._log(t, "opened", info)
            return
        if what == "shut":
            self._log(t, "shut", info)
            return
        self._log(t, f"{what}_{'on' if on else 'off'}", info)
        key = f"fridge:{what}"
        if on:
            if what == "door":
                title = f"{name}: door left open?"
                msg = (f"It warmed up quickly from {info['base']:.1f}°C to {temp:.1f}°C and hasn't cooled down in "
                       f"{info['minutes']} minutes. Check the door is shut.")
            elif what == "warm":
                title = f"{name} is too warm: {temp:.1f}°C"
                msg = (f"It has been above {self.cfg['warm_above']:g}°C for {info['minutes']} minutes. "
                       "Check it's switched on and the door is shut.")
            else:
                title = f"{name} is freezing: {temp:.1f}°C"
                msg = "Cans and bottles can burst below about -2°C. Turn the thermostat up a notch."
            if health is not None:
                health._raise(key, f"fridge_{what}", None, title, msg)
            self._event(what, name, temp, title)
        elif health is not None:
            words = {"door": f"{name} is cooling down again ({temp:.1f}°C)",
                     "warm": f"{name} is cold again ({temp:.1f}°C)",
                     "cold": f"{name} is above freezing again ({temp:.1f}°C)"}[what]
            health._clear(key, title=words, message="")

    def _garage(self, name, v):
        s = self.cfg
        health = self._health()
        if not self.garage_cold and s.get("garage_alert") and v <= s["garage_below"]:
            self.garage_cold = True
            title = f"{name} is near freezing: {v:.1f}°C"
            if health is not None:
                health._raise("garage:cold", "garage_cold", None, title,
                              "Anything stored out there that minds the frost (beer, paint, pipes) could freeze.")
            self._event("garage_cold", name, v, title)
        elif self.garage_cold and (v >= s["garage_below"] + 1 or not s.get("garage_alert")):
            self.garage_cold = False
            if health is not None:
                health._clear("garage:cold", title=f"{name} is above freezing again ({v:.1f}°C)", message="",
                              quiet=not s.get("garage_alert"))

    def start(self):
        threading.Thread(target=self._loop, name="beerfridge", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(20):
            try:
                self.check()
            except Exception:
                log.exception("Beer fridge check")

    # ---- the beer stock ------------------------------------------------------------------

    def stock(self, all_=False):
        with self._lock:
            rows = self.db.execute("SELECT id, name, style, abv, count, added, updated FROM stock "
                                   "ORDER BY count = 0, name COLLATE NOCASE").fetchall()
        out = []
        for i, n, st, abv, c, a, u in rows:
            if c <= 0 and not all_:
                continue
            out.append({"id": i, "name": n, "style": st or "other", "style_name": STYLE.get(st or "other", STYLE["other"])["name"],
                        "abv": abv, "count": c, "added": a, "updated": u})
        return out

    def _clean_beer(self, body, cur=None):
        cur = cur or {}
        name = " ".join(str(body.get("name", cur.get("name", "")) or "").split())[:50]
        if not name:
            raise ValueError("Give the beer a name.")
        style = str(body.get("style") or cur.get("style") or guess_style(name))
        if style not in STYLE:
            style = guess_style(name)
        abv = body.get("abv", cur.get("abv"))
        if abv in ("", None):
            abv = None
        else:
            try:
                abv = round(max(0.0, min(20.0, float(str(abv).rstrip("%")))), 1)
            except ValueError:
                raise ValueError("Strength (ABV) must be a number, like 4.5")
        return name, style, abv

    def add_beer(self, body):
        name, style, abv = self._clean_beer(body)
        try:
            count = max(0, min(200, int(body.get("count", 1))))
        except (TypeError, ValueError):
            raise ValueError("How many must be a whole number")
        now = int(self.clock())
        with self._lock:
            row = self.db.execute("SELECT id, count FROM stock WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
            if row:          # the same beer again: top it up
                self.db.execute("UPDATE stock SET count = count + ?, style = ?, abv = COALESCE(?, abv), updated = ? WHERE id = ?",
                                (count, style, abv, now, row[0]))
                bid = row[0]
            else:
                if self.db.execute("SELECT COUNT(*) FROM stock").fetchone()[0] >= MAX_BEERS:
                    self.db.execute("DELETE FROM stock WHERE id IN (SELECT id FROM stock WHERE count <= 0 ORDER BY updated LIMIT 1)")
                    if self.db.execute("SELECT COUNT(*) FROM stock").fetchone()[0] >= MAX_BEERS:
                        raise ValueError(f"Up to {MAX_BEERS} different beers.")
                bid = secrets.token_hex(4)
                self.db.execute("INSERT INTO stock VALUES (?,?,?,?,?,?,?)", (bid, name, style, abv, count, now, now))
            if count:
                self.db.execute("INSERT INTO moves VALUES (?,?,?,?)", (now, bid, name, count))
            self.db.commit()
        return self.beer(bid)

    def beer(self, bid):
        return next((b for b in self.stock(all_=True) if b["id"] == bid), None)

    def change_beer(self, bid, body):
        now = int(self.clock())
        with self._lock:
            row = self.db.execute("SELECT name, style, abv, count FROM stock WHERE id = ?", (bid,)).fetchone()
            if not row:
                raise KeyError(bid)
            name, style, abv, count = row
            new = count
            if "delta" in body:
                try:
                    new = count + int(body["delta"])
                except (TypeError, ValueError):
                    raise ValueError("Change must be a whole number")
            elif "count" in body:
                try:
                    new = int(body["count"])
                except (TypeError, ValueError):
                    raise ValueError("How many must be a whole number")
            new = max(0, min(500, new))
            if any(k in body for k in ("name", "style", "abv")):
                name, style, abv = self._clean_beer({k: body[k] for k in ("name", "style", "abv") if k in body},
                                                    {"name": name, "style": style, "abv": abv})
            self.db.execute("UPDATE stock SET name = ?, style = ?, abv = ?, count = ?, updated = ? WHERE id = ?",
                            (name, style, abv, new, now, bid))
            if new != count:
                self.db.execute("INSERT INTO moves VALUES (?,?,?,?)", (now, bid, name, new - count))
            self.db.commit()
        return self.beer(bid)

    def remove_beer(self, bid):
        with self._lock:
            n = self.db.execute("DELETE FROM stock WHERE id = ?", (bid,)).rowcount
            self.db.commit()
        if not n:
            raise KeyError(bid)

    def drunk(self, days=7):
        """Beers taken out in the last few days."""
        since = int(self.clock()) - days * 86400
        with self._lock:
            rows = self.db.execute("SELECT name, -SUM(delta) FROM moves WHERE delta < 0 AND t >= ? GROUP BY name "
                                   "ORDER BY 2 DESC", (since,)).fetchall()
        return [{"name": n, "count": c} for n, c in rows]

    # ---- what the pages show --------------------------------------------------------------

    def openings(self, days=30):
        now = self.clock()
        today = datetime.date.fromtimestamp(now)
        start = today - datetime.timedelta(days=days - 1)
        a = int(datetime.datetime.combine(start, datetime.time()).timestamp())
        with self._lock:
            rows = self.db.execute("SELECT t, kind, minutes FROM events WHERE t >= ? AND kind IN ('opened', 'shut') ORDER BY t",
                                   (a,)).fetchall()
        by = collections.Counter()
        last, longest = None, None
        for t, kind, minutes in rows:
            d = datetime.date.fromtimestamp(t).isoformat()
            if kind == "opened":
                by[d] += 1
                last = t
            elif minutes is not None and (longest is None or minutes > longest["minutes"]):
                longest = {"t": t, "minutes": minutes, "day": d}
        series = [[(start + datetime.timedelta(days=i)).isoformat(), by.get((start + datetime.timedelta(days=i)).isoformat(), 0)]
                  for i in range(days)]
        week = sum(n for _, n in series[-7:])
        return {"today": by.get(today.isoformat(), 0), "week": week, "by_day": series, "last": last, "longest": longest}

    def alerts_log(self, limit=20):
        with self._lock:
            rows = self.db.execute("SELECT t, kind, temp, minutes FROM events WHERE kind LIKE '%_on' ORDER BY t DESC LIMIT ?",
                                   (limit,)).fetchall()
        words = {"door_on": "Door left open", "warm_on": "Too warm", "cold_on": "Freezing"}
        return [{"t": t, "kind": k[:-3], "words": words.get(k, k), "temp": _r(v), "minutes": m} for t, k, v, m in rows]

    def _block(self, which, days):
        r = self.reading(which)
        if r is None:
            return None
        ex = self._extras()
        lt = ex.latest.get(r["id"]) or {}
        all_days = ex.days(r["id"], 100000)
        shown = all_days[-days:]
        now = self.clock()
        today_s = datetime.date.fromtimestamp(now).isoformat()
        today = all_days[-1] if all_days and all_days[-1]["day"] == today_s else None
        finished = [d for d in all_days if d["day"] != today_s]
        rec = {}
        if all_days:
            rec["lowest"] = min(all_days, key=lambda d: d["low"])
            rec["highest"] = max(all_days, key=lambda d: d["high"])
        if finished:
            rec["warmest_day"] = max(finished, key=lambda d: d["avg"])
            rec["coldest_day"] = min(finished, key=lambda d: d["avg"])
        week = [d["avg"] for d in all_days[-7:] if d.get("avg") is not None]
        prev = [d["avg"] for d in all_days[-14:-7] if d.get("avg") is not None]
        out = {"id": r["id"], "name": r["name"], "url": r.get("url", ""), "unit": r.get("unit") or "°C", "now": lt.get("value"), "t": lt.get("t"),
               "error": lt.get("error"), "today": today, "h48": ex.history(r["id"], 48), "days": shown, "records": rec,
               "week_avg": _r(sum(week) / len(week)) if week else None,
               "week_change": _r(sum(week) / len(week) - sum(prev) / len(prev)) if week and prev else None,
               "logged_days": len(all_days)}
        if which == "fridge":
            since = int(now) - 86400
            with ex._lock:
                vals = [v for (v,) in ex.db.execute("SELECT v FROM readings WHERE id = ? AND t >= ?", (r["id"], since))]
            lo, hi = RIGHT_RANGE
            out["in_range_pct"] = round(100 * sum(1 for v in vals if lo <= v <= hi) / len(vals)) if vals else None
            out["state"] = dict(self.fridge_watch.flags)
            out["opening_now"] = bool(self.fridge_watch.rise)
            try:
                from .pubgarden import beer_for
                out["serves"] = beer_for(lt.get("value")) if lt.get("value") is not None else None
            except Exception:
                out["serves"] = None
        else:
            out["state"] = {"cold": self.garage_cold}
        return out

    def summary(self, days=30):
        days = max(7, min(400, int(days)))
        ex = self._extras()
        return {"settings": dict(self.cfg), "fridge": self._block("fridge", days), "garage": self._block("garage", days),
                "openings": self.openings(min(days, 60)), "alerts": self.alerts_log(),
                "stock": self.stock(), "out": [b for b in self.stock(all_=True) if b["count"] <= 0][:12],
                "drunk": self.drunk(7), "styles": [{"key": k, "name": v["name"]} for k, v in STYLE.items()],
                "readings": [{"id": r["id"], "name": r["name"]} for r in (ex.readings if ex is not None else [])],
                "pint": self.pint()}

    def pint(self, data=None):
        """Pint of the day, from what's in the fridge and the weather."""
        from . import pint
        try:
            ctx = pint.context_from_hub(self.hub) if data is None else pint.context_from_site(data)
        except Exception:
            log.exception("Couldn't read the weather for the pint of the day")
            ctx = {}
        fr = self.reading("fridge")
        ex = self._extras()
        if fr is not None and ex is not None:
            ctx["fridge"] = (ex.latest.get(fr["id"]) or {}).get("value")
        return pint.choose(self.stock(), ctx, datetime.date.fromtimestamp(self.clock()))

    def widget(self):
        """Just what the phone's beer fridge widget draws: fridge and garage now with today's low and
        high and the last 24 hours, door openings, the pint of the day, and what's in stock."""
        def block(which):
            try:
                b = self._block(which, 7)
            except Exception:
                log.exception("Beer fridge widget: %s", which)
                return None
            if not b:
                return None
            t = b.get("today") or {}
            out = {"name": b["name"], "now": b["now"], "t": b["t"], "low": t.get("low"), "high": t.get("high"),
                   "h24": [p for p in (b.get("h48") or []) if p[0] >= int(self.clock()) - 86400],
                   "week_avg": b.get("week_avg"), "state": b.get("state") or {}}
            if which == "fridge":
                out.update({"in_range_pct": b.get("in_range_pct"), "opening_now": b.get("opening_now"),
                            "serves": b.get("serves")})
            return out
        stock = self.stock()
        try:
            pint = self.pint()
        except Exception:
            log.exception("Pint of the day for the widget")
            pint = None
        op = self.openings(7)
        extra = {}
        fa = getattr(self.hub, "fridge_app", None)
        if fa is not None:     # the Beer Fridge app's drinkability and the garden (fridgeapp.py)
            try:
                temps = fa.now_temps()
                extra["drinkability"] = fa.drinkability_now(temps, stock)
                extra["garden"] = {"now": temps.get("garden")} if temps.get("garden") is not None else None
            except Exception:
                log.exception("Beer fridge widget: drinkability")
        return {**extra, "fridge": block("fridge"), "garage": block("garage"),
                "openings": {"today": op["today"], "week": op["week"], "last": op["last"],
                             "by_day": op["by_day"][-7:]},
                "pint": pint, "bottles": sum(b["count"] for b in stock), "kinds": len(stock),
                "stock": [{"name": b["name"], "style": b["style_name"], "count": b["count"]} for b in stock[:6]],
                "drunk_week": sum(d["count"] for d in self.drunk(7)),
                "updated": datetime.datetime.fromtimestamp(self.clock()).strftime("%H:%M")}

    def public(self, data):
        """What the weather website shows: the pint of the day, and the stock only if allowed."""
        if not self.cfg.get("pint_on_website", True):
            return None
        p = self.pint(data)
        if not self.cfg.get("stock_on_website"):
            p.pop("left", None)
            p.pop("others", None)
        else:
            p["stock"] = [{"name": b["name"], "style": b["style_name"], "count": b["count"]} for b in self.stock()]
        return p


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    bf = hub.beer_fridge

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    @app.get("/api/fridge")
    def get_fridge(days: int = 30):
        return bf.summary(days)

    @app.get("/api/fridge/widget")
    def get_fridge_widget():
        return bf.widget()

    @app.put("/api/fridge/settings")
    async def put_settings(request: Request):
        try:
            return bf.update_settings(await body_of(request))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/fridge/stock")
    async def add_beer(request: Request):
        try:
            return bf.add_beer(await body_of(request))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.put("/api/fridge/stock/{bid}")
    async def change_beer(bid: str, request: Request):
        try:
            return bf.change_beer(bid, await body_of(request))
        except KeyError:
            raise HTTPException(404, "No such beer")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/fridge/stock/{bid}")
    def remove_beer(bid: str):
        try:
            bf.remove_beer(bid)
        except KeyError:
            raise HTTPException(404, "No such beer")
        return {"ok": True}
