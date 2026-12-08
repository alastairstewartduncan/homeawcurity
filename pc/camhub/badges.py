"""Weather badges: milestones the garden has reached, like "first frost" or "warmest day of the year".

Worked out from the days kept for good (the garden temperature from weather.py, sunshine, rain
and snow from daylight.py), so nothing extra is stored and old badges never go missing. A badge
earned in the last week is marked new. Also a few still to come ("next"), with how close it got.

Years are calendar years for warm things; winters run from 1 July to 30 June for frost and snow,
so a winter's first frost and first snow are counted across New Year.
"""
import datetime
import logging
import threading
import time

log = logging.getLogger("camhub.badges")

FROST = 0.0
HARD_FROST = -4.0
NEW_DAYS = 7
CACHE_SECONDS = 600


def _d(iso):
    return datetime.date.fromisoformat(iso)


def _day(iso):
    d = _d(iso)
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')} {d.year}"


def winter_of(day):
    """'2026/27' for any day from 1 July 2026 to 30 June 2027."""
    y = day.year if day.month >= 7 else day.year - 1
    return f"{y}/{str(y + 1)[2:]}"


def _badge(out, today, bid, icon, title, text, day, group, value=None, unit="°C"):
    out.append({"id": bid, "icon": icon, "title": title, "text": text, "day": day, "group": group,
                "value": value, "unit": unit, "new": (today - _d(day)).days < NEW_DAYS})


def _runs(days, test, need):
    """(start, end, length) of each run of `need`+ days in a row where test(day) holds."""
    out, run = [], []
    prev = None
    for d in days:
        day = _d(d["day"])
        ok = test(d)
        if ok and run and prev is not None and (day - prev).days == 1:
            run.append(d)
        else:
            if len(run) >= need:
                out.append((run[0]["day"], run[-1]["day"], len(run)))
            run = [d] if ok else []
        prev = day
    if len(run) >= need:
        out.append((run[0]["day"], run[-1]["day"], len(run)))
    return out


