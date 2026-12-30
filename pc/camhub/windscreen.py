"""Scrape the windscreen: a warning the evening before an icy morning, with how early to go out.

You say when you leave and on which days. At the time you pick the evening before, the night ahead
is looked at, and if the windscreen is likely to be iced over when you leave, one heads-up goes to
the phones: "Scrape the windscreen tomorrow: go out by 07:50".

- With a Met Office forecast (Settings > Your area, with a DataHub key) it goes hour by hour. Glass
  under a clear, still sky gets a few degrees colder than the air, so a windscreen can freeze when
  the air is still above zero. Ice needs damp air too, rain before a freeze makes it thicker, and a
  milder end to the night can melt it before you go.
- Without a key it uses the hourly Open-Meteo forecast the barbecue outlook (bbq.py) already keeps,
  when that's on. Nothing more is asked for here.
- With neither it goes by the garden sensor (climate.py): this evening's temperature, less what the
  garden usually loses between this time and the morning.
How long to allow (5 to 20 minutes) is a rule of thumb, not a measurement.

One frost, one alert. While this is on:
- it takes over from area.py's "Frost likely tonight" note. On an evening with a frost but nothing
  to scrape (or not a day you drive), that note goes at this time instead;
- wxinsights.py says these words on the Echo, rather than its own;
- climate.py's frost alert (the garden really is below 2°C) isn't sent to the phones for a frost
  that's been warned about here. Its Sonoff switch and smart home rules still run. If the evening
  comes and there's nothing to warn about, or it's much colder than was forecast, it goes as usual.

Settings (config.json "windscreen"): see DEFAULTS. The last warning is in area/windscreen.json.
"""
import datetime
import json
import logging
import os
import re
import statistics
import threading

log = logging.getLogger("camhub.windscreen")

DEFAULTS = {"enabled": True, "leave_at": "08:00", "days": [0, 1, 2, 3, 4, 5, 6], "warn_at": "18:00"}
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
LATEST = 23             # the evening's warning isn't sent after this hour
TICK = 60
RAIN = range(9, 16)     # Met Office weather codes
SNOW = range(16, 28)    # sleet, hail and snow
MUCH_COLDER = 2.0       # a garden this far below the forecast low is news again
NIGHTS = 14             # nights of garden readings used without a forecast
MIN_NIGHTS = 4


def _time(v, lo, hi, what):
    m = TIME_RE.match(str(v or "").strip())
    if not m:
        raise ValueError(f"{what} must be a time like 08:00")
    t = f"{int(m[1]):02d}:{m[2]}"
    if not lo <= t <= hi:
        raise ValueError(f"{what} must be between {lo} and {hi}")
    return t


def clean_settings(body, current=None):
    out = {**DEFAULTS, "days": list(DEFAULTS["days"])}
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "leave_at" in body:
        out["leave_at"] = _time(body["leave_at"], "04:00", "12:00", "When you leave")
    if "warn_at" in body:
        out["warn_at"] = _time(body["warn_at"], "15:00", "22:00", "The warning")
    if "days" in body:
        try:
            out["days"] = sorted({int(d) for d in body["days"] if 0 <= int(d) <= 6})
        except (TypeError, ValueError):
            raise ValueError("The days must be numbers from 0 (Monday) to 6 (Sunday)")
    return out


def _at(day, hhmm):
    h, m = hhmm.split(":")
    return datetime.datetime.combine(day, datetime.time(int(h), int(m)))


def deg(v):
    """-0.4 -> "0°C", not "-0°C"."""
    return f"{round(v) + 0:d}°C"


# ---- will it be icy? -------------------------------------------------------------------------

def glass_drop(code, wind):
    """How much colder than the air a windscreen gets, in °C: most under a clear, still sky."""
    if code is None:
        d = 1.5
    elif code <= 1:
        d = 3.0
    elif code <= 3:
        d = 2.0
    elif code <= 8:
        d = 0.5
    else:
        d = 0.0
    return d / 2 if (wind or 0) > 12 else d


def minutes_for(glass, wet=False):
    return (5 if glass > -3 else 10 if glass > -6 else 15) + (5 if wet else 0)


