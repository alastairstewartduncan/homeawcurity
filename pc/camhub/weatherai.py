"""The nightly AI weather review, and Ask about the weather.

Each night (00:30 by default) the day that has just finished is looked at against the day before,
the last week, the last month, the same time last year, the season so far and the records, and
written up as a short review: a headline, a paragraph, a few points and a look at tomorrow. The
numbers are all worked out here (facts()); the AI only puts them into words, so it can't invent a
temperature. With no AI source, or if the AI fails, the app writes the review itself from the same
facts.

The reviews are shown in the Weather tab, where you can also ask questions about the whole weather
log ("How does this autumn compare with last?", "When was the last frost?"). The latest review is
also shown on the public weather website (publicweather.py), but only the review: questions are
asked in the app, never on the website. Nothing is sent to the phones.

Reviews are kept for good in stats/weather_reviews.jsonl (about 1 KB a day).
"""
import datetime
import json
import logging
import os
import re
import threading
import time
import uuid

from . import ai

log = logging.getLogger("camhub.weatherai")

DEFAULTS = {"enabled": True, "time": "00:30", "source": "", "website": True}
FROST = 0.0
JOBS_KEPT = 20
OLLAMA_OPTIONS = {"num_ctx": 8192, "temperature": 0.3}

REVIEW_SYSTEM = (
    "You write the nightly weather review for a home weather station in the UK (a garden temperature "
    "sensor, a camera that sees sunshine, rain and snow, and a microphone for garden noise). You are given "
    "facts worked out from the station's own log. Write in plain, friendly British English, like a good local "
    "weather presenter: the day itself, how it compares with the day before, the last week and month, the same "
    "time last year, the season so far, and any records. Use only the numbers given; never invent any. Round "
    "temperatures to one decimal place with °C. Leave out anything the facts don't cover. "
    "Reply with JSON only, in this shape: {\"headline\": \"under 12 words\", \"summary\": \"3 to 5 sentences\", "
    "\"points\": [\"3 to 6 short points about trends and comparisons\"], \"outlook\": \"one sentence about "
    "tomorrow, or empty if there is no forecast\"}")

ASK_SYSTEM = (
    "You answer questions about a home weather station's own log (garden temperature and humidity, daylight, "
    "sunshine, rain and snow seen by a camera, garden noise in dB, and other readings such as a beer fridge). "
    "You are given the log's facts and tables. Answer in plain, friendly British English, in a few sentences. "
    "Use only the numbers given; if the log doesn't cover the question, say what it does show instead. "
    "Rain, snow and sunshine are minutes the camera saw them, not millimetres.")

SUGGESTIONS = ["How does this week compare with last week?", "When was the last frost?",
               "Is this season warmer than last year?", "What was the sunniest day this month?",
               "Which month has been the wettest?", "How cold did it get last night?"]


def _r(v, places=1):
    return None if v is None else round(float(v), places)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _d(iso):
    return datetime.date.fromisoformat(iso)


def _nice_day(iso):
    d = _d(iso)
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"


def _hm(minutes):
    m = int(round(minutes or 0))
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m} min"


def season_of(day):
    """Meteorological season: (name, first day). December belongs to the winter that runs into the next year."""
    m = day.month
    if m in (12, 1, 2):
        y = day.year if m == 12 else day.year - 1
        return "winter", datetime.date(y, 12, 1)
    if m in (3, 4, 5):
        return "spring", datetime.date(day.year, 3, 1)
    if m in (6, 7, 8):
        return "summer", datetime.date(day.year, 6, 1)
    return "autumn", datetime.date(day.year, 9, 1)


def _year_back(day, years=1):
    try:
        return day.replace(year=day.year - years)
    except ValueError:      # 29 February
        return day.replace(year=day.year - years, day=28)


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    body = body if isinstance(body, dict) else {}
    for k in ("enabled", "website"):
        if k in body:
            out[k] = bool(body[k])
    if "time" in body:
        t = str(body["time"] or "")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise ValueError("Give the time as HH:MM, like 00:30.")
        out["time"] = t
    if "source" in body:
        out["source"] = str(body["source"] or "")[:80]
    return out


