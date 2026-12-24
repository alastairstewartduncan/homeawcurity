"""Extra readings: numbers from other gadgets in the house (the beer fridge, a greenhouse, a pond),
read from a web address on the home network once a minute and logged, so the Weather tab and the
public weather website can show and graph them.

Each reading is {"id", "name", "url", "path", "unit", "public", "user", "password"}; the
username and password (basic or digest sign-in, for gadgets that ask for one) never leave this PC. The address can answer with a
plain number ("4.2") or JSON; "path" picks the number out of JSON, like "temperature" or
"StatusSNS.DS18B20.Temperature" (dots go down a level, a number picks from a list). Every reading
is kept for 400 days in stats/extras.db, and each finished day's low, high and average for good.
"""
import datetime
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request

log = logging.getLogger("camhub.extras")

EVERY = 60
KEEP_DAYS = 400
MAX_BYTES = 65536
MAX_READINGS = 8
GARAGE_RE = re.compile(r"garage|shed|workshop", re.I)


def pick_obj(data, path):
    """Whatever is at a dotted path in JSON (a whole object for a path like "current")."""
    cur = data
    for part in [p for p in str(path or "").split(".") if p]:
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            low = {str(k).lower(): v for k, v in cur.items()}
            if part in cur:
                cur = cur[part]
            elif part.lower() in low:
                cur = low[part.lower()]
            else:
                return None
        else:
            return None
    return cur


def pick(data, path):
    """The number at a dotted path in JSON (or the plain number the gadget sent)."""
    cur = data
    for part in [p for p in str(path or "").split(".") if p]:
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            if part in cur:
                cur = cur[part]
            else:   # be forgiving about capitals
                low = {str(k).lower(): v for k, v in cur.items()}
                if part.lower() not in low:
                    return None
                cur = low[part.lower()]
        else:
            return None
    if isinstance(cur, bool):
        return None
    if isinstance(cur, (int, float)):
        return float(cur)
    if isinstance(cur, str):
        m = re.search(r"-?\d+(?:\.\d+)?", cur)
        return float(m.group()) if m else None
    return None


def parse(raw, path):
    text = raw.decode("utf-8", "replace").strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = text
    if isinstance(data, dict) and (data.get("_dead") or data.get("_stale")):
        return None     # the gadget's own page says its sensor has stopped reporting
    return pick(data, path)


def clean_reading(body, current=None):
    cur = dict(current or {})
    out = {"id": cur.get("id") or secrets.token_hex(4)}
    name = " ".join(str(body.get("name", cur.get("name", "")) or "").split())[:40]
    if not name:
        raise ValueError("Give the reading a name, like Beer fridge.")
    url = str(body.get("url", cur.get("url", "")) or "").strip()
    if not re.match(r"^https?://[^\s/]+", url):
        raise ValueError("The address must start with http:// or https://")
    out.update({"name": name, "url": url[:300],
                "path": str(body.get("path", cur.get("path", "")) or "").strip()[:120],
                "unit": str(body.get("unit", cur.get("unit", "°C")) or "").strip()[:8],
                "public": bool(body.get("public", cur.get("public", True))),
                "user": str(body.get("user", cur.get("user", "")) or "")[:80]})
    # A blank password in a change keeps the saved one.
    pw = body.get("password")
    out["password"] = str(pw)[:120] if pw not in (None, "") else cur.get("password", "")
    return out


EARLIEST = datetime.date(1971, 1, 1)


def _r(v, places=1):
    return None if v is None else round(float(v), places)


