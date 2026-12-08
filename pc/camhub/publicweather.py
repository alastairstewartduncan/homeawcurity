"""The public weather website: the Weather tab's log, made into a read-only page anyone can open.

It runs on its own port (default 8090), as a separate little web app that only knows four things:
the page, its own script and style, and one JSON summary of the weather. Nothing else of the
recorder (cameras, recordings, settings, the login) can be reached through it, whatever is asked.
The one exception is Ask Alexa's link (/alexa/<key>/ask, alexa.py), when you allow it: it needs
its own long key, and only answers questions out loud.

What goes out is boiled down on purpose: temperatures, humidity, daylight and darkness, sunshine,
rain and snow minutes, garden noise in decibels, sunrise and sunset, and (when Your area has a
Met Office key) the forecast, plus last night's written weather review (weatherai.py, words only).
No live pictures or recordings, no sensor or camera ids, no postcode, no settings. The one
exception is the sky time-lapse videos (skylapse.py), and only when "Show on the website" is ticked.

The summary is worked out at most once a minute however many people look, and each address may ask
for 120 things a minute. Plain http, because a self-made certificate scares visitors off; put it
behind your own name and certificate if you want https (or give it a certificate and key here).
The router port can be opened by UPnP, like away access, or by hand.
"""
import asyncio
import collections
import datetime
import logging
import os
import subprocess
import threading
import time

from . import upnp

log = logging.getLogger("camhub.publicweather")

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "public")
FILES = {"site.js": "application/javascript", "site.css": "text/css", "pint.js": "application/javascript", "pint.css": "text/css", "fun.js": "application/javascript", "fun.css": "text/css", "icon.svg": "image/svg+xml", "logo.svg": "image/svg+xml",
         "more.js": "application/javascript"}
FIREWALL_RULE = "Home Camera weather website"
MAPPING_NAME = "Home Camera weather website"
DEFAULTS = {"enabled": False, "port": 8090, "title": "Garden weather station", "place": "", "about": "",
            "noise": True, "forecast": True, "upnp": False, "address": "duncan.co.uk", "https_cert": "", "https_key": ""}
CACHE_SECONDS = 60
PER_MINUTE = 120
UPNP_EVERY = 1800


def _r(v, places=1):
    return None if v is None else round(float(v), places)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def to_min(hhmm):
    if not hhmm:
        return None
    try:
        a, b = str(hhmm).split(":")
        return int(a) * 60 + int(b)
    except ValueError:
        return None


def clean_settings(body, current, main_port=8080, away_port=None):
    out = dict(current)
    if "port" in body:
        try:
            port = int(body["port"])
        except (TypeError, ValueError):
            raise ValueError("The port must be a number.")
        if not (port in (80, 443) or 1024 <= port <= 65535):
            raise ValueError("Choose port 80, 443, or one from 1024 to 65535.")
        if port == int(main_port):
            raise ValueError("That port is the viewer's own. Choose another.")
        if away_port is not None and port == int(away_port):
            raise ValueError("That port is used by away-from-home access. Choose another.")
        out["port"] = port
    for k, n in (("title", 60), ("place", 60), ("about", 400)):
        if k in body:
            out[k] = " ".join(str(body[k] or "").split())[:n]
    if "title" in body and not out["title"]:
        out["title"] = DEFAULTS["title"]
    for k in ("enabled", "noise", "forecast", "upnp"):
        if k in body:
            out[k] = bool(body[k])
    if "address" in body:
        a = str(body["address"] or "").strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
        if a and not all(c.isalnum() or c in ".-:[]" for c in a):
            raise ValueError("Enter just a name like weather.example.com, or an address.")
        out["address"] = a[:253]
    for k in ("https_cert", "https_key"):
        if k in body:
            p = str(body[k] or "").strip().strip('"')
            if p and not os.path.isfile(p):
                raise ValueError(f"There's no file at {p}")
            out[k] = p
    if bool(out.get("https_cert")) != bool(out.get("https_key")):
        raise ValueError("For https, give both the certificate and its key (or neither).")
    return out