# ---- the log, one row a day -------------------------------------------------------------------

def merge_days(summary):
    """weather.summary() -> {day: {low, high, avg, hum, sun, rain, snow, lying, light, noise...}}."""
    by = {}
    T = (summary or {}).get("temperature") or {}
    for d in T.get("days") or []:
        if d.get("low") is None:
            continue
        by.setdefault(d["day"], {"day": d["day"]}).update(
            {k: d.get(k) for k in ("low", "high", "avg", "hum", "low_at", "high_at")})
    D = (summary or {}).get("daylight") or {}
    for d in list(D.get("days") or []) + ([D["today"]] if D.get("today") else []):
        row = by.setdefault(d["day"], {"day": d["day"]})
        row.update({"sun": d.get("sun") or 0, "rain": d.get("rain") or 0, "snow": d.get("snow") or 0,
                    "lying": d.get("lying") or 0, "light": (d.get("light") or 0) + (d.get("est_light") or 0),
                    "sunrise": d.get("sunrise"), "sunset": d.get("sunset"), "seen": 1440 - (d.get("unknown") or 0)})
    N = (summary or {}).get("noise") or {}
    for d in list(N.get("days") or []) + ([N["today"]] if N.get("today") else []):
        by.setdefault(d["day"], {"day": d["day"]}).update(
            {"noise": d.get("avg"), "noise_day": d.get("day_avg"), "noise_night": d.get("night_avg"),
             "noise_peak": d.get("peak")})
    return by


def _stats(rows):
    """Averages and totals over a list of day rows."""
    temps = [r for r in rows if r.get("avg") is not None]
    sky = [r for r in rows if r.get("seen") is not None]
    out = {"days": len(rows)}
    if temps:
        out.update({"avg": _r(_mean(r["avg"] for r in temps)), "avg_high": _r(_mean(r["high"] for r in temps)),
                    "avg_low": _r(_mean(r["low"] for r in temps)), "lowest": _r(min(r["low"] for r in temps)),
                    "highest": _r(max(r["high"] for r in temps)),
                    "frosts": sum(1 for r in temps if r["low"] < FROST), "temp_days": len(temps)})
    if sky:
        out.update({"sun_min": sum(r.get("sun") or 0 for r in sky), "rain_min": sum(r.get("rain") or 0 for r in sky),
                    "snow_min": sum(r.get("snow") or 0 for r in sky),
                    "rain_days": sum(1 for r in sky if (r.get("rain") or 0) >= 10),
                    "sunny_days": sum(1 for r in sky if (r.get("sun") or 0) >= 120), "sky_days": len(sky)})
    return out


def _between(by, a, b):
    """Rows for days a..b inclusive."""
    out, d = [], a
    while d <= b:
        r = by.get(d.isoformat())
        if r:
            out.append(r)
        d += datetime.timedelta(days=1)
    return out


def _change(a, b, key="avg"):
    if not a or not b or a.get(key) is None or b.get(key) is None:
        return None
    return _r(a[key] - b[key])