def earn(days, today):
    """All badges from the daily table: [{"day", "low", "high", "avg", "sun", "rain", "snow", "lying"}],
    oldest first, today's (so far) last if there is one. Returns {"earned": [...newest first],
    "next": [...], "groups": [...]}."""
    days = sorted((d for d in days if d.get("day")), key=lambda d: d["day"])
    out = []
    temps = [d for d in days if d.get("low") is not None and d.get("high") is not None]

    # ---- calendar years: warm things, and the extremes of each year ----
    years = sorted({d["day"][:4] for d in temps})
    for y in years:
        yd = [d for d in temps if d["day"][:4] == y]
        g = y
        hi = max(yd, key=lambda d: d["high"])
        lo = min(yd, key=lambda d: d["low"])
        if len(yd) >= 7:
            _badge(out, today, f"warmest-{y}", "🌡️", f"Warmest day of {y}" + (" so far" if y == str(today.year) else ""),
                   f"{hi['high']:.1f}°C on {_day(hi['day'])}.", hi["day"], g, hi["high"])
            _badge(out, today, f"coldest-{y}", "🥶", f"Coldest night of {y}" + (" so far" if y == str(today.year) else ""),
                   f"{lo['low']:.1f}°C on {_day(lo['day'])}.", lo["day"], g, lo["low"])
        for limit, icon, name in ((20, "😎", "First 20°C day"), (25, "☀️", "First summer day (25°C)"), (30, "🔥", "First 30°C scorcher")):
            first = next((d for d in yd if d["high"] >= limit), None)
            if first:
                _badge(out, today, f"first{limit}-{y}", icon, f"{name} of {y}", f"{first['high']:.1f}°C on {_day(first['day'])}.",
                       first["day"], g, first["high"])
        for a, b, n in _runs(yd, lambda d: d["high"] >= 25, 3)[:3]:
            _badge(out, today, f"heatwave-{a}", "🥵", "Heatwave", f"{n} days in a row at 25°C or more, {_day(a)} to {_day(b)}.", b, g, n, "days")
        trop = next((d for d in yd if d["low"] >= 20), None)
        if trop:
            _badge(out, today, f"tropical-{y}", "🌴", f"Tropical night of {y}", f"It didn't drop below {trop['low']:.1f}°C on {_day(trop['day'])}.",
                   trop["day"], g, trop["low"])
        swing = max(yd, key=lambda d: d["high"] - d["low"])
        if swing["high"] - swing["low"] >= 15:
            _badge(out, today, f"swing-{y}", "🎢", f"Rollercoaster day of {y}",
                   f"From {swing['low']:.1f}°C to {swing['high']:.1f}°C on {_day(swing['day'])}: a {swing['high'] - swing['low']:.1f}° swing.",
                   swing["day"], g, round(swing["high"] - swing["low"], 1), "°")

    # Sunshine and rain (camera), by calendar year.
    seen = [d for d in days if d.get("sun") is not None or d.get("rain") is not None]
    for y in sorted({d["day"][:4] for d in seen}):
        yd = [d for d in seen if d["day"][:4] == y]
        sunny = max(yd, key=lambda d: d.get("sun") or 0)
        if (sunny.get("sun") or 0) >= 120:
            h, m = divmod(int(sunny["sun"]), 60)
            _badge(out, today, f"sunniest-{y}", "🌞", f"Sunniest day of {y}" + (" so far" if y == str(today.year) else ""),
                   f"{h}h {m:02d}m of sunshine on {_day(sunny['day'])}.", sunny["day"], y, sunny["sun"], "min")
        wet = max(yd, key=lambda d: d.get("rain") or 0)
        if (wet.get("rain") or 0) >= 120:
            h, m = divmod(int(wet["rain"]), 60)
            _badge(out, today, f"wettest-{y}", "🌧️", f"Wettest day of {y}" + (" so far" if y == str(today.year) else ""),
                   f"Rain seen for {h}h {m:02d}m on {_day(wet['day'])}.", wet["day"], y, wet["rain"], "min")
        dry = _runs(yd, lambda d: (d.get("rain") or 0) < 10 and (d.get("snow") or 0) < 10, 7)
        if dry:
            a, b, n = max(dry, key=lambda r: r[2])
            _badge(out, today, f"dry-{y}", "🏜️", f"Longest dry spell of {y}" if n < 14 else f"Dry fortnight of {y}",
                   f"{n} days in a row with no rain seen, {_day(a)} to {_day(b)}.", b, y, n, "days")
        soggy = _runs(yd, lambda d: (d.get("rain") or 0) >= 10, 5)
        if soggy:
            a, b, n = max(soggy, key=lambda r: r[2])
            _badge(out, today, f"soggy-{y}", "☔", f"Soggy spell of {y}", f"Rain seen {n} days in a row, {_day(a)} to {_day(b)}.", b, y, n, "days")

    # ---- winters: frost and snow ----
    winters = sorted({winter_of(_d(d["day"])) for d in days})
    for w in winters:
        wd = [d for d in days if winter_of(_d(d["day"])) == w]
        wt = [d for d in wd if d.get("low") is not None]
        g = f"Winter {w}"
        first = next((d for d in wt if d["low"] < FROST), None)
        if first:
            _badge(out, today, f"firstfrost-{w}", "❄️", f"First frost of winter {w}", f"{first['low']:.1f}°C on {_day(first['day'])}.",
                   first["day"], g, first["low"])
        hard = next((d for d in wt if d["low"] <= HARD_FROST), None)
        if hard:
            _badge(out, today, f"hardfrost-{w}", "🧊", f"First hard frost of winter {w}", f"Down to {hard['low']:.1f}°C on {_day(hard['day'])}.",
                   hard["day"], g, hard["low"])
        ice = next((d for d in wt if d.get("high") is not None and d["high"] < FROST), None)
        if ice:
            _badge(out, today, f"iceday-{w}", "🥶", f"Ice day, winter {w}", f"It stayed below freezing all day on {_day(ice['day'])} (high {ice['high']:.1f}°C).",
                   ice["day"], g, ice["high"])
        streak = _runs(wt, lambda d: d["low"] < FROST, 5)
        if streak:
            a, b, n = max(streak, key=lambda r: r[2])
            _badge(out, today, f"froststreak-{w}", "⛄", f"Frosty run, winter {w}", f"{n} frosty nights in a row, {_day(a)} to {_day(b)}.", b, g, n, "nights")
        snow = next((d for d in wd if (d.get("snow") or 0) >= 10), None)
        if snow:
            _badge(out, today, f"firstsnow-{w}", "🌨️", f"First snow of winter {w}", f"Snow seen falling on {_day(snow['day'])}.", snow["day"], g)
        lying = next((d for d in wd if (d.get("lying") or 0) >= 60), None)
        if lying:
            _badge(out, today, f"snowlying-{w}", "☃️", f"Snow on the ground, winter {w}", f"Snow lying on {_day(lying['day'])}.", lying["day"], g)
        # Last frost of spring, once spring is over (from 1 June).
        end_year = int(w[:4]) + 1
        if today >= datetime.date(end_year, 6, 1):
            spring = [d for d in wt if d["day"][:4] == str(end_year) and d["low"] < FROST]
            if spring:
                last = spring[-1]
                _badge(out, today, f"lastfrost-{w}", "🌱", f"Last frost of spring {end_year}", f"{last['low']:.1f}°C on {_day(last['day'])}. Safe to plant out after that.",
                       last["day"], g, last["low"])

    # ---- all time ----
    if len(temps) >= 30:
        hi = max(temps, key=lambda d: d["high"])
        lo = min(temps, key=lambda d: d["low"])
        _badge(out, today, "record-high", "🏆", "Record high", f"{hi['high']:.1f}°C on {_day(hi['day'])}, the warmest since the log began.",
               hi["day"], "All time", hi["high"])
        _badge(out, today, "record-low", "🏆", "Record low", f"{lo['low']:.1f}°C on {_day(lo['day'])}, the coldest since the log began.",
               lo["day"], "All time", lo["low"])
    logged = [d for d in days if d.get("low") is not None or d.get("sun") is not None]
    for n, icon, name in ((30, "📅", "A month of weather"), (100, "💯", "100 days of weather"), (365, "🎂", "A whole year of weather"),
                          (730, "🎂", "Two years of weather"), (1000, "🏅", "1,000 days of weather")):
        if len(logged) >= n:
            _badge(out, today, f"logged-{n}", icon, name, f"The station has logged {n:,} days (since {_day(logged[0]['day'])}).",
                   logged[n - 1]["day"], "All time", n, "days")

    out.sort(key=lambda b: (b["day"], b["id"]), reverse=True)

    # ---- still to come this year / winter ----
    nxt = []
    y = str(today.year)
    have = {b["id"] for b in out}
    yd = [d for d in temps if d["day"][:4] == y]
    if yd:
        warm = max(d["high"] for d in yd)
        for limit, icon, name in ((20, "😎", "First 20°C day"), (25, "☀️", "First summer day (25°C)")):
            if f"first{limit}-{y}" not in have:
                nxt.append({"id": f"first{limit}-{y}", "icon": icon, "title": f"{name} of {y}",
                            "text": f"Warmest so far this year: {warm:.1f}°C.", "progress": max(0, min(1, warm / limit))})
                break
    w = winter_of(today)
    wt = [d for d in temps if winter_of(_d(d["day"])) == w]
    if wt and (today.month >= 9 or today.month <= 4):
        cold = min(d["low"] for d in wt)
        if f"firstfrost-{w}" not in have:
            nxt.append({"id": f"firstfrost-{w}", "icon": "❄️", "title": f"First frost of winter {w}",
                        "text": f"Coldest so far this winter: {cold:.1f}°C.", "progress": max(0, min(1, (12 - cold) / 12))})
        elif f"hardfrost-{w}" not in have:
            nxt.append({"id": f"hardfrost-{w}", "icon": "🧊", "title": f"First hard frost of winter {w}",
                        "text": f"Coldest so far this winter: {cold:.1f}°C (needs {HARD_FROST:.0f}°C).",
                        "progress": max(0, min(1, cold / HARD_FROST)) if cold < 0 else 0})
        if f"firstsnow-{w}" not in have:
            nxt.append({"id": f"firstsnow-{w}", "icon": "🌨️", "title": f"First snow of winter {w}",
                        "text": "The camera hasn't seen any snow fall yet this winter.", "progress": 0})
    for n, icon, name in ((100, "💯", "100 days of weather"), (365, "🎂", "A whole year of weather"), (1000, "🏅", "1,000 days of weather")):
        if 0 < len(logged) < n:
            nxt.append({"id": f"logged-{n}", "icon": icon, "title": name, "text": f"{len(logged)} days logged, {n - len(logged)} to go.",
                        "progress": len(logged) / n})
            break

    groups = []
    for b in out:
        if b["group"] not in groups:
            groups.append(b["group"])
    return {"earned": out, "next": nxt, "groups": groups, "count": len(out),
            "new": sum(1 for b in out if b["new"])}


