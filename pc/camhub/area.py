"""Your area: local crime, weather warnings, wind, sunrise and sunset, and flood warnings.

Everything here comes from free, official public data. Nothing about you, your cameras or your
recordings is sent: only the postcode (once, to find where it is) and that spot on the map.

- Where you are: the postcode set in Settings > Your area is looked up once with postcodes.io
  (the free postcode service built on Ordnance Survey and ONS open data), which gives the latitude
  and longitude, the council and the region. After that the postcode is not sent anywhere again,
  and only the spot, rounded to about 100 m, is used for the lookups below.
- Local crime (data.police.uk, no key): street-level crime within a mile, month by month. Police
  forces publish each month about 6 to 8 weeks later. Checked twice a day for a new month; when one
  comes out and burglaries or vehicle crime are clearly up on the months before (half as many
  again, and at least 2 more), a heads-up goes to the phones once.
- Met Office warnings (no key): the National Severe Weather Warnings for your region, from the
  Met Office's own warnings feed, checked every 30 minutes. A new warning shows on the Live tab and
  goes to the phones; it clears by itself when the Met Office lifts it.
- Wind and frost forecast (optional, free Met Office DataHub key): the hourly forecast for your
  spot, checked every hour. Gusts at or above your limit mark motion recordings "windy: could be
  plants or bins moving", and can hold their alerts back. Without a key, a Met Office wind warning
  does the same. In the late afternoon, if the forecast low tonight is below your frost temperature,
  a "frost likely tonight" heads-up goes to the phones (or windscreen.py's warning instead, when on).
- Sunrise, sunset, dusk and dawn: worked out on this PC from the spot (nothing is sent). Night
  pictures (nightmode.py) can switch at dusk and dawn instead of at set times.
- Flood warnings (Environment Agency, England only, no key): flood alerts and warnings within a
  few km, checked every 15 minutes. Flood warnings and severe flood warnings go to the phones and
  show on the Live tab until they're lifted; flood alerts (be prepared) can too.

Settings in config.json under "area"; what was found is kept in area/area.json next to it.
"""
import datetime
import json
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

log = logging.getLogger("camhub.area")

POSTCODES_URL = "https://api.postcodes.io/postcodes/"
POLICE_DATES_URL = "https://data.police.uk/api/crimes-street-dates"
POLICE_CRIMES_URL = "https://data.police.uk/api/crimes-street/all-crime"
POLICE_SITE = "https://www.police.uk/"
WARNINGS_URL = "https://www.metoffice.gov.uk/public/data/PWSCache/WarningsRSS/Region/"
WARNINGS_PAGE = "https://www.metoffice.gov.uk/weather/warnings-and-advice/uk-warnings"
DATAHUB_URL = "https://data.hub.api.metoffice.gov.uk/sitespecific/v0/point/hourly"
DATAHUB_REGISTER = "https://datahub.metoffice.gov.uk/"
FLOODS_URL = "https://environment.data.gov.uk/flood-monitoring/id/floods"
FLOODS_PAGE = "https://check-for-flooding.service.gov.uk/"
USER_AGENT = "ASD-Home-Security/1.0 (home security camera software)"
TIMEOUT = 15

# Met Office warning regions, as the warnings feed names them.
REGIONS = {
    "os": "Orkney & Shetland", "he": "Highlands & Eilean Siar", "gr": "Grampian",
    "ta": "Central, Tayside & Fife", "st": "Strathclyde", "dg": "SW Scotland, Lothian Borders",
    "ni": "Northern Ireland", "wl": "Wales", "nw": "North West England", "ne": "North East England",
    "yh": "Yorkshire & Humber", "wm": "West Midlands Region", "em": "East Midlands",
    "ee": "East of England", "sw": "South West England", "se": "London & South East England",
}
# postcodes.io "region" (England) or "country" -> Met Office region.
_REGION_GUESS = {
    "london": "se", "south east": "se", "south west": "sw", "east of england": "ee",
    "east midlands": "em", "west midlands": "wm", "yorkshire and the humber": "yh",
    "north east": "ne", "north west": "nw", "wales": "wl", "northern ireland": "ni",
}
# Scottish councils -> Met Office region (postcodes.io gives the council as admin_district).
_SCOTLAND = {
    "orkney islands": "os", "shetland islands": "os", "highland": "he", "na h-eileanan siar": "he",
    "aberdeen city": "gr", "aberdeenshire": "gr", "moray": "gr",
    "angus": "ta", "dundee city": "ta", "perth and kinross": "ta", "fife": "ta", "stirling": "ta",
    "falkirk": "ta", "clackmannanshire": "ta",
    "dumfries and galloway": "dg", "scottish borders": "dg", "city of edinburgh": "dg",
    "east lothian": "dg", "midlothian": "dg", "west lothian": "dg",
}