def facts(by, day, forecast=None, extras=None, records=None):
    """Everything worth saying about `day`, as numbers, against the log in `by` (see merge_days)."""
    iso = day.isoformat()
    row = by.get(iso)
    one = datetime.timedelta(days=1)
    f = {"day": iso, "day_name": _nice_day(iso), "logged_days": len(by)}
    if row:
        f["the_day"] = {k: v for k, v in row.items() if k != "day" and v is not None}
    prev = by.get((day - one).isoformat())
    if prev:
        f["day_before"] = {k: prev.get(k) for k in ("low", "high", "avg", "sun", "rain", "snow") if prev.get(k) is not None}
        if row:
            f["vs_day_before"] = {k: _r(row[k] - prev[k]) for k in ("low", "high", "avg")
                                  if row.get(k) is not None and prev.get(k) is not None}

    week = _stats(_between(by, day - 6 * one, day))
    week_before = _stats(_between(by, day - 13 * one, day - 7 * one))
    month = _stats(_between(by, day - 29 * one, day))
    month_before = _stats(_between(by, day - 59 * one, day - 30 * one))
    f["last_7_days"] = week
    if week_before.get("temp_days") or week_before.get("sky_days"):
        f["7_days_before"] = week_before
        f["week_change"] = _change(week, week_before)
    f["last_30_days"] = month
    if month_before.get("temp_days") or month_before.get("sky_days"):
        f["30_days_before"] = month_before
        f["month_change"] = _change(month, month_before)

    # Where the day sits in the last 30 days.
    recent = [r for r in _between(by, day - 29 * one, day) if r.get("avg") is not None]
    if row and row.get("avg") is not None and len(recent) >= 5:
        f["rank_in_30_days"] = {
            "warmest_high": 1 + sum(1 for r in recent if r["high"] > row["high"]),
            "coldest_low": 1 + sum(1 for r in recent if r["low"] < row["low"]), "of": len(recent)}
        f["vs_30_day_average"] = {"high": _r(row["high"] - _mean(r["high"] for r in recent)),
                                  "low": _r(row["low"] - _mean(r["low"] for r in recent))}
    # Warmest or coldest for how long.
    if row and row.get("high") is not None:
        for key, better, label in (("high", lambda a, b: a >= b, "warmest_for_days"),
                                   ("low", lambda a, b: a <= b, "coldest_night_for_days")):
            d, n = day - one, 0
            first = min(by) if by else iso
            while d.isoformat() >= first:
                r = by.get(d.isoformat())
                if r and r.get(key) is not None and better(r[key], row[key]):
                    break
                n += 1
                d -= one
            if n >= 7:
                f[label] = n if d.isoformat() >= first else f"{n} (the whole log)"

    # The same time last year (a week either side, so one odd day doesn't decide it).
    ly = _year_back(day)
    last_year = _stats(_between(by, ly - 3 * one, ly + 3 * one))
    if last_year.get("temp_days") or last_year.get("sky_days"):
        f["same_week_last_year"] = last_year
        f["vs_last_year"] = _change(week, last_year)
    ly_row = by.get(ly.isoformat())
    if ly_row:
        f["same_day_last_year"] = {k: ly_row.get(k) for k in ("low", "high", "avg", "sun", "rain") if ly_row.get(k) is not None}

    # The season so far, and the same stretch of last year's season.
    name, start = season_of(day)
    so_far = _stats(_between(by, start, day))
    f["season"] = {"name": name, "since": start.isoformat(), "day_of_season": (day - start).days + 1, **so_far}
    ly_start = _year_back(start)
    ly_season = _stats(_between(by, ly_start, ly_start + (day - start)))
    if ly_season.get("temp_days") or ly_season.get("sky_days"):
        f["same_point_last_season"] = ly_season
        f["season_change"] = _change(so_far, ly_season)
    # The month so far against the same month last year.
    m_start = day.replace(day=1)
    f["month_so_far"] = {"month": day.strftime("%B"), **_stats(_between(by, m_start, day))}
    ly_month = _stats(_between(by, _year_back(m_start), _year_back(day)))
    if ly_month.get("temp_days"):
        f["same_month_last_year_so_far"] = ly_month

    # Runs: frosty nights, dry days, sunny days in a row, ending on the day.
    def run(test):
        n, d = 0, day
        while True:
            r = by.get(d.isoformat())
            if not r or not test(r):
                return n
            n += 1
            d -= one
    frost_run = run(lambda r: r.get("low") is not None and r["low"] < FROST)
    dry_run = run(lambda r: r.get("seen") is not None and (r.get("rain") or 0) < 10)
    if frost_run:
        f["frosty_nights_in_a_row"] = frost_run
    if dry_run >= 3:
        f["dry_days_in_a_row"] = dry_run
    frosts = [k for k, r in by.items() if k < iso and r.get("low") is not None and r["low"] < FROST]
    if frosts and not frost_run:
        last = max(frosts)
        f["last_frost"] = {"day": last, "days_ago": (day - _d(last)).days, "low": by[last]["low"]}

    # Day length change over the week.
    if row and row.get("sunrise") and row.get("sunset"):
        wk = by.get((day - 7 * one).isoformat()) or {}

        def length(r):
            try:
                a, b = r["sunrise"].split(":"), r["sunset"].split(":")
                return int(b[0]) * 60 + int(b[1]) - int(a[0]) * 60 - int(a[1])
            except (KeyError, ValueError, AttributeError):
                return None
        L, L7 = length(row), length(wk) if wk.get("sunrise") else None
        if L is not None:
            f["day_length"] = {"minutes": L, "change_over_week_min": None if L7 is None else L - L7}

    if records:
        rec = {k: records.get(k) for k in ("highest", "lowest", "warmest_day", "coldest_day", "frost_days",
                                          "longest_frost", "since", "days") if records.get(k) is not None}
        f["records"] = rec
        broke = []
        if row:
            if (rec.get("highest") or {}).get("day") == iso:
                broke.append("highest temperature")
            if (rec.get("lowest") or {}).get("day") == iso:
                broke.append("lowest temperature")
            if (rec.get("warmest_day") or {}).get("day") == iso:
                broke.append("warmest day")
            if (rec.get("coldest_day") or {}).get("day") == iso:
                broke.append("coldest day")
        if broke and len(by) >= 14:
            f["records_set_on_the_day"] = broke

    for x in extras or []:
        dd = next((d for d in x.get("days") or [] if d.get("day") == iso), None)
        if dd:
            f.setdefault("other_readings", []).append({"name": x.get("name"), "unit": x.get("unit"),
                                                       "low": dd.get("low"), "high": dd.get("high"), "avg": dd.get("avg")})
    if forecast:
        f["forecast_next"] = forecast
    return f


