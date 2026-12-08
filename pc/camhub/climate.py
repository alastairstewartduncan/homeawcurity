"""Garden temperature and humidity, from Sonoff switches that have a sensor (such as the TH16).

Every 5 minutes each Sonoff in Settings > Smart home is read over the home network (sonoff.py).
Readings are kept in memory and written to stats/climate.db twice an hour, and kept for a year.

Frost alert ("climate" in config.json):
  {"frost_alert": true, "frost_below": 2.0,     alert when it drops below this (°C)
   "frost_switch": ""}                          a Sonoff to switch on while it's frosty (and off after)
It goes off once when the temperature drops below frost_below, as a health alert (so it reaches the
phones), and clears when it is back 1°C above. It also sends a "frost" event, so smart home rules
can use it too.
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
KEEP_DAYS = 400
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
            if health is not None:
                health._raise(key, "frost", None, title, msg)
            self.hub.events.publish({"type": "frost", "device": dev["id"], "camera_name": name,
                                     "temperature": temp})
        elif dev["id"] in self.frosty and (temp >= s["frost_below"] + WARM_AGAIN or not s["frost_alert"]):
            self.frosty.discard(dev["id"])
            if s["frost_switch"]:
                self._switch(s["frost_switch"], "off", temp)
            if health is not None:
                health._clear(key, title=f"{name} is above freezing again ({temp:.1f}°C)", message="",
                              quiet=not s["frost_alert"])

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

    def history(self, device, hours=24):
        """Readings for the graph. Over a day, averaged into half hours to keep it light."""
        hours = max(1, min(24 * 31, int(hours)))
        since = int(self.clock()) - hours * 3600
        step = 1 if hours <= 24 else 1800
        with self._lock:
            rows = self.db.execute(
                "SELECT (t / ?) * ? AS b, AVG(temperature), AVG(humidity), MIN(temperature), MAX(temperature) "
                "FROM climate WHERE device = ? AND t >= ? GROUP BY b ORDER BY b",
                (step, step, device, since)).fetchall()
            pend = [r for r in self._buffer if r[1] == device and r[0] >= since]
        pts = [{"t": r[0], "temperature": _r(r[1]), "humidity": _r(r[2], 0)} for r in rows]
        pts += [{"t": r[0], "temperature": _r(r[2]), "humidity": _r(r[3], 0)} for r in pend]
        temps = [p["temperature"] for p in pts if p["temperature"] is not None]
        return {"points": pts, "min": min(temps) if temps else None, "max": max(temps) if temps else None}

    def summary(self, hours=24):
        out = []
        for dev in self.sensors():
            latest = self.latest.get(dev["id"])
            hist = self.history(dev["id"], hours)
            if not latest and not hist["points"]:
                continue
            out.append({"id": dev["id"], "name": dev.get("name") or "Sonoff", "latest": latest,
                        "frosty": dev["id"] in self.frosty, **hist})
        switches = [{"id": d["id"], "name": d.get("name") or d["id"]}
                    for d in (self.hub.home_links.data["devices"] if getattr(self.hub, "home_links", None) else [])
                    if "off" in _actions(d)]
        return {"sensors": out, "settings": self.settings, "switches": switches, "hours": hours}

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


def _r(v, places=1):
    return None if v is None else round(float(v), places)


def _actions(d):
    from .homelinks import KINDS

    return KINDS.get(d.get("kind"), {}).get("actions", [])


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    cl = hub.climate

    @app.get("/api/climate")
    def get_climate(hours: int = 24):
        return cl.summary(hours)

    @app.put("/api/climate/settings")
    async def put_climate(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return cl.update_settings(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