class Limiter:
    """Up to PER_MINUTE requests a minute from each address."""
    def __init__(self, per_minute=PER_MINUTE, clock=time.monotonic):
        self.per = per_minute
        self.clock = clock
        self.hits = collections.defaultdict(collections.deque)
        self._lock = threading.Lock()

    def allow(self, ip):
        now = self.clock()
        with self._lock:
            q = self.hits[ip]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per:
                return False
            q.append(now)
            if len(self.hits) > 5000:   # forget the quiet ones
                for k in [k for k, v in self.hits.items() if not v or now - v[-1] > 60]:
                    del self.hits[k]
            return True


# ---- what the page shows ---------------------------------------------------------------------

def _plural(n, one, many=None):
    return f"{n} {one}" if n == 1 else f"{n} {many or one + 's'}"


def _hm(minutes):
    m = int(round(minutes))
    return f"{m // 60}h {m % 60:02d}m"


def next_solstice(today):
    """The next shortest or longest day (northern hemisphere), and which it is."""
    for y in (today.year, today.year + 1):
        for d, kind in ((datetime.date(y, 6, 21), "longest"), (datetime.date(y, 12, 21), "shortest")):
            if d >= today:
                return d, kind
    return None, None


def insights(data, today, hour=23):
    """A handful of plain sentences worth knowing, worked out from the log: the page's "smart" bit.
    Each is {"icon", "text"}; the best ones first."""
    out = []
    T = data.get("temperature") or {}
    now, td = T.get("now") or {}, T.get("today") or {}
    rec, tr = T.get("records") or {}, T.get("trend") or {}
    days = [d for d in data.get("days") or [] if d.get("low") is not None]
    past = [d for d in days if d["day"] < today.isoformat()]

    # Records broken today.
    if td and rec and len(days) >= 14:
        if td.get("high") is not None and rec.get("highest", {}).get("day") == today.isoformat():
            out.append({"icon": "record", "text": f"New record high today: {td['high']:.1f}°C, the warmest since the log began."})
        if td.get("low") is not None and rec.get("lowest", {}).get("day") == today.isoformat():
            out.append({"icon": "record", "text": f"New record low today: {td['low']:.1f}°C, the coldest since the log began."})

    # Today against the last month.
    recent = [d for d in past if (today - datetime.date.fromisoformat(d["day"])).days <= 30]
    if td.get("high") is not None and len(recent) >= 7 and hour >= 15:
        avg_hi = _mean(d["high"] for d in recent)
        diff = td["high"] - avg_hi
        if abs(diff) >= 1.5:
            out.append({"icon": "warm" if diff > 0 else "cold",
                        "text": f"Today's high is {abs(diff):.1f}° {'above' if diff > 0 else 'below'} the average for the last month."})

    # Warmest or coldest for a while.
    if td.get("high") is not None and len(past) >= 10 and hour >= 15:
        for d in reversed(past):
            if d["high"] is not None and d["high"] >= td["high"]:
                gap = (today - datetime.date.fromisoformat(d["day"])).days
                if gap >= 10:
                    out.append({"icon": "warm", "text": f"The warmest day for {gap} days."})
                break
        else:
            out.append({"icon": "warm", "text": f"The warmest day in the whole {_plural(len(past) + 1, 'day')} of the log."})
    if td.get("low") is not None and len(past) >= 10:
        for d in reversed(past):
            if d["low"] is not None and d["low"] <= td["low"]:
                gap = (today - datetime.date.fromisoformat(d["day"])).days
                if gap >= 10:
                    out.append({"icon": "cold", "text": f"The coldest night for {gap} days."})
                break

    # Week on week, year on year.
    if tr.get("week_change") is not None and abs(tr["week_change"]) >= 0.5:
        c = tr["week_change"]
        out.append({"icon": "trend-up" if c > 0 else "trend-down",
                    "text": f"This week is {abs(c):.1f}° {'warmer' if c > 0 else 'colder'} than last week."})
    if tr.get("vs_year_ago") is not None and abs(tr["vs_year_ago"]) >= 0.5:
        c = tr["vs_year_ago"]
        out.append({"icon": "calendar", "text": f"{abs(c):.1f}° {'warmer' if c >= 0 else 'colder'} than this week last year."})

    # Frost.
    frosts = [d for d in past if d["low"] is not None and d["low"] < 0]
    if td.get("low") is not None and td["low"] < 0:
        run = 1
        for i, d in enumerate(reversed(past)):
            if d["low"] is not None and d["low"] < 0 and d["day"] == (today - datetime.timedelta(days=i + 1)).isoformat():
                run += 1
            else:
                break
        out.append({"icon": "frost", "text": f"Frost today, down to {td['low']:.1f}°C" +
                    (f": {run} frosty nights in a row." if run > 1 else ".")})
    elif frosts:
        gap = (today - datetime.date.fromisoformat(frosts[-1]["day"])).days
        if gap <= 120:
            out.append({"icon": "frost", "text": f"Last frost {_plural(gap, 'day')} ago ({frosts[-1]['low']:.1f}°C)."})
    month = [d for d in days if d["day"][:7] == today.isoformat()[:7] and d["low"] is not None and d["low"] < 0]
    if len(month) >= 2:
        out.append({"icon": "frost", "text": f"{len(month)} frosty nights so far this month."})

    # Daylight getting longer or shorter.
    dl = data.get("daylight") or {}
    sun = dl.get("sun_today") or {}
    lens = []
    for d in (dl.get("days") or [])[-8:]:
        a, b = to_min(d.get("sunrise")), to_min(d.get("sunset"))
        if a is not None and b is not None:
            lens.append(b - a)
    if sun.get("length") is not None and len(lens) >= 7:
        per_day = (sun["length"] - lens[-7]) / 7
        when, kind = next_solstice(today)
        tail = f" The {kind} day is {when.strftime('%-d %B') if os.name != 'nt' else when.strftime('%d %B').lstrip('0')}." if when else ""
        if abs(per_day) >= 0.5:
            out.append({"icon": "sun", "text": f"Days are getting {'longer' if per_day > 0 else 'shorter'} by about "
                                               f"{abs(per_day):.0f} minute{'s' if round(abs(per_day)) != 1 else ''} a day.{tail}"})
        else:
            out.append({"icon": "sun", "text": f"Day length is barely changing at the moment ({_hm(sun['length'])} of sun).{tail}"})

    # Sunshine and rain.
    st = dl.get("stats") or {}
    ddays = dl.get("days") or []
    if ddays:
        sunniest = max(ddays, key=lambda d: d.get("sun") or 0)
        if (sunniest.get("sun") or 0) >= 60:
            out.append({"icon": "sun", "text": f"Sunniest day lately: {_day(sunniest['day'])}, with {_hm(sunniest['sun'])} of sunshine."})
        dry = 0
        for d in reversed(ddays):
            if (d.get("rain") or 0) >= 10:
                break
            dry += 1
        tdy = dl.get("today") or {}
        if (tdy.get("rain") or 0) >= 10:
            out.append({"icon": "rain", "text": f"Rain seen today for {_hm(tdy['rain'])}."})
        elif dry >= 5 and st.get("rain_days") is not None:
            out.append({"icon": "dry", "text": f"{dry} dry days in a row (no rain seen by the camera)."})

    # Noise.
    ns = (data.get("noise") or {}).get("stats") or {}
    if ns.get("quietest_hour") is not None and ns.get("loudest_hour") is not None:
        out.append({"icon": "noise", "text": f"Quietest around {ns['quietest_hour']:02d}:00, busiest around {ns['loudest_hour']:02d}:00."})

    if now.get("humidity") is not None and now["humidity"] >= 95:
        out.append({"icon": "rain", "text": f"Very damp out: {now['humidity']:.0f}% humidity."})
    return out[:9]