def forecast_for(area, day):
    """Tomorrow (the day after `day`... the review is written after midnight, so: the coming day)."""
    if area is None:
        return None
    try:
        hours = area.data.get("forecast") or []
    except Exception:
        return None
    want = day.isoformat()
    temps, gusts = [], []
    for h in hours:
        try:
            t = datetime.datetime.fromisoformat(h["time"]).astimezone().date().isoformat()
        except (KeyError, ValueError, TypeError):
            continue
        if t != want:
            continue
        if h.get("temp") is not None:
            temps.append(h["temp"])
        if h.get("low") is not None:
            temps.append(h["low"])
        if h.get("gust") is not None:
            gusts.append(h["gust"])
    if not temps:
        return None
    out = {"day": want, "low": _r(min(temps)), "high": _r(max(temps))}
    if gusts:
        out["max_gust_mph"] = round(max(gusts))
    return out


# ---- writing it up without AI ----------------------------------------------------------------

def plain_review(f):
    """The review in the app's own words, from the same facts (no AI needed)."""
    day = f.get("the_day") or {}
    name = f["day_name"]
    points = []
    if day.get("low") is not None:
        head_bits = []
        if f.get("records_set_on_the_day"):
            head_bits.append("a record " + f["records_set_on_the_day"][0])
        elif isinstance(f.get("warmest_for_days"), int) and f["warmest_for_days"] >= 10:
            head_bits.append(f"warmest for {f['warmest_for_days']} days")
        elif isinstance(f.get("coldest_night_for_days"), int) and f["coldest_night_for_days"] >= 10:
            head_bits.append(f"coldest night for {f['coldest_night_for_days']} days")
        elif day["low"] < FROST:
            head_bits.append("a frosty start")
        if (day.get("rain") or 0) >= 60:
            head_bits.append("a wet one")
        elif (day.get("sun") or 0) >= 180:
            head_bits.append("plenty of sunshine")
        headline = f"{name.split()[0]}: " + (", ".join(head_bits) if head_bits else f"{day['low']:.1f}°C to {day['high']:.1f}°C")
        summary = (f"{name} ran from a low of {day['low']:.1f}°C" + (f" at {day['low_at']}" if day.get("low_at") else "") +
                   f" to a high of {day['high']:.1f}°C" + (f" at {day['high_at']}" if day.get("high_at") else "") +
                   f", averaging {day['avg']:.1f}°C.")
    else:
        headline = f"{name.split()[0]}: no temperature logged"
        summary = f"There's no garden temperature for {name}."
    sky = []
    if day.get("seen"):
        if day.get("sun"):
            sky.append(f"{_hm(day['sun'])} of sunshine")
        if day.get("rain"):
            sky.append(f"{_hm(day['rain'])} of rain")
        if day.get("snow"):
            sky.append(f"{_hm(day['snow'])} of snow")
        summary += " The camera saw " + (", ".join(sky) if sky else "no sunshine, rain or snow") + "."
    vb = f.get("vs_day_before") or {}
    if vb.get("avg") is not None:
        c = vb["avg"]
        summary += (" About the same as the day before." if abs(c) < 0.5 else
                    f" {abs(c):.1f}° {'warmer' if c > 0 else 'colder'} than the day before.")

    wc = f.get("week_change")
    if wc is not None:
        points.append("This week was about the same as last week." if abs(wc) < 0.3 else
                      f"The last 7 days averaged {f['last_7_days']['avg']:.1f}°C, {abs(wc):.1f}° {'warmer' if wc > 0 else 'colder'} than the week before.")
    mc = f.get("month_change")
    if mc is not None and abs(mc) >= 0.5:
        points.append(f"The last 30 days were {abs(mc):.1f}° {'warmer' if mc > 0 else 'colder'} than the 30 before.")
    ly = f.get("vs_last_year")
    if ly is not None:
        points.append(f"{abs(ly):.1f}° {'warmer' if ly >= 0 else 'colder'} than the same week last year.")
    s = f.get("season") or {}
    if s.get("avg") is not None:
        txt = f"The {s['name']} so far ({s['day_of_season']} days) has averaged {s['avg']:.1f}°C with {s.get('frosts', 0)} frost{'s' if s.get('frosts') != 1 else ''}"
        sc = f.get("season_change")
        if sc is not None:
            txt += f", {abs(sc):.1f}° {'warmer' if sc >= 0 else 'colder'} than last {s['name']} at this point"
        points.append(txt + ".")
    if f.get("frosty_nights_in_a_row", 0) >= 2:
        points.append(f"{f['frosty_nights_in_a_row']} frosty nights in a row.")
    elif f.get("last_frost"):
        lf = f["last_frost"]
        points.append(f"The last frost was {lf['days_ago']} day{'s' if lf['days_ago'] != 1 else ''} ago ({lf['low']:.1f}°C).")
    if f.get("dry_days_in_a_row", 0) >= 5:
        points.append(f"{f['dry_days_in_a_row']} dry days in a row.")
    dl = f.get("day_length") or {}
    if dl.get("change_over_week_min"):
        c = dl["change_over_week_min"]
        points.append(f"Days are {abs(c)} minutes {'longer' if c > 0 else 'shorter'} than a week ago.")
    outlook = ""
    fc = f.get("forecast_next")
    if fc:
        outlook = f"Tomorrow: {fc['low']:.0f}°C to {fc['high']:.0f}°C" + (f", gusts up to {fc['max_gust_mph']} mph" if fc.get("max_gust_mph") else "") + "."
    return {"headline": headline, "summary": summary, "points": points[:6], "outlook": outlook}


