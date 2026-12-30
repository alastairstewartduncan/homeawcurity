"""More from the weather log: the garden against the Met Office, a rain gauge from the camera,
garden jobs, weather warnings spoken on Alexa, and "on this day".

- Compare with the Met Office. Each time Your area (area.py) fetches the hourly forecast for your
  spot, a copy is kept here (stats/wxmore.db, 40 days). Each finished day, the forecast made the
  evening before (the one nearest 6 pm) is set against what the garden sensor really measured, and
  against what the camera saw (rain or not); that row is kept for good, so "how often was the
  forecast right" builds up over the months. With a free Met Office DataHub Land Observations key
  (it can be the same as the forecast key), the nearest official weather station's hourly readings
  are added alongside: temperature, humidity, wind, pressure and what the weather was doing.
- Rain gauge. The camera can't weigh rain, so this counts minutes of rain seen falling
  (daylight.py, sky.py): per day, per month, dry spells and wet spells, and when in the day it rains.
- Garden jobs. Plain rules from the garden sensor, the camera's rain log and the Met Office forecast:
  when to water, mow, cover plants, grit the path, tie things down, hang washing out or plant out.
- Weather warnings by voice. Met Office warnings, frost tonight, gales and the first snow of the
  winter are spoken on an Echo through a saved Voice Monkey announce link (Smart home), once each,
  and never in the quiet hours (they wait until morning if they still matter).
- On this day: the same date a year ago (and every year back the log goes), else a month and a week
  ago, for the Weather tab and the website.

Settings in config.json under "wx_more". Nothing here sends anything about you anywhere: the
station lookup sends only the spot area.py already uses (rounded to about 100 m).
"""
import datetime
import json
import logging
import os
import sqlite3
import threading
import time
import urllib.parse

log = logging.getLogger("camhub.wxinsights")

OBS_URL = "https://data.hub.api.metoffice.gov.uk/observation-land/1/"
OBS_PAGE = "https://datahub.metoffice.gov.uk/"
KNOTS_TO_MPH = 1.15078
TICK = 120
OBS_EVERY = 3600
FC_KEEP_DAYS = 40
OBS_KEEP_DAYS = 400
RAIN_DAY = 10           # minutes of rain seen before a day counts as wet (as daylight.py's stats)
CLOSE = 2.0             # a forecast temperature within this many degrees counts as right
FROST_HOUR = 16         # the spoken frost warning goes from this hour (as area.py's)

DEFAULTS = {
    "obs_key": "", "compare": True,
    "voice": False, "speaker": "", "warnings": True, "frost": True, "frost_below": 1.0,
    "storm": True, "gust_mph": 45, "snow": True, "quiet_from": "21:30", "quiet_to": "07:30",
    "jobs": True,
}
SECRETS = ("obs_key",)

SCHEMA = """
CREATE TABLE IF NOT EXISTS fc (made INTEGER NOT NULL, target INTEGER NOT NULL, temp REAL, low REAL, rain REAL,
  gust REAL, code INTEGER, PRIMARY KEY (made, target));
CREATE TABLE IF NOT EXISTS obs (t INTEGER PRIMARY KEY, temp REAL, hum REAL, wind REAL, gust REAL, mslp REAL,
  code INTEGER, vis REAL);
CREATE TABLE IF NOT EXISTS acc (day TEXT PRIMARY KEY, fc_high REAL, fc_low REAL, fc_rain REAL, fc_code INTEGER,
  made TEXT, high REAL, low REAL, rain INTEGER, st_high REAL, st_low REAL);
"""

# Met Office weather codes (forecast "significantWeatherCode" and station "weather_code").
CODES = {
    0: "Clear", 1: "Sunny", 2: "Partly cloudy", 3: "Partly cloudy", 5: "Mist", 6: "Fog", 7: "Cloudy",
    8: "Overcast", 9: "Light showers", 10: "Light showers", 11: "Drizzle", 12: "Light rain",
    13: "Heavy showers", 14: "Heavy showers", 15: "Heavy rain", 16: "Sleet showers", 17: "Sleet showers",
    18: "Sleet", 19: "Hail showers", 20: "Hail showers", 21: "Hail", 22: "Light snow showers",
    23: "Light snow showers", 24: "Light snow", 25: "Heavy snow showers", 26: "Heavy snow showers",
    27: "Heavy snow", 28: "Thundery showers", 29: "Thundery showers", 30: "Thunder",
}


def code_words(c):
    try:
        return CODES.get(int(c), "")
    except (TypeError, ValueError):
        return ""


def wet_code(c):
    try:
        return int(c) >= 9
    except (TypeError, ValueError):
        return False