class Extras:
    def __init__(self, hub, folder=None, clock=time.time, opener=None):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.opener = opener or self._open
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self.config.data.setdefault("extra_readings", [])
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "extras.db"), check_same_thread=False)
        self.db.executescript("CREATE TABLE IF NOT EXISTS readings (t INTEGER NOT NULL, id TEXT NOT NULL, v REAL);"
                              "CREATE INDEX IF NOT EXISTS readings_id_t ON readings (id, t);"
                              "CREATE TABLE IF NOT EXISTS days (id TEXT NOT NULL, day TEXT NOT NULL, low REAL, high REAL, "
                              "avg REAL, n INTEGER, PRIMARY KEY (id, day));")
        self.db.commit()
        self.latest = {}       # id -> {"t", "value"} or {"t", "error"}
        self._stop = threading.Event()
        self._pruned = 0

    @property
    def readings(self):
        return self.config.data["extra_readings"]

    @staticmethod
    def _open(url, user="", password=""):
        handlers = []
        if user or password:
            pm = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            pm.add_password(None, url, user, password)
            handlers = [urllib.request.HTTPBasicAuthHandler(pm), urllib.request.HTTPDigestAuthHandler(pm)]
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, headers={"User-Agent": "HomeCamera", "Accept": "application/json, text/plain"})
        try:
            with opener.open(req, timeout=5) as r:
                return r.read(MAX_BYTES)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise ValueError("It asks for a sign-in: fill in the username and password" if not (user or password)
                                 else "The username or password wasn't accepted")
            raise ValueError(f"It answered {e.code} {e.reason}")

    def _get(self, r):
        if r.get("user") or r.get("password"):
            return self.opener(r["url"], r.get("user", ""), r.get("password", ""))
        return self.opener(r["url"])

    # ---- settings --------------------------------------------------------------------------

    def add(self, body):
        if len(self.readings) >= MAX_READINGS:
            raise ValueError(f"Up to {MAX_READINGS} extra readings.")
        r = clean_reading(body)
        with self._lock:
            self.readings.append(r)
            self.config.save()
        self.read_one(r)
        return r

    def change(self, rid, body):
        with self._lock:
            for i, r in enumerate(self.readings):
                if r["id"] == rid:
                    self.readings[i] = clean_reading(body, r)
                    self.config.save()
                    self.latest.pop(rid, None)
                    self.read_one(self.readings[i])
                    return self.readings[i]
        raise KeyError(rid)

    def remove(self, rid):
        with self._lock:
            before = len(self.readings)
            self.config.data["extra_readings"] = [r for r in self.readings if r["id"] != rid]
            if len(self.readings) == before:
                raise KeyError(rid)
            self.config.save()
            self.db.execute("DELETE FROM readings WHERE id = ?", (rid,))
            self.db.execute("DELETE FROM days WHERE id = ?", (rid,))
            self.db.commit()
            self.latest.pop(rid, None)

    def test(self, body):
        """Reads an address once without saving, so Settings can show what it would get."""
        r = clean_reading({**body, "name": body.get("name") or "Test"})
        raw = self._get(r)
        v = parse(raw, r["path"])
        sample = raw[:300].decode("utf-8", "replace")
        if v is None:
            raise ValueError(f"Got an answer, but no number at '{r['path'] or '(whole answer)'}'. It said: {sample}")
        return {"value": _r(v, 2), "unit": r["unit"], "answer": sample}

    # ---- reading ---------------------------------------------------------------------------

    def read_one(self, r):
        now = int(self.clock())
        try:
            raw = self._get(r)
            v = parse(raw, r["path"])
            if v is None:
                raise ValueError("no number in the answer")
            self._spot_garage(r, raw)
        except Exception as e:
            self.latest[r["id"]] = {"t": now, "value": None, "error": str(e)[:160]}
            return None
        self.latest[r["id"]] = {"t": now, "value": _r(v, 2), "error": None}
        with self._lock:
            self.db.execute("INSERT INTO readings VALUES (?,?,?)", (now, r["id"], v))
            self.db.commit()
        return v

    def _spot_garage(self, r, raw):
        """The beer fridge gadget also sends the garage (like current.fridge and current.garage in
        one answer). If only the fridge was added, add the garage next to it, once: if it's then
        removed, it stays removed."""
        last = (r.get("path") or "").split(".")
        if not re.search(r"fridge|beer|keg", last[-1], re.I) or self.config.data.get("extra_garage_spotted"):
            return
        if any(GARAGE_RE.search(x.get("name") or "") or GARAGE_RE.search((x.get("path") or "").split(".")[-1])
               for x in self.readings):
            self.config.data["extra_garage_spotted"] = True
            self.config.save()
            return
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
            parent = pick_obj(data, ".".join(last[:-1]))
        except (ValueError, AttributeError):
            return
        if not isinstance(parent, dict):
            return
        key = next((k for k in parent if GARAGE_RE.search(str(k)) and pick(parent, str(k)) is not None), None)
        if key is None or len(self.readings) >= MAX_READINGS:
            return
        g = clean_reading({"name": "Garage", "url": r["url"], "path": ".".join(last[:-1] + [str(key)]),
                           "unit": r.get("unit") or "°C", "public": r.get("public", True),
                           "user": r.get("user", ""), "password": r.get("password", "")})
        with self._lock:
            self.readings.append(g)
            self.config.data["extra_garage_spotted"] = True
            self.config.save()
        log.info("Added the garage reading found next to %s (%s)", r.get("name"), g["path"])
        try:
            self.read_one(g)
        except Exception:
            pass

    def read_all(self):
        for r in list(self.readings):
            self.read_one(r)
        now = self.clock()
        if now - self._pruned > 3600:
            self._pruned = now
            self.finish_days()
            with self._lock:
                self.db.execute("DELETE FROM readings WHERE t < ?", (int(now) - KEEP_DAYS * 86400,))
                self.db.commit()

    def finish_days(self):
        """Keeps each finished day's low, high and average for good (the readings go after 400 days)."""
        today = datetime.date.fromtimestamp(self.clock()).isoformat()
        with self._lock:
            rows = self.db.execute("SELECT id, t, v FROM readings ORDER BY id, t").fetchall()
            done = {(r[0], r[1]) for r in self.db.execute("SELECT id, day FROM days")}
            by = {}
            for rid, t, v in rows:
                d = datetime.date.fromtimestamp(t).isoformat()
                if d < today and (rid, d) not in done:
                    by.setdefault((rid, d), []).append(v)
            self.db.executemany("INSERT OR REPLACE INTO days VALUES (?,?,?,?,?,?)",
                                [(rid, d, min(vs), max(vs), sum(vs) / len(vs), len(vs)) for (rid, d), vs in by.items()])
            self.db.commit()

    def start(self):
        threading.Thread(target=self._loop, name="extras", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(5 if not self.latest else EVERY):
            if self.readings:
                try:
                    self.read_all()
                except Exception:
                    log.exception("Extra readings")

    # ---- what the pages show --------------------------------------------------------------------

    def history(self, rid, hours=48):
        since = int(self.clock()) - hours * 3600
        step = 600 if hours <= 48 else 3600
        with self._lock:
            rows = self.db.execute("SELECT (t / ?) * ?, AVG(v) FROM readings WHERE id = ? AND t >= ? GROUP BY 1 ORDER BY 1",
                                   (step, step, rid, since)).fetchall()
        return [[t, _r(v)] for t, v in rows]

    def days(self, rid, days=400):
        """Each day's low, high and average: the kept days, plus any not summed up yet (today)."""
        today = datetime.date.fromtimestamp(self.clock())
        # "All of them" asks for a huge number of days. Never reach back before 1971: Windows can't
        # turn a date before 1970 into a time (OSError), which broke the beer fridge card and the CSV.
        since = max(today - datetime.timedelta(days=max(1, min(days, 100000)) - 1), EARLIEST)
        a = int(datetime.datetime.combine(since, datetime.time()).timestamp())
        with self._lock:
            kept = {r[0]: {"day": r[0], "low": _r(r[1]), "high": _r(r[2]), "avg": _r(r[3])} for r in self.db.execute(
                "SELECT day, low, high, avg FROM days WHERE id = ? AND day >= ?", (rid, since.isoformat()))}
            last = max(kept) if kept else ""
            start = max(a, int(datetime.datetime.combine(datetime.date.fromisoformat(last), datetime.time()).timestamp()) + 86400) if last else a
            rows = self.db.execute("SELECT t, v FROM readings WHERE id = ? AND t >= ? ORDER BY t", (rid, start)).fetchall()
        by = {}
        for t, v in rows:
            by.setdefault(datetime.date.fromtimestamp(t).isoformat(), []).append(v)
        for d, vs in by.items():
            kept.setdefault(d, {"day": d, "low": _r(min(vs)), "high": _r(max(vs)), "avg": _r(sum(vs) / len(vs))})
        return [kept[d] for d in sorted(kept)]

    def summary(self, public_only=False, hours=48):
        out = []
        for r in self.readings:
            if public_only and not r.get("public", True):
                continue
            lt = self.latest.get(r["id"]) or {}
            days = self.days(r["id"])
            today = days[-1] if days and days[-1]["day"] == datetime.date.fromtimestamp(self.clock()).isoformat() else None
            item = {"name": r["name"], "unit": r["unit"], "now": lt.get("value"), "t": lt.get("t"),
                    "today": today, "h48": self.history(r["id"], hours), "days": days,
                    "lowest": min(days, key=lambda d: d["low"]) if days else None,
                    "highest": max(days, key=lambda d: d["high"]) if days else None}
            if not public_only:
                item.update({"id": r["id"], "url": r["url"], "path": r["path"], "public": r.get("public", True),
                             "user": r.get("user", ""), "has_password": bool(r.get("password")), "error": lt.get("error")})
            out.append(item)
        return out


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    ex = hub.extras

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    @app.get("/api/extras")
    def list_extras():
        return {"readings": ex.summary()}

    @app.post("/api/extras")
    async def add_extra(request: Request):
        import asyncio
        body = await body_of(request)
        try:
            return await asyncio.to_thread(ex.add, body)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/extras/test")
    async def test_extra(request: Request):
        import asyncio
        body = await body_of(request)
        try:
            return await asyncio.to_thread(ex.test, body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            raise HTTPException(400, f"Couldn't read it: {e}")

    @app.put("/api/extras/{rid}")
    async def change_extra(rid: str, request: Request):
        import asyncio
        body = await body_of(request)
        try:
            return await asyncio.to_thread(ex.change, rid, body)
        except KeyError:
            raise HTTPException(404, "No such reading")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/extras/{rid}")
    def remove_extra(rid: str):
        try:
            ex.remove(rid)
        except KeyError:
            raise HTTPException(404, "No such reading")
        return {"ok": True}