def _clean_review(j):
    if not isinstance(j, dict) or not str(j.get("summary") or "").strip():
        return None
    pts = j.get("points") if isinstance(j.get("points"), list) else []
    return {"headline": " ".join(str(j.get("headline") or "").split())[:120],
            "summary": str(j.get("summary") or "").strip()[:1500],
            "points": [" ".join(str(p).split())[:300] for p in pts if str(p).strip()][:6],
            "outlook": " ".join(str(j.get("outlook") or "").split())[:300]}


def log_tables(by, today, days=60):
    """The log as compact text for Ask: the recent days one per line, then month by month, then seasons."""
    lines = ["Recent days (day: low/high/avg °C, humidity %, sunshine/rain/snow minutes, noise dB):"]
    start = today - datetime.timedelta(days=days - 1)
    for k in sorted(by):
        if k < start.isoformat():
            continue
        r = by[k]
        bits = [k]
        if r.get("avg") is not None:
            bits.append(f"{r['low']}/{r['high']}/{r['avg']}" + (f" {r['hum']:.0f}%" if r.get("hum") is not None else ""))
        if r.get("seen") is not None:
            bits.append(f"sun {r.get('sun', 0)} rain {r.get('rain', 0)}" + (f" snow {r['snow']}" if r.get("snow") else ""))
        if r.get("noise") is not None:
            bits.append(f"{r['noise']:.0f}dB")
        lines.append(" ".join(bits))
    months = {}
    for k, r in by.items():
        months.setdefault(k[:7], []).append(r)
    lines.append("\nMonth by month (avg °C, lowest, highest, frosts, sunshine h, rain h, rain days, days logged):")
    for m in sorted(months):
        s = _stats(months[m])
        lines.append(f"{m}: " + ", ".join(str(x) for x in (
            s.get("avg"), s.get("lowest"), s.get("highest"), s.get("frosts"),
            round(s["sun_min"] / 60, 1) if "sun_min" in s else None, round(s["rain_min"] / 60, 1) if "rain_min" in s else None,
            s.get("rain_days"), s["days"])))
    seasons = {}
    for k, r in by.items():
        name, start_d = season_of(_d(k))
        label = f"{name} {start_d.year}" + (f"/{str(start_d.year + 1)[2:]}" if name == "winter" else "")
        seasons.setdefault((start_d, label), []).append(r)
    lines.append("\nSeasons (avg °C, lowest, highest, frosts, sunshine h, rain h, days logged):")
    for (_, label), rows in sorted(seasons.items()):
        s = _stats(rows)
        lines.append(f"{label}: " + ", ".join(str(x) for x in (
            s.get("avg"), s.get("lowest"), s.get("highest"), s.get("frosts"),
            round(s["sun_min"] / 60, 1) if "sun_min" in s else None, round(s["rain_min"] / 60, 1) if "rain_min" in s else None,
            s["days"])))
    return "\n".join(lines)


