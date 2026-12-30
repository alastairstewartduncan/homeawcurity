"""Garden temperature and humidity, from Sonoff switches that have a sensor (such as the TH16).

Every 5 minutes each Sonoff in Settings > Smart home is read over the home network (sonoff.py).
Readings are kept in memory and written to stats/climate.db every 2 minutes, and kept for ten years
(about 100,000 small rows a year per sensor), so the graphs can show whole years and compare them.

Frost alert ("climate" in config.json):
  {"frost_alert": true, "frost_below": 2.0,     alert when it drops below this (°C)
   "frost_switch": ""}                          a Sonoff to switch on while it's frosty (and off after)
It goes off once when the temperature drops below frost_below, as a health alert (so it reaches the
phones), and clears when it is back 1°C above. It also sends a "frost" event, so smart home rules
can use it too. The phones aren't told again about a frost windscreen.py warns about that evening.
"""
import datetime
import logging
import os
import sqlite3
import threading
import time

log = logging.getLogger("camhub.climate")

SAMPLE_SECONDS = 300
FLUSH_SECONDS = 120     # saved to disk every 2 minutes, so a power cut or update loses little
KEEP_DAYS = 3650        # ten years: the graphs go back a day, week, month or year at a time
WARM_AGAIN = 1.0          # degrees above the frost temperature before the alert clears

SCHEMA = """
CREATE TABLE IF NOT EXISTS climate (
  t INTEGER NOT NULL, device TEXT NOT NULL, temperature REAL, humidity REAL, switch INTEGER);
CREATE INDEX IF NOT EXISTS climate_dt ON climate(device, t);
"""

DEFAULTS = {"frost_alert": True, "frost_below": 2.0, "frost_switch": ""}


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    if "frost_alert" in body:
        out["frost_alert"] = bool(body["frost_alert"])
    if "frost_below" in body:
        try:
            out["frost_below"] = round(max(-30.0, min(20.0, float(body["frost_below"]))), 1)
        except (TypeError, ValueError):
            raise ValueError("The frost temperature must be a number")
    if "frost_switch" in body:
        out["frost_switch"] = str(body.get("frost_switch") or "")[:40]
    return out


