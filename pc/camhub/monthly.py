"""The monthly security report: a PDF of the month before, made on the PC on the 1st.

What's in it (all from what this PC already keeps, nothing is sent anywhere to make it):
- At a glance: visitors, strangers, vehicles, parcels, recordings and alerts, each against the
  month before, and a few sentences about the month.
- Visitors per day, and the busiest times of the week (stats.py counts).
- Unknown visitors with their pictures and how often they came (visitors.py), people and number
  plates from the Who's been log (sightings.py), and parcels.
- Alerts by type, and the notable ones (strangers, loitering, parcels taken, camera problems).
- Camera health: time online, how often and how long a camera was offline, and the disk.
- Garden temperature, when a Sonoff sensor is set up (climate.py): lows, highs and frosty days.
- Hot spots: where movement happened in each camera's picture.

On the 1st of the month (at the time set, 08:00 unless you change it, or later that week if the
PC was off) the report for the month before is made, kept in stats/reports/ next to
config.json, and the phones are told it's ready (event "monthly_report"). Any month, including
this one so far, can also be made from the Stats tab. Reports older than two years are deleted.
"""
import calendar
import datetime
import logging
import os
import re
import threading

import cv2
import numpy as np

from . import pdfdoc

log = logging.getLogger("camhub.monthly")

MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
KEEP_MONTHS = 24
CATCH_UP_DAYS = 7         # if the PC was off on the 1st, the report is still made that week

# Print-friendly colours, matching the app's light theme.
INK = "#0f172a"
MUTED = "#5b6781"
LINE = "#dbe2ee"
PANEL = "#eef2f8"
ACCENT = "#2563eb"
NAVY = "#0b1020"
GREEN = "#16a34a"
AMBER = "#d97706"
RED = "#dc2626"
GREY = "#94a3b8"

ALERT_NAMES = {
    "stranger": "Strangers", "returning_stranger": "Returning strangers", "known_person": "Family arriving",
    "vehicle": "Vehicles", "loitering": "Loitering", "line_crossed": "Line crossed",
    "suspicious": "Suspicious behaviour", "animal": "Animals", "car_security": "Car security",
    "parcel_arrived": "Parcels delivered", "parcel_taken": "Parcels taken", "doorbell": "Doorbell presses",
    "ai_alert": "AI alerts", "tamper": "Camera tampering", "frost": "Frost",
    "problem:camera_offline": "Camera offline", "problem:disk_low": "Disk nearly full",
    "problem:disk_folder": "Recordings couldn't be saved", "problem:recording_failed": "Recording failed",
    "problem:frost": "Frost warnings", "problem:camera_tamper": "Camera covered, blurred or moved",
}
# Listed one by one in the report (the rest are only counted).
NOTABLE = ("stranger", "returning_stranger", "loitering", "suspicious", "car_security", "line_crossed", "parcel_taken", "tamper",
           "doorbell", "ai_alert")
SKIP = ("who_is_this", "bins_not_out")

MARGIN = 40
PAGE_BOTTOM = pdfdoc.A4_H - 50


def month_range(month):
    """'2026-11' -> (first day, last day)."""
    m = MONTH_RE.match(str(month or ""))
    if not m:
        raise ValueError("Month should look like 2026-11")
    y, mo = int(m.group(1)), int(m.group(2))
    return datetime.date(y, mo, 1), datetime.date(y, mo, calendar.monthrange(y, mo)[1])


def month_before(month):
    first, _ = month_range(month)
    return (first - datetime.timedelta(days=1)).strftime("%Y-%m")


def month_name(month):
    first, _ = month_range(month)
    return first.strftime("%B %Y")


def plural(n, one, many=None):
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def change(now, before, name):
    """'12% more than October', 'about the same as October' or '' (no figures for then)."""
    if not before:
        return ""
    pc = round(100 * (now - before) / before)
    if abs(pc) < 5:
        return f"about the same as {name}"
    return f"{abs(pc)}% {'more' if pc > 0 else 'fewer'} than {name}"


def fmt_hour(h):
    return datetime.time(h).strftime("%I%p").lstrip("0").lower()


def fmt_when(iso):
    try:
        d = datetime.datetime.fromisoformat(str(iso)[:19])
    except ValueError:
        return str(iso or "")
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b, %H:%M')}"


def fmt_day(day):
    try:
        d = datetime.date.fromisoformat(str(day)[:10])
    except ValueError:
        return str(day or "")
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def fmt_minutes(m):
    m = int(round(m))
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h} h {m} min" if m else f"{h} h"
    return f"{h // 24} days {h % 24} h"


def fmt_bytes(n):
    if n is None:
        return "-"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


# ---------------------------------------------------------------------------------------------
# Gathering the figures
# ---------------------------------------------------------------------------------------------