class WeatherReview:
    def __init__(self, hub, folder=None, now=None):
        self.hub = hub
        self.now = now or datetime.datetime.now
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(hub.config.path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self.path = os.path.join(self.folder, "weather_reviews.jsonl")
        self._lock = threading.Lock()
        self._writing = threading.Lock()
        self._stop = threading.Event()
        self.jobs = {}
        self.writing = None     # the day being written now, for the page
        hub.config.data["weather_ai"] = clean_settings({}, hub.config.data.get("weather_ai"))

    @property
    def settings(self):
        return self.hub.config.data["weather_ai"]

    def save_settings(self, body):
        self.hub.config.data["weather_ai"] = clean_settings(body, self.settings)
        self.hub.config.save()
        return self.status()

    # ---- AI source -------------------------------------------------------------------

    def sources(self):
        sec = self.hub.config.data.get("ai") or {}
        return [{"id": s.get("id"), "name": s.get("name") or s.get("id"), "model": s.get("model") or ""}
                for s in sec.get("sources") or []]

    def source(self):
        sec = self.hub.config.data.get("ai") or {}
        sources = sec.get("sources") or []
        want = self.settings.get("source") or sec.get("default_source") or ""
        return next((s for s in sources if s.get("id") == want), sources[0] if sources else None)

    def _chat(self, system, prompt, max_tokens, timeout, purpose):
        src = self.source()
        if src is None:
            raise ai.AIError("Add an AI source first (AI tab).")
        opts = OLLAMA_OPTIONS if (src.get("kind") == "ollama") else None
        text = ai.chat(src, system, prompt, max_tokens=max_tokens, timeout=timeout, purpose=purpose, options=opts)
        return ai.strip_thinking(text or ""), src

    # ---- the log ------------------------------------------------------------------------

    def log(self):
        w = getattr(self.hub, "weather", None)
        if w is None:
            return {}, None
        s = w.summary(800)
        return merge_days(s), ((s.get("temperature") or {}).get("records"))

    def _extras(self):
        ex = getattr(self.hub, "extras", None)
        if ex is None:
            return []
        try:
            return ex.summary(public_only=False)
        except Exception:
            return []

    def facts_for(self, day):
        by, records = self.log()
        fc = forecast_for(getattr(self.hub, "area", None), day + datetime.timedelta(days=1))
        return facts(by, day, forecast=fc, extras=self._extras(), records=records), by

    # ---- writing the review ---------------------------------------------------------------

    def write(self, day=None, use_ai=True):
        """Writes (or rewrites) the review of `day` (yesterday by default) and keeps it."""
        day = day or (self.now().date() - datetime.timedelta(days=1))
        with self._writing:
            self.writing = day.isoformat()
            try:
                w = getattr(self.hub, "weather", None)
                if w is not None:
                    try:
                        w.finish_days()
                    except Exception:
                        log.exception("Couldn't sum up the temperature log before the review")
                f, _ = self.facts_for(day)
                review, by, err = None, None, ""
                if use_ai and self.source() is not None:
                    t = time.time()
                    try:
                        text, src = self._chat(REVIEW_SYSTEM, "Facts (JSON):\n" + json.dumps(f, separators=(",", ":")),
                                               700, 600, "Weather review")
                        review = _clean_review(ai.parse_json(text))
                        if review is None:
                            err = "The AI's reply wasn't readable, so the app wrote this one."
                        else:
                            by = {"model": src.get("model") or "", "source": src.get("name") or "",
                                  "seconds": round(time.time() - t)}
                    except Exception as e:
                        log.info("AI weather review failed: %s", e)
                        err = f"The AI couldn't write it ({e}), so the app did."
                if review is None:
                    review = plain_review(f)
                rec = {"day": day.isoformat(), "made": self.now().isoformat(timespec="seconds"), **review,
                       "by": by or {"model": "", "source": "the app"}, "note": err, "facts": f}
                self._save(rec)
                log.info("Weather review for %s: %s", rec["day"], rec["headline"])
                return rec
            finally:
                self.writing = None

    def _save(self, rec):
        with self._lock:
            items = [r for r in self._read() if r.get("day") != rec["day"]]
            items.append(rec)
            items.sort(key=lambda r: r.get("day", ""))
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                for r in items:
                    fh.write(json.dumps(r, separators=(",", ":")) + "\n")
            os.replace(tmp, self.path)
        site = getattr(self.hub, "public_weather", None)
        if site is not None:
            try:
                with site._cache_lock:
                    site._cache = (0.0, None)
            except Exception:
                pass

    def _read(self):
        out = []
        try:
            with open(self.path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out

    def reviews(self, limit=60):
        with self._lock:
            items = self._read()
        return list(reversed(items))[:limit]

    def review(self, day=None):
        items = self.reviews(100000)
        if day:
            return next((r for r in items if r.get("day") == day), None)
        return items[0] if items else None

    def public(self):
        """The latest review for the website: words only (no facts, model or settings)."""
        if not self.settings.get("website"):
            return None
        r = self.review()
        if not r:
            return None
        return {k: r.get(k) for k in ("day", "headline", "summary", "points", "outlook")}

    # ---- the nightly clock ------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._clock, name="weather-review", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _clock(self):
        if self._stop.wait(90):
            return
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Nightly weather review failed")
            if self._stop.wait(60):
                return

    def tick(self, now=None):
        """Writes the review of yesterday once its time has come today (and catches up after a restart)."""
        s = self.settings
        now = now or self.now()
        if not s["enabled"] or now.strftime("%H:%M") < s["time"]:
            return None
        day = now.date() - datetime.timedelta(days=1)
        if self.review(day.isoformat()) is not None:
            return None
        by, _ = self.log()
        if not by:
            return None
        return self.write(day)

    # ---- questions ------------------------------------------------------------------------

    def answer(self, question, history=()):
        by, records = self.log()
        if not by:
            return {"answer": "There's nothing in the weather log yet.", "by": None}
        today = self.now().date()
        f = facts(by, today, forecast=forecast_for(getattr(self.hub, "area", None), today),
                  extras=self._extras(), records=records)
        f.pop("the_day", None)
        latest = self.review()
        parts = [f"Today is {_nice_day(today.isoformat())}. Facts worked out from the log (today so far counts in the "
                 f"recent figures):\n{json.dumps(f, separators=(',', ':'))}",
                 log_tables(by, today)]
        if latest:
            parts.append(f"Last night's review ({latest['day']}): {latest.get('summary', '')}")
        for q, a in list(history)[-3:]:
            parts.append(f"Earlier question: {q}\nEarlier answer: {a}")
        parts.append(f"Question: {question}")
        with ai.foreground():
            text, src = self._chat(ASK_SYSTEM, "\n\n".join(parts), 450, 300, "Weather questions")
        return {"answer": text.strip() or "The AI gave no answer. Try asking another way.",
                "by": {"model": src.get("model") or "", "source": src.get("name") or ""}}

    def ask(self, question, history=()):
        """Starts a question as a job (a model on a slow PC can take a minute or two)."""
        job = {"id": uuid.uuid4().hex[:12], "question": question, "done": False, "answer": "", "error": "",
               "started": time.time()}
        self.jobs[job["id"]] = job
        for k in list(self.jobs)[:-JOBS_KEPT]:
            self.jobs.pop(k, None)

        def run():
            try:
                job.update(self.answer(question, history))
            except Exception as e:
                log.info("Weather question failed: %s", e)
                job["error"] = str(e) or "The AI didn't answer."
            job["seconds"] = round(time.time() - job["started"], 1)
            job["done"] = True
        threading.Thread(target=run, name="weather-ask", daemon=True).start()
        return job

    def status(self):
        src = self.source()
        return {"settings": dict(self.settings), "sources": self.sources(),
                "source": {"name": src.get("name"), "model": src.get("model") or ""} if src else None,
                "writing": self.writing, "suggestions": SUGGESTIONS}


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    rv = hub.weather_review

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    def shown(r):
        return {k: v for k, v in r.items() if k != "facts"} if r else None

    @app.get("/api/weather/review")
    def get_review(day: str = ""):
        r = rv.review(day) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or "") else rv.review()
        return {**rv.status(), "review": shown(r), "days": [x["day"] for x in rv.reviews(400)]}

    @app.put("/api/weather/review/settings")
    async def put_review_settings(request: Request):
        try:
            return rv.save_settings(await body_of(request))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/weather/review/write")
    async def write_review(request: Request):
        body = await body_of(request)
        day = str(body.get("day") or "")
        if day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise HTTPException(400, "Give the day as YYYY-MM-DD")
        d = datetime.date.fromisoformat(day) if day else None
        if rv.writing:
            raise HTTPException(409, "A review is being written already. Give it a minute.")
        day_iso = (d or (rv.now().date() - datetime.timedelta(days=1))).isoformat()
        rv.writing = day_iso      # shown straight away; write() sets it again
        threading.Thread(target=rv.write, args=(d, bool(body.get("ai", True))), name="weather-review-now",
                         daemon=True).start()
        return {"writing": day_iso}

    @app.post("/api/weather/ask")
    async def weather_ask(request: Request):
        body = await body_of(request)
        q = " ".join(str(body.get("q") or "").split())[:300]
        if not q:
            raise HTTPException(400, "Type a question")
        if rv.source() is None:
            raise HTTPException(400, "Questions need an AI source. Add one in the AI tab (the local AI model works).")
        hist = []
        for h in (body.get("history") or [])[-3:]:
            if isinstance(h, dict):
                hist.append((str(h.get("q") or "")[:300], str(h.get("a") or "")[:800]))
        job = rv.ask(q, hist)
        return {"id": job["id"]}

    @app.get("/api/weather/ask/{job_id}")
    def weather_ask_job(job_id: str):
        job = rv.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "That question has gone. Ask again.")
        return {**job, "waited": round(time.time() - job["started"])}
