"""Room temperatures: a small Zigbee temperature and humidity sensor in each room.

The sensors join through the USB stick (doors.py, zigbee.py); any that measure temperature become a
room. They send a reading when it changes and at least every hour. Each room's latest reading goes
to stats/rooms.db every 5 minutes (written out every 2 minutes or so) and is kept for ten years, for
the same day, week, month and year graphs as the garden (climate.graph).

Alerts ("rooms" in config.json), as health alerts, so they reach the phones once and clear by themselves:
  {"cold_alert": true, "cold_below": 10,       a room colder than this (°C)
   "damp_alert": true, "damp_above": 70,       a room more humid than this (%) ...
   "damp_hours": 3}                            ... for this long, so a shower or cooking doesn't count
A room set to "Never" alert (a garage, say) is left out of both.
"""
import datetime
import logging
import os
import sqlite3
import threading
import time

from .climate import KEEP_DAYS, SCHEMA, graph

log = logging.getLogger("camhub.rooms")

SAMPLE_SECONDS = 300
FLUSH_SECONDS = 120
STALE_SECONDS = 2 * 3600 + 600      # they speak at least hourly: after two misses it's an old reading
WARMER = 1.0                        # degrees above "cold" before that alert clears
DRIER = 5                           # and % below "damp"

DEFAULTS = {"cold_alert": True, "cold_below": 10.0, "damp_alert": True, "damp_above": 70, "damp_hours": 3}


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    for k in ("cold_alert", "damp_alert"):
        if k in body:
            out[k] = bool(body[k])
    for k, lo, hi, to, what in (("cold_below", -10, 25, float, "The cold temperature"),
                                ("damp_above", 40, 95, int, "The damp level"),
                                ("damp_hours", 1, 48, int, "The hours")):
        if k in body:
            try:
                out[k] = to(max(lo, min(hi, float(body[k]))))
            except (TypeError, ValueError, OverflowError):
                raise ValueError(f"{what} must be a number")
    return out


def feel(temp, hum):
    """A word for how the room is: "cold", "cool", "comfortable", "warm", "hot", or "damp"."""
    if temp is None:
        return ""
    if temp < 14:
        return "cold"
    if hum is not None and hum > 70:
        return "damp"
    return "cool" if temp < 18 else "comfortable" if temp < 23.5 else "warm" if temp < 27 else "hot"


