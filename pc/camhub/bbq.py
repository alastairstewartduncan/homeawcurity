"""Barbecue score: a 10-day outlook scoring each evening for eating outside.

Each evening (by default 17:00 to 22:00) gets a score out of 10 from the forecast: how warm it
will feel, the chance of rain and how much, the wind and gusts, the cloud, and how long it stays
light (sunset from area.py, worked out here, nothing asked for it). The best hour of the evening
and the reasons are kept too, and the best evening of the ten is picked out.

Where the forecast comes from:
- The Met Office DataHub three-hourly site-specific forecast, when Your area has a Met Office key
  (the same free key the wind and frost forecast uses). It covers about the next seven days.
- Open-Meteo (open-meteo.com, free, no account or key) for the days the Met Office doesn't cover,
  or for all ten days when there's no Met Office key. It's only told home rounded to about 1 km.
  Untick "Use Open-Meteo" to use the Met Office only (then the outlook is about seven days).
Both are asked at most every three hours, and the last answer is kept on disk.

Settings in config.json under "bbq":
    {"enabled": true, "open_meteo": true, "website": true, "from": 17, "to": 22}
"""
import datetime
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("camhub.bbq")

DEFAULTS = {"enabled": True, "open_meteo": True, "website": True, "from": 17, "to": 22}
DAYS = 10
EVERY = 3 * 3600
RETRY = 20 * 60
TIMEOUT = 15
USER_AGENT = "ASD-Home-Security/1.0 (home weather station)"
METOFFICE_URL = "https://data.hub.api.metoffice.gov.uk/sitespecific/v0/point/three-hourly"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
MS_TO_MPH = 2.23694

# Met Office significant weather codes -> (cloud %, words). Rain codes have rain anyway.
MO_SKY = {0: (5, "Clear"), 1: (10, "Sunny"), 2: (40, "Partly cloudy"), 3: (40, "Partly cloudy"),
          5: (90, "Mist"), 6: (100, "Fog"), 7: (80, "Cloudy"), 8: (100, "Overcast"),
          9: (70, "Light showers"), 10: (70, "Light showers"), 11: (90, "Drizzle"), 12: (90, "Light rain"),
          13: (80, "Heavy showers"), 14: (80, "Heavy showers"), 15: (100, "Heavy rain"),
          16: (80, "Sleet showers"), 17: (80, "Sleet showers"), 18: (100, "Sleet"),
          19: (80, "Hail showers"), 20: (80, "Hail showers"), 21: (100, "Hail"),
          22: (80, "Light snow showers"), 23: (80, "Light snow showers"), 24: (100, "Light snow"),
          25: (80, "Heavy snow showers"), 26: (80, "Heavy snow showers"), 27: (100, "Heavy snow"),
          28: (80, "Thunder showers"), 29: (80, "Thunder showers"), 30: (100, "Thunder")}
# WMO codes (Open-Meteo) -> words.
WMO = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Fog",
       51: "Drizzle", 53: "Drizzle", 55: "Drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
       61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
       71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Showers", 81: "Showers",
       82: "Heavy showers", 85: "Snow showers", 86: "Snow showers", 95: "Thunder", 96: "Thunder and hail",
       99: "Thunder and hail"}


class LookupFailed(Exception):
    pass