class MonthlyReports:
    def __init__(self, stats):
        self.stats = stats
        self.hub = stats.hub
        self.folder = os.path.join(stats.folder, "reports")
        self._make_lock = threading.Lock()

    # ---- when ----

    def tick(self, now=None):
        s = self.stats.settings
        if not s.get("monthly_report"):
            return None
        now = now or datetime.datetime.now()
        if now.day > CATCH_UP_DAYS or (now.day == 1 and now.strftime("%H:%M") < s.get("monthly_time", "08:00")):
            return None
        month = month_before(now.strftime("%Y-%m"))
        with self.stats._lock:
            if self.stats.db.execute("SELECT 1 FROM monthly WHERE month = ?", (month,)).fetchone():
                return None
        return self.send(month, today=now.date())

    # ---- files ----

    def path(self, month):
        month_range(month)
        return os.path.join(self.folder, f"security-report-{month}.pdf")

    def made(self, limit=24):
        with self.stats._lock:
            rows = [dict(r) for r in self.stats.db.execute(
                "SELECT month, made, title, text FROM monthly ORDER BY month DESC LIMIT ?", (limit,))]
        for r in rows:
            r["ready"] = os.path.isfile(self.path(r["month"]))
        return rows

    def pdf(self, month, today=None, fresh=False):
        """The PDF for a month: the one kept from the 1st if there is one, otherwise made now.
        A month that hasn't finished is always made fresh (it's "so far")."""
        today = today or datetime.date.today()
        first, last = month_range(month)
        if first > today:
            raise ValueError("That month hasn't started yet")
        p = self.path(month)
        if not fresh and last < today and os.path.isfile(p):
            with open(p, "rb") as f:
                return f.read()
        with self._make_lock:
            data, _ = self.build(month, today)
            if last < today:
                self._keep(month, data)
            return data

    def _keep(self, month, data):
        os.makedirs(self.folder, exist_ok=True)
        p = self.path(month)
        with open(p + ".tmp", "wb") as f:
            f.write(data)
        os.replace(p + ".tmp", p)
        self._tidy_files()

    def _tidy_files(self):
        try:
            names = sorted(n for n in os.listdir(self.folder) if re.fullmatch(r"security-report-\d{4}-\d{2}\.pdf", n))
        except OSError:
            return
        for n in names[:-KEEP_MONTHS] if len(names) > KEEP_MONTHS else []:
            try:
                os.remove(os.path.join(self.folder, n))
            except OSError:
                pass

    def build(self, month, today=None):
        """(PDF bytes, the figures it was made from)."""
        figures = self.gather(month, today)
        return render(figures), figures

    def send(self, month, today=None, test=False):
        """Makes the report, keeps it and tells the phones (test: not counted as the month's one)."""
        today = today or datetime.date.today()
        with self._make_lock:
            data, f = self.build(month, today)
            done = f["last"] < today.isoformat()
            if done:
                self._keep(month, data)
        made = datetime.datetime.now().isoformat(timespec="seconds")
        title, text = headline(f)
        if not test:
            with self.stats._lock:
                self.stats.db.execute("INSERT OR REPLACE INTO monthly (month, made, file, title, text) VALUES (?, ?, ?, ?, ?)",
                                      (month, made, os.path.basename(self.path(month)), title, text))
                self.stats.db.commit()
        self.hub.events.publish({"type": "monthly_report", "month": month, "title": title, "text": text,
                                 "url": f"/api/stats/monthly/{month}.pdf", "time": made, "test": bool(test),
                                 "partial": not done})
        log.info("Monthly report for %s: %s. %s", month, title, text)
        return {"month": month, "title": title, "text": text, "made": made, "partial": not done,
                "url": f"/api/stats/monthly/{month}.pdf"}

    # ---- the figures ----

    def gather(self, month, today=None):
        today = today or datetime.date.today()
        first, last = month_range(month)
        until = min(last, today)
        if until < first:
            raise ValueError("That month hasn't started yet")
        days = (until - first).days + 1
        st = self.stats
        act = st.activity(days, today=until)
        prev = month_before(month)
        pfirst, plast = month_range(prev)
        before = st.activity((plast - pfirst).days + 1, today=plast)
        start_iso, end_iso = first.isoformat(), (until + datetime.timedelta(days=1)).isoformat()
        alerts = self._alerts(start_iso, end_iso)
        prev_alerts = self._alerts(pfirst.isoformat(), (plast + datetime.timedelta(days=1)).isoformat())
        f = {
            "month": month, "name": month_name(month), "first": first.isoformat(), "last": last.isoformat(),
            "until": until.isoformat(), "partial": until < last, "days": days,
            "prev_name": pfirst.strftime("%B"), "made": datetime.datetime.now().isoformat(timespec="minutes"),
            "totals": act["totals"], "before": before["totals"], "daily": act["daily"],
            "heatmap": act["heatmap"], "busiest": act["busiest"], "face_recognition": act["face_recognition"],
            "alerts": alerts, "alerts_before": prev_alerts,
            "cameras": self._camera_health(first, until), "disk": self._disk(),
            "visitors": self._visitors(start_iso, end_iso), "log": self._log(start_iso, end_iso),
            "climate": self._climate(first, until), "hotspots": self._hotspots(),
        }
        return f

    def _alerts(self, a, b):
        with self.stats._lock:
            rows = [dict(r) for r in self.stats.db.execute(
                "SELECT time, type, camera, camera_name, title, message, picture, alerted FROM alerts "
                "WHERE time >= ? AND time < ? ORDER BY time", (a, b))]
        names = {cid: c.cfg.get("name") or cid for cid, c in self.hub.cameras.items()}
        for r in rows:
            if not r["camera_name"] and r["camera"]:
                r["camera_name"] = names.get(r["camera"], r["camera"])
        return [r for r in rows if r["type"] not in SKIP]

    def _camera_health(self, first, until):
        t0 = int(datetime.datetime.combine(first, datetime.time()).timestamp())
        t1 = int(datetime.datetime.combine(until + datetime.timedelta(days=1), datetime.time()).timestamp())
        with self.stats._lock:
            rows = self.stats.db.execute("SELECT t, camera, online, fps, rtt FROM samples WHERE t >= ? AND t < ? "
                                         "ORDER BY t", (t0, t1)).fetchall()
        by = {}
        for r in rows:
            by.setdefault(r["camera"], []).append(r)
        step = self._sample_minutes()
        out = []
        for cam_id, cam in list(self.hub.cameras.items()):
            rs = by.get(cam_id, [])
            item = {"id": cam_id, "name": cam.cfg.get("name") or cam_id, "samples": len(rs), "uptime": None,
                    "outages": 0, "longest": 0, "offline_minutes": 0, "rtt": None, "fps": None, "worst_day": None}
            if rs:
                item["uptime"] = round(100.0 * sum(r["online"] for r in rs) / len(rs), 2)
                run, runs, off_days = 0, [], {}
                for r in rs:
                    if not r["online"]:
                        run += 1
                        d = datetime.date.fromtimestamp(r["t"]).isoformat()
                        off_days[d] = off_days.get(d, 0) + 1
                    elif run:
                        runs.append(run)
                        run = 0
                if run:
                    runs.append(run)
                item["outages"] = len(runs)
                item["longest"] = max(runs) * step if runs else 0
                item["offline_minutes"] = sum(runs) * step
                if off_days:
                    d, n = max(off_days.items(), key=lambda x: x[1])
                    item["worst_day"] = {"day": d, "minutes": n * step}
                rtts = sorted(r["rtt"] for r in rs if r["rtt"] is not None)
                item["rtt"] = rtts[len(rtts) // 2] if rtts else None
                fps = [r["fps"] for r in rs if r["fps"] is not None]
                item["fps"] = round(sum(fps) / len(fps), 1) if fps else None
            out.append(item)
        return out

    @staticmethod
    def _sample_minutes():
        from .stats import SAMPLE_SECONDS
        return SAMPLE_SECONDS / 60

    def _disk(self):
        try:
            with self.stats._lock:
                rec = self.stats.db.execute("SELECT day, SUM(bytes) b FROM recorded WHERE day >= ? GROUP BY day",
                                            ((datetime.date.today() - datetime.timedelta(days=8)).isoformat(),)).fetchall()
            return self.stats.disk_outlook([], rec)
        except Exception:
            log.exception("Monthly report: disk part failed")
            return None

    def _pic(self, name):
        smart = getattr(self.hub, "smart", None)
        store = getattr(smart, "store", None)
        p = store.pic_path(name) if store is not None and name else None
        if not p:
            return None
        try:
            with open(p, "rb") as f:
                return f.read()
        except OSError:
            return None

    def _visitors(self, a, b):
        """Unknown visitors (not family) who came this month, most visits first."""
        smart = getattr(self.hub, "smart", None)
        store = getattr(smart, "visitors", None)
        if store is None:
            return None
        with store._lock:
            vs = [dict(v, visits=list(v.get("visits", []))) for v in store.visitors]
        out = []
        for v in vs:
            visits = [x for x in v["visits"] if a <= str(x.get("time") or "")[:19] < b]
            if not visits:
                continue
            name = v.get("label") or f"Visitor {v.get('number') or '?'}"
            pic = v.get("face_pic") or v.get("pic") or next((x.get("pic") for x in reversed(visits) if x.get("pic")), None)
            out.append({"name": name, "visits": len(visits), "first": visits[0].get("time"),
                        "last": visits[-1].get("time"), "regular": bool(v.get("regular")),
                        "face": bool(v.get("faces")), "pic": pic,
                        "cameras": sorted({x.get("camera_name") or x.get("camera") or "" for x in visits} - {""}),
                        "seen_before": str(v.get("first") or "")[:19] < a})
        out.sort(key=lambda x: (x["visits"], str(x["last"] or "")), reverse=True)
        for v in out[:12]:
            v["pic_data"] = self._pic(v["pic"])
        return out

    def _log(self, a, b):
        """People and vehicles from the Who's been log this month."""
        smart = getattr(self.hub, "smart", None)
        lg = getattr(smart, "log", None)
        if lg is None:
            return None
        try:
            with lg._lock:
                groups = lg._group_info()
                rows = lg.db.execute(
                    "SELECT grp, kind, COUNT(*) n, COUNT(DISTINCT substr(time, 1, 10)) days, MIN(time) first, "
                    "MAX(time) last, MAX(known) known FROM sightings WHERE time >= ? AND time < ? AND grp IS NOT NULL "
                    "GROUP BY grp ORDER BY n DESC, last DESC", (a, b)).fetchall()
                plates = {r["grp"]: r["plate"] for r in lg.db.execute(
                    "SELECT grp, plate FROM sightings WHERE plate IS NOT NULL AND time >= ? AND time < ? "
                    "ORDER BY plate_sure ASC", (a, b))}
                total = lg.db.execute("SELECT COUNT(*) FROM sightings WHERE time >= ? AND time < ?", (a, b)).fetchone()[0]
        except Exception:
            log.exception("Monthly report: Who's been part failed")
            return None
        from . import plates as platemod
        people, vehicles = [], []
        for r in rows:
            g = groups.get(r["grp"])
            item = {"name": lg._name(g, r["grp"]), "count": r["n"], "days": r["days"], "first": r["first"],
                    "last": r["last"], "family": r["grp"].startswith("p:") or bool(r["known"]),
                    "named": bool(g and g.get("label")),
                    "plate": platemod.pretty(plates[r["grp"]]) if r["grp"] in plates else None}
            (vehicles if r["kind"] == "vehicle" else people).append(item)
        return {"entries": total, "people": people, "vehicles": vehicles}

    def _climate(self, first, until):
        cl = getattr(self.hub, "climate", None)
        if cl is None or getattr(cl, "db", None) is None:
            return None
        t0 = int(datetime.datetime.combine(first, datetime.time()).timestamp())
        t1 = int(datetime.datetime.combine(until + datetime.timedelta(days=1), datetime.time()).timestamp())
        try:
            if hasattr(cl, "flush"):
                cl.flush()
            with cl._lock:
                rows = cl.db.execute("SELECT t, device, temperature, humidity FROM climate WHERE t >= ? AND t < ? "
                                     "ORDER BY t", (t0, t1)).fetchall()
            frost = float((cl.settings or {}).get("frost_below", 2.0))
            names = {d["id"]: d.get("name") or "Sonoff" for d in cl.sensors()}
        except Exception:
            log.exception("Monthly report: temperature part failed")
            return None
        by = {}
        for t, dev, temp, hum in rows:
            by.setdefault(dev, []).append((t, temp, hum))
        out = []
        for dev, rs in by.items():
            temps = [(t, v) for t, v, _ in rs if v is not None]
            if not temps:
                continue
            hums = [h for _, _, h in rs if h is not None]
            daily = {}
            for t, v in temps:
                d = datetime.date.fromtimestamp(t).isoformat()
                lo, hi = daily.get(d, (v, v))
                daily[d] = (min(lo, v), max(hi, v))
            low = min(temps, key=lambda x: x[1])
            high = max(temps, key=lambda x: x[1])
            out.append({"id": dev, "name": names.get(dev, "Sonoff"),
                        "low": round(low[1], 1), "low_at": datetime.datetime.fromtimestamp(low[0]).isoformat(timespec="minutes"),
                        "high": round(high[1], 1), "high_at": datetime.datetime.fromtimestamp(high[0]).isoformat(timespec="minutes"),
                        "mean": round(sum(v for _, v in temps) / len(temps), 1),
                        "humidity": round(sum(hums) / len(hums)) if hums else None,
                        "frost_below": frost, "frosty_days": sum(1 for lo, _ in daily.values() if lo < frost),
                        "freezing_days": sum(1 for lo, _ in daily.values() if lo < 0),
                        "daily": [{"day": d, "low": round(lo, 1), "high": round(hi, 1)} for d, (lo, hi) in sorted(daily.items())]})
        return out

    def _hotspots(self):
        out = []
        for cam_id, cam in list(self.hub.cameras.items()):
            heat = self.stats.heat_for(cam_id)
            if heat.total() <= 0:
                continue
            try:
                jpeg = cam.latest_jpeg(85)[0] if hasattr(cam, "latest_jpeg") else None
            except Exception:
                jpeg = None
            out.append({"name": cam.cfg.get("name") or cam_id, "picture": glow_picture(jpeg, heat)})
        return out


def glow_picture(jpeg, heat, width=640):
    """The camera's picture (or plain grey) with the hot spots glowing on top, as a JPEG."""
    base = None
    if jpeg:
        base = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if base is None:
        base = np.full((360, 640, 3), 70, np.uint8)
    h = int(round(base.shape[0] * width / base.shape[1]))
    base = cv2.resize(base, (width, h), interpolation=cv2.INTER_AREA)
    png = heat.picture(width, h)
    glow = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED) if png else None
    if glow is not None and glow.shape[:2] == base.shape[:2] and glow.shape[2] == 4:
        a = glow[..., 3:4].astype(np.float32) / 255
        base = (base * (1 - a) + glow[..., :3] * a).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", base, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return (buf.tobytes(), width, h) if ok else None