CRIME_NAMES = {
    "anti-social-behaviour": "Anti-social behaviour", "bicycle-theft": "Bike theft",
    "burglary": "Burglary", "criminal-damage-arson": "Criminal damage and arson", "drugs": "Drugs",
    "other-theft": "Other theft", "possession-of-weapons": "Weapons", "public-order": "Public order",
    "robbery": "Robbery", "shoplifting": "Shoplifting", "theft-from-the-person": "Theft from a person",
    "vehicle-crime": "Vehicle crime", "violent-crime": "Violence and sexual offences",
    "other-crime": "Other crime",
}
# The crimes that matter most to a home camera; a clear rise in these gets a heads-up.
WATCHED = {"burglary": ("burglary", "burglaries"), "vehicle-crime": ("vehicle crime", "vehicle crimes")}
NEAR_M = 250            # "near you": within this many metres of home
KEEP_MONTHS = 13
FIRST_MONTHS = 7        # months fetched when the postcode is first set (latest + 6 to compare with)
RISE_TIMES = 1.5
RISE_BY = 2

FLOOD_LEVELS = {1: "Severe flood warning", 2: "Flood warning", 3: "Flood alert", 4: "Warning no longer in force"}
WARN_LEVELS = {"yellow": 1, "amber": 2, "red": 3}

CRIME_EVERY = 12 * 3600
WARNINGS_EVERY = 30 * 60
FORECAST_EVERY = 60 * 60
FLOODS_EVERY = 15 * 60
ERROR_RETRY = 10 * 60
FROST_NOTE_HOUR = 16      # the frost heads-up goes from this hour onwards, once a night

DEFAULTS = {
    "postcode": "", "lat": None, "lon": None, "place": "", "region": "", "country": "",
    "warn_region": "",
    "crime": True, "crime_alert": True,
    "weather": True, "warn_level": "yellow", "metoffice_key": "",
    "wind_mph": 35, "hold_windy": False, "frost_forecast": True, "frost_below": 1.0,
    "floods": True, "flood_km": 3, "flood_alerts": False,
}
SECRETS = ("metoffice_key",)


class LookupFailed(Exception):
    pass


def clean_postcode(pc):
    s = re.sub(r"[^A-Za-z0-9]", "", str(pc or "")).upper()[:8]
    if not s:
        return ""
    if not re.fullmatch(r"[A-Z]{1,2}[0-9][A-Z0-9]?[0-9][A-Z]{2}", s):
        raise ValueError("That doesn't look like a UK postcode (like SW1A 1AA)")
    return s[:-3] + " " + s[-3:]


def guess_region(info):
    """Which Met Office warnings region a postcodes.io answer is in."""
    country = str(info.get("country") or "").lower()
    if country == "scotland":
        return _SCOTLAND.get(str(info.get("admin_district") or "").lower(), "st")
    return _REGION_GUESS.get(str(info.get("region") or "").lower()) or _REGION_GUESS.get(country, "")


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    for k in ("crime", "crime_alert", "weather", "hold_windy", "frost_forecast", "floods", "flood_alerts"):
        if k in body:
            out[k] = bool(body[k])
    if "warn_level" in body:
        if body["warn_level"] not in ("yellow", "amber", "red", "off"):
            raise ValueError("Choose yellow, amber, red or off for weather warnings")
        out["warn_level"] = body["warn_level"]
    if "warn_region" in body:
        r = str(body["warn_region"] or "")
        if r and r not in REGIONS:
            raise ValueError("Choose one of the Met Office regions")
        out["warn_region"] = r
    for k, lo, hi in (("wind_mph", 15, 80), ("flood_km", 1, 20)):
        if k in body:
            try:
                out[k] = int(max(lo, min(hi, int(float(body[k])))))
            except (TypeError, ValueError):
                raise ValueError(f"{'Wind speed' if k == 'wind_mph' else 'Distance'} must be a number")
    if "frost_below" in body:
        try:
            out["frost_below"] = round(max(-10.0, min(5.0, float(body["frost_below"]))), 1)
        except (TypeError, ValueError):
            raise ValueError("The frost temperature must be a number")
    if "metoffice_key" in body and body["metoffice_key"] is not None:
        v = str(body["metoffice_key"]).strip()
        if v != "saved":       # the page shows "saved" for a key it isn't sent back
            out["metoffice_key"] = v[:2000]
    return out


# ---- maths ------------------------------------------------------------------------------------