def clean_settings(b, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    b = b or {}
    for k in ("enabled", "open_meteo", "website"):
        if k in b:
            out[k] = bool(b[k])
    for k, lo, hi in (("from", 12, 20), ("to", 18, 24)):
        if k in b:
            try:
                out[k] = int(max(lo, min(hi, float(b[k]))))
            except (TypeError, ValueError):
                pass
    if out["to"] <= out["from"] + 1:
        out["to"] = min(24, out["from"] + 2)
    return out


def _num(v, scale=1.0):
    try:
        return None if v is None else round(float(v) * scale, 1)
    except (TypeError, ValueError):
        return None


def _utc(s):
    t = datetime.datetime.fromisoformat(str(s).replace("Z", ""))
    return t.replace(tzinfo=datetime.timezone.utc) if t.tzinfo is None else t.astimezone(datetime.timezone.utc)


# ---- reading the two forecasts -------------------------------------------------------------------

def parse_metoffice(d):
    """Met Office three-hourly site-specific -> [{time (UTC iso), temp, feels, rain_p, rain_mm,
    wind, gust, cloud, words, src}]."""
    try:
        series = d["features"][0]["properties"]["timeSeries"]
    except (KeyError, IndexError, TypeError):
        raise LookupFailed("the Met Office forecast wasn't readable")
    out = []
    for h in series or []:
        try:
            t = _utc(h["time"])
        except (KeyError, ValueError, TypeError):
            continue
        hi, lo = _num(h.get("maxScreenAirTemp")), _num(h.get("minScreenAirTemp"))
        temp = _num(h.get("screenTemperature"))
        if temp is None and hi is not None and lo is not None:
            temp = round((hi + lo) / 2, 1)
        temp = temp if temp is not None else hi
        code = h.get("significantWeatherCode")
        cloud, words = MO_SKY.get(code, (70, "")) if code is not None else (None, "")
        out.append({"time": t.isoformat(timespec="minutes"), "temp": temp,
                    "feels": _num(h.get("feelsLikeTemp", h.get("feelsLikeTemperature"))),
                    "rain_p": _num(h.get("probOfPrecipitation")),
                    "rain_mm": _num(h.get("totalPrecipAmount")),
                    "wind": _num(h.get("windSpeed10m"), MS_TO_MPH),
                    "gust": _num(h.get("windGustSpeed10m", h.get("max10mWindGust")), MS_TO_MPH),
                    "cloud": cloud, "words": words, "src": "Met Office"})
    return out


def parse_open_meteo(d):
    """Open-Meteo hourly (asked for in GMT, winds in mph) -> the same shape as parse_metoffice."""
    try:
        H = d["hourly"]
        times = H["time"]
    except (KeyError, TypeError):
        raise LookupFailed("Open-Meteo's forecast wasn't readable")

    def col(k, i):
        v = H.get(k) or []
        return v[i] if i < len(v) else None
    out = []
    for i, s in enumerate(times):
        try:
            t = _utc(s)
        except (ValueError, TypeError):
            continue
        code = col("weather_code", i)
        out.append({"time": t.isoformat(timespec="minutes"), "temp": _num(col("temperature_2m", i)),
                    "feels": _num(col("apparent_temperature", i)),
                    "rain_p": _num(col("precipitation_probability", i)),
                    "rain_mm": _num(col("precipitation", i)),
                    "wind": _num(col("wind_speed_10m", i)), "gust": _num(col("wind_gusts_10m", i)),
                    "cloud": _num(col("cloud_cover", i)), "words": WMO.get(code, "") if code is not None else "",
                    "src": "Open-Meteo"})
    return out


# ---- scoring ---------------------------------------------------------------------------------------

def _lerp(x, pts):
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


# How it feels (°C) -> points out of 10, before rain, wind and the rest.
FEEL = [(2, 0), (6, 1.5), (10, 3.5), (13, 5), (16, 7), (19, 8.5), (22, 9.5), (26, 10), (30, 9), (34, 7)]


def score_hour(h, sunset=None):
    """(score 0-10 as a float, reasons [(sign, text)]) for one forecast hour, local time in h["local"]."""
    t = h.get("feels") if h.get("feels") is not None else h.get("temp")
    if t is None:
        return None, []
    why = []
    pts = _lerp(t, FEEL)
    word = ("Hot" if t >= 26 else "Lovely and warm" if t >= 19 else "Mild" if t >= 14 else "Cool" if t >= 10
            else "Cold" if t >= 4 else "Freezing")
    why.append(("+" if t >= 14 else "·" if t >= 10 else "−", f"{word}: feels like {t:.0f}°C"))
    p = h.get("rain_p")
    mm = h.get("rain_mm") or 0
    if p is not None:
        pts -= 6 * (p / 100) ** 1.2
        if p >= 60:
            why.append(("−", f"Rain likely ({p:.0f}%)"))
        elif p >= 25:
            why.append(("−", f"{p:.0f}% chance of rain"))
        elif p <= 10:
            why.append(("+", "Dry"))
    if mm >= 1:
        pts -= 2
        why.append(("−", f"{mm:.1f} mm of rain"))
    elif mm >= 0.3 and p is None:
        pts -= 1.5
        why.append(("−", "Some rain"))
    g, w = h.get("gust"), h.get("wind")
    if g is not None and g >= 35:
        pts -= 3; why.append(("−", f"Gusts of {g:.0f} mph"))
    elif g is not None and g >= 25:
        pts -= 1.5; why.append(("−", f"Breezy: gusts {g:.0f} mph"))
    elif w is not None and w >= 15:
        pts -= 1; why.append(("−", f"Windy: {w:.0f} mph"))
    elif w is not None and w <= 6:
        pts += 0.3; why.append(("+", "Still air"))
    local = h.get("local")
    c = h.get("cloud")
    light = sunset is not None and local is not None and local < sunset
    if c is not None and c <= 30 and light:
        pts += 0.7; why.append(("+", "Clear and sunny"))
    elif c is not None and c <= 30 and t >= 12:
        why.append(("+", "Clear skies"))
    if sunset is not None and local is not None and local >= sunset + datetime.timedelta(minutes=40):
        pts -= 0.7
    return max(0.0, min(10.0, pts)), why


WORDS = [(9, "Perfect barbecue evening"), (7, "Great for eating outside"), (5, "Good with a jumper on"),
         (3, "Hardy souls only"), (1, "Fire pit and coats"), (0, "Cook indoors")]


def word_for(s):
    return next(w for lo, w in WORDS if s >= lo)


def score_evening(hours, day, sunset=None, start=17, end=22):
    """One evening from the forecast hours that fall in it (any spacing). None if none do."""
    ev = []
    for h in hours:
        loc = h.get("local")
        if loc is None or loc.date() != day or not start <= loc.hour < end:
            continue
        s, why = score_hour(h, sunset)
        if s is not None:
            ev.append((h, s, why))
    if not ev:
        return None
    best_h, best_s, best_why = max(ev, key=lambda x: (x[1], -abs(x[0]["local"].hour - 19)))
    mean = sum(s for _, s, _ in ev) / len(ev)
    value = round(0.6 * best_s + 0.4 * mean)
    why = list(best_why)
    if sunset is not None:
        sn = sunset.strftime("%H:%M")
        if sunset.hour < start or (sunset.hour == start and sunset.minute < 30):
            why.append(("−", f"Dark early: sunset {sn}"))
        elif sunset.hour >= 20 and sunset.minute >= 30 or sunset.hour >= 21:
            why.append(("+", f"Light till late: sunset {sn}"))
        else:
            why.append(("·", f"Sunset {sn}"))
    temps = [h["temp"] for h, _, _ in ev if h.get("temp") is not None]
    rain = [h["rain_p"] for h, _, _ in ev if h.get("rain_p") is not None]
    return {"day": day.isoformat(), "score": value, "word": word_for(value),
            "best": best_h["local"].strftime("%H:%M"), "best_score": round(best_s, 1),
            "temp": round(max(temps), 1) if temps else None, "low": round(min(temps), 1) if temps else None,
            "feels": best_h.get("feels"), "rain": round(max(rain)) if rain else None,
            "gust": max((h.get("gust") or 0 for h, _, _ in ev), default=None) or None,
            "words": best_h.get("words") or "", "sunset": sunset.strftime("%H:%M") if sunset else None,
            "why": [{"sign": a, "text": b} for a, b in why], "src": best_h.get("src"),
            "hours": [{"at": h["local"].strftime("%H:%M"), "score": round(s, 1), "temp": h.get("temp"),
                       "rain": h.get("rain_p")} for h, s, _ in ev]}


def merge(mo, om):
    """The Met Office hours where it has them for that day, Open-Meteo's for the rest."""
    def by_day(hours):
        out = {}
        for h in hours or []:
            out.setdefault(h["local"].date(), []).append(h)
        return out
    a, b = by_day(mo), by_day(om)
    out = {}
    for day in set(a) | set(b):
        # A Met Office day needs at least two steps in it to count (the last day is often cut short).
        out[day] = a[day] if len(a.get(day, [])) >= 2 else b.get(day) or a.get(day) or []
    return out


def outlook(mo, om, today, sunsets=None, start=17, end=22, days=DAYS):
    """The 10-day outlook: {"days": [...], "best": day or None}."""
    for hours in (mo, om):
        for h in hours or []:
            if "local" not in h:
                h["local"] = _utc(h["time"]).astimezone().replace(tzinfo=None)
    by = merge(mo, om)
    out = []
    for i in range(days):
        day = today + datetime.timedelta(days=i)
        sunset = (sunsets or {}).get(day)
        ev = score_evening(by.get(day, []), day, sunset, start, end)
        if ev is not None:
            out.append(ev)
    best = max(out, key=lambda e: (e["score"], e["best_score"]), default=None)
    return {"days": out, "best": best["day"] if best else None}


# ---- the part that runs -------------------------------------------------------------------------

class Barbecue:
    def __init__(self, hub, folder=None, opener=None, clock=time.time, now=datetime.datetime.now):
        self.hub = hub
        self.config = hub.config
        self.opener = opener or self._open
        self.clock = clock
        self.now = now
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self._path = os.path.join(self.folder, "bbq.json")
        self.config.data["bbq"] = clean_settings({}, self.config.data.get("bbq"))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.data = {"mo": [], "om": [], "at": None, "errors": {}}
        try:
            with open(self._path, encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                self.data.update({k: v for k, v in saved.items() if k in self.data})
        except (OSError, ValueError):
            pass
        self._next = 0.0

    @property
    def settings(self):
        return self.config.data["bbq"]

    def update_settings(self, body):
        self.config.data["bbq"] = clean_settings(body, self.settings)
        self.config.save()
        self._next = 0.0
        self._wake.set()
        return self.status()

    @staticmethod
    def _open(url, headers=None):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, (e.read() if hasattr(e, "read") else b"")

    def _get(self, url, who, headers=None):
        try:
            status, body = self.opener(url, headers)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise LookupFailed(f"couldn't reach {who} ({getattr(e, 'reason', e)})")
        if status in (401, 403):
            raise LookupFailed(f"{who} didn't accept the request")
        if status >= 300:
            raise LookupFailed(f"{who} answered {status}")
        try:
            return json.loads(body or b"null")
        except ValueError:
            raise LookupFailed(f"{who}'s answer wasn't readable")

    def _area(self):
        a = getattr(self.hub, "area", None)
        return a if a is not None and a.located() else None

    def fetch(self):
        """Asks the forecasts again. Keeps the last good answer of each if one fails."""
        area = self._area()
        if area is None:
            with self._lock:
                self.data["errors"] = {"area": "Set your postcode in Settings › Your area first."}
            return
        lat, lon = area.spot()
        errors = {}
        key = area.settings.get("metoffice_key")
        mo, om = self.data.get("mo") or [], self.data.get("om") or []
        if key:
            q = urllib.parse.urlencode({"latitude": f"{lat:.3f}", "longitude": f"{lon:.3f}",
                                        "excludeParameterMetadata": "true"})
            try:
                d = self._get(f"{METOFFICE_URL}?{q}", "the Met Office DataHub",
                              headers={"apikey": key, "Accept": "application/json"})
                mo = parse_metoffice(d) if d else []
            except LookupFailed as e:
                errors["mo"] = str(e)
        else:
            mo = []
        if self.settings["open_meteo"]:
            q = urllib.parse.urlencode({
                "latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}",
                "hourly": "temperature_2m,apparent_temperature,precipitation_probability,precipitation,"
                          "cloud_cover,wind_speed_10m,wind_gusts_10m,weather_code",
                "wind_speed_unit": "mph", "timezone": "GMT", "forecast_days": DAYS})
            try:
                om = parse_open_meteo(self._get(f"{OPEN_METEO_URL}?{q}", "Open-Meteo"))
            except LookupFailed as e:
                errors["om"] = str(e)
        else:
            om = []
        with self._lock:
            self.data.update({"mo": mo, "om": om, "errors": errors,
                              "at": self.now().isoformat(timespec="minutes") if (mo or om) else self.data.get("at")})
            tmp = self._path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f)
                os.replace(tmp, self._path)
            except OSError:
                log.exception("Couldn't save the barbecue outlook")
        site = getattr(self.hub, "public_weather", None)
        if site is not None and hasattr(site, "forget"):
            site.forget()

    def _sunsets(self, today):
        area = self._area()
        if area is None:
            return {}
        from .area import sun_times
        lat, lon = area.spot()
        out = {}
        for i in range(DAYS):
            day = today + datetime.timedelta(days=i)
            try:
                out[day] = sun_times(day, lat, lon)["sunset"]
            except Exception:
                pass
        return out

    def outlook(self):
        s = self.settings
        today = self.now().date()
        with self._lock:
            mo = [dict(h) for h in self.data.get("mo") or []]
            om = [dict(h) for h in self.data.get("om") or []]
        o = outlook(mo, om, today, self._sunsets(today), s["from"], s["to"])
        srcs = sorted({d["src"] for d in o["days"] if d.get("src")})
        o["source"] = " and ".join(srcs)
        return o

    def status(self):
        s = dict(self.settings)
        area = getattr(self.hub, "area", None)
        out = {"settings": s, "at": self.data.get("at"), "errors": dict(self.data.get("errors") or {}),
               "located": self._area() is not None,
               "metoffice": bool(area is not None and area.settings.get("metoffice_key"))}
        if s["enabled"]:
            out.update(self.outlook())
        else:
            out.update({"days": [], "best": None})
        return out

    def public(self):
        """For the weather website: the scores and reasons only."""
        if not self.settings["enabled"] or not self.settings["website"]:
            return None
        o = self.outlook()
        if not o["days"]:
            return None
        return {"days": o["days"], "best": o["best"], "source": o["source"],
                "from": self.settings["from"], "to": self.settings["to"]}

    # ---- loop ----

    def start(self):
        threading.Thread(target=self._loop, name="bbq", daemon=True).start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def _loop(self):
        if self._stop.wait(45):
            return
        while not self._stop.is_set():
            if self.settings["enabled"] and self.clock() >= self._next:
                try:
                    self.fetch()
                    self._next = self.clock() + (RETRY if self.data.get("errors") and not self.data.get("at") else EVERY)
                except Exception:
                    log.exception("Barbecue outlook failed")
                    self._next = self.clock() + RETRY
            self._wake.wait(60)
            self._wake.clear()


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    bb = hub.bbq

    @app.get("/api/bbq")
    def get_bbq():
        return bb.status()

    @app.put("/api/bbq/settings")
    async def put_bbq(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        out = bb.update_settings(body)
        site = getattr(hub, "public_weather", None)
        if site is not None and hasattr(site, "forget"):
            site.forget()
        return out

    @app.post("/api/bbq/refresh")
    async def refresh_bbq():
        import asyncio
        await asyncio.to_thread(bb.fetch)
        return bb.status()