def photo(data, box_w, box_h, max_px=360):
    """A stored JPEG cut to the box's shape (keeping the top, where faces are), as
    (jpeg, width, height), or None."""
    if not data:
        return None
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        return None
    ih, iw = img.shape[:2]
    want = box_w / box_h
    if iw / ih > want:
        nw = int(ih * want)
        x0 = (iw - nw) // 2
        img = img[:, x0:x0 + nw]
    else:
        nh = int(iw / want)
        y0 = max(0, min((ih - nh) // 4, ih - nh))
        img = img[y0:y0 + nh]
    ih, iw = img.shape[:2]
    if max(ih, iw) > max_px:
        s = max_px / max(ih, iw)
        img = cv2.resize(img, (max(1, int(iw * s)), max(1, int(ih * s))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return (buf.tobytes(), img.shape[1], img.shape[0]) if ok else None


def alert_counts(alerts):
    out = {}
    for a in alerts:
        out[a["type"]] = out.get(a["type"], 0) + 1
    return out


def sent_count(alerts):
    """Alerts that went to the phones (family arriving and other quiet events not counted)."""
    return sum(1 for a in alerts if a.get("alerted") and a["type"] != "known_person")


def uptime_line(cams):
    ups = [c for c in cams if c["uptime"] is not None]
    if not ups:
        return ""
    worst = min(ups, key=lambda c: c["uptime"])
    if worst["uptime"] >= 99.5:
        return "Cameras online all month." if len(ups) > 1 else f"{worst['name']} was online all month."
    return f"{worst['name']} was online {worst['uptime']:.1f}% of the month ({plural(worst['outages'], 'break')})."


def headline(f):
    """(title, text) for the notification and the list on the Stats tab."""
    t = f["totals"]
    month = f["name"].split(" ")[0]
    parts = [plural(t["people"], "visitor")]
    if f["face_recognition"]:
        parts.append(plural(t["stranger"], "stranger"))
    if t["vehicle"]:
        parts.append(plural(t["vehicle"], "vehicle"))
    if t["parcel"]:
        parts.append(plural(t["parcel"], "parcel"))
    title = f"{month}{' so far' if f['partial'] else ''}: " + ", ".join(parts)
    lines = []
    if f["busiest"]:
        b = f["busiest"]
        lines.append(f"Busiest: {b['weekday']}s around {fmt_hour(b['hour'])}.")
    n = sent_count(f["alerts"])
    lines.append(f"{plural(n, 'alert')}.")
    up = uptime_line(f["cameras"])
    if up:
        lines.append(up)
    lines.append("The PDF report is ready to download.")
    return title, " ".join(lines)


def summary_sentences(f):
    """The 'At a glance' paragraph."""
    t, b, prev = f["totals"], f["before"], f["prev_name"]
    s = []
    c = change(t["people"], b["people"], prev)
    s.append(f"{plural(t['people'], 'visitor')} came to the property" + (f", {c}." if c else "."))
    if f["face_recognition"]:
        if t["family"] or t["stranger"]:
            s.append(f"Faces were recognised {plural(t['family'], 'time')} as family, and "
                     f"{plural(t['stranger'], 'stranger')} {'was' if t['stranger'] == 1 else 'were'} seen.")
    vis = f["visitors"] or []
    back = [v for v in vis if v["visits"] > 1]
    if back:
        s.append(f"{plural(len(back), 'unknown visitor')} came more than once; the most often was "
                 f"{back[0]['name']} ({plural(back[0]['visits'], 'visit')}).")
    if t["vehicle"]:
        s.append(f"{plural(t['vehicle'], 'vehicle')} stopped" +
                 (f" ({change(t['vehicle'], b['vehicle'], prev)})" if b["vehicle"] else "") + ".")
    counts = alert_counts(f["alerts"])
    if t["parcel"]:
        taken = counts.get("parcel_taken", 0)
        s.append(f"{plural(t['parcel'], 'parcel')} {'was' if t['parcel'] == 1 else 'were'} delivered"
                 + (f", and {plural(taken, 'parcel')} {'was' if taken == 1 else 'were'} seen being taken." if taken else "."))
    if f["busiest"]:
        bz = f["busiest"]
        s.append(f"The busiest time was {bz['weekday']}s around {fmt_hour(bz['hour'])}.")
    up = uptime_line(f["cameras"])
    if up:
        s.append(up)
    for c in f["climate"] or []:
        s.append(f"{c['name']}: lowest {c['low']:.1f}°C, highest {c['high']:.1f}°C"
                 + (f", {plural(c['frosty_days'], 'frosty day')}." if c["frosty_days"] else "."))
    return " ".join(s)


# ---------------------------------------------------------------------------------------------
# Drawing the PDF
# ---------------------------------------------------------------------------------------------

SHIELD = "32 3.5 m 53.5 11 l 53.5 29.6 l 53.5 43.2 44.7 54.2 32 60 c 19.3 54.2 10.5 43.2 10.5 29.6 c 10.5 11 l h"


def draw_logo(pdf, x, y, size):
    s = size / 64
    pdf.path(SHIELD, fill="#1e4fc0", origin=(x, y), scale=s)
    pdf.path("19 28.5 m 32 18 l 45 28.5 l", stroke="#ffffff", line=4, origin=(x, y), scale=s)
    pdf.circle(x + 32 * s, y + 37 * s, 8.2 * s, stroke="#ffffff", line=3.6 * s)
    pdf.circle(x + 32 * s, y + 37 * s, 3.4 * s, fill="#ffffff")
    pdf.circle(x + 42.5 * s, y + 45.5 * s, 3.4 * s, fill="#ff4d5e", stroke="#0f2a6b", line=1.4 * s)


def nice_step(top, lines=4):
    if top <= 0:
        return 1
    raw = top / lines
    mag = 10 ** int(np.floor(np.log10(raw)))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return max(1, m * mag) if top >= lines else 1
    return 10 * mag


class Layout:
    """Puts blocks one under another, starting a new page when one doesn't fit."""

    def __init__(self, pdf, f):
        self.pdf, self.f = pdf, f
        self.y = 0
        self.w = pdfdoc.A4_W - 2 * MARGIN

    def need(self, h):
        if self.y + h > PAGE_BOTTOM:
            self.pdf.new_page()
            self.y = MARGIN + 6

    def heading(self, text, sub=None, keep=60):
        self.need(30 + keep)
        self.y += 8
        self.pdf.rect(MARGIN, self.y - 1, 4, 18, fill=ACCENT)
        self.pdf.text(MARGIN + 12, self.y + 13, text, 14, True, INK)
        self.y += 24
        if sub:
            self.y = self.pdf.paragraph(MARGIN, self.y + 8, sub, self.w, 9, colour=MUTED, leading=12) - 2
        self.y += 4

    def para(self, text, size=10, colour=INK):
        lines = pdfdoc.wrap(text, self.w, size)
        self.need(len(lines) * size * 1.4 + 4)
        self.y = self.pdf.paragraph(MARGIN, self.y + size, text, self.w, size, colour=colour, leading=size * 1.4)

    def table(self, cols, rows, size=9):
        """cols: [(title, width share, align)], rows: lists of text."""
        total = sum(c[1] for c in cols)
        widths = [self.w * c[1] / total for c in cols]
        row_h = size + 8
        def head():
            self.need(row_h * 2)
            x = MARGIN
            self.pdf.rect(MARGIN, self.y, self.w, row_h, fill=PANEL)
            for (title, _, align), w in zip(cols, widths):
                tx = x + 6 if align == "left" else x + w - 6
                self.pdf.text(tx, self.y + size + 3, title, size - 0.5, True, MUTED, align)
                x += w
            self.y += row_h
        head()
        for i, r in enumerate(rows):
            if self.y + row_h > PAGE_BOTTOM:
                self.need(row_h * 3)
                head()
            x = MARGIN
            for j, ((_, _, align), w) in enumerate(zip(cols, widths)):
                cell = pdfdoc.fit(r[j] if r[j] is not None else "", w - 12, size, j == 0)
                tx = x + 6 if align == "left" else x + w - 6
                self.pdf.text(tx, self.y + size + 3, cell, size, j == 0, INK, align)
                x += w
            self.y += row_h
            self.pdf.line(MARGIN, self.y, MARGIN + self.w, self.y, LINE, 0.5)
        self.y += 6


def render(f):
    pdf = pdfdoc.Pdf(title=f"Security report, {f['name']}", author="A.S.D Home Security")
    L = Layout(pdf, f)
    draw_header(pdf, f)
    L.y = 132
    # At a glance
    L.heading("At a glance", keep=40)
    L.para(summary_sentences(f))
    L.y += 10
    draw_tiles(L, f)
    draw_daily(L, f)
    draw_heatmap(L, f)
    draw_visitors(L, f)
    draw_log(L, f)
    draw_parcels(L, f)
    draw_alerts(L, f)
    draw_health(L, f)
    draw_climate(L, f)
    draw_hotspots(L, f)
    # Footers, now the number of pages is known.
    n = len(pdf.pages)
    for i in range(n):
        pdf.goto(i)
        y = pdfdoc.A4_H - 26
        pdf.line(MARGIN, y - 12, pdfdoc.A4_W - MARGIN, y - 12, LINE, 0.5)
        pdf.text(MARGIN, y, f"A.S.D Home Security  ·  Security report, {f['name']}"
                 + ("  ·  so far" if f["partial"] else ""), 8, colour=MUTED)
        pdf.text(pdfdoc.A4_W - MARGIN, y, f"Page {i + 1} of {n}", 8, colour=MUTED, align="right")
    return pdf.output()


def draw_header(pdf, f):
    pdf.rect(0, 0, pdfdoc.A4_W, 112, fill=NAVY)
    pdf.rect(0, 112, pdfdoc.A4_W, 3, fill=ACCENT)
    draw_logo(pdf, MARGIN, 24, 62)
    x = MARGIN + 78
    pdf.text(x, 40, "A.S.D  HOME SECURITY", 9, True, "#60a5fa")
    pdf.text(x, 68, "Monthly security report", 22, True, "#ffffff")
    sub = f["name"] + (f"  (so far, to {fmt_day(f['until'])})" if f["partial"] else "")
    pdf.text(x, 90, sub, 13, False, "#c7d2fe")
    made = datetime.datetime.fromisoformat(f["made"])
    pdf.text(pdfdoc.A4_W - MARGIN, 40, "Made on this PC", 8, False, "#8e9bb3", "right")
    pdf.text(pdfdoc.A4_W - MARGIN, 52, made.strftime("%d %b %Y, %H:%M").lstrip("0"), 8, False, "#8e9bb3", "right")


def draw_tiles(L, f):
    pdf, t, b = L.pdf, f["totals"], f["before"]
    alerts_now, alerts_before = sent_count(f["alerts"]), sent_count(f["alerts_before"])
    tiles = [("Visitors", t["people"], b["people"]),
             ("Strangers" if f["face_recognition"] else "Family seen", t["stranger"] if f["face_recognition"] else t["family"],
              b["stranger"] if f["face_recognition"] else b["family"]),
             ("Vehicles", t["vehicle"], b["vehicle"]), ("Parcels", t["parcel"], b["parcel"]),
             ("Recordings", t["activity"], b["activity"]), ("Alerts sent", alerts_now, alerts_before)]
    if not f["face_recognition"]:
        tiles[1] = ("Unknown visitors", len(f["visitors"] or []), None)
    cols, gap, th = 3, 10, 58
    tw = (L.w - gap * (cols - 1)) / cols
    L.need(2 * th + gap + 10)
    for i, (label, now, before) in enumerate(tiles):
        x = MARGIN + (i % cols) * (tw + gap)
        y = L.y + (i // cols) * (th + gap)
        pdf.rect(x, y, tw, th, fill=PANEL, radius=8)
        pdf.text(x + 12, y + 17, label, 9, False, MUTED)
        pdf.text(x + 12, y + 41, f"{now:,}", 22, True, INK)
        if before is not None:
            if before:
                pc = round(100 * (now - before) / before)
                txt, col = (("same as " + f["prev_name"]), MUTED) if abs(pc) < 5 else \
                    (f"{'+' if pc > 0 else '-'}{abs(pc)}% on {f['prev_name']}", MUTED)
            else:
                txt, col = (f"none in {f['prev_name']}" if now else ""), MUTED
            pdf.text(x + tw - 10, y + 41, pdfdoc.fit(txt, tw / 2, 8), 8, False, col, "right")
    L.y += 2 * th + gap + 8


def draw_daily(L, f):
    pdf = L.pdf
    daily = f["daily"]
    L.heading("Visitors per day", "People seen on the property each day. Grey bars are vehicles.", keep=150)
    h, x0, top_pad = 120, MARGIN + 26, 6
    L.need(h + 30)
    y0 = L.y + top_pad
    top = max([d["people"] for d in daily] + [d["vehicle"] for d in daily] + [1])
    step = nice_step(top)
    top = step * int(np.ceil(top / step))
    w = L.w - 26
    v = 0
    while v <= top:
        y = y0 + h - h * v / top
        pdf.line(x0, y, x0 + w, y, LINE, 0.5)
        pdf.text(x0 - 5, y + 3, f"{v:g}", 7.5, False, MUTED, "right")
        v += step
    n = len(daily)
    slot = w / max(n, 1)
    bw = max(2.0, slot * 0.62)
    for i, d in enumerate(daily):
        x = x0 + i * slot + (slot - bw) / 2
        if d["vehicle"]:
            vh = h * d["vehicle"] / top
            pdf.rect(x + bw * 0.55, y0 + h - vh, bw * 0.45, vh, fill="#cbd5e1")
        if d["people"]:
            ph = h * d["people"] / top
            pdf.rect(x, y0 + h - ph, bw * (0.55 if d["vehicle"] else 1), ph, fill=ACCENT)
        day = datetime.date.fromisoformat(d["day"])
        if n <= 16 or day.day == 1 or day.day % 5 == 0:
            pdf.text(x + bw / 2, y0 + h + 11, str(day.day), 7.5, False, MUTED, "center")
    L.y = y0 + h + 22


def draw_heatmap(L, f):
    pdf = L.pdf
    grid = f["heatmap"]["people"]
    use = "people"
    if not any(any(r) for r in grid):
        grid, use = f["heatmap"]["activity"], "activity"
    sub = "When people come, by day of the week and hour. Darker means more." if use == "people" else \
        "When there was movement, by day of the week and hour. Darker means more."
    if f["busiest"]:
        bz = f["busiest"]
        sub += f" Busiest: {bz['weekday']}s around {fmt_hour(bz['hour'])}."
    L.heading("Busiest times", sub, keep=110)
    x0, cw, ch, gap = MARGIN + 30, (L.w - 30) / 24, 11, 1.5
    L.need(7 * (ch + gap) + 24)
    top = max(max(r) for r in grid) or 1
    shades = ["#eef2f8", "#c7d7f9", "#93b4f5", "#5b8def", "#2563eb", "#1e40af"]
    for d, name in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]):
        y = L.y + d * (ch + gap)
        pdf.text(MARGIN, y + ch - 2, name, 8, False, MUTED)
        for hr in range(24):
            v = grid[d][hr]
            level = 0 if not v else 1 + min(4, int(4.999 * v / top))
            pdf.rect(x0 + hr * cw + gap / 2, y, cw - gap, ch, fill=shades[level], radius=1.5)
    y = L.y + 7 * (ch + gap) + 10
    for hr in range(0, 24, 3):
        pdf.text(x0 + hr * cw + cw / 2, y, f"{hr:02d}:00", 7, False, MUTED, "center")
    L.y = y + 8


def draw_visitors(L, f):
    vis = f["visitors"]
    if vis is None:
        return
    pdf = L.pdf
    sub = ("People the PC doesn't know, remembered by their face or build and clothes. "
           "Most visits first. Name them in the app's Smart tab if you know who they are.")
    L.heading("Unknown visitors", sub, keep=150)
    if not vis:
        L.para("No unknown visitors were remembered this month." if f["face_recognition"] else
               "No unknown visitors were remembered this month. Turn on face recognition in the Smart tab to "
               "remember who comes.", 9.5, MUTED)
        return
    show = vis[:12]
    cols, gap = 4, 10
    cw = (L.w - gap * (cols - 1)) / cols
    ph = cw * 0.95
    card_h = ph + 50
    for i, v in enumerate(show):
        if i % cols == 0:
            L.need(card_h + gap)
            row_y = L.y
        x = MARGIN + (i % cols) * (cw + gap)
        pdf.rect(x, row_y, cw, card_h, fill=PANEL, radius=8)
        pic = photo(v.get("pic_data"), cw, ph)
        if pic:
            pdf.image(pic[0], pic[1], pic[2], x, row_y, cw, ph)
        else:
            pdf.rect(x, row_y, cw, ph, fill="#dbe2ee", radius=8)
            pdf.text(x + cw / 2, row_y + ph / 2 + 3, "No picture", 8, False, MUTED, "center")
        pdf.text(x + 8, row_y + ph + 14, pdfdoc.fit(v["name"], cw - 16, 9.5, True), 9.5, True, INK)
        tag = plural(v["visits"], "visit") + (" · regular" if v["regular"] else "")
        pdf.text(x + 8, row_y + ph + 27, pdfdoc.fit(tag, cw - 16, 8), 8, False, AMBER if v["visits"] > 2 and not v["regular"] else MUTED)
        pdf.text(x + 8, row_y + ph + 39, pdfdoc.fit("Last: " + fmt_when(v["last"]), cw - 16, 8), 8, False, MUTED)
        if i % cols == cols - 1 or i == len(show) - 1:
            L.y = row_y + card_h + gap
    if len(vis) > len(show):
        L.para(f"And {plural(len(vis) - len(show), 'more unknown visitor')} who came once.", 9, MUTED)


def draw_log(L, f):
    lg = f["log"]
    if not lg or not lg["entries"]:
        return
    people = lg["people"]
    if people:
        L.heading("People in the Who's been log", "Everyone logged on the property this month, most often first.", keep=80)
        rows = [[p["name"] + (" (family)" if p["family"] and "family" not in p["name"].lower() else ""),
                 str(p["count"]), str(p["days"]), fmt_when(p["first"]), fmt_when(p["last"])] for p in people[:15]]
        L.table([("Who", 3, "left"), ("Times", 1, "right"), ("Days", 1, "right"),
                 ("First this month", 2.2, "left"), ("Last", 2.2, "left")], rows)
        if len(people) > 15:
            L.para(f"And {plural(len(people) - 15, 'more person', 'more people')}.", 9, MUTED)
    vehicles = lg["vehicles"]
    if vehicles:
        L.heading("Vehicles and number plates", "Vehicles that stopped, with the plate when it could be read.", keep=80)
        rows = [[(v["plate"] or "Plate not read") + (f" ({v['name']})" if v["named"] else ""),
                 str(v["count"]), str(v["days"]), fmt_when(v["first"]), fmt_when(v["last"])] for v in vehicles[:15]]
        L.table([("Plate", 3, "left"), ("Times", 1, "right"), ("Days", 1, "right"),
                 ("First this month", 2.2, "left"), ("Last", 2.2, "left")], rows)
        if len(vehicles) > 15:
            L.para(f"And {plural(len(vehicles) - 15, 'more vehicle')}.", 9, MUTED)


def draw_parcels(L, f):
    parcels = [a for a in f["alerts"] if a["type"] in ("parcel_arrived", "parcel_taken")]
    if not parcels:
        return
    L.heading("Parcels", "Each parcel left at the door, and any seen being taken away.", keep=60)
    rows = [[("Taken" if a["type"] == "parcel_taken" else "Delivered"), fmt_when(a["time"]),
             a["camera_name"] or a["camera"]] for a in parcels[-30:]]
    L.table([("What", 1.4, "left"), ("When", 2, "left"), ("Camera", 2, "left")], rows)


def draw_alerts(L, f):
    alerts = f["alerts"]
    counts = alert_counts(alerts)
    before = alert_counts(f["alerts_before"])
    L.heading("Alerts", "Everything the PC flagged this month, by type, against " + f["prev_name"] + ".", keep=70)
    if not counts:
        L.para("No alerts this month.", 9.5, MUTED)
        return
    rows = []
    for t, n in sorted(counts.items(), key=lambda x: -x[1]):
        name = ALERT_NAMES.get(t) or (t.split(":", 1)[1].replace("_", " ").capitalize() if ":" in t
                                      else t.replace("_", " ").capitalize())
        rows.append([name, str(n), str(before.get(t, 0))])
    L.table([("Type", 4, "left"), ("This month", 1.4, "right"), (f["prev_name"], 1.4, "right")], rows)
    notable = [a for a in alerts if a["type"] in NOTABLE or a["type"].startswith("problem:")]
    if notable:
        L.heading("Notable alerts", "Strangers, loitering, parcels taken, tampering and camera problems, newest first.", keep=60)
        rows = [[fmt_when(a["time"]), a["camera_name"] or a["camera"] or "PC", a["title"] or ALERT_NAMES.get(a["type"], a["type"])]
                for a in reversed(notable[-25:])]
        L.table([("When", 2, "left"), ("Where", 1.6, "left"), ("What", 5, "left")], rows)
        if len(notable) > 25:
            L.para(f"And {plural(len(notable) - 25, 'earlier one')}.", 9, MUTED)


def draw_health(L, f):
    L.heading("Cameras and the PC", "Checked every 5 minutes while the PC is on.", keep=70)
    cams = f["cameras"]
    rows = []
    for c in cams:
        if c["uptime"] is None:
            rows.append([c["name"], "no data", "-", "-", "-"])
            continue
        rows.append([c["name"], f"{c['uptime']:.1f}%", str(c["outages"]),
                     fmt_minutes(c["longest"]) if c["outages"] else "-",
                     f"{c['rtt']:.0f} ms" if c["rtt"] is not None else "-"])
    if rows:
        L.table([("Camera", 3, "left"), ("Online", 1.3, "right"), ("Breaks", 1.2, "right"),
                 ("Longest break", 1.8, "right"), ("Response", 1.4, "right")], rows)
    for c in cams:
        if c.get("worst_day") and c["worst_day"]["minutes"] >= 30:
            L.para(f"{c['name']} was offline longest on {fmt_day(c['worst_day']['day'])} "
                   f"({fmt_minutes(c['worst_day']['minutes'])}).", 9, MUTED)
    d = f["disk"]
    if d and d.get("free") is not None:
        line = f"Disk: {fmt_bytes(d['free'])} free of {fmt_bytes(d['total'])}; recordings use {fmt_bytes(d['recordings'])}."
        if d.get("levels_off"):
            line += f" Old recordings make way for new ones, keeping {d['retention_days']} days."
        elif d.get("days_left") is not None:
            line += f" Room for about {d['days_left']} more days at the current rate."
        L.para(line, 9.5)


def draw_climate(L, f):
    cl = f["climate"]
    if not cl:
        return
    pdf = L.pdf
    for c in cl:
        sub = (f"Lowest {c['low']:.1f}°C ({fmt_when(c['low_at'])}), highest {c['high']:.1f}°C ({fmt_when(c['high_at'])}), "
               f"average {c['mean']:.1f}°C" + (f", humidity {c['humidity']}%" if c["humidity"] is not None else "") + ". "
               f"{plural(c['frosty_days'], 'day')} below {c['frost_below']:g}°C, {plural(c['freezing_days'], 'day')} below freezing.")
        L.heading(f"Temperature: {c['name']}", sub, keep=130)
        days = c["daily"]
        h, x0 = 100, MARGIN + 26
        L.need(h + 26)
        y0 = L.y + 4
        lo = min(min(d["low"] for d in days), 0)
        hi = max(max(d["high"] for d in days), lo + 5)
        step = nice_step(hi - lo)
        lo = step * np.floor(lo / step)
        hi = step * np.ceil(hi / step)
        w = L.w - 26
        ty = lambda v: y0 + h - h * (v - lo) / (hi - lo)  # noqa: E731
        v = lo
        while v <= hi + 1e-6:
            pdf.line(x0, ty(v), x0 + w, ty(v), "#94a3b8" if abs(v) < 1e-6 else LINE, 0.8 if abs(v) < 1e-6 else 0.5)
            pdf.text(x0 - 5, ty(v) + 3, f"{v:g}°", 7.5, False, MUTED, "right")
            v += step
        first = datetime.date.fromisoformat(f["first"])
        n = (datetime.date.fromisoformat(f["last"]) - first).days + 1
        slot = w / n
        for d in days:
            i = (datetime.date.fromisoformat(d["day"]) - first).days
            x = x0 + i * slot + slot * 0.2
            top, bot = ty(d["high"]), ty(d["low"])
            pdf.rect(x, top, slot * 0.6, max(1.0, bot - top), fill=RED if d["low"] < 0 else (AMBER if d["low"] < c["frost_below"] else ACCENT), radius=1.5)
        for i in range(n):
            day = first + datetime.timedelta(days=i)
            if day.day == 1 or day.day % 5 == 0:
                pdf.text(x0 + i * slot + slot / 2, y0 + h + 11, str(day.day), 7.5, False, MUTED, "center")
        L.y = y0 + h + 18
        L.para("Each bar runs from the day's low to its high. Amber: below the frost alert; red: below freezing.", 8, MUTED)


def draw_hotspots(L, f):
    spots = [s for s in f["hotspots"] if s["picture"]]
    if not spots:
        return
    pdf = L.pdf
    L.heading("Hot spots", "Where movement happened most in each camera's picture over the last few weeks.", keep=180)
    cols = 2 if len(spots) > 1 else 1
    gap = 12
    cw = (L.w - gap * (cols - 1)) / cols if cols > 1 else L.w * 0.7
    for i, s in enumerate(spots):
        jpeg, pw, ph = s["picture"]
        h = cw * ph / pw
        if i % cols == 0:
            L.need(h + 22)
            row_y = L.y
        x = MARGIN + (i % cols) * (cw + gap)
        pdf.image(jpeg, pw, ph, x, row_y, cw, h)
        pdf.text(x, row_y + h + 13, s["name"], 9, True, INK)
        if i % cols == cols - 1 or i == len(spots) - 1:
            L.y = row_y + h + 22


def add_routes(app, hub):
    from fastapi import HTTPException
    from fastapi.responses import Response

    mr = hub.stats.monthly

    def check(month):
        try:
            month_range(month)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/stats/monthly")
    def list_monthly():
        today = datetime.date.today()
        months, d = [], today.replace(day=1)
        for _ in range(13):
            months.append({"month": d.strftime("%Y-%m"), "name": d.strftime("%B %Y"),
                           "partial": d.year == today.year and d.month == today.month})
            d = (d - datetime.timedelta(days=1)).replace(day=1)
        return {"settings": hub.stats.settings, "made": mr.made(), "months": months}

    @app.get("/api/stats/monthly/{month}.pdf")
    def get_pdf(month: str, fresh: bool = False):
        check(month)
        try:
            data = mr.pdf(month, fresh=fresh)
        except ValueError as e:
            raise HTTPException(400, str(e))
        name = f"ASD-security-report-{month}.pdf"
        return Response(data, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    @app.post("/api/stats/monthly/{month}/send")
    def send_now(month: str):
        """Makes the month's report and tells the phones now, as a test."""
        check(month)
        try:
            return mr.send(month, test=True)
        except ValueError as e:
            raise HTTPException(400, str(e))