def distance_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _sun_utc(day, lat, lon, angle):
    """(rise, set) as UTC datetimes for the sun crossing `angle` degrees, on `day`. None for a
    day it doesn't (midsummer in the far north). From the sunrise equation; within a minute or two."""
    jd_noon = day.toordinal() + 1721424.5 + 0.5
    n = round(jd_noon - 2451545.0)
    j = n - lon / 360.0
    m = (357.5291 + 0.98560028 * j) % 360
    mr = math.radians(m)
    c = 1.9148 * math.sin(mr) + 0.02 * math.sin(2 * mr) + 0.0003 * math.sin(3 * mr)
    lam = math.radians((m + c + 180 + 102.9372) % 360)
    transit = 2451545.0 + j + 0.0053 * math.sin(mr) - 0.0069 * math.sin(2 * lam)
    dec = math.asin(math.sin(lam) * math.sin(math.radians(23.4397)))
    phi = math.radians(lat)
    cos_w = (math.sin(math.radians(angle)) - math.sin(phi) * math.sin(dec)) / (math.cos(phi) * math.cos(dec))
    if cos_w < -1 or cos_w > 1:
        return None
    w = math.degrees(math.acos(cos_w))

    def to_dt(jd):
        return datetime.datetime.fromtimestamp((jd - 2440587.5) * 86400, tz=datetime.timezone.utc)
    return to_dt(transit - w / 360), to_dt(transit + w / 360)


def sun_times(day, lat, lon):
    """Dawn, sunrise, sunset and dusk on `day`, as local (this PC's time zone) datetimes without a
    time zone. Dawn and dusk are civil twilight: when it's light enough to see without lights."""
    out = {}
    for name, angle in (("sun", -0.833), ("civil", -6.0)):
        r = _sun_utc(day, lat, lon, angle)
        if r is None:
            out[name] = (None, None)
        else:
            out[name] = tuple(t.astimezone().replace(tzinfo=None) for t in r)
    return {"dawn": out["civil"][0], "sunrise": out["sun"][0], "sunset": out["sun"][1], "dusk": out["civil"][1]}


def is_dark(now, lat, lon):
    """Is it between dusk and dawn at `now` (local datetime)? None if it can't be worked out."""
    t = sun_times(now.date(), lat, lon)
    if t["dawn"] is None or t["dusk"] is None:
        return None
    return now < t["dawn"] or now >= t["dusk"]


def _hhmm(t):
    return t.strftime("%H:%M") if t else None


# ---- reading what the services send -------------------------------------------------------------

def summarise_crimes(crimes, lat, lon):
    """One month's list from data.police.uk -> counts by category and the watched ones near home."""
    by_cat, near = {}, []
    for c in crimes or []:
        if not isinstance(c, dict):
            continue
        cat = str(c.get("category") or "other-crime")
        by_cat[cat] = by_cat.get(cat, 0) + 1
        loc = c.get("location") or {}
        try:
            d = distance_m(lat, lon, float(loc.get("latitude")), float(loc.get("longitude")))
        except (TypeError, ValueError):
            continue
        if d <= NEAR_M and cat in WATCHED:
            street = str(((loc.get("street") or {}).get("name")) or "").strip()
            outcome = (c.get("outcome_status") or {}).get("category") if isinstance(c.get("outcome_status"), dict) else None
            near.append({"category": cat, "street": street[:80], "metres": int(round(d)),
                         "outcome": str(outcome)[:80] if outcome else None})
    near.sort(key=lambda x: x["metres"])
    return {"total": sum(by_cat.values()), "by_category": by_cat, "near": near[:20]}


def month_name(m):
    try:
        return datetime.datetime.strptime(m, "%Y-%m").strftime("%B %Y")
    except (TypeError, ValueError):
        return str(m)


def crime_rises(months):
    """Watched categories that clearly rose in the latest month, compared with the months before.
    months: {"2026-09": summary, ...}. Returns [{"category", "count", "usual", "near"}]."""
    keys = sorted(months)
    if len(keys) < 3:
        return []
    latest, before = keys[-1], keys[-7:-1]
    out = []
    for cat in WATCHED:
        now = months[latest]["by_category"].get(cat, 0)
        usual = sum(months[k]["by_category"].get(cat, 0) for k in before) / len(before)
        if now >= usual * RISE_TIMES and now - usual >= RISE_BY:
            near = [n for n in months[latest].get("near", []) if n["category"] == cat]
            out.append({"category": cat, "count": now, "usual": round(usual, 1), "near": near})
    return out


def rise_message(month, rises):
    parts = []
    for r in rises:
        one, many = WATCHED[r["category"]]
        usual = r["usual"]
        usual_words = "fewer than 1" if usual < 1 else f"about {usual:g}".replace(".0", "")
        s = f"{r['count']} {many if r['count'] != 1 else one} within a mile (usually {usual_words} a month)"
        if r["near"]:
            streets = sorted({n["street"] for n in r["near"] if n["street"]})
            s += f", {len(r['near'])} within {NEAR_M} m"
            if streets:
                s += " (" + ", ".join(streets[:2]).lower().replace("on or near ", "near ") + ")"
        parts.append(s)
    return f"In {month_name(month)} there were " + "; and ".join(parts) + ". Worth checking doors, windows and cars are locked."


_VALID = re.compile(r"valid from\s+(\d{4})\s+\w{3}\s+(\d{1,2})\s+(\w{3})\s+to\s+(\d{4})\s+\w{3}\s+(\d{1,2})\s+(\w{3})", re.I)
_WARN_TITLE = re.compile(r"(yellow|amber|red)\s+warning\s+of\s+(.+?)(?:\s+affecting\s+(.+))?$", re.I)