def from_forecast(hours, start, leave):
    """hours: area.py's forecast; start, leave: local datetimes. -> {"icy", "low", "at_leave",
    "minutes", "why"}, or None if the forecast doesn't reach from start to leave."""
    rows = []
    for h in hours or []:
        try:
            t = datetime.datetime.fromisoformat(h["time"]).astimezone().replace(tzinfo=None)
        except (KeyError, TypeError, ValueError):
            continue
        if h.get("temp") is None or not start - datetime.timedelta(hours=1) < t <= leave + datetime.timedelta(minutes=30):
            continue
        glass = h["temp"] - glass_drop(h.get("code"), h.get("wind"))
        hum = h.get("hum")
        damp = hum is None or glass <= h["temp"] - (100 - hum) / 5     # at or below the dew point
        rows.append({"t": t, "air": h["temp"], "low": h["low"] if h.get("low") is not None else h["temp"],
                     "glass": glass, "damp": damp, "code": h.get("code")})
    rows.sort(key=lambda r: r["t"])
    if not rows or rows[-1]["t"] < leave - datetime.timedelta(hours=1) or \
            rows[0]["t"] > start + datetime.timedelta(hours=2):
        return None
    end = rows[-1]
    late = [r for r in rows if r["t"] >= leave - datetime.timedelta(hours=4)]
    coldest = min(r["glass"] for r in late)
    frozen = min(r["glass"] for r in late[-2:]) <= 0.5      # still frozen when you go
    rain = snow = frost = False
    for r in rows:
        if r["code"] in SNOW:
            snow = True
        elif r["code"] in RAIN:
            rain, frost = True, False       # rain washes earlier frost off
        if r["glass"] <= 0 and r["damp"]:
            frost = True
    snow = snow and end["air"] <= 2
    wet = rain and coldest <= 0
    icy = snow or (frozen and (frost or wet))
    why = ("snow or sleet overnight" if snow else "rain first, then a freeze" if wet else
           "clear skies" if any((r["code"] if r["code"] is not None else 9) <= 3 for r in late) else "a cold night")
    return {"icy": icy, "low": min(r["low"] for r in rows), "at_leave": end["air"],
            "minutes": minutes_for(coldest, snow or wet) if icy else 0, "why": why if icy else ""}


def from_open_meteo(rows):
    """bbq.py's Open-Meteo hours in the shape from_forecast reads: cloud, rain and snow as the
    nearest Met Office weather code."""
    out = []
    for h in rows or []:
        cloud = h.get("cloud")
        if (h.get("rain_mm") or 0) >= 0.1:
            code = 24 if "snow" in (h.get("words") or "").lower() else 12
        else:
            code = None if cloud is None else 0 if cloud < 25 else 2 if cloud < 60 else 7
        out.append({"time": h.get("time"), "temp": h.get("temp"), "wind": h.get("wind"), "code": code})
    return out


def from_garden(points, now, leave):
    """points: [(local datetime, °C)] from the garden sensor over the last couple of weeks.
    Takes what the garden usually loses between this time of day and the morning off its
    temperature now. None without a reading just now or enough nights to go by."""
    def near(t):
        got = [(abs((p - t).total_seconds()), v) for p, v in points if abs((p - t).total_seconds()) <= 2700]
        return min(got)[1] if got else None

    current = near(now)
    if current is None:
        return None
    drops = []
    for n in range(1, NIGHTS + 1):
        back = datetime.timedelta(days=n)
        then, until = near(now - back), leave - back
        morning = [v for p, v in points if until - datetime.timedelta(hours=3) <= p <= until]
        if then is not None and morning:
            drops.append(then - min(morning))
    if len(drops) < MIN_NIGHTS:
        return None
    low = current - statistics.median(drops)
    glass = low - glass_drop(None, None)
    icy = glass <= 0
    return {"icy": icy, "low": round(low, 1), "at_leave": round(low, 1), "minutes": minutes_for(glass) if icy else 0,
            "why": "going by how your garden usually cools overnight" if icy else "", "source": "garden"}