class Climate:
    def __init__(self, hub, folder=None, clock=time.time, reader=None):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.reader = reader
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self.config.data["climate"] = clean_settings({}, self.config.data.get("climate"))
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "climate.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._buffer = []          # rows not written yet
        self.latest = {}           # device id -> {"t", "temperature", "humidity", "on", "name"}
        self.frosty = set()        # device ids with a frost alert going
        self._held = {}            # device id -> (when, °C) for a frost windscreen.py is warning about
        self._noted = set()        # device ids whose missing reading has been logged
        self._stop = threading.Event()

    @property
    def settings(self):
        return self.config.data["climate"]

    def update_settings(self, body):
        with self._lock:
            self.config.data["climate"] = clean_settings(body, self.settings)
            self.config.save()
        return self.settings

    # ---- reading the sensors -----------------------------------------------------------

    def sensors(self):
        links = getattr(self.hub, "home_links", None)
        if links is None:
            return []
        return [d for d in links.data["devices"] if d.get("kind") == "sonoff" and d.get("host")]

    def _read(self, dev):
        if self.reader:
            return self.reader(dev)
        from . import sonoff

        return sonoff.state(dev)

    def sample(self):
        now = int(self.clock())
        for dev in self.sensors():
            try:
                st = self._read(dev)
            except Exception as err:
                self._note(dev, f"couldn't read it: {err}")
                continue
            temp, hum = st.get("temperature"), st.get("humidity")
            if temp is None and hum is None:
                self._note(dev, "no temperature in its answer" if st.get("on") is not None
                           else "it hasn't answered yet")
                continue
            self._noted.discard(dev["id"])
            on = st.get("on")
            row = (now, dev["id"], temp, hum, None if on is None or st.get("guessed") else int(bool(on)))
            with self._lock:
                self._buffer.append(row)
                self.latest[dev["id"]] = {"t": now, "temperature": temp, "humidity": hum, "on": on,
                                          "name": dev.get("name") or "Sonoff"}
            if temp is not None:
                self.check_frost(dev, float(temp))

    def _note(self, dev, why):
        """Says once in the log (not every 5 minutes) why a sensor gave no reading."""
        if dev["id"] not in self._noted:
            self._noted.add(dev["id"])
            log.info("No temperature from %s yet: %s", dev.get("name") or "the Sonoff", why)

    def flush(self):
        with self._lock:
            rows, self._buffer = self._buffer, []
            if rows:
                self.db.executemany("INSERT INTO climate VALUES (?,?,?,?,?)", rows)
            self.db.execute("DELETE FROM climate WHERE t < ?", (int(self.clock()) - KEEP_DAYS * 86400,))
            self.db.commit()

    # ---- frost ---------------------------------------------------------------------------

    def check_frost(self, dev, temp):
        s = self.settings
        name = dev.get("name") or "The garden"
        key = "frost:" + dev["id"]
        health = getattr(self.hub, "health", None)
        if s["frost_alert"] and temp < s["frost_below"] and dev["id"] not in self.frosty:
            self.frosty.add(dev["id"])
            title = f"Frost warning: {name} is {temp:.1f}°C"
            msg = f"It has dropped below {s['frost_below']:g}°C."
            if s["frost_switch"]:
                self._switch(s["frost_switch"], "on", temp)
                sw = self._device_name(s["frost_switch"])
                msg += f" {sw} has been switched on." if sw else ""
            since = datetime.datetime.fromtimestamp(self.clock())
            if self._warned(since, temp):
                self._held[dev["id"]] = (since, temp)
                log.info("%s. %s Not sent to the phones: the windscreen warning covers it", title, msg)
            elif health is not None:
                health._raise(key, "frost", None, title, msg)
            self.hub.events.publish({"type": "frost", "device": dev["id"], "camera_name": name,
                                     "temperature": temp})
        elif dev["id"] in self.frosty and (temp >= s["frost_below"] + WARM_AGAIN or not s["frost_alert"]):
            self.frosty.discard(dev["id"])
            self._held.pop(dev["id"], None)
            if s["frost_switch"]:
                self._switch(s["frost_switch"], "off", temp)
            if health is not None:
                health._clear(key, title=f"{name} is above freezing again ({temp:.1f}°C)", message="",
                              quiet=not s["frost_alert"])
        elif dev["id"] in self._held and not self._warned(*self._held[dev["id"]]):
            # The evening came and there was nothing to warn about after all: say it's cold now.
            del self._held[dev["id"]]
            if health is not None and temp < s["frost_below"]:
                health._raise(key, "frost", None, f"Frost warning: {name} is {temp:.1f}°C",
                              f"It has dropped below {s['frost_below']:g}°C.")

    def _warned(self, since, temp):
        ws = getattr(self.hub, "windscreen", None)
        try:
            return ws is not None and ws.covers(since, temp)
        except Exception:
            log.exception("Couldn't check the windscreen warning")
            return False

    def _device_name(self, dev_id):
        links = getattr(self.hub, "home_links", None)
        d = links.device(dev_id) if links else None
        return d.get("name") if d else ""

    def _switch(self, dev_id, do, temp):
        links = getattr(self.hub, "home_links", None)
        if links is None or links.device(dev_id) is None:
            return
        e = {"type": "frost", "camera_name": "Frost", "temperature": temp}
        links._jobs.put(lambda: links._do({"device": dev_id, "do": do, "target": ""}, e, "Frost"))

    # ---- graphs ----------------------------------------------------------------------------

    def history(self, device, hours=24, end=None):
        """Readings for the graph over `hours` up to `end` (a time; now when left out).
        A day shows every reading, a week or month half-hour averages, and anything longer one point
        a day with that day's low and high ("lo", "hi"), so a whole year stays light."""
        hours = max(1, min(24 * 366, int(hours)))
        now = int(self.clock())
        end = now if not end else min(now, int(end))
        since = end - hours * 3600
        daily = hours > 24 * 32
        with self._lock:
            if daily:
                rows = self.db.execute(
                    "SELECT date(t, 'unixepoch', 'localtime') AS d, AVG(temperature), AVG(humidity), MIN(temperature), "
                    "MAX(temperature) FROM climate WHERE device = ? AND t >= ? AND t <= ? GROUP BY d ORDER BY d",
                    (device, since, end)).fetchall()
            else:
                step = 1 if hours <= 24 else 1800
                rows = self.db.execute(
                    "SELECT (t / ?) * ? AS b, AVG(temperature), AVG(humidity), MIN(temperature), MAX(temperature) "
                    "FROM climate WHERE device = ? AND t >= ? AND t <= ? GROUP BY b ORDER BY b",
                    (step, step, device, since, end)).fetchall()
            pend = [r for r in self._buffer if r[1] == device and since <= r[0] <= end]
            first = self.db.execute("SELECT MIN(t) FROM climate WHERE device = ?", (device,)).fetchone()[0]
        if daily:
            by = {r[0]: {"t": _midday(r[0]), "day": r[0], "temperature": _r(r[1]), "humidity": _r(r[2], 0),
                         "lo": _r(r[3]), "hi": _r(r[4])} for r in rows}
            extra = {}
            for r in pend:
                extra.setdefault(datetime.date.fromtimestamp(r[0]).isoformat(), []).append(r)
            for d, rs in extra.items():
                ts = [r[2] for r in rs if r[2] is not None]
                hs = [r[3] for r in rs if r[3] is not None]
                p = by.get(d)
                if p is None and ts:
                    by[d] = {"t": _midday(d), "day": d, "temperature": _r(sum(ts) / len(ts)),
                             "humidity": _r(sum(hs) / len(hs), 0) if hs else None, "lo": _r(min(ts)), "hi": _r(max(ts))}
                elif p is not None and ts:
                    p["lo"] = _r(min([p["lo"]] + ts) if p["lo"] is not None else min(ts))
                    p["hi"] = _r(max([p["hi"]] + ts) if p["hi"] is not None else max(ts))
            pts = [by[d] for d in sorted(by)]
            lows = [p["lo"] for p in pts if p.get("lo") is not None]
            highs = [p["hi"] for p in pts if p.get("hi") is not None]
            lo, hi = (min(lows) if lows else None), (max(highs) if highs else None)
        else:
            pts = [{"t": r[0], "temperature": _r(r[1]), "humidity": _r(r[2], 0)} for r in rows]
            pts += [{"t": r[0], "temperature": _r(r[2]), "humidity": _r(r[3], 0)} for r in pend]
            temps = [p["temperature"] for p in pts if p["temperature"] is not None]
            lo, hi = (min(temps) if temps else None), (max(temps) if temps else None)
        if first is None and pend:
            first = min(r[0] for r in pend)
        return {"points": pts, "min": lo, "max": hi, "daily": daily, "first": first}

    def summary(self, hours=24, end=None):
        hours = max(1, min(24 * 366, int(hours)))
        now = int(self.clock())
        end = None if not end or int(end) >= now - 60 else int(end)
        out = []
        for dev in self.sensors():
            latest = self.latest.get(dev["id"])
            hist = self.history(dev["id"], hours, end)
            if not latest and not hist["points"] and hist["first"] is None:
                continue
            out.append({"id": dev["id"], "name": dev.get("name") or "Sonoff", "latest": latest,
                        "frosty": dev["id"] in self.frosty, **hist})
        switches = [{"id": d["id"], "name": d.get("name") or d["id"]}
                    for d in (self.hub.home_links.data["devices"] if getattr(self.hub, "home_links", None) else [])
                    if "off" in _actions(d)]
        return {"sensors": out, "settings": self.settings, "switches": switches, "hours": hours,
                "end": end or now, "now": now, "live": end is None}

    def current(self):
        """The reading now for each sensor, with today's low and high, for the home screen."""
        now = int(self.clock())
        day = datetime.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        since = int(day.timestamp())
        out = []
        for dev in self.sensors():
            latest = self.latest.get(dev["id"])
            with self._lock:
                rows = [r for r in self._buffer if r[1] == dev["id"]]
                if not latest:
                    # Just restarted: use the last saved reading if it's recent.
                    r = self.db.execute("SELECT t, temperature, humidity FROM climate WHERE device = ? "
                                        "AND t >= ? ORDER BY t DESC LIMIT 1",
                                        (dev["id"], now - 6 * 3600)).fetchone()
                    if rows and (not r or rows[-1][0] >= r[0]):
                        r = (rows[-1][0], rows[-1][2], rows[-1][3])
                    if r:
                        latest = {"t": r[0], "temperature": r[1], "humidity": r[2]}
                lo, hi = self.db.execute("SELECT MIN(temperature), MAX(temperature) FROM climate "
                                         "WHERE device = ? AND t >= ?", (dev["id"], since)).fetchone()
            temps = [r[2] for r in rows if r[0] >= since and r[2] is not None]
            temps += [v for v in (lo, hi) if v is not None]
            if not latest or latest.get("temperature") is None and latest.get("humidity") is None:
                continue
            out.append({"id": dev["id"], "name": dev.get("name") or "Sonoff", "t": latest["t"],
                        "age": max(0, now - int(latest["t"])),
                        "temperature": _r(latest.get("temperature")), "humidity": _r(latest.get("humidity"), 0),
                        "low": _r(min(temps)) if temps else None, "high": _r(max(temps)) if temps else None,
                        "frosty": dev["id"] in self.frosty})
        return out

    # ---- running -------------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._loop, name="climate", daemon=True).start()

    def stop(self):
        self._stop.set()
        try:
            self.flush()
        except sqlite3.Error:
            pass

    def _loop(self):
        last_flush = time.monotonic()
        if self._stop.wait(30):
            return
        while True:
            try:
                if self.sensors():
                    self.sample()
                if time.monotonic() - last_flush >= FLUSH_SECONDS:
                    last_flush = time.monotonic()
                    self.flush()
            except Exception:
                log.exception("Climate reading failed")
            if self._stop.wait(SAMPLE_SECONDS):
                return


def _midday(day):
    """Noon on a day ("2026-12-12"), local time, as a timestamp: where a day's point sits on the graph."""
    return int(datetime.datetime.combine(datetime.date.fromisoformat(day), datetime.time(12)).timestamp())


def _r(v, places=1):
    return None if v is None else round(float(v), places)


def _actions(d):
    from .homelinks import KINDS

    return KINDS.get(d.get("kind"), {}).get("actions", [])


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    cl = hub.climate

    @app.get("/api/climate")
    def get_climate(hours: int = 24, end: int = 0):
        return cl.summary(hours, end or None)

    @app.put("/api/climate/settings")
    async def put_climate(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return cl.update_settings(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