def _when(hhmm, day, mon, today):
    try:
        m = datetime.datetime.strptime(mon[:3].title(), "%b").month
        y = today.year
        if m < today.month - 6:
            y += 1
        elif m > today.month + 6:
            y -= 1
        return datetime.datetime(y, m, int(day), int(hhmm[:2]), int(hhmm[2:]))
    except (ValueError, TypeError):
        return None


def parse_warnings(xml_bytes, today=None):
    """The Met Office warnings feed (RSS) -> [{"id", "level", "what", "areas", "title", "text",
    "from", "to", "link"}]. Lenient: anything it can't read is left as None."""
    today = today or datetime.datetime.now()
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        raise LookupFailed("the Met Office warnings weren't readable")
    out = []
    for item in root.iter("item"):
        def get(tag):
            el = item.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""
        title, text, link = get("title"), get("description"), get("link")
        wid = get("guid") or link or title
        m = _WARN_TITLE.search(title)
        level = m.group(1).lower() if m else None
        what = m.group(2).strip().lower() if m else ""
        areas = (m.group(3) or "").strip() if m else ""
        start = end = None
        v = _VALID.search(text) or _VALID.search(title)
        if v:
            start = _when(v.group(1), v.group(2), v.group(3), today)
            end = _when(v.group(4), v.group(5), v.group(6), today)
            if start and end and end < start:
                end = end.replace(year=end.year + 1)
        out.append({"id": wid[:300], "level": level, "what": what[:80], "areas": areas[:200],
                    "title": title[:300], "text": re.sub(r"<[^>]+>", " ", text)[:1500].strip(),
                    "from": start.isoformat(timespec="minutes") if start else None,
                    "to": end.isoformat(timespec="minutes") if end else None,
                    "link": link if link.startswith("https://") else WARNINGS_PAGE})
    return out


def warning_active(w, now, ahead_hours=3):
    """In force now (or within `ahead_hours`)? Unknown times count as in force."""
    try:
        start = datetime.datetime.fromisoformat(w["from"]) if w.get("from") else None
        end = datetime.datetime.fromisoformat(w["to"]) if w.get("to") else None
    except ValueError:
        return True
    if end and now > end:
        return False
    if start and ahead_hours is not None and now < start - datetime.timedelta(hours=ahead_hours):
        return False
    return True


MS_TO_MPH = 2.23694


def parse_forecast(d, now_utc=None):
    """Met Office DataHub hourly site-specific forecast -> [{"time" (UTC iso), "temp", "low",
    "wind", "gust", "hum" (%), "rain_prob" (%), "rain_mm", "code" (Met Office weather code)}] for the next
    36 hours, winds in mph."""
    now_utc = now_utc or datetime.datetime.now(datetime.timezone.utc)
    try:
        series = d["features"][0]["properties"]["timeSeries"]
    except (KeyError, IndexError, TypeError):
        raise LookupFailed("the Met Office forecast wasn't readable")
    out = []
    for h in series or []:
        try:
            t = datetime.datetime.strptime(str(h["time"]).replace("Z", ""), "%Y-%m-%dT%H:%M").replace(tzinfo=datetime.timezone.utc)
        except (KeyError, ValueError):
            continue
        if t < now_utc - datetime.timedelta(hours=1) or t > now_utc + datetime.timedelta(hours=36):
            continue

        def num(k, scale=1.0):
            v = h.get(k)
            return None if v is None else round(float(v) * scale, 1)
        gust = h.get("windGustSpeed10m", h.get("max10mWindGust"))
        out.append({"time": t.isoformat(timespec="minutes"), "temp": num("screenTemperature"),
                    "low": num("minScreenAirTemp") if h.get("minScreenAirTemp") is not None else num("screenTemperature"),
                    "wind": num("windSpeed10m", MS_TO_MPH),
                    "gust": None if gust is None else round(float(gust) * MS_TO_MPH, 1),
                    "hum": num("screenRelativeHumidity"), "rain_prob": num("probOfPrecipitation"), "rain_mm": num("totalPrecipAmount"),
                    "code": None if h.get("significantWeatherCode") is None else int(h["significantWeatherCode"])})
    return out


def parse_floods(d, lat, lon):
    out = []
    for f in (d or {}).get("items") or []:
        try:
            level = int(f.get("severityLevel"))
        except (TypeError, ValueError):
            continue
        if level not in (1, 2, 3):
            continue
        area = f.get("floodArea") or {}
        out.append({"id": str(f.get("floodAreaID") or f.get("@id") or f.get("description"))[:120],
                    "level": level, "severity": FLOOD_LEVELS[level],
                    "where": str(f.get("description") or area.get("riverOrSea") or "")[:200],
                    "river": str(area.get("riverOrSea") or "")[:100],
                    "message": str(f.get("message") or "")[:2000].strip(),
                    "changed": f.get("timeSeverityChanged") or f.get("timeMessageChanged") or f.get("timeRaised")})
    out.sort(key=lambda x: x["level"])
    return out