class Rooms:
    def __init__(self, doors, folder, clock=time.time):
        self.doors = doors
        self.config = doors.config
        self.clock = clock
        self.config.data["rooms"] = clean_settings({}, self.config.data.get("rooms"))
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(folder, "rooms.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._buffer = []           # rows not written yet
        self.latest = {}            # ieee -> {"t", "temperature", "humidity"}
        self._damp_since = {}
        self._sampled = self._flushed = clock()
        self._restore()

    @property
    def settings(self):
        return self.config.data["rooms"]

    def update_settings(self, body):
        with self._lock:
            self.config.data["rooms"] = clean_settings(body, self.settings)
            self.config.save()
        for ieee in list(self.latest):
            self.check(ieee)
        return self.settings

    def ids(self):
        return [i for i, c in self.doors.settings["sensors"].items() if c.get("role") == "room"]

    def _restore(self):
        """After a restart: the last saved reading, until the sensor next speaks (within the hour)."""
        for ieee in self.ids():
            r = self.db.execute("SELECT t, temperature, humidity FROM climate WHERE device = ? ORDER BY t DESC LIMIT 1",
                                (ieee,)).fetchone()
            if r:
                self.latest[ieee] = {"t": r[0], "temperature": r[1], "humidity": r[2]}
                # So a sensor that died while the PC was off is still noticed.
                self.doors.state.setdefault(ieee, {"ieee": ieee, "open": None, "battery": None, "heard": r[0]})

    # ---- readings ----------------------------------------------------------------------------

    def reading(self, ieee, what, value, now):
        """From the stick, as it comes in: temperature and humidity arrive separately."""
        with self._lock:
            first = ieee not in self.latest
            cur = self.latest.setdefault(ieee, {"t": now, "temperature": None, "humidity": None})
            cur[what], cur["t"] = value, now
        if first:
            self._sampled = min(self._sampled, now - SAMPLE_SECONDS + 10)   # start its graph soon
        self.doors._jobs.put(lambda: self.check(ieee))

    def tick(self):
        """Every second or so, from the doors thread."""
        now = self.clock()
        if now - self._sampled >= SAMPLE_SECONDS or now < self._sampled:
            self._sampled = now
            self.sample()
        if now - self._flushed >= FLUSH_SECONDS or now < self._flushed:
            self._flushed = now
            self.flush()

    def sample(self):
        now = int(self.clock())
        rooms = set(self.ids())
        with self._lock:
            for ieee, r in self.latest.items():
                if ieee in rooms and now - r["t"] <= STALE_SECONDS:
                    self._buffer.append((now, ieee, r["temperature"], r["humidity"], None))
        for ieee in rooms:
            self.check(ieee)

    def flush(self):
        with self._lock:
            if not self._buffer:
                return
            rows, self._buffer[:] = list(self._buffer), []
            self.db.executemany("INSERT INTO climate VALUES (?,?,?,?,?)", rows)
            self.db.execute("DELETE FROM climate WHERE t < ?", (int(self.clock()) - KEEP_DAYS * 86400,))
            self.db.commit()

    def forget(self, ieee, history=False):
        """A sensor was removed. Its past readings stay (it may come back) unless history is True."""
        with self._lock:
            self.latest.pop(ieee, None)
            self._damp_since.pop(ieee, None)
            if history:
                self._buffer[:] = [r for r in self._buffer if r[1] != ieee]
                self.db.execute("DELETE FROM climate WHERE device = ?", (ieee,))
                self.db.commit()
        self._clear("cold", ieee, quiet=True)
        self._clear("damp", ieee, quiet=True)

    def stop(self):
        try:
            self.flush()
        except sqlite3.Error:
            log.exception("Couldn't save the room temperatures")

    # ---- alerts ------------------------------------------------------------------------------

    def _health(self):
        return getattr(self.doors.hub, "health", None)

    def _clear(self, what, ieee, title=None, quiet=False):
        h = self._health()
        if h is not None:
            h._clear(f"room_{what}:{ieee}", title=title, quiet=quiet)

    def check(self, ieee):
        h, r, s = self._health(), self.latest.get(ieee), self.settings
        cfg = self.doors.sensor_cfg(ieee)
        if h is None or r is None or cfg is None:
            return
        now, name = self.clock(), self.doors.name_of(ieee)
        if now - r["t"] > STALE_SECONDS:
            return
        wanted = cfg.get("alert") != "never"
        temp, hum = r["temperature"], r["humidity"]
        if not (wanted and s["cold_alert"]):
            self._clear("cold", ieee, quiet=True)
        elif temp is not None and temp < s["cold_below"]:
            h._raise(f"room_cold:{ieee}", "room_cold", None, f"{name} is cold: {temp:.1f}°C",
                     f"It has dropped below {s['cold_below']:g}°C. Is the heating on, or a window open?")
        elif temp is not None and temp >= s["cold_below"] + WARMER:
            self._clear("cold", ieee, title=f"{name} has warmed up ({temp:.1f}°C)")
        if not (wanted and s["damp_alert"]):
            self._damp_since.pop(ieee, None)
            self._clear("damp", ieee, quiet=True)
        elif hum is not None and hum > s["damp_above"]:
            since = self._damp_since.setdefault(ieee, now)
            if now - since >= s["damp_hours"] * 3600:
                h._raise(f"room_damp:{ieee}", "room_damp", None, f"{name} is damp: {hum:.0f}% humidity",
                         f"It has been above {s['damp_above']}% for {s['damp_hours']} hours, which can lead to "
                         "mould. Open a window for a while, or run a dehumidifier.")
        elif hum is not None:
            self._damp_since.pop(ieee, None)
            if hum <= s["damp_above"] - DRIER:
                self._clear("damp", ieee, title=f"{name} has dried out ({hum:.0f}% humidity)")

    # ---- views -------------------------------------------------------------------------------

    def view(self, ieee):
        now = self.clock()
        midnight = datetime.datetime.combine(datetime.date.fromtimestamp(now), datetime.time()).timestamp()
        with self._lock:
            r = dict(self.latest.get(ieee) or {"t": None, "temperature": None, "humidity": None})
            lo, hi = self.db.execute("SELECT MIN(temperature), MAX(temperature) FROM climate WHERE device = ? "
                                     "AND t >= ?", (ieee, int(midnight))).fetchone()
            temps = [b[2] for b in self._buffer if b[1] == ieee and b[0] >= midnight and b[2] is not None]
        if r["temperature"] is not None and r["t"] >= midnight:
            temps.append(r["temperature"])
        temps += [v for v in (lo, hi) if v is not None]
        r.update(low=min(temps) if temps else None, high=max(temps) if temps else None,
                 stale=r["t"] is not None and now - r["t"] > STALE_SECONDS,
                 feel=feel(r["temperature"], r["humidity"]))
        return r

    def summary(self):
        rooms = [{"id": i, "name": self.doors.name_of(i), **self.view(i)} for i in self.ids()]
        rooms.sort(key=lambda x: x["name"].lower())
        return {"rooms": rooms, "settings": self.settings}

    def history(self, ieee, hours=24, end=None):
        if ieee not in self.ids():
            raise KeyError(ieee)
        hours, now = max(1, min(24 * 366, int(hours))), int(self.clock())
        end = None if not end or int(end) >= now - 60 else int(end)
        with self._lock:
            pend = list(self._buffer)
        return {"id": ieee, "name": self.doors.name_of(ieee), "hours": hours, "end": end or now,
                "now": now, "live": end is None, **graph(self.db, self._lock, pend, now, ieee, hours, end)}