# ---- the service -----------------------------------------------------------------------------

class Windscreen:
    def __init__(self, hub, folder=None, now=datetime.datetime.now):
        self.hub = hub
        self.config = hub.config
        self.now = now
        folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "area")
        os.makedirs(folder, exist_ok=True)
        self._path = os.path.join(folder, "windscreen.json")
        self.config.data["windscreen"] = clean_settings({}, self.config.data.get("windscreen"))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self.told = {}          # {"day" (the evening), "kind": scrape/frost/clear, "low", "title", "message", "say"}
        try:
            with open(self._path, encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                self.told = saved
        except (OSError, ValueError):
            pass

    @property
    def settings(self):
        return self.config.data["windscreen"]

    @property
    def enabled(self):
        return bool(self.settings["enabled"])

    def update_settings(self, body):
        with self._lock:
            self.config.data["windscreen"] = clean_settings(body, self.settings)
            self.config.save()
        return self.public()

    # ---- the night ahead ----

    def _garden_points(self, now):
        cl = getattr(self.hub, "climate", None)
        if cl is None:
            return []
        sensors = cl.sensors()
        if not sensors:
            return []
        pts = cl.history(sensors[0]["id"], 24 * (NIGHTS + 1))["points"]
        return [(datetime.datetime.fromtimestamp(p["t"]), p["temperature"]) for p in pts if p["temperature"] is not None]

    def _open_meteo(self, now):
        """The barbecue outlook's hourly forecast, if it's from the last 12 hours."""
        b = getattr(self.hub, "bbq", None)
        if b is None or not b.settings["enabled"] or not b.settings["open_meteo"] or (b.data.get("errors") or {}).get("om"):
            return []
        try:
            old = now - datetime.datetime.fromisoformat(b.data["at"])
        except (KeyError, TypeError, ValueError):
            return []
        return from_open_meteo(b.data.get("om")) if old < datetime.timedelta(hours=12) else []

    def outlook(self):
        """The next time you could be leaving (this morning, or tomorrow's): will it be icy?"""
        now, s = self.now(), self.settings
        leave = _at(now.date(), s["leave_at"])
        if now >= leave:
            leave += datetime.timedelta(days=1)
        area = getattr(self.hub, "area", None)
        out = None
        evening = leave.replace(hour=18, minute=0) - datetime.timedelta(days=1)
        if area is not None and area.located() and area.settings.get("weather") and area.settings.get("metoffice_key"):
            out = from_forecast(area.data.get("forecast"), max(now, evening), leave)
            if out:
                out["source"] = "the Met Office forecast"
        if out is None:
            out = from_forecast(self._open_meteo(now), max(now, evening), leave)
            if out:
                out["source"] = "the Open-Meteo forecast"
        if out is None and (now.hour >= 15 or now.date() == leave.date()):
            out = from_garden(self._garden_points(now), now, leave)
        if out is None:
            return None
        out.update({"day": leave.date().isoformat(), "leave_at": s["leave_at"], "drive": leave.weekday() in s["days"],
                    "tomorrow": leave.date() > now.date()})
        if out["icy"]:
            out["go_out"] = (leave - datetime.timedelta(minutes=out["minutes"])).strftime("%H:%M")
        return out

    def _plain_frost(self):
        """area.py's forecast low tonight, if it's one its own note would have gone out for."""
        area = getattr(self.hub, "area", None)
        if area is None or not (area.settings.get("weather") and area.settings.get("frost_forecast")):
            return None
        f = area.frost_tonight()
        return f if f and f["low"] < area.settings["frost_below"] else None

    def decide(self):
        """What this evening's warning is: {"kind", "low", "title", "message", "say"}, or None if
        there's nothing to go by yet."""
        o = self.outlook()
        f = self._plain_frost()
        if o and o["icy"] and o["drive"]:
            low = min(o["low"], f["low"]) if f else o["low"]
            msg = (f"About {deg(o['at_leave'])} at {o['leave_at']} ({o['why']}), so allow around {o['minutes']} minutes "
                   "before you set off. A cover on the windscreen tonight would save the scraping.")
            say = (f"The windscreen is likely to be icy tomorrow. Go out by {o['go_out']} to scrape it, "
                   f"{o['minutes']} minutes before you leave.")
            if f:
                msg += " Bring in anything that might freeze."
                say += " Worth covering the plants tonight too."
            return {"kind": "scrape", "low": low, "title": f"Scrape the windscreen tomorrow: go out by {o['go_out']}",
                    "message": msg, "say": say}
        if f:
            return {"kind": "frost", "low": f["low"], "title": f"Frost likely tonight: down to {deg(f['low'])}",
                    "message": f"The Met Office forecast for your area says it will be coldest around {f['at']}. "
                               "Worth covering tender plants and bringing in anything that might freeze.",
                    "say": f"Frost tonight. It should get down to {round(f['low']) + 0} degrees around {f['at']}. "
                           "Worth covering the plants."}
        return {"kind": "clear", "low": o["low"], "title": "", "message": "", "say": ""} if o else None

    def tick(self):
        now, s = self.now(), self.settings
        today = now.date().isoformat()
        with self._lock:
            if not s["enabled"] or self.told.get("day") == today or now < _at(now.date(), s["warn_at"]) or now.hour >= LATEST:
                return None
            d = self.decide()
            if d is None:
                return None
            area = getattr(self.hub, "area", None)
            already = area is not None and area.data.get("frost_told") == today
            self.told = {"day": today, **d}
            self._save()
            if area is not None:
                area.data["frost_told"] = today     # so turning this off tonight doesn't send that one too
            if d["kind"] == "clear" or (d["kind"] == "frost" and already):
                return None
        log.info("%s. %s", d["title"], d["message"])
        self.hub.events.publish({"type": "area_note", "kind": "frost", "title": d["title"], "message": d["message"],
                                 "time": now.isoformat(timespec="seconds")})
        return d

    def _save(self):
        tmp = self._path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.told, f)
            os.replace(tmp, self._path)
        except OSError:
            log.exception("Couldn't save the windscreen warning")

    # ---- one frost, one alert ----

    def covers(self, since, temp):
        """Has a frost that reached the garden at `since` (local datetime, `temp` °C then) been
        warned about here, or is it about to be this evening?"""
        if not self.enabled:
            return False
        told = self.told
        if told.get("kind") in ("scrape", "frost"):
            eve = datetime.date.fromisoformat(told["day"])
            a = datetime.datetime.combine(eve, datetime.time(12))
            if a <= since < a + datetime.timedelta(days=1):
                return temp >= told["low"] - MUCH_COLDER
        now = self.now()
        if since.date() == now.date() and since.hour >= 12 and told.get("day") != now.date().isoformat() \
                and now < _at(now.date(), self.settings["warn_at"]) + datetime.timedelta(minutes=10):
            d = self.decide()
            return d is not None and d["kind"] != "clear"
        return False

    def spoken(self):
        """What the Echo should say this evening, once the phones have been told; None if nothing."""
        t = self.told
        return (t.get("say") or None) if t.get("day") == self.now().date().isoformat() else None

    # ---- running ----

    def start(self):
        threading.Thread(target=self._loop, name="windscreen", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        # A little after area.py's first look, so there's a fresh forecast to go by.
        if self._stop.wait(90):
            return
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Windscreen check failed")
            if self._stop.wait(TICK):
                return

    def public(self):
        area = getattr(self.hub, "area", None)
        t = self.told
        return {"settings": self.settings, "outlook": self.outlook(),
                "forecast_key": bool(area is not None and area.located() and area.settings.get("metoffice_key")),
                "told": {k: t[k] for k in ("day", "kind", "title", "message")} if t.get("title") else None}


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request

    ws = hub.windscreen

    @app.get("/api/windscreen")
    async def get_windscreen():
        return await asyncio.to_thread(ws.public)

    @app.put("/api/windscreen")
    async def put_windscreen(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return await asyncio.to_thread(ws.update_settings, body)
        except ValueError as e:
            raise HTTPException(400, str(e))