def _r(v, places=1):
    return None if v is None else round(float(v), places)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _hm(minutes):
    h, m = divmod(int(round(minutes or 0)), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def _hhmm_to_min(s, default):
    try:
        a, b = str(s).split(":")
        return int(a) % 24 * 60 + int(b) % 60
    except (ValueError, AttributeError):
        return default


def _num(body, key, lo, hi, what):
    try:
        v = float(body[key])
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number")
    return max(lo, min(hi, v))


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    for k in ("compare", "voice", "warnings", "frost", "storm", "snow", "jobs"):
        if k in body:
            out[k] = bool(body[k])
    if "obs_key" in body and body["obs_key"] is not None:
        key = str(body["obs_key"]).strip()
        if key != "********":
            if any(c.isspace() for c in key) or len(key) > 4000:
                raise ValueError("That doesn't look like a Met Office key")
            out["obs_key"] = key
    if "speaker" in body:
        out["speaker"] = str(body.get("speaker") or "")[:80]
    if "frost_below" in body:
        out["frost_below"] = round(_num(body, "frost_below", -10, 10, "The frost temperature"), 1)
    if "gust_mph" in body:
        out["gust_mph"] = int(_num(body, "gust_mph", 20, 100, "The gust speed"))
    for k in ("quiet_from", "quiet_to"):
        if k in body:
            v = str(body[k] or "").strip()
            m = _hhmm_to_min(v, None)
            if m is None:
                raise ValueError("Quiet hours are times like 21:30")
            out[k] = f"{m // 60:02d}:{m % 60:02d}"
    return out


def in_quiet(now, start, end):
    """Is `now` (a datetime) inside the quiet hours start..end ("HH:MM", may wrap midnight)?"""
    a, b = _hhmm_to_min(start, 21 * 60 + 30), _hhmm_to_min(end, 7 * 60 + 30)
    m = now.hour * 60 + now.minute
    if a == b:
        return False
    return a <= m < b if a < b else (m >= a or m < b)


# ---- the Met Office station ---------------------------------------------------------------

def parse_nearest(d):
    """The nearest-station answer -> {"geohash", "name"}. Accepts a list, or a dict holding one."""
    items = d if isinstance(d, list) else (d or {}).get("features") or (d or {}).get("data") or [d]
    for it in items or []:
        if not isinstance(it, dict):
            continue
        p = it.get("properties") if isinstance(it.get("properties"), dict) else it
        gh = p.get("geohash") or p.get("geoHash")
        if gh:
            name = p.get("area") or p.get("name") or p.get("site_name") or p.get("region") or ""
            return {"geohash": str(gh)[:12], "name": str(name)[:60], "region": str(p.get("region") or "")[:60]}
    return None


def parse_obs(d):
    """Hourly observations -> [{"t", "temp", "hum", "wind" (mph), "gust" (mph), "mslp", "code", "vis"}]."""
    items = d if isinstance(d, list) else (d or {}).get("observations") or (d or {}).get("data") or []
    out = []
    for o in items:
        if not isinstance(o, dict):
            continue
        when = o.get("datetime") or o.get("time") or o.get("date_time")
        try:
            t = datetime.datetime.fromisoformat(str(when).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            continue

        def f(k, scale=1.0):
            v = o.get(k)
            try:
                return None if v is None or v == "" else round(float(v) * scale, 1)
            except (TypeError, ValueError):
                return None
        code = o.get("weather_code")
        try:
            code = None if code is None or code == "" else int(code)
        except (TypeError, ValueError):
            code = None
        out.append({"t": int(t.timestamp()), "temp": f("temperature"), "hum": f("humidity"),
                    "wind": f("wind_speed", KNOTS_TO_MPH), "gust": f("wind_gust", KNOTS_TO_MPH),
                    "mslp": f("mslp"), "code": code, "vis": f("visibility")})
    return sorted(out, key=lambda x: x["t"])


# ---- forecast accuracy --------------------------------------------------------------------

def day_ahead(snapshots, day):
    """From {made: [hours]} pick the forecast made the evening before `day` (nearest 18:00, made
    between noon the day before and midnight) and boil it down to that day's high, low and rain
    chance. None if no snapshot covers most of the day."""
    eve = datetime.datetime.combine(day - datetime.timedelta(days=1), datetime.time(18))
    lo = int(datetime.datetime.combine(day - datetime.timedelta(days=1), datetime.time(12)).timestamp())
    hi = int(datetime.datetime.combine(day, datetime.time()).timestamp())
    cands = [m for m in snapshots if lo <= m < hi]
    if not cands:
        return None
    made = min(cands, key=lambda m: abs(m - eve.timestamp()))
    a, b = hi, hi + 86400
    hours = [h for h in snapshots[made] if a <= h["target"] < b]
    if len(hours) < 18:
        return None
    temps = [h["temp"] for h in hours if h["temp"] is not None]
    lows = [h["low"] if h["low"] is not None else h["temp"] for h in hours]
    lows = [x for x in lows if x is not None]
    rains = [h["rain"] for h in hours if h["rain"] is not None]
    codes = [h["code"] for h in hours if h["code"] is not None]
    if not temps:
        return None
    return {"high": max(temps), "low": min(lows) if lows else min(temps),
            "rain": max(rains) if rains else None,
            "code": max(codes, key=lambda c: (wet_code(c), c)) if codes else None,
            "made": datetime.datetime.fromtimestamp(made).isoformat(timespec="minutes")}


def accuracy(rows):
    """rows: acc rows (dicts) with fc_* and garden high/low/rain. Scores for the page."""
    t = [r for r in rows if r.get("fc_high") is not None and r.get("high") is not None and r.get("low") is not None]
    if not t:
        return None
    eh = [r["fc_high"] - r["high"] for r in t]
    el = [r["fc_low"] - r["low"] for r in t if r.get("fc_low") is not None]
    right = sum(1 for r in t if abs(r["fc_high"] - r["high"]) <= CLOSE and
                (r.get("fc_low") is None or abs(r["fc_low"] - r["low"]) <= CLOSE))
    rn = [r for r in rows if r.get("fc_rain") is not None and r.get("rain") is not None]
    rain_right = sum(1 for r in rn if (r["fc_rain"] >= 50) == (r["rain"] >= RAIN_DAY))
    st = [r for r in rows if r.get("st_high") is not None and r.get("high") is not None]
    out = {"days": len(t), "right": right, "right_pct": round(100 * right / len(t)),
           "high_error": _r(_mean(abs(x) for x in eh)), "low_error": _r(_mean(abs(x) for x in el)) if el else None,
           "high_bias": _r(_mean(eh)), "low_bias": _r(_mean(el)) if el else None,
           "rain_days": len(rn), "rain_right": rain_right,
           "rain_pct": round(100 * rain_right / len(rn)) if rn else None,
           "vs_station_high": _r(_mean(r["high"] - r["st_high"] for r in st)) if st else None,
           "vs_station_low": _r(_mean(r["low"] - r["st_low"] for r in st if r.get("st_low") is not None)) if st else None}
    words = []
    if out["right_pct"] is not None:
        words.append(f"The day-ahead forecast got the high and low within {CLOSE:.0f}° on {right} of {len(t)} days ({out['right_pct']}%).")
    b = out["high_bias"]
    if b is not None and abs(b) >= 0.8:
        words.append(f"It usually puts the high {abs(b):.1f}° too {'warm' if b > 0 else 'cold'} for your garden.")
    b = out["low_bias"]
    if b is not None and abs(b) >= 0.8:
        words.append(f"Your nights run {abs(b):.1f}° {'colder' if b > 0 else 'milder'} than it says.")
    if out["rain_pct"] is not None and len(rn) >= 3:
        words.append(f"Rain or dry was right on {rain_right} of {len(rn)} days ({out['rain_pct']}%).")
    v = out["vs_station_low"]
    if v is not None and abs(v) >= 0.8:
        words.append(f"Nights in the garden are {abs(v):.1f}° {'milder' if v > 0 else 'colder'} than at the weather station.")
    out["words"] = words
    return out


# ---- rain gauge ---------------------------------------------------------------------------

def rain_gauge(days, today, hours=None):
    """days: [{"day", "rain", "snow", "seen"?}] oldest first, today last if logged.
    -> per day, month totals, dry and wet spells, the wettest day, and rain by hour."""
    if not days:
        return None
    by = {d["day"]: d for d in days}
    first = datetime.date.fromisoformat(days[0]["day"])
    # Spells, walking every day from the first (days not logged break a spell).
    spells, cur = [], None
    d = first
    while d <= today:
        r = by.get(d.isoformat())
        kind = None if r is None else ("wet" if (r.get("rain") or 0) + (r.get("snow") or 0) >= RAIN_DAY else "dry")
        if d == today and kind == "dry":
            kind = "dry"   # a dry morning still counts towards a dry spell
        if cur and kind == cur["kind"]:
            cur["days"] += 1
            cur["to"] = d.isoformat()
        else:
            if cur:
                spells.append(cur)
            cur = {"kind": kind, "from": d.isoformat(), "to": d.isoformat(), "days": 1} if kind else None
        d += datetime.timedelta(days=1)
    if cur:
        spells.append(cur)
    now_spell = spells[-1] if spells and spells[-1]["to"] == today.isoformat() else None
    year = str(today.year)
    dry = [s for s in spells if s["kind"] == "dry"]
    wet = [s for s in spells if s["kind"] == "wet"]
    longest_dry = max(dry, key=lambda s: (s["days"], s["to"])) if dry else None
    longest_wet = max(wet, key=lambda s: (s["days"], s["to"])) if wet else None
    dry_year = max((s for s in dry if s["to"][:4] == year), key=lambda s: s["days"], default=None)
    months = {}
    for r in days:
        m = months.setdefault(r["day"][:7], {"month": r["day"][:7], "rain": 0, "snow": 0, "wet_days": 0, "days": 0})
        m["rain"] += r.get("rain") or 0
        m["snow"] += r.get("snow") or 0
        m["days"] += 1
        if (r.get("rain") or 0) + (r.get("snow") or 0) >= RAIN_DAY:
            m["wet_days"] += 1
    wettest = max(days, key=lambda r: r.get("rain") or 0)
    last_rain = next((r["day"] for r in reversed(days) if (r.get("rain") or 0) >= RAIN_DAY), None)
    out = {"days": [{"day": r["day"], "rain": r.get("rain") or 0, "snow": r.get("snow") or 0} for r in days[-60:]],
           "months": [months[k] for k in sorted(months)][-12:],
           "now": now_spell, "longest_dry": longest_dry, "longest_wet": longest_wet, "dry_this_year": dry_year,
           "wettest": {"day": wettest["day"], "rain": wettest.get("rain") or 0} if (wettest.get("rain") or 0) else None,
           "last_rain": last_rain, "hours": hours or [],
           "this_month": months.get(today.isoformat()[:7])}
    words = []
    if now_spell and now_spell["kind"] == "dry" and now_spell["days"] >= 2:
        words.append(f"{now_spell['days']} dry days in a row.")
    elif now_spell and now_spell["kind"] == "wet" and now_spell["days"] >= 2:
        words.append(f"Rain seen {now_spell['days']} days running.")
    tm = out["this_month"]
    if tm:
        words.append(f"This month so far: {_hm(tm['rain'])} of rain on {tm['wet_days']} day{'s' if tm['wet_days'] != 1 else ''}.")
    if longest_dry and longest_dry["days"] >= 3:
        words.append(f"Longest dry spell in the log: {longest_dry['days']} days, to {longest_dry['to']}.")
    out["words"] = words
    return out


# ---- garden jobs --------------------------------------------------------------------------

def garden_jobs(c, now):
    """c: what we know (any key may be missing):
      temp, hum: garden now; today_low, today_high; recent: last 14 finished days [{low, high, avg}];
      dry_days: days since rain was seen; rain_12h: minutes of rain seen in the last 12 hours;
      fc: next 24 hours [{"time" (aware iso), "temp", "low", "rain", "gust"}]; frost: {"low", "at"} tonight;
      sunset "HH:MM"; light (bool); lying (snow lying now).
    -> [{"id", "title", "state" (do/wait/go/no), "text"}], most urgent first."""
    jobs = []
    fc = c.get("fc") or []
    nowu = datetime.datetime.now(datetime.timezone.utc)

    def within(hours):
        out = []
        for h in fc:
            try:
                t = datetime.datetime.fromisoformat(h["time"])
            except (KeyError, ValueError, TypeError):
                continue
            if t.tzinfo is None:
                t = t.replace(tzinfo=datetime.timezone.utc)
            if nowu - datetime.timedelta(hours=1) <= t <= nowu + datetime.timedelta(hours=hours):
                out.append((t, h))
        return out

    def at(t):
        return t.astimezone().strftime("%H:%M")

    def rain_due(hours, pct=50):
        for t, h in within(hours):
            if (h.get("rain") or 0) >= pct:
                return t, h["rain"]
        return None

    recent = [d for d in c.get("recent") or [] if d.get("avg") is not None]
    week = recent[-7:]
    avg7 = _mean(d["avg"] for d in week)
    high3 = _mean(d["high"] for d in recent[-3:] if d.get("high") is not None)
    month = now.month
    sunset = c.get("sunset")
    hum, temp = c.get("hum"), c.get("temp")
    rain12 = c.get("rain_12h") or 0
    dry = c.get("dry_days")
    light = c.get("light")

    # Frost tonight: cover plants.
    fr = c.get("frost")
    if fr and fr.get("low") is not None and fr["low"] < (c.get("frost_below") if c.get("frost_below") is not None else 1.0):
        jobs.append({"id": "frost", "title": "Cover tender plants", "state": "do",
                     "text": f"Frost likely tonight, down to {fr['low']:.0f}°C around {fr.get('at') or 'dawn'}. Fleece tender plants, "
                             f"move pots against the house and bring in anything that can freeze{' before sunset at ' + sunset if sunset else ''}."})
        if rain12 >= RAIN_DAY or (hum or 0) >= 90:
            jobs.append({"id": "grit", "title": "Grit the path", "state": "do",
                         "text": "It's been wet and it's going below freezing, so paths and the drive could turn icy by morning."})
    elif not fc and recent[-2:] and all(d.get("low") is not None and d["low"] < 0 for d in recent[-2:]) \
            and c.get("today_high") is not None and c["today_high"] < 5:
        jobs.append({"id": "frost", "title": "Cover tender plants", "state": "do",
                     "text": "The last two nights went below freezing and today stayed cold, so expect another frost."})

    # Wind.
    gusts = [(t, h["gust"]) for t, h in within(24) if h.get("gust") is not None]
    if gusts:
        t, g = max(gusts, key=lambda x: x[1])
        if g >= 40:
            jobs.append({"id": "wind", "title": "Tie things down", "state": "do",
                         "text": f"Gusts up to {g:.0f} mph around {at(t)}. Secure the trampoline, garden furniture, bins and the greenhouse door."})
        elif g >= 30:
            jobs.append({"id": "wind", "title": "Breezy", "state": "wait",
                         "text": f"Gusts up to {g:.0f} mph around {at(t)}: stake tall plants and leave spraying or bonfires for another day."})

    # Snow lying.
    if c.get("lying"):
        jobs.append({"id": "snow", "title": "Knock snow off", "state": "do",
                     "text": "Snow is lying. Brush it off hedges, shrubs and the greenhouse roof before the weight snaps branches."})

    # Heat.
    hot = [(t, h["temp"]) for t, h in within(24) if h.get("temp") is not None and h["temp"] >= 27]
    if hot:
        jobs.append({"id": "heat", "title": "Shade and water early", "state": "do",
                     "text": f"Up to {max(x for _, x in hot):.0f}°C on the way. Water first thing, shade seedlings and give pets and birds water."})

    # Watering, in the growing season.
    growing = (avg7 is not None and avg7 >= 6) or 4 <= month <= 9
    if growing and (high3 is not None and high3 >= 12 or 5 <= month <= 8):
        due = rain_due(24, 60)
        if due:
            jobs.append({"id": "water", "title": "Watering", "state": "wait",
                         "text": f"Rain is due ({due[1]:.0f}% chance around {at(due[0])}), so leave the watering can."})
        elif dry is not None and ((dry >= 3 and (high3 or 0) >= 18) or (dry >= 5 and (high3 or 0) >= 12)):
            jobs.append({"id": "water", "title": "Water this evening", "state": "do",
                         "text": f"{dry} dry days with highs around {high3:.0f}°C. Pots, baskets and new plants first, in the evening so less is lost."})
        elif dry is not None:
            jobs.append({"id": "water", "title": "Watering", "state": "no",
                         "text": "No need yet: rain was seen " + ("today." if dry == 0 else f"{dry} day{'s' if dry != 1 else ''} ago.")})

    # Mowing.
    if avg7 is not None and avg7 < 6 and not (4 <= month <= 9):
        jobs.append({"id": "mow", "title": "Mowing", "state": "no",
                     "text": f"Grass barely grows below about 6°C (it's averaged {avg7:.0f}°C this week), so the mower can stay away."})
    elif avg7 is not None or 3 <= month <= 10:
        why = None
        if c.get("today_low") is not None and c["today_low"] < 0 and now.hour < 12:
            why = "There was frost this morning; walking on frozen grass browns it. Leave it until it has thawed."
        elif rain12 >= RAIN_DAY:
            why = f"Rain seen in the last 12 hours ({_hm(rain12)}), so the grass will be wet and clump."
        elif hum is not None and hum >= 90:
            why = f"It's very damp ({hum:.0f}% humidity): the grass won't be dry."
        else:
            due = rain_due(6, 50)
            if due:
                why = f"Rain is due around {at(due[0])}."
        if why:
            jobs.append({"id": "mow", "title": "Mowing", "state": "wait", "text": why})
        elif light is False or now.hour >= 19:
            jobs.append({"id": "mow", "title": "Mow tomorrow", "state": "go", "text": "Dry enough, but it's getting dark. Tomorrow, if it stays dry."})
        else:
            jobs.append({"id": "mow", "title": "Good day to mow", "state": "go",
                         "text": "The grass should be dry and no rain is due for the next few hours."})

    # Washing line.
    if light is not False and 7 <= now.hour < 15:
        due = rain_due(6, 30)
        if not due and (hum is None or hum < 80) and (temp is None or temp >= 7):
            jobs.append({"id": "washing", "title": "Good drying day", "state": "go",
                         "text": "Dry for the next few hours" + (f", {temp:.0f}°C and {hum:.0f}% humidity." if temp is not None and hum is not None else ".")})
        elif due:
            jobs.append({"id": "washing", "title": "Washing line", "state": "no",
                         "text": f"Rain likely around {at(due[0])}: dry it indoors."})

    # Planting out tender plants in spring.
    if 4 <= month <= 6:
        lows = [d["low"] for d in recent[-7:] if d.get("low") is not None]
        cold = min(lows) if lows else None
        if fr and fr.get("low") is not None and fr["low"] < 3:
            jobs.append({"id": "plant", "title": "Planting out", "state": "wait", "text": "Still frosty at night: keep tender plants under cover."})
        elif cold is not None and cold >= 5:
            jobs.append({"id": "plant", "title": "Safe to plant out", "state": "go",
                         "text": f"Every night this week stayed above 5°C (lowest {cold:.1f}°C): tender plants can go out."})
        elif cold is not None:
            jobs.append({"id": "plant", "title": "Planting out", "state": "wait",
                         "text": f"It went down to {cold:.1f}°C this week. Wait for a week of nights above 5°C."})

    order = {"do": 0, "wait": 1, "go": 2, "no": 3}
    jobs.sort(key=lambda j: order[j["state"]])
    return jobs


# ---- on this day --------------------------------------------------------------------------

def _back(today, years=0, days=0):
    if years:
        try:
            return today.replace(year=today.year - years)
        except ValueError:      # 29 February
            return today.replace(year=today.year - years, day=28)
    return today - datetime.timedelta(days=days)


def on_this_day(today, garden, light, noise=None, now_day=None):
    """garden/light/noise: {iso day: row}. -> {"years": [...], "looking_back": [...], "record": ...}."""
    def row(d, label, kind):
        k = d.isoformat()
        g, L, n = garden.get(k) or {}, light.get(k) or {}, (noise or {}).get(k) or {}
        if not g and not L:
            return None
        out = {"day": k, "label": label, "kind": kind, "low": g.get("low"), "high": g.get("high"), "avg": g.get("avg"),
               "sun": L.get("sun"), "rain": L.get("rain"), "snow": L.get("snow"), "lying": L.get("lying"),
               "noise": n.get("avg")}
        words = []
        if (L.get("snow") or 0) >= RAIN_DAY or (L.get("lying") or 0) >= 60:
            words.append("snowy")
        if (L.get("rain") or 0) >= 60:
            words.append("wet")
        elif (L.get("rain") or 0) >= RAIN_DAY:
            words.append("showery")
        if (L.get("sun") or 0) >= 180:
            words.append("sunny")
        if g.get("low") is not None and g["low"] < 0:
            words.append("frosty")
        out["words"] = ", ".join(words).capitalize() if words else ("Dry and grey" if L else "")
        if now_day and now_day.get("high") is not None and g.get("high") is not None:
            out["vs_today"] = _r(now_day["high"] - g["high"])
        return out

    years = []
    for y in range(1, 30):
        d = _back(today, years=y)
        r = row(d, "A year ago" if y == 1 else f"{y} years ago", "year")
        if r:
            years.append(r)
    back = []
    if not years:
        for days, label in ((7, "A week ago"), (30, "A month ago")):
            r = row(_back(today, days=days), label, "back")
            if r:
                back.append(r)
    record = None
    highs = [r for r in years if r.get("high") is not None]
    if len(highs) >= 2:
        w = max(highs, key=lambda r: r["high"])
        c = min((r for r in years if r.get("low") is not None), key=lambda r: r["low"], default=None)
        record = {"warmest": {"day": w["day"], "high": w["high"]},
                  "coldest": {"day": c["day"], "low": c["low"]} if c else None}
    first = min(list(garden) + list(light), default=None)
    out = {"today": today.isoformat(), "years": years, "looking_back": back, "record": record,
           "first": first}
    if not years and first:
        try:
            out["first_anniversary"] = _back(datetime.date.fromisoformat(first), years=-1).isoformat()
        except ValueError:
            pass
    return out


# ---- the service --------------------------------------------------------------------------

class WeatherMore:
    def __init__(self, hub, folder=None, now=None, clock=time.time, opener=None, speak=None):
        self.hub = hub
        self.config = hub.config
        self.now = now or datetime.datetime.now
        self.clock = clock
        self._opener = opener
        self._speak = speak
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        cfg = self.config.data.setdefault("wx_more", {})
        for k, v in DEFAULTS.items():
            cfg.setdefault(k, v)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "wxmore.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()
        self.state_path = os.path.join(self.folder, "wxmore.json")
        try:
            with open(self.state_path, encoding="utf-8") as f:
                self.state = json.load(f)
        except (OSError, ValueError):
            self.state = {}
        self.state.setdefault("told", {})
        self.state.setdefault("said", [])
        self.errors = {}
        self._obs_due = 0
        self._stop = threading.Event()

    @property
    def settings(self):
        return self.config.data["wx_more"]

    def update_settings(self, body):
        with self._lock:
            old_key = self.settings.get("obs_key")
            self.config.data["wx_more"] = clean_settings(body, self.settings)
            if self.settings.get("obs_key") != old_key:
                self.state.pop("station", None)
                self._obs_due = 0
            self.config.save()
            self._save()
        return self.public_settings()

    def public_settings(self):
        s = self.settings
        out = {k: v for k, v in s.items() if k not in SECRETS}
        out["saved"] = {k: bool(s.get(k)) for k in SECRETS}
        area = getattr(self.hub, "area", None)
        out["forecast_key"] = bool(area is not None and area.settings.get("metoffice_key"))
        out["located"] = bool(area is not None and area.located())
        al = getattr(self.hub, "alexa", None)
        try:
            out["speakers"] = al.speakers() if al is not None else self._speakers()
        except Exception:
            out["speakers"] = []
        out["page"] = OBS_PAGE
        return out

    def _speakers(self):
        links = getattr(self.hub, "home_links", None)
        if links is None:
            return []
        return [{"id": d["id"], "name": d.get("name") or "Echo"} for d in links.data.get("devices", [])
                if d.get("kind") == "alexa" and "announce" in str(d.get("url") or "").lower()]

    def _save(self):
        tmp = self.state_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f)
            os.replace(tmp, self.state_path)
        except OSError:
            log.exception("Couldn't save the weather extras")

    # ---- running ----

    def start(self):
        threading.Thread(target=self._loop, name="wx-more", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        if self._stop.wait(60):
            return
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Weather extras check failed")
            if self._stop.wait(TICK):
                return

    def tick(self):
        self.keep_forecast()
        if self.settings["compare"] and self._obs_key() and self.clock() >= self._obs_due:
            try:
                self.check_station()
                self.errors.pop("station", None)
                self._obs_due = self.clock() + OBS_EVERY
            except Exception as e:
                self.errors["station"] = str(e) if isinstance(e, ValueError) else "couldn't reach the Met Office"
                self._obs_due = self.clock() + 900
                log.warning("Met Office station check: %s", e)
        try:
            self.score_days()
        except Exception:
            log.exception("Couldn't score the forecast")
        if self.settings["voice"]:
            self.speak_warnings()

    # ---- forecast archive and scoring ----

    @property
    def area(self):
        return getattr(self.hub, "area", None)

    def keep_forecast(self):
        a = self.area
        if a is None:
            return
        made_at = a.data.get("forecast_at")
        fc = a.data.get("forecast") or []
        if not made_at or not fc or made_at == self.state.get("kept_at"):
            return
        made = int(datetime.datetime.fromisoformat(made_at).timestamp())
        rows = []
        for h in fc:
            try:
                t = int(datetime.datetime.fromisoformat(h["time"]).timestamp())
            except (KeyError, ValueError, TypeError):
                continue
            rows.append((made, t, h.get("temp"), h.get("low"), h.get("rain_prob"), h.get("gust"), h.get("code")))
        with self._lock:
            self.db.executemany("INSERT OR REPLACE INTO fc VALUES (?,?,?,?,?,?,?)", rows)
            self.db.execute("DELETE FROM fc WHERE made < ?", (made - FC_KEEP_DAYS * 86400,))
            self.db.commit()
        self.state["kept_at"] = made_at
        self._save()

    def _snapshots(self, a, b):
        with self._lock:
            rows = self.db.execute("SELECT made, target, temp, low, rain, gust, code FROM fc WHERE made >= ? AND made < ?",
                                   (a, b)).fetchall()
        snaps = {}
        for made, t, temp, low, rain, gust, code in rows:
            snaps.setdefault(made, []).append({"target": t, "temp": temp, "low": low, "rain": rain, "gust": gust, "code": code})
        return snaps

    def _garden_primary(self):
        w = getattr(self.hub, "weather", None)
        if w is None:
            return None, None
        s = w.sensors()
        return (w, s[0]["id"]) if s else (w, None)

    def garden_days(self):
        w, dev = self._garden_primary()
        if not dev:
            return {}
        try:
            w.finish_days()
        except Exception:
            pass
        out = {d["day"]: d for d in w._stored(dev)}
        try:
            t = w.day_of(dev, self.now().date())
            if t:
                out[t["day"]] = t
        except Exception:
            pass
        return out

    def light_days(self, with_today=True):
        dl = getattr(self.hub, "daylight", None)
        if dl is None:
            return {}
        first = dl._first_day()
        if first is None:
            return {}
        out = dict(dl._stored(first))
        if with_today:
            now = self.now()
            try:
                out[now.date().isoformat()] = dl.summarise(now.date(), upto=now.hour * 60 + now.minute)
            except Exception:
                pass
        return out

    def _station_day(self, day):
        a = int(datetime.datetime.combine(day, datetime.time()).timestamp())
        with self._lock:
            r = self.db.execute("SELECT MIN(temp), MAX(temp), COUNT(temp) FROM obs WHERE t >= ? AND t < ?", (a, a + 86400)).fetchone()
        return (r[0], r[1]) if r and r[2] and r[2] >= 18 else (None, None)

    def score_days(self):
        """Fills in one row per finished day that has a day-ahead forecast."""
        with self._lock:
            r = self.db.execute("SELECT MIN(made) FROM fc").fetchone()
            done = {x[0] for x in self.db.execute("SELECT day FROM acc WHERE high IS NOT NULL")}
        if not r or r[0] is None:
            return
        today = self.now().date()
        day = datetime.datetime.fromtimestamp(r[0]).date() + datetime.timedelta(days=1)
        garden = light = None
        while day < today:
            k = day.isoformat()
            if k not in done:
                a = int(datetime.datetime.combine(day - datetime.timedelta(days=1), datetime.time(12)).timestamp())
                f = day_ahead(self._snapshots(a, a + 12 * 3600), day)
                if f is not None:
                    if garden is None:
                        garden, light = self.garden_days(), self.light_days(with_today=False)
                    g, L = garden.get(k) or {}, light.get(k)
                    sl, sh = self._station_day(day)
                    with self._lock:
                        self.db.execute("INSERT OR REPLACE INTO acc VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                        (k, f["high"], f["low"], f["rain"], f["code"], f["made"], g.get("high"), g.get("low"),
                                         None if L is None else (L.get("rain") or 0) + (L.get("snow") or 0), sh, sl))
            day += datetime.timedelta(days=1)
        with self._lock:
            self.db.commit()

    def acc_rows(self, days=None):
        q = "SELECT day, fc_high, fc_low, fc_rain, fc_code, made, high, low, rain, st_high, st_low FROM acc"
        args = []
        if days:
            q += " WHERE day >= ?"
            args.append((self.now().date() - datetime.timedelta(days=days)).isoformat())
        with self._lock:
            rows = self.db.execute(q + " ORDER BY day", args).fetchall()
        keys = ("day", "fc_high", "fc_low", "fc_rain", "fc_code", "made", "high", "low", "rain", "st_high", "st_low")
        return [dict(zip(keys, r)) for r in rows]

    # ---- the Met Office station ----

    def _obs_key(self):
        k = self.settings.get("obs_key")
        if k:
            return k
        return None

    def _get(self, url):
        import urllib.request
        req = urllib.request.Request(url, headers={"apikey": self._obs_key() or "", "Accept": "application/json",
                                                   "User-Agent": "ASD-Home-Security/1.0 (home security camera software)"})
        if self._opener is not None:
            return self._opener(req)
        import urllib.error
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise ValueError("the Met Office didn't accept the Land Observations key")
            raise

    def check_station(self):
        a = self.area
        if a is None or not a.located():
            raise ValueError("set your postcode in Settings > Your area first")
        st = self.state.get("station")
        if not st:
            lat, lon = a.spot()
            q = urllib.parse.urlencode({"lat": f"{lat:.3f}", "lon": f"{lon:.3f}"})
            st = parse_nearest(self._get(OBS_URL + "nearest?" + q))
            if not st:
                raise ValueError("the Met Office didn't name a station near you")
            self.state["station"] = st
            self._save()
        obs = parse_obs(self._get(OBS_URL + urllib.parse.quote(st["geohash"])))
        with self._lock:
            self.db.executemany("INSERT OR REPLACE INTO obs VALUES (?,?,?,?,?,?,?,?)",
                                [(o["t"], o["temp"], o["hum"], o["wind"], o["gust"], o["mslp"], o["code"], o["vis"]) for o in obs])
            self.db.execute("DELETE FROM obs WHERE t < ?", (int(self.clock()) - OBS_KEEP_DAYS * 86400,))
            self.db.commit()
        self.state["station_checked"] = self.now().isoformat(timespec="minutes")
        return len(obs)

    def _obs_since(self, since):
        with self._lock:
            rows = self.db.execute("SELECT t, temp, hum, wind, gust, mslp, code, vis FROM obs WHERE t >= ? ORDER BY t",
                                   (since,)).fetchall()
        return [{"t": r[0], "temp": r[1], "hum": r[2], "wind": r[3], "gust": r[4], "mslp": r[5], "code": r[6],
                 "words": code_words(r[6]), "vis": r[7]} for r in rows]

    # ---- side by side ----

    def compare(self):
        now = int(self.clock())
        a = self.area
        cl = getattr(self.hub, "climate", None)
        _, dev = self._garden_primary()
        garden = []
        if cl is not None and dev:
            try:
                garden = [[p["t"], p["temperature"]] for p in cl.history(dev, 48)["points"] if p["temperature"] is not None]
            except Exception:
                garden = []
        # What the forecast said for each past hour: the newest one made at least 6 hours before.
        snaps = self._snapshots(now - 4 * 86400, now + 3600)
        past = {}
        for made in sorted(snaps):
            for h in snaps[made]:
                if now - 48 * 3600 <= h["target"] <= now and made <= h["target"] - 6 * 3600 and h["temp"] is not None:
                    past[h["target"]] = h["temp"]
        ahead = []
        if a is not None:
            for h in a.data.get("forecast") or []:
                try:
                    t = int(datetime.datetime.fromisoformat(h["time"]).timestamp())
                except (KeyError, ValueError, TypeError):
                    continue
                if t >= now - 3600 and h.get("temp") is not None:
                    ahead.append([t, h["temp"]])
        station = self._obs_since(now - 48 * 3600)
        cur = {}
        if cl is not None:
            try:
                c = next((x for x in cl.current() if x["id"] == dev), None)
                if c:
                    cur["garden"] = {"temp": c.get("temperature"), "hum": c.get("humidity")}
            except Exception:
                pass
        if a is not None:
            try:
                h = a._hour_now()
                if h:
                    cur["forecast"] = {"temp": h.get("temp"), "rain": h.get("rain_prob"), "gust": h.get("gust"),
                                       "words": code_words(h.get("code"))}
            except Exception:
                pass
        if station and now - station[-1]["t"] <= 3 * 3600:
            s = station[-1]
            cur["station"] = {k: s[k] for k in ("t", "temp", "hum", "wind", "gust", "mslp", "words")}
        rows = self.acc_rows(400)
        recent = rows[-30:]
        st = self.state.get("station") or {}
        return {"now": cur, "garden": garden, "forecast_past": sorted([t, v] for t, v in past.items()), "forecast_ahead": ahead,
                "station_series": [[o["t"], o["temp"]] for o in station if o["temp"] is not None],
                "station": {"name": st.get("name") or "", "region": st.get("region") or ""} if st else None,
                "score": accuracy(recent), "score_all": accuracy(rows) if len(rows) > len(recent) else None,
                "days": [dict(r, fc_words=code_words(r.get("fc_code"))) for r in rows[-14:]],
                "has_forecast": bool(a is not None and a.settings.get("metoffice_key")),
                "has_station": bool(self._obs_key()), "error": self.errors.get("station")}

    # ---- rain gauge ----

    def rain_hours(self, days=90):
        dl = getattr(self.hub, "daylight", None)
        if dl is None:
            return []
        since = int(self.clock()) - days * 86400
        with dl._lock:
            rows = dl.db.execute("SELECT t FROM minutes WHERE t >= ? AND fall = 'rain'", (since,)).fetchall()
            rows += [(t,) for t, v in dl._buffer.items() if t >= since and v[3] == "rain"]
        hours = [0] * 24
        for (t,) in rows:
            hours[datetime.datetime.fromtimestamp(t).hour] += 1
        return hours

    def rain(self):
        light = self.light_days()
        days = [{"day": k, "rain": v.get("rain") or 0, "snow": v.get("snow") or 0} for k, v in sorted(light.items())]
        return rain_gauge(days, self.now().date(), self.rain_hours())

    def _rain_recent(self, hours):
        dl = getattr(self.hub, "daylight", None)
        if dl is None:
            return 0
        since = int(self.clock()) - hours * 3600
        with dl._lock:
            n = dl.db.execute("SELECT COUNT(*) FROM minutes WHERE t >= ? AND fall = 'rain'", (since,)).fetchone()[0]
            n += sum(1 for t, v in dl._buffer.items() if t >= since and v[3] == "rain")
        return n

    # ---- garden jobs ----

    def jobs(self):
        now = self.now()
        c = {"frost_below": self.settings.get("frost_below")}
        garden = self.garden_days()
        today = now.date().isoformat()
        c["recent"] = [garden[k] for k in sorted(garden) if k < today][-14:]
        t = garden.get(today) or {}
        c["today_low"], c["today_high"] = t.get("low"), t.get("high")
        cl = getattr(self.hub, "climate", None)
        _, dev = self._garden_primary()
        if cl is not None and dev:
            try:
                cur = next((x for x in cl.current() if x["id"] == dev), None)
                if cur:
                    c["temp"], c["hum"] = cur.get("temperature"), cur.get("humidity")
            except Exception:
                pass
        light = self.light_days()
        dry = None
        if light:
            dry = 0
            for k in sorted(light, reverse=True):
                if (light[k].get("rain") or 0) >= RAIN_DAY:
                    break
                dry += 1
        c["dry_days"] = dry
        c["rain_12h"] = self._rain_recent(12)
        dl = getattr(self.hub, "daylight", None)
        if dl is not None:
            c["light"] = dl.state
            c["lying"] = bool((dl.latest or {}).get("snow_lying"))
        a = self.area
        if a is not None:
            c["fc"] = a.data.get("forecast") or []
            try:
                c["frost"] = a.frost_tonight()
                s = a.sun()
                c["sunset"] = (s or {}).get("sunset")
            except Exception:
                pass
        return garden_jobs(c, now)

    # ---- on this day ----

    def onthisday(self):
        garden = self.garden_days()
        light = self.light_days()
        noise = {}
        nl = getattr(self.hub, "noise", None)
        if nl is not None:
            try:
                first = nl._first_day()
                if first is not None:
                    noise = {k: nl._shown(v) for k, v in nl._stored(first).items()}
            except Exception:
                noise = {}
        today = self.now().date()
        return on_this_day(today, garden, light, noise, now_day=garden.get(today.isoformat()))

    # ---- speaking warnings on Alexa ----

    def say(self, text):
        if self._speak is not None:
            return self._speak(text)
        sp = self.settings.get("speaker")
        links = getattr(self.hub, "home_links", None)
        dev = links.device(sp) if links is not None and sp else None
        if not dev or dev.get("kind") != "alexa":
            raise ValueError("Pick an Echo (a Voice Monkey announce link from Smart home) first.")
        from .alexa import announce_link
        from .homelinks import alexa_call
        return alexa_call({"url": announce_link(dev.get("url") or "", text)})

    def to_say(self):
        """[(key, words)] worth saying now, whether or not they've been said."""
        s = self.settings
        now = self.now()
        out = []
        a = self.area
        if a is not None and a.located():
            if s["warnings"]:
                from .area import WARN_LEVELS
                lvl = WARN_LEVELS.get(a.settings.get("warn_level") or "yellow", 1)
                for w in a.current_warnings():
                    if WARN_LEVELS.get(w.get("level") or "yellow", 1) < lvl:
                        continue
                    when = ""
                    try:
                        if w.get("from") and w.get("to"):
                            f, t = (datetime.datetime.fromisoformat(w[k]) for k in ("from", "to"))
                            when = f" from {spoken_time(f, now)} until {spoken_time(t, now)}"
                    except ValueError:
                        pass
                    out.append(("warn:" + str(w.get("id")),
                                f"Weather warning. The Met Office has a {w.get('level') or ''} warning for {w.get('what') or 'bad weather'}{when}.".replace("  ", " ")))
            ws = getattr(self.hub, "windscreen", None)
            if s["frost"] and ws is not None and ws.enabled:
                words = ws.spoken()      # the same warning as the phones, at the same time
                if words:
                    out.append(("frost:" + now.date().isoformat(), words))
            elif s["frost"] and now.hour >= FROST_HOUR:
                try:
                    f = a.frost_tonight()
                except Exception:
                    f = None
                if f and f.get("low") is not None and f["low"] < s["frost_below"]:
                    out.append(("frost:" + now.date().isoformat(),
                                f"Frost tonight. It should get down to {f['low']:.0f} degrees around {f.get('at') or 'dawn'}. "
                                "Worth covering the plants and the car windscreen."))
            if s["storm"]:
                nowu = datetime.datetime.now(datetime.timezone.utc)
                worst = None
                for h in a.data.get("forecast") or []:
                    try:
                        t = datetime.datetime.fromisoformat(h["time"])
                    except (KeyError, ValueError, TypeError):
                        continue
                    if nowu <= t + datetime.timedelta(hours=1) and t <= nowu + datetime.timedelta(hours=12) and h.get("gust") is not None:
                        if worst is None or h["gust"] > worst[1]:
                            worst = (t, h["gust"])
                if worst and worst[1] >= s["gust_mph"]:
                    out.append(("storm:" + now.date().isoformat(),
                                f"Gales on the way. Gusts of up to {worst[1]:.0f} miles an hour around "
                                f"{spoken_time(worst[0].astimezone().replace(tzinfo=None), now)}. Time to tie down the garden furniture and the bins."))
        dl = getattr(self.hub, "daylight", None)
        if s["snow"] and dl is not None:
            latest = dl.latest or {}
            fresh = latest.get("t") and self.clock() - latest["t"] < 600
            if fresh and latest.get("falling") == "snow":
                season = now.year if now.month >= 7 else now.year - 1
                if self.state.get("snow_season") != season:
                    out.append((f"firstsnow:{season}", "It's snowing! The camera has spotted the first snow of the winter."))
                else:
                    out.append(("snow:" + now.date().isoformat(), "It's started snowing outside."))
        return out

    def speak_warnings(self):
        s = self.settings
        if not s["voice"] or not s.get("speaker") and self._speak is None:
            return []
        now = self.now()
        told = self.state["told"]
        said = []
        for key, words in self.to_say():
            if key in told:
                continue
            if in_quiet(now, s["quiet_from"], s["quiet_to"]):
                continue       # still true in the morning? then it's said then
            try:
                self.say(words)
            except Exception as e:
                log.warning("Couldn't speak the weather warning: %s", e)
                self.errors["voice"] = str(e)
                break
            self.errors.pop("voice", None)
            told[key] = now.isoformat(timespec="minutes")
            if key.startswith("firstsnow:"):
                self.state["snow_season"] = int(key.split(":")[1])
                told["snow:" + now.date().isoformat()] = told[key]
            self.state["said"] = ([{"at": told[key], "text": words}] + self.state["said"])[:20]
            said.append(words)
        # Forget old keys (warnings are re-said only if the Met Office issues a new one).
        cut = (now - datetime.timedelta(days=60)).isoformat()
        self.state["told"] = {k: v for k, v in told.items() if v >= cut or k.startswith("firstsnow:")}
        if said or len(told) != len(self.state["told"]):
            self._save()
        return said

    # ---- for the pages ----

    def summary(self):
        out = {"settings": self.public_settings(), "said": self.state.get("said", [])[:10],
               "errors": dict(self.errors), "station_checked": self.state.get("station_checked")}
        for k, f in (("compare", self.compare), ("rain", self.rain), ("jobs", self.jobs), ("onthisday", self.onthisday)):
            try:
                out[k] = f()
            except Exception:
                log.exception("Weather extras: %s failed", k)
                out[k] = None
        return out

    def public(self):
        """For the website: numbers and words only."""
        out = {}
        if self.settings.get("compare"):
            try:
                c = self.compare()
                c.pop("error", None)
                c.pop("has_station", None)
                out["compare"] = c
            except Exception:
                log.exception("Couldn't build the forecast comparison for the website")
        for k, f in (("rain", self.rain), ("onthisday", self.onthisday)):
            try:
                out[k] = f()
            except Exception:
                log.exception("Couldn't build %s for the website", k)
        if self.settings.get("jobs"):
            try:
                out["jobs"] = self.jobs()
            except Exception:
                log.exception("Couldn't build the garden jobs for the website")
        return out


def spoken_time(t, now):
    """'6 pm tonight', '9 am tomorrow', '3 pm on Thursday'."""
    h = t.hour % 12 or 12
    clock = f"{h}{':%02d' % t.minute if t.minute else ''} {'am' if t.hour < 12 else 'pm'}"
    if t.hour == 12 and t.minute == 0:
        clock = "midday"
    if t.hour == 0 and t.minute == 0:
        clock = "midnight"
    d = (t.date() - now.date()).days
    if d == 0:
        return clock + (" tonight" if t.hour >= 18 else " today")
    if d == 1:
        return clock + (" tomorrow night" if t.hour >= 21 else " tomorrow")
    if 1 < d < 7:
        return f"{clock} on {t.strftime('%A')}"
    return f"{clock} on {t.day} {t.strftime('%B')}"


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request

    wm = hub.wx_more

    @app.get("/api/weather/more")
    async def get_more():
        return await asyncio.to_thread(wm.summary)

    @app.put("/api/weather/more/settings")
    async def put_more(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            out = await asyncio.to_thread(wm.update_settings, body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if wm.settings["compare"] and wm._obs_key():
            threading.Thread(target=wm.tick, daemon=True).start()
        return out

    @app.post("/api/weather/more/say")
    async def try_voice(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = {}
        text = str((body or {}).get("text") or "This is a test of the weather warnings from your camera app.")[:300]
        try:
            res = await asyncio.to_thread(wm.say, text)
        except Exception as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "result": res}