# ---- the service -----------------------------------------------------------------------------------

class Area:
    TICK = 60

    def __init__(self, hub, folder=None, clock=time.time, now=datetime.datetime.now, opener=None):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.now = now
        self.opener = opener or self._open
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(self.config.path)), "area")
        os.makedirs(self.folder, exist_ok=True)
        self._path = os.path.join(self.folder, "area.json")
        self.config.data["area"] = clean_settings({}, self.config.data.get("area"))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._due = {}           # job -> clock time it's next due
        self.errors = {}         # job -> last problem, in words
        self.data = {"crime": {}, "crime_told": None, "crime_latest": None, "warnings": [],
                     "warnings_told": [], "forecast": [], "forecast_at": None, "floods": [],
                     "floods_told": {}, "frost_told": None, "checked": {}}
        try:
            with open(self._path, encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                self.data.update({k: v for k, v in saved.items() if k in self.data})
        except (OSError, ValueError):
            pass

    @property
    def settings(self):
        return self.config.data["area"]

    def located(self):
        s = self.settings
        return s.get("lat") is not None and s.get("lon") is not None

    def spot(self):
        """Home, rounded to about 100 m: all the services below are told no more than this."""
        s = self.settings
        return round(float(s["lat"]), 3), round(float(s["lon"]), 3)

    def _save(self):
        with self._lock:
            tmp = self._path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f)
                os.replace(tmp, self._path)
            except OSError:
                log.exception("Couldn't save the area details")

    # ---- talking to the services ----

    @staticmethod
    def _open(url, headers=None):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, (e.read() if hasattr(e, "read") else b"")

    def _get(self, url, who, headers=None, as_json=True):
        try:
            status, body = self.opener(url, headers)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise LookupFailed(f"couldn't reach {who} ({getattr(e, 'reason', e)})")
        if status == 404:
            return None
        if status in (401, 403):
            raise LookupFailed(f"{who} didn't accept the request" + (". Check the Met Office key." if "DataHub" in who else ""))
        if status == 429:
            raise LookupFailed(f"{who} is busy, trying again later")
        if status >= 300:
            raise LookupFailed(f"{who} answered {status}")
        if not as_json:
            return body
        try:
            return json.loads(body or b"null")
        except ValueError:
            raise LookupFailed(f"{who}'s answer wasn't readable")

    # ---- settings ----

    def update_settings(self, body):
        """Saves the settings. A new postcode is looked up straight away (raises ValueError if it
        isn't a real one), and everything is checked again for the new spot."""
        with self._lock:
            new = clean_settings(body, self.settings)
            moved = False
            if "postcode" in body:
                pc = clean_postcode(body["postcode"])
                if pc != self.settings.get("postcode") or (pc and not self.located()):
                    moved = True
                    if pc:
                        info = self.find_postcode(pc)
                        if not body.get("warn_region"):
                            new["warn_region"] = guess_region(info) or new["warn_region"]
                        info.pop("admin_district", None)
                        new.update(info)
                    else:
                        new.update({"postcode": "", "lat": None, "lon": None, "place": "", "region": "",
                                    "country": "", "warn_region": ""})
            key_changed = new["metoffice_key"] != self.settings.get("metoffice_key")
            region_changed = new["warn_region"] != self.settings.get("warn_region")
            self.config.data["area"] = new
            self.config.save()
            if moved:
                self.data.update({"crime": {}, "crime_told": None, "crime_latest": None, "warnings": [],
                                  "forecast": [], "forecast_at": None, "floods": [], "checked": {}})
                self._clear_all_alerts()
                self._due.clear()
            if key_changed:
                self._due.pop("forecast", None)
                if not new["metoffice_key"]:
                    self.data["forecast"] = []
            if region_changed:
                self._due.pop("warnings", None)
            if not new["floods"]:
                self._clear_floods()
            self._save()
        return self.public()

    def find_postcode(self, pc):
        try:
            d = self._get(POSTCODES_URL + urllib.parse.quote(pc.replace(" ", "")), "the postcode lookup")
        except LookupFailed as e:
            raise ValueError(f"Couldn't look up the postcode: {e}")
        r = (d or {}).get("result") if isinstance(d, dict) else None
        if not r or r.get("latitude") is None:
            raise ValueError(f"{pc} isn't a postcode that's in use. Check it and try again.")
        place = ", ".join(x for x in (r.get("admin_ward"), r.get("admin_district")) if x)
        return {"postcode": r.get("postcode") or pc, "lat": float(r["latitude"]), "lon": float(r["longitude"]),
                "place": place[:120], "region": str(r.get("region") or "")[:60],
                "country": str(r.get("country") or "")[:40], "admin_district": r.get("admin_district")}

    # ---- running ----

    def start(self):
        threading.Thread(target=self._loop, name="area", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        if self._stop.wait(45):
            return
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Area check failed")
            if self._stop.wait(self.TICK):
                return

    def tick(self, force=False):
        """Runs whichever checks are due."""
        if not self.located():
            return
        s = self.settings
        jobs = (("floods", s["floods"], self.check_floods, FLOODS_EVERY),
                ("warnings", s["weather"] and s["warn_region"], self.check_warnings, WARNINGS_EVERY),
                ("forecast", s["weather"] and s["metoffice_key"], self.check_forecast, FORECAST_EVERY),
                ("crime", s["crime"], self.check_crime, CRIME_EVERY))
        for name, on, job, every in jobs:
            if not on or (not force and self.clock() < self._due.get(name, 0)):
                continue
            try:
                job()
                self.errors.pop(name, None)
                self._due[name] = self.clock() + every
                self.data["checked"][name] = self.now().isoformat(timespec="seconds")
            except LookupFailed as e:
                self.errors[name] = str(e)
                self._due[name] = self.clock() + ERROR_RETRY
                log.warning("Area %s check: %s", name, e)
            except Exception as e:
                self.errors[name] = "something went wrong"
                self._due[name] = self.clock() + ERROR_RETRY
                log.exception("Area %s check failed: %s", name, e)
        if s["weather"] and s["frost_forecast"]:
            self.check_frost_tonight()
        self._save()

    def refresh(self):
        self.tick(force=True)
        return self.public()

    # ---- crime ----

    def check_crime(self):
        dates = self._get(POLICE_DATES_URL, "police.uk") or []
        months = sorted({str(x.get("date")) for x in dates if isinstance(x, dict) and x.get("date")})
        if not months:
            raise LookupFailed("police.uk didn't say which months it has")
        latest = months[-1]
        if latest == self.data.get("crime_latest") and latest in self.data["crime"]:
            return
        want = [m for m in months[-FIRST_MONTHS:] if m not in self.data["crime"]]
        lat, lon = self.spot()
        for m in want:
            q = urllib.parse.urlencode({"lat": f"{lat:.3f}", "lng": f"{lon:.3f}", "date": m})
            crimes = self._get(f"{POLICE_CRIMES_URL}?{q}", "police.uk")
            if crimes is None:
                continue
            self.data["crime"][m] = summarise_crimes(crimes, *self.spot())
        for m in sorted(self.data["crime"])[:-KEEP_MONTHS]:
            self.data["crime"].pop(m, None)
        first = self.data.get("crime_latest") is None
        self.data["crime_latest"] = latest
        rises = crime_rises(self.data["crime"])
        if rises and self.settings["crime_alert"] and self.data.get("crime_told") != latest and not first:
            self.data["crime_told"] = latest
            self._note("crime", "Heads-up: more " + " and ".join(WATCHED[r["category"]][0] for r in rises) + " near you",
                       rise_message(latest, rises))
        elif first:
            # The first look shouldn't alert about months that came out long ago; the card shows them.
            self.data["crime_told"] = latest

    def crime_summary(self):
        months = self.data["crime"]
        if not months:
            return None
        keys = sorted(months)
        latest = keys[-1]
        before = keys[-7:-1]
        cur = months[latest]
        cats = []
        for cat, n in sorted(cur["by_category"].items(), key=lambda kv: -kv[1]):
            usual = (sum(months[k]["by_category"].get(cat, 0) for k in before) / len(before)) if before else None
            cats.append({"category": cat, "name": CRIME_NAMES.get(cat, cat.replace("-", " ").capitalize()),
                         "count": n, "usual": None if usual is None else round(usual, 1),
                         "watched": cat in WATCHED})
        for cat in WATCHED:
            if cat not in cur["by_category"]:
                usual = (sum(months[k]["by_category"].get(cat, 0) for k in before) / len(before)) if before else None
                cats.append({"category": cat, "name": CRIME_NAMES[cat], "count": 0,
                             "usual": None if usual is None else round(usual, 1), "watched": True})
        trend = [{"month": k, "total": months[k]["total"],
                  **{c: months[k]["by_category"].get(c, 0) for c in WATCHED}} for k in keys]
        return {"month": latest, "month_name": month_name(latest), "total": cur["total"],
                "categories": cats, "near": cur.get("near", []), "trend": trend,
                "rises": crime_rises(months), "radius": "1 mile", "near_m": NEAR_M}

    # ---- Met Office warnings ----

    def check_warnings(self):
        region = self.settings["warn_region"]
        body = self._get(WARNINGS_URL + region, "the Met Office", as_json=False)
        if body is None:
            raise LookupFailed("the Met Office has no warnings feed for that region")
        warnings = parse_warnings(body, self.now())
        self.data["warnings"] = warnings
        self._tell_warnings()

    def active_warnings(self):
        """In force now or within 3 hours (what makes it windy now)."""
        now = self.now()
        return [w for w in self.data["warnings"] if warning_active(w, now)]

    def current_warnings(self):
        """Every warning that hasn't ended yet, including ones for the next few days."""
        now = self.now()
        return [w for w in self.data["warnings"] if warning_active(w, now, ahead_hours=None)]

    def _tell_warnings(self):
        health = getattr(self.hub, "health", None)
        lvl = WARN_LEVELS.get(self.settings["warn_level"], 99)
        active = {w["id"]: w for w in self.current_warnings()
                  if WARN_LEVELS.get(w.get("level") or "yellow", 1) >= lvl}
        told = set(self.data.get("warnings_told") or [])
        for wid, w in active.items():
            if wid not in told and health is not None:
                when = ""
                if w.get("from") and w.get("to"):
                    a, b = (datetime.datetime.fromisoformat(w[k]) for k in ("from", "to"))
                    when = f" From {a.strftime('%H:%M %a %d %b')} to {b.strftime('%H:%M %a %d %b')}."
                level = (w.get("level") or "").title()
                title = f"Met Office {level.lower() + ' ' if level else ''}warning: {w.get('what') or 'weather'}".strip()
                extra = " Gusts can set off motion alerts with plants and bins moving." if "wind" in (w.get("what") or "") else ""
                health._raise("area:warn:" + wid, "weather", None, title, (w.get("areas") or "Your region") + "." + when + extra)
        for wid in told - set(active):
            if health is not None:
                health._clear("area:warn:" + wid, quiet=True)
        self.data["warnings_told"] = sorted(active)

    # ---- wind and frost forecast ----

    def check_forecast(self):
        lat, lon = self.spot()
        q = urllib.parse.urlencode({"latitude": f"{lat:.3f}", "longitude": f"{lon:.3f}",
                                    "excludeParameterMetadata": "true"})
        d = self._get(f"{DATAHUB_URL}?{q}", "the Met Office DataHub",
                      headers={"apikey": self.settings["metoffice_key"], "Accept": "application/json"})
        if d is None:
            raise LookupFailed("the Met Office DataHub had no forecast for your spot")
        self.data["forecast"] = parse_forecast(d)
        self.data["forecast_at"] = self.now().isoformat(timespec="minutes")

    def _hour_now(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        best = None
        for h in self.data.get("forecast") or []:
            t = datetime.datetime.fromisoformat(h["time"])
            if t <= now + datetime.timedelta(minutes=30):
                best = h
        if best is not None:
            t = datetime.datetime.fromisoformat(best["time"])
            if now - t > datetime.timedelta(hours=2):
                return None
        return best

    def wind_now(self):
        """{"gust", "wind", "windy", "why"}: is it windy enough here for plants and bins to set off
        motion? From the forecast if there's a key, otherwise from a Met Office wind warning."""
        s = self.settings
        if not self.located() or not s["weather"]:
            return {"windy": False}
        h = self._hour_now()
        if h is not None and h.get("gust") is not None:
            windy = h["gust"] >= s["wind_mph"]
            return {"windy": windy, "gust": h["gust"], "wind": h.get("wind"),
                    "why": f"gusts of {h['gust']:.0f} mph" if windy else ""}
        for w in self.active_warnings():
            if "wind" in (w.get("what") or ""):
                return {"windy": True, "why": f"{w.get('level') or 'a'} wind warning".strip()}
        return {"windy": False}

    def frost_tonight(self):
        """The lowest forecast temperature between now and tomorrow's sunrise, or None."""
        if not self.located() or not self.data.get("forecast"):
            return None
        now = self.now()
        tomorrow = sun_times(now.date() + datetime.timedelta(days=1), *self.spot())["sunrise"]
        until = (tomorrow or now + datetime.timedelta(hours=16)).astimezone(datetime.timezone.utc)
        start = datetime.datetime.now(datetime.timezone.utc)
        lows = []
        for h in self.data["forecast"]:
            t = datetime.datetime.fromisoformat(h["time"])
            if start - datetime.timedelta(hours=1) <= t <= until and h.get("low") is not None:
                lows.append((h["low"], t))
        if not lows:
            return None
        low, at = min(lows)
        return {"low": low, "at": at.astimezone().strftime("%H:%M")}

    def check_frost_tonight(self):
        ws = getattr(self.hub, "windscreen", None)
        if ws is not None and ws.enabled:
            return      # it sends this evening's one frost warning, with when to scrape the car
        now = self.now()
        if now.hour < FROST_NOTE_HOUR or self.data.get("frost_told") == now.date().isoformat():
            return
        f = self.frost_tonight()
        if f is None:
            return
        self.data["frost_told"] = now.date().isoformat()
        if f["low"] < self.settings["frost_below"]:
            self._note("frost", f"Frost likely tonight: down to {f['low']:.0f}°C",
                       f"The Met Office forecast for your area says it will be coldest around {f['at']}. "
                       "Worth covering the car windscreen and bringing in anything that might freeze.")

    # ---- floods ----

    def check_floods(self):
        lat, lon = self.spot()
        q = urllib.parse.urlencode({"lat": f"{lat:.3f}", "long": f"{lon:.3f}", "dist": self.settings["flood_km"]})
        d = self._get(f"{FLOODS_URL}?{q}", "the Environment Agency")
        self.data["floods"] = parse_floods(d, lat, lon)
        self._tell_floods()

    def _tell_floods(self):
        health = getattr(self.hub, "health", None)
        told = dict(self.data.get("floods_told") or {})
        notify_level = 3 if self.settings["flood_alerts"] else 2
        now = {}
        for f in self.data["floods"]:
            if f["level"] > notify_level:
                continue
            now[f["id"]] = f["level"]
            if told.get(f["id"]) != f["level"] and health is not None:
                # New, or the severity changed: say so (a fresh alert, not just new words).
                health._clear("area:flood:" + f["id"], quiet=True)
                msg = f["message"].split("\n")[0][:400] if f["message"] else ""
                health._raise("area:flood:" + f["id"], "flood", None, f"{f['severity']}: {f['where']}",
                              msg or "From the Environment Agency. Check for flooding at check-for-flooding.service.gov.uk.")
        for fid in set(told) - set(now):
            if health is not None:
                health._clear("area:flood:" + fid, title="Flood warning lifted",
                              message="The Environment Agency has lifted the flood warning near you.")
        self.data["floods_told"] = now

    def _clear_floods(self):
        health = getattr(self.hub, "health", None)
        for fid in list(self.data.get("floods_told") or {}):
            if health is not None:
                health._clear("area:flood:" + fid, quiet=True)
        self.data["floods_told"] = {}

    def _clear_all_alerts(self):
        self._clear_floods()
        health = getattr(self.hub, "health", None)
        for wid in self.data.get("warnings_told") or []:
            if health is not None:
                health._clear("area:warn:" + wid, quiet=True)
        self.data["warnings_told"] = []

    # ---- notes to the phones ----

    def _note(self, kind, title, message):
        log.info("Area: %s. %s", title, message)
        self.hub.events.publish({"type": "area_note", "kind": kind, "title": title, "message": message,
                                 "time": self.now().isoformat(timespec="seconds")})

    # ---- motion in the wind ----

    def tag_event(self, e):
        """Marks motion recordings that start while it's windy, and holds their alerts back if
        that's what was chosen. People and smart alerts are never touched."""
        if e.get("type") != "clip_started" or e.get("person") or e.get("smart"):
            return e
        try:
            w = self.wind_now()
        except Exception:
            return e
        if w.get("windy"):
            e["windy"] = True
            e["windy_note"] = f"Windy ({w.get('why') or 'strong gusts'}): could be plants or bins moving."
            if self.settings["hold_windy"] and "alert" not in e:
                e["alert"] = False
                e["held"] = "windy"
        return e

    # ---- night pictures at dusk and dawn ----

    def is_dark(self, now=None):
        if not self.located():
            return None
        return is_dark(now or self.now(), *self.spot())

    def sun(self, day=None):
        if not self.located():
            return None
        t = sun_times(day or self.now().date(), *self.spot())
        return {k: _hhmm(v) for k, v in t.items()}

    # ---- for the page ----

    def public(self):
        s = dict(self.settings)
        out = {k: v for k, v in s.items() if k not in SECRETS}
        out["saved"] = {k: bool(s.get(k)) for k in SECRETS}
        out["located"] = self.located()
        out["regions"] = [{"code": k, "name": v} for k, v in REGIONS.items()]
        out["links"] = {"police": POLICE_SITE, "warnings": WARNINGS_PAGE, "floods": FLOODS_PAGE,
                        "datahub": DATAHUB_REGISTER}
        out["errors"] = dict(self.errors)
        out["checked"] = dict(self.data.get("checked") or {})
        if not self.located():
            return out
        today = self.now().date()
        out["sun"] = {"today": self.sun(today), "tomorrow": self.sun(today + datetime.timedelta(days=1)),
                      "dark": self.is_dark()}
        out["crime_data"] = self.crime_summary() if s["crime"] else None
        out["warnings"] = self.current_warnings() if s["weather"] and s["warn_region"] else []
        out["wind"] = self.wind_now()
        h = self._hour_now()
        out["now"] = h
        out["frost"] = self.frost_tonight() if s["metoffice_key"] else None
        out["flood_list"] = self.data["floods"] if s["floods"] else []
        out["england"] = (s.get("country") or "England") == "England"
        return out


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request

    area = hub.area

    @app.get("/api/area")
    def get_area():
        return area.public()

    @app.put("/api/area")
    async def put_area(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            out = await asyncio.to_thread(area.update_settings, body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if area.located():
            threading.Thread(target=area.tick, kwargs={"force": True}, daemon=True).start()
        return out

    @app.post("/api/area/refresh")
    async def refresh():
        if not area.located():
            raise HTTPException(400, "Set your postcode first")
        return await asyncio.to_thread(area.refresh)