class Badges:
    """Gathers the kept-for-good days from the weather logs and works out the badges (cached)."""
    def __init__(self, hub, now=datetime.datetime.now):
        self.hub = hub
        self.now = now
        self._cache = (0.0, None)
        self._lock = threading.Lock()

    def days(self):
        today = self.now().date()
        by = {}
        w = getattr(self.hub, "weather", None)
        if w is not None:
            try:
                sensors = w.sensors()
                if sensors:
                    dev = sensors[0]["id"]
                    rows = [d for d in w._stored(dev) if d["low"] is not None]
                    t = w.day_of(dev, today)
                    if t and t.get("low") is not None:
                        rows.append(t)
                    for d in rows:
                        by.setdefault(d["day"], {"day": d["day"]}).update(
                            {"low": d["low"], "high": d["high"], "avg": d.get("avg")})
            except Exception:
                log.exception("Couldn't read the temperature days for badges")
        dl = getattr(self.hub, "daylight", None)
        if dl is not None:
            try:
                first = dl._first_day()
                if first is not None:
                    stored = dl._stored(first)
                    n = self.now()
                    stored[today.isoformat()] = dl.summarise(today, upto=n.hour * 60 + n.minute)
                    for k, d in stored.items():
                        if d:
                            by.setdefault(k, {"day": k}).update(
                                {"sun": d.get("sun"), "rain": d.get("rain"), "snow": d.get("snow"), "lying": d.get("lying")})
            except Exception:
                log.exception("Couldn't read the daylight days for badges")
        return [by[k] for k in sorted(by)]

    def summary(self):
        with self._lock:
            at, data = self._cache
            if data is not None and time.monotonic() - at < CACHE_SECONDS:
                return data
            data = earn(self.days(), self.now().date())
            self._cache = (time.monotonic(), data)
            return data

    def public(self):
        s = self.summary()
        return {"earned": s["earned"][:40], "next": s["next"], "count": s["count"], "new": s["new"]}


def add_routes(app, hub):
    import asyncio

    @app.get("/api/badges")
    async def get_badges():
        return await asyncio.to_thread(hub.badges.summary)