def _day(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def _sky_now(dl):
    n = (dl or {}).get("now") or {}
    words = n.get("words") or "Not seen"
    return {"words": words, "light": n.get("light"), "since": n.get("since")}


def build(hub, settings, now=None, private=False):
    """The public summary: only numbers and words, no ids, pictures or settings.

    private=True is the same page inside the app (signed in): every extra reading and every
    sky time-lapse show, whatever the website is allowed to share."""
    now = now or datetime.datetime.now()
    today = now.date()
    w = getattr(hub, "weather", None)
    raw = w.summary(400) if w is not None else {}
    T = dict(raw.get("temperature") or {})
    D = raw.get("daylight") or {}
    N = raw.get("noise") if settings.get("noise") else None

    # Temperature: the last 48 hours in half hours, from the first (or only) sensor.
    h48 = []
    cl = getattr(hub, "climate", None)
    dev = T.get("device")
    if cl is not None and dev:
        try:
            pts = cl.history(dev, 48)["points"]
            h48 = [[p["t"], p["temperature"], p["humidity"]] for p in pts if p["temperature"] is not None]
        except Exception:
            log.exception("Couldn't read the last two days of temperatures")
    hourly = []
    if cl is not None and dev:
        try:
            pts = cl.history(dev, 24 * 30)["points"]
            hourly = [[p["t"], p["temperature"], p["humidity"]] for p in pts if p["temperature"] is not None]
        except Exception:
            log.exception("Couldn't read the last month of temperatures")
    tnow = T.get("now") or {}
    temperature = {
        "now": {"temperature": _r(tnow.get("temperature")), "humidity": _r(tnow.get("humidity"), 0),
                "t": tnow.get("t")} if tnow else {},
        "today": T.get("today"), "records": T.get("records"), "trend": T.get("trend"),
        "months": T.get("months") or [], "h48": h48, "hourly": hourly,
        "sensor": next((s["name"] for s in T.get("sensors") or [] if s["id"] == dev), None),
    }

    # Merge the days of all three logs into one table.
    by = {}
    for d in T.get("days") or []:
        by.setdefault(d["day"], {"day": d["day"]}).update(
            {"low": d["low"], "high": d["high"], "avg": d["avg"], "hum": d["hum"], "low_at": d.get("low_at"),
             "high_at": d.get("high_at")})
    dl_days = list(D.get("days") or []) + ([D["today"]] if D.get("today") else [])
    for d in dl_days:
        by.setdefault(d["day"], {"day": d["day"]}).update(
            {"light": d["light"] + d["est_light"], "dark": d["dark"] + d["est_dark"], "seen": 1440 - d["unknown"],
             "sun": d["sun"], "rain": d["rain"], "snow": d["snow"], "lying": d["lying"],
             "sunrise": d.get("sunrise"), "sunset": d.get("sunset"),
             "light_from": d.get("light_from"), "dark_from": d.get("dark_from")})
    if N:
        for d in list(N.get("days") or []) + ([N["today"]] if N.get("today") else []):
            by.setdefault(d["day"], {"day": d["day"]}).update(
                {"noise": d["avg"], "noise_day": d["day_avg"], "noise_night": d["night_avg"], "noise_peak": d["peak"],
                 "quiet": d["bg"]})
    days = [by[k] for k in sorted(by)]

    tdy = D.get("today") or {}
    daylight = {"now": _sky_now(D), "sun_today": D.get("sun_today"), "stats": D.get("stats"),
                "today": {k: tdy.get(k) for k in ("light", "dark", "est_light", "est_dark", "sun", "rain", "snow",
                                                   "lying", "runs", "wruns", "light_from", "dark_from")} if tdy else None,
                "located": D.get("located")}
    noise = None
    if N:
        nn = N.get("now") or {}
        mins = N.get("today_minutes") or []
        # Five-minute steps keep the page light.
        five = {}
        for m, avg, bg, pk in mins:
            five.setdefault(m // 5 * 5, []).append((avg, pk))
        noise = {"now": {"db": nn.get("db"), "word": nn.get("word"), "like": nn.get("like"),
                         "listening": bool(nn.get("listening"))} if nn.get("enabled") else None,
                 "today": [[m, _r(_mean(a for a, _ in v)), _r(max((p for _, p in v if p is not None), default=None))]
                           for m, v in sorted(five.items())],
                 "stats": N.get("stats"), "scale": N.get("scale"), "loud": N.get("loud_level")}

    forecast, warnings = [], []
    area = getattr(hub, "area", None)
    if area is not None and settings.get("forecast"):
        try:
            for h in (area.data.get("forecast") or [])[:36]:
                forecast.append({k: h.get(k) for k in ("time", "temp", "low", "wind", "gust")})
            warnings = [{"title": x.get("title", ""), "level": x.get("level", ""), "kind": x.get("kind", "")}
                        for x in area.current_warnings()]
        except Exception:
            log.exception("Couldn't read the forecast for the website")

    extras = []
    ex = getattr(hub, "extras", None)
    if ex is not None:
        try:
            extras = ex.summary(public_only=not private)
        except Exception:
            log.exception("Couldn't read the extra readings for the website")
    others = []
    if cl is not None:
        try:
            others = [{"name": c["name"], "temperature": c["temperature"], "humidity": c["humidity"],
                       "low": c["low"], "high": c["high"]} for c in cl.current() if c.get("id") != dev]
        except Exception:
            log.exception("Couldn't read the other sensors for the website")

    smart = insights({"temperature": {**temperature, "now": temperature["now"]}, "days": days,
                      "daylight": {**daylight, "days": [d for d in dl_days if d["day"] < today.isoformat()]},
                      "noise": noise}, today, now.hour)
    try:
        from .pubgarden import advise
        pub = advise({"temperature": temperature, "daylight": daylight, "forecast": forecast,
                      "extras": extras, "sensors": others})
    except Exception:
        log.exception("Couldn't work out the beer garden forecast")
        pub = None
    pint = None
    bf = getattr(hub, "beer_fridge", None)
    if bf is not None:
        try:   # Pint of the day (beerfridge.py, pint.py): the stock only shows if that's ticked
            pint = bf.public({"temperature": temperature, "daylight": daylight, "forecast": forecast})
        except Exception:
            log.exception("Couldn't pick the pint of the day")
    review = None
    rv = getattr(hub, "weather_review", None)
    if rv is not None:
        try:
            review = rv.public()
        except Exception:
            log.exception("Couldn't read the weather review for the website")
    skies = []
    sl = getattr(hub, "sky_lapse", None)
    if sl is not None:
        try:
            skies = sl.public(everything=private)
        except Exception:
            log.exception("Couldn't list the sky time-lapses for the website")
    # The garden against the Met Office, rain gauge, garden jobs and on this day (wxinsights.py).
    more = None
    wm = getattr(hub, "wx_more", None)
    if wm is not None:
        try:
            more = wm.public()
        except Exception:
            log.exception("Couldn't read the weather extras for the website")
    fun = fun_parts(hub)
    return {
        **fun,
        "more": more,
        "pub": pub, "pint": pint, "review": review, "skies": skies,
        "site": {"title": settings.get("title") or DEFAULTS["title"], "place": settings.get("place", ""),
                 "about": settings.get("about", "")},
        "updated": now.isoformat(timespec="seconds"), "today": today.isoformat(),
        "utc_offset": int(now.astimezone().utcoffset().total_seconds() // 60) if now.tzinfo is None else 0,
        "temperature": temperature, "daylight": daylight, "noise": noise, "days": days,
        "forecast": forecast, "warnings": warnings, "insights": smart, "extras": extras, "sensors": others,
        "has": {"temperature": bool(T.get("sensors")), "daylight": bool(dl_days), "noise": bool(noise),
                "forecast": bool(forecast)},
    }


def fun_parts(hub):
    """The barbecue outlook (bbq.py) and weather badges (badges.py), for the fun part of the page."""
    out = {"bbq": None, "badges": None}
    for key, name in (("bbq", "bbq"), ("badges", "badges")):
        part = getattr(hub, name, None)
        if part is None:
            continue
        try:
            out[key] = part.public()
        except Exception:
            log.exception("Couldn't work out the %s for the website", key)
    return out


class PublicWeather:
    def __init__(self, hub, config=None):
        self.hub = hub
        self.config = config or hub.config
        cfg = self.config.data.setdefault("public_weather", {})
        for k, v in DEFAULTS.items():
            cfg.setdefault(k, v)
        self.limiter = Limiter()
        self._cache = (0.0, None)
        self._station_cache = (0.0, None)
        self._cache_lock = threading.Lock()
        self._loop = None
        self._server = None
        self._task = None
        self._running_port = None
        self.listening = {"state": "off", "message": ""}
        self.router = {"state": "off", "message": "", "external_ip": ""}
        self.firewall = ""
        self.visits = collections.deque(maxlen=20000)   # times of page loads, for the "seen" count
        self._wake = threading.Event()
        self._stop = threading.Event()

    @property
    def cfg(self):
        return self.config.data["public_weather"]

    # ---- the summary, at most once a minute -------------------------------------------------

    def summary(self):
        with self._cache_lock:
            at, data = self._cache
            if data is not None and time.monotonic() - at < CACHE_SECONDS:
                return data
            data = build(self.hub, self.cfg)
            self._cache = (time.monotonic(), data)
            return data

    def station(self):
        """The same page for the station view inside the app: noise and forecast always on, every
        extra reading and sky time-lapse, whatever the website is allowed to share."""
        with self._cache_lock:
            at, data = self._station_cache
            if data is not None and time.monotonic() - at < CACHE_SECONDS:
                return data
            data = build(self.hub, {**self.cfg, "noise": True, "forecast": True}, private=True)
            self._station_cache = (time.monotonic(), data)
            return data

    def forget(self):
        """Drops the cached summary, so a change shows at once."""
        with self._cache_lock:
            self._cache = (0.0, None)
            self._station_cache = (0.0, None)

    def visits_since(self, seconds):
        cut = time.time() - seconds
        return sum(1 for t in self.visits if t >= cut)

    # ---- settings ------------------------------------------------------------------------------

    def update(self, body):
        remote = (self.config.data.get("remote") or {})
        new = clean_settings(body, self.cfg, self.config.server.get("port", 8080),
                             remote.get("port") if remote.get("enabled") else None)
        old_port = self._running_port
        self.config.data["public_weather"] = new
        self.config.save()
        self.forget()
        self.apply(old_port)
        return self.status()

    def addresses(self):
        port = int(self.cfg["port"])
        https = bool(self.cfg.get("https_cert"))
        scheme = "https" if https else "http"
        tail = "" if (port == 80 and not https) or (port == 443 and https) else f":{port}"
        lan = upnp.local_ip_towards(self.router.get("router") or "192.0.2.1")
        remote = getattr(self.hub, "remote", None)
        ext = (self.router.get("external_ip") or (remote.router.get("external_ip", "") if remote else ""))
        host = self.cfg.get("address") or ext
        return {"home_url": f"{scheme}://{lan}{tail}/" if lan else "",
                "public_url": f"{scheme}://{host}{tail}/" if host else ""}

    def status(self):
        return {**{k: self.cfg.get(k) for k in DEFAULTS}, **self.addresses(),
                "listening": dict(self.listening), "router": dict(self.router), "firewall": self.firewall,
                "visits_24h": self.visits_since(86400), "visits_7d": self.visits_since(7 * 86400)}

    # ---- running the port ------------------------------------------------------------------------

    def attach(self, loop):
        self._loop = loop
        threading.Thread(target=self._router_loop, name="weather-site-router", daemon=True).start()
        self.apply()

    def apply(self, old_port=None):
        if self._loop is None:
            return
        self._old_port = old_port
        self._wake.set()
        future = asyncio.run_coroutine_threadsafe(self._restart(), self._loop)
        try:
            in_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            in_loop = False
        if not in_loop:
            try:
                future.result(10)
            except Exception:
                pass

    async def _restart(self):
        await self._stop_server()
        if not self.cfg["enabled"]:
            self.listening = {"state": "off", "message": ""}
            return
        import uvicorn

        class QuietServer(uvicorn.Server):
            def install_signal_handlers(self):
                pass

            def capture_signals(self):
                import contextlib
                return contextlib.nullcontext()

        port = int(self.cfg["port"])
        try:
            ssl = {}
            if self.cfg.get("https_cert") and self.cfg.get("https_key"):
                ssl = {"ssl_certfile": self.cfg["https_cert"], "ssl_keyfile": self.cfg["https_key"]}
            config = uvicorn.Config(make_app(self), host=self.config.server.get("host", "0.0.0.0"), port=port,
                                    lifespan="off", log_level="warning", access_log=False, log_config=None,
                                    server_header=False, limit_concurrency=48, timeout_keep_alive=10, **ssl)
            server = QuietServer(config)
            self._server = server
            self._task = asyncio.create_task(server.serve())
            for _ in range(50):
                await asyncio.sleep(0.1)
                if server.started or self._task.done():
                    break
            if server.started:
                self._running_port = port
                self.listening = {"state": "ok", "message": f"The website is on port {port}."}
                log.info("Weather website: listening on port %s", port)
            else:
                self.listening = {"state": "error", "message": f"Couldn't use port {port}. Another program may be using it: choose another."}
                self._server = None
        except Exception as e:
            log.exception("The weather website didn't start")
            self.listening = {"state": "error", "message": f"Couldn't start: {e}"}
            self._server = None

    async def _stop_server(self):
        server, task = self._server, self._task
        self._server = self._task = None
        if server is not None:
            server.should_exit = True
            if task is not None:
                try:
                    await asyncio.wait_for(task, 5)
                except Exception:
                    pass

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self.cfg.get("upnp") and self.cfg.get("enabled"):
            try:
                upnp.Router.find(1.5).delete_mapping(int(self.cfg["port"]))
            except Exception:
                pass

    def _router_loop(self):
        mapped, last = None, 0.0
        while not self._stop.is_set():
            woke = self._wake.is_set()
            self._wake.clear()
            cfg = self.cfg
            try:
                if woke:
                    self._firewall(cfg["enabled"], int(cfg["port"]))
                want = int(cfg["port"]) if cfg["enabled"] and cfg["upnp"] else None
                if mapped is not None and mapped != want:
                    try:
                        upnp.Router.find().delete_mapping(mapped)
                    except Exception:
                        pass
                    mapped = None
                if want is not None and (woke or mapped != want or time.time() - last > UPNP_EVERY):
                    try:
                        r = upnp.Router.find()
                        lan = upnp.local_ip_towards(r.host)
                        r.add_mapping(want, lan, want, MAPPING_NAME, lease=3600)
                        self.router = {"state": "ok", "external_ip": r.external_ip(), "router": r.host,
                                       "message": f"Your router is forwarding port {want} to this PC ({lan})."}
                        mapped, last = want, time.time()
                    except Exception as e:
                        self.router = {"state": "error", "external_ip": self.router.get("external_ip", ""),
                                       "message": f"Your router didn't open the port automatically ({e}). "
                                                  "Turn on UPnP in the router, or forward the port by hand."}
                elif not cfg["enabled"] or not cfg["upnp"]:
                    self.router = {"state": "off", "message": "", "external_ip": self.router.get("external_ip", "")}
            except Exception as e:
                log.warning("Weather website router check: %s", e)
            self._wake.wait(60)

    def _firewall(self, enabled, port):
        if os.name != "nt":
            return

        def netsh(*args):
            return subprocess.run(["netsh", "advfirewall", "firewall", *args], capture_output=True,
                                  creationflags=0x08000000, timeout=20)
        netsh("delete", "rule", f"name={FIREWALL_RULE}")
        if enabled:
            r = netsh("add", "rule", f"name={FIREWALL_RULE}", "dir=in", "action=allow", "protocol=TCP",
                      f"localport={port}", "profile=any")
            self.firewall = "ok" if r.returncode == 0 else "Windows Firewall didn't accept the rule."
        else:
            self.firewall = ""


# ---- the public web app (its own, so nothing else can be reached) ----------------------------------

HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; "
                               "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def make_app(site):
    from fastapi import FastAPI, Request
    from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

    from . import fastweb

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(fastweb.GzipJson)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        ip = request.client.host if request.client else "?"
        if request.method not in ("GET", "HEAD"):
            return PlainTextResponse("Read only", status_code=405, headers=HEADERS)
        if not site.limiter.allow(ip):
            return PlainTextResponse("Slow down a little, please.", status_code=429,
                                     headers={**HEADERS, "Retry-After": "30"})
        resp = await call_next(request)
        for k, v in HEADERS.items():
            resp.headers[k] = v
        return resp

    # Ask Alexa: Voice Monkey reaches this port from the internet, so its links work here too,
    # when that's allowed (alexa.py checks the key and the setting).
    from .alexa import add_public_route
    add_public_route(app, site.hub, "website")

    @app.get("/")
    def page():
        site.visits.append(time.time())
        return FileResponse(os.path.join(STATIC, "index.html"), media_type="text/html",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/history.csv")
    async def history():
        w = getattr(site.hub, "weather", None)
        if w is None:
            return PlainTextResponse("No weather log", status_code=404)
        text = await asyncio.to_thread(w.history_csv)
        return Response(text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="weather-history.csv"', "Cache-Control": "public, max-age=600"})

    @app.get("/sky/{date}.{ext}")
    def sky_file(date: str, ext: str):
        """A sky time-lapse video or picture, only for days the station chose to show."""
        sl = getattr(site.hub, "sky_lapse", None)
        p = sl.public_file(date, "." + ext) if sl is not None else None
        if not p:
            return Response(status_code=404)
        return FileResponse(p, media_type="video/mp4" if ext == "mp4" else "image/jpeg",
                            headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/{name}")
    def asset(name: str):
        if name == "robots.txt":
            return PlainTextResponse("User-agent: *\nAllow: /\n")
        if name not in FILES:
            return PlainTextResponse("Not found", status_code=404)
        return FileResponse(os.path.join(STATIC, name), media_type=FILES[name],
                            headers={"Cache-Control": "public, max-age=300"})

    @app.get("/api/weather.json")
    async def data():
        try:
            d = await asyncio.to_thread(site.summary)
        except Exception:
            log.exception("Weather website summary failed")
            return JSONResponse({"error": "The weather log can't be read just now."}, status_code=503)
        return JSONResponse(d, headers={"Cache-Control": f"public, max-age={CACHE_SECONDS}"})

    @app.api_route("/{rest:path}", methods=["GET", "HEAD"])
    def nothing(rest: str):
        return Response(status_code=404)

    return app


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    site = hub.public_weather

    @app.get("/api/public-weather")
    def get_site():
        return site.status()

    @app.put("/api/public-weather")
    async def put_site(request: Request):
        if request.scope.get("camhub.device"):
            raise HTTPException(403, "Change the weather website at home.")
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        try:
            return await asyncio.to_thread(site.update, body)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/public-weather/preview")
    async def preview():
        """What the website would show, so the Weather tab can preview it before it's switched on."""
        return await asyncio.to_thread(site.summary)

    add_station_routes(app, hub)


# The weather website inside the app (Weather tab > Station): the same page and drawings, served
# from the app's own port behind its sign-in, so it works at home and away whether or not the
# public website is switched on. The Weather tab shows it in a frame, so these may be framed by
# the app itself (and nothing else).
STATION_HEADERS = {"X-Frame-Options": "SAMEORIGIN", "Content-Security-Policy": "frame-ancestors 'self'"}


def add_station_routes(app, hub):
    from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

    site = hub.public_weather

    @app.get("/station")
    def station_root():
        return RedirectResponse("/station/")

    @app.get("/station/")
    def station_page():
        return FileResponse(os.path.join(STATIC, "index.html"), media_type="text/html",
                            headers={"Cache-Control": "no-cache", **STATION_HEADERS})

    @app.get("/station/api/weather.json")
    async def station_data():
        try:
            d = await asyncio.to_thread(site.station)
        except Exception:
            log.exception("Station view summary failed")
            return JSONResponse({"error": "The weather log can't be read just now."}, status_code=503,
                                headers=STATION_HEADERS)
        return JSONResponse(d, headers={"Cache-Control": "no-store", **STATION_HEADERS})

    @app.get("/station/history.csv")
    async def station_history():
        w = getattr(hub, "weather", None)
        if w is None:
            return PlainTextResponse("No weather log", status_code=404)
        text = await asyncio.to_thread(w.history_csv)
        return Response(text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="weather-history.csv"'})

    @app.get("/station/sky/{date}.{ext}")
    def station_sky(date: str, ext: str):
        sl = getattr(hub, "sky_lapse", None)
        p = sl.public_file(date, "." + ext, everything=True) if sl is not None else None
        if not p:
            return Response(status_code=404)
        return FileResponse(p, media_type="video/mp4" if ext == "mp4" else "image/jpeg",
                            headers={"Cache-Control": "private, max-age=3600", **STATION_HEADERS})

    @app.get("/station/{name}")
    def station_asset(name: str):
        if name not in FILES:
            return PlainTextResponse("Not found", status_code=404)
        return FileResponse(os.path.join(STATIC, name), media_type=FILES[name],
                            headers={"Cache-Control": "no-cache", **STATION_HEADERS})
