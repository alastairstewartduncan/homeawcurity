"""Deliveries: when parcels usually come, and a warning when one is left out too long.

Every parcel left on the doorstep and taken in (the parcel watch in smart.py) is noted. From
those this works out, on this PC:
- the usual time of day parcels come (the shortest stretch of the day that holds most of them)
  and the busiest hour;
- which days of the week they usually come, and the chance of one today;
- how long a parcel usually waits before it's taken in.

A parcel still on the doorstep after a while ("left_minutes"; 0 works it out from how long
parcels usually wait here: twice the usual wait, between 30 minutes and 3 hours, or an hour
until it knows) sends a "parcel_waiting" alert with a picture of the doorstep now. If one is
still there in the evening ("evening_time"), a reminder goes too, so it isn't left out all night.

Which order a parcel probably is, from your delivery emails, is in mailorders.py (off until
you turn it on).

The log is deliveries.json next to config.json (the last 500 parcels). The first time, it's
filled from the smart alerts already kept (smart/activity.jsonl).

Settings live in config.json under "deliveries":
    {"enabled": true, "left_alert": true, "left_minutes": 0, "evening_reminder": true,
     "evening_time": "20:00"}
"""
import datetime
import json
import logging
import math
import os
import queue
import re
import statistics
import threading

log = logging.getLogger("camhub.deliveries")

DEFAULTS = {"enabled": True, "left_alert": True, "left_minutes": 0, "evening_reminder": True,
            "evening_time": "20:00"}
KEEP = 500
LOOK_BACK = 120         # days of deliveries the patterns are learnt from
MIN_LEARN = 3           # deliveries needed before patterns are given
SHARE = 0.7             # the usual window holds this share of deliveries
AUTO_DEFAULT = 60       # minutes before a waiting parcel alerts, until the usual wait is known
AUTO_MIN, AUTO_MAX = 30, 180
MATCH_SECONDS = 600     # a waiting parcel and a logged arrival this close together are the same
CHECK_EVERY = 30
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def clean_settings(b, current=None):
    out = dict(current or DEFAULTS)
    b = b if isinstance(b, dict) else {}
    for k in ("enabled", "left_alert", "evening_reminder"):
        if k in b:
            out[k] = bool(b[k])
    if "left_minutes" in b:
        try:
            out["left_minutes"] = max(0, min(24 * 60, int(b["left_minutes"])))
        except (TypeError, ValueError):
            pass
    t = str(b.get("evening_time") or "").strip()
    if TIME_RE.match(t):
        h, m = t.split(":")
        out["evening_time"] = f"{int(h):02d}:{m}"
    return out


def _dt(text):
    try:
        return datetime.datetime.fromisoformat(str(text)[:19])
    except (TypeError, ValueError):
        return None


def hhmm(minutes):
    minutes = int(minutes) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def fmt_minutes(m):
    m = int(round(m))
    if m < 60:
        return f"{m} minute{'s' if m != 1 else ''}"
    h, r = divmod(m, 60)
    out = f"{h} hour{'s' if h != 1 else ''}"
    return out + (f" {r} min" if r else "")


def usual_window(minutes, share=SHARE):
    """The shortest stretch of the day (start, end in minutes after midnight) holding `share` of
    the times, rounded out to half hours. Times just after midnight wrap round."""
    if not minutes:
        return None
    pts = sorted(int(m) % 1440 for m in minutes)
    n = len(pts)
    k = max(1, math.ceil(n * share))
    doubled = pts + [p + 1440 for p in pts]
    best = None
    for i in range(n):
        a, b = doubled[i], doubled[i + k - 1]
        if best is None or b - a < best[1] - best[0]:
            best = (a, b)
    start = (best[0] // 30) * 30
    end = -(-best[1] // 30) * 30
    if end == start:
        end = start + 30
    return start % 1440, end % 1440 if end % 1440 else 1440


def patterns(records, now=None):
    """What's usual, from the delivery log."""
    now = now or datetime.datetime.now()
    since = now - datetime.timedelta(days=LOOK_BACK)
    arr = []
    for r in records:
        t = _dt(r.get("arrived"))
        if t is not None and since <= t <= now:
            arr.append((t, r))
    out = {"count": len(arr), "learning": len(arr) < MIN_LEARN}
    waits = []
    for t, r in arr:
        taken = _dt(r.get("taken"))
        if taken is not None and taken >= t and (taken - t).total_seconds() < 2 * 86400:
            waits.append((taken - t).total_seconds() / 60)
    out["usual_wait"] = round(statistics.median(waits)) if len(waits) >= MIN_LEARN else None
    if out["learning"]:
        out["text"] = ("Still learning when your parcels come: "
                       f"{len(arr)} so far, it needs {MIN_LEARN}." if arr else
                       "Still learning when your parcels come: no parcels noticed yet.")
        return out
    mins = [t.hour * 60 + t.minute for t, _ in arr]
    win = usual_window(mins)
    out["window"] = {"start": hhmm(win[0]), "end": hhmm(win[1])}
    hours = [0] * 24
    for m in mins:
        hours[m // 60] += 1
    out["hours"] = hours
    peak = max(range(24), key=lambda h: hours[h])
    out["peak_hour"] = peak
    # Chance of a delivery on each day of the week: days with one / those days in the log's span.
    first = min(t for t, _ in arr).date()
    span_days = max(7, (now.date() - first).days + 1)
    days_with = {}
    for t, _ in arr:
        days_with.setdefault(t.weekday(), set()).add(t.date())
    chance = []
    for wd in range(7):
        n_days = sum(1 for i in range(span_days) if (first + datetime.timedelta(days=i)).weekday() == wd)
        chance.append(round(min(1.0, len(days_with.get(wd, ())) / max(1, n_days)), 2))
    out["weekday_chance"] = chance
    counts = [len([1 for t, _ in arr if t.weekday() == wd]) for wd in range(7)]
    out["weekday_counts"] = counts
    top = sorted(range(7), key=lambda d: -counts[d])
    busiest = [WEEKDAYS[d] for d in top[:2] if counts[d] and counts[d] >= max(counts) * 0.6]
    out["busiest_days"] = busiest
    quiet = [WEEKDAYS[d] for d in range(7) if not counts[d]]
    today = now.weekday()
    out["today"] = {"chance": chance[today], "weekday": WEEKDAYS[today]}
    lines = [f"Parcels usually come between {out['window']['start']} and {out['window']['end']}"
             + (f", most often on {' and '.join(busiest)}" if busiest else "") + "."]
    if quiet and len(quiet) <= 3 and len(arr) >= 10:
        lines.append(f"Hardly ever on {' or '.join(quiet)}.")
    if out["usual_wait"] is not None:
        lines.append(f"They're usually taken in within {fmt_minutes(max(1, out['usual_wait']))}.")
    out["text"] = " ".join(lines)
    c = chance[today]
    end_min = win[1] if win[1] > win[0] else win[1] + 1440
    if c >= 0.3 and now.hour * 60 + now.minute < end_min:
        out["today"]["text"] = (f"A parcel is {'likely' if c >= 0.6 else 'possible'} today "
                                f"({round(c * 100)}% of {WEEKDAYS[today]}s), most likely "
                                f"{out['window']['start']} to {out['window']['end']}.")
    else:
        out["today"]["text"] = (f"A parcel isn't likely today ({round(c * 100)}% of {WEEKDAYS[today]}s)."
                                if c < 0.3 else "The usual delivery time has passed for today.")
    return out


def left_threshold(settings, pats):
    """Minutes a parcel may wait before the alert."""
    if settings.get("left_minutes"):
        return int(settings["left_minutes"])
    w = pats.get("usual_wait")
    if w is None:
        return AUTO_DEFAULT
    return int(max(AUTO_MIN, min(AUTO_MAX, round(w * 2 / 5) * 5)))


class Deliveries:
    def __init__(self, hub):
        self.hub = hub
        self.config = hub.config
        self.config.data["deliveries"] = clean_settings(self.config.data.get("deliveries") or {})
        self.path = os.path.join(os.path.dirname(self.config.path), "deliveries.json")
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._events = None
        self.records = []
        self._load()
        # Which order is it? From your delivery emails (mailorders.py), off until turned on.
        from .mailorders import MailOrders
        self.mail = MailOrders(hub, self)
        hub.mail_orders = self.mail

    @property
    def settings(self):
        return self.config.data["deliveries"]

    # ---- the log ----

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self.records = [r for r in data if isinstance(r, dict)][-KEEP:]
            return
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.warning("Couldn't read %s; starting the delivery log again", self.path)
        self.records = []
        self._seed()

    def _seed(self):
        """The first time: the parcels already in the smart alerts, oldest first."""
        smart = getattr(self.hub, "smart", None)
        try:
            acts = [a for a in list(smart.activity) if isinstance(a, dict)]
        except (AttributeError, TypeError):
            return
        for a in sorted(acts, key=lambda a: str(a.get("time") or "")):
            self.note(a, save=False)
        if self.records:
            log.info("Deliveries: %d parcel(s) from earlier alerts", len(self.records))
            self._save()

    def _save(self):
        with self._lock:
            data = list(self.records[-KEEP:])
            self.records = data
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=0)
            os.replace(tmp, self.path)
        except OSError:
            log.exception("Couldn't save the delivery log")

    def _find_open(self, camera, near=None):
        for r in reversed(self.records):
            if r.get("camera") != camera:
                continue
            if near is not None:
                t = _dt(r.get("arrived"))
                if t is not None and abs((t - near).total_seconds()) <= MATCH_SECONDS:
                    return r
                continue
            if not r.get("taken"):
                return r
            return None
        return None

    def note(self, e, save=True):
        """Notes a parcel_arrived or parcel_taken event."""
        t = e.get("type")
        if t not in ("parcel_arrived", "parcel_taken"):
            return False
        when = _dt(e.get("time")) or datetime.datetime.now().replace(microsecond=0)
        cam = e.get("camera")
        with self._lock:
            if t == "parcel_arrived":
                if self._find_open(cam, near=when) is not None:
                    return False
                # A parcel still marked as waiting when a new one comes was taken in unseen.
                self.records.append({"camera": cam, "camera_name": e.get("camera_name") or cam,
                                     "arrived": when.isoformat(timespec="seconds"), "taken": None,
                                     "away": bool(e.get("away")), "clip": e.get("clip")})
                if isinstance(e.get("order"), dict):
                    self.records[-1]["order"] = e["order"]
            else:
                r = self._find_open(cam)
                if r is None:
                    return False
                r["taken"] = when.isoformat(timespec="seconds")
                if e.get("taken_by"):
                    r["taken_by"] = e.get("taken_by")
        if save:
            self._save()
        return True

    # ---- background ----

    def start(self):
        self._events = self.hub.events.subscribe()
        threading.Thread(target=self._work, name="deliveries", daemon=True).start()
        self.mail.start()

    def stop(self):
        self._stop.set()
        self.mail.stop()
        if self._events is not None:
            self.hub.events.unsubscribe(self._events)

    def _work(self):
        while not self._stop.is_set():
            try:
                while True:
                    try:
                        e = self._events.get(timeout=CHECK_EVERY)
                    except queue.Empty:
                        break
                    if e.get("type") in ("parcel_arrived", "parcel_taken"):
                        self.note(e)
                    if self._stop.is_set():
                        return
                    if self._events.empty():
                        break
                self.check()
            except Exception:
                log.exception("Delivery check failed")
                self._stop.wait(CHECK_EVERY)

    def waiting(self):
        """Parcels on the doorstep now: [(watcher, status)]."""
        smart = getattr(self.hub, "smart", None)
        out = []
        for w in list(getattr(smart, "watchers", {}).values()):
            try:
                st = w.parcel_status()
            except Exception:
                continue
            if st.get("state") == "parcel" and st.get("since"):
                out.append((w, st))
        return out

    def _record_for(self, w, since):
        with self._lock:
            r = self._find_open(w.id, near=since)
            if r is None:
                # Waiting since before the log started (or its alert was missed).
                r = {"camera": w.id, "camera_name": getattr(w, "name", w.id),
                     "arrived": since.isoformat(timespec="seconds"), "taken": None}
                self.records.append(r)
            return r

    def check(self, now=None):
        """Sends the "left out too long" and evening alerts that are due. Returns what was sent."""
        s = self.settings
        if not s["enabled"]:
            return []
        now = now or datetime.datetime.now()
        sent = []
        waiting = self.waiting()
        if not waiting:
            return sent
        pats = patterns(self.records, now)
        limit = left_threshold(s, pats)
        eh, em = (int(x) for x in s["evening_time"].split(":"))
        evening = now.replace(hour=eh, minute=em, second=0, microsecond=0)
        changed = False
        for w, st in waiting:
            since = _dt(st["since"])
            if since is None:
                continue
            r = self._record_for(w, since)
            mins = (now - since).total_seconds() / 60
            if s["left_alert"] and mins >= limit and not r.get("left_alerted"):
                r["left_alerted"] = now.isoformat(timespec="seconds")
                changed = True
                if now >= evening and s["evening_reminder"]:
                    r["evening_alerted"] = now.date().isoformat()
                sent.append(self._alert(w, st, mins, pats, "left"))
            elif (s["evening_reminder"] and now >= evening and since < evening - datetime.timedelta(minutes=10)
                  and r.get("evening_alerted") != now.date().isoformat() and now - evening < datetime.timedelta(hours=3)):
                r["evening_alerted"] = now.date().isoformat()
                changed = True
                sent.append(self._alert(w, st, mins, pats, "evening"))
        if changed:
            self._save()
        return sent

    def _someone_home(self):
        smart = getattr(self.hub, "smart", None)
        try:
            return bool(smart.someone_home())
        except Exception:
            return False

    def _alert(self, w, st, mins, pats, why):
        home = self._someone_home()
        long = fmt_minutes(mins)
        if why == "evening":
            title = f"{w.name}: parcel still outside"
            msg = f"A parcel has been on the doorstep for {long} and it's getting late."
        else:
            title = f"{w.name}: parcel left out {long}"
            msg = f"A parcel has been on the doorstep for {long}."
            if pats.get("usual_wait") is not None:
                msg += f" Parcels here are usually taken in within {fmt_minutes(max(1, pats['usual_wait']))}."
        msg += " Bring it in when you can." if home else " Nobody's home: you could ask a neighbour to take it in."
        picture = None
        try:
            picture = w.cam.latest_jpeg()[0]
        except Exception:
            picture = None
        extra = {"away": not home, "since": st.get("since"), "minutes": round(mins), "why": why, "alert": True,
                 "open": "smart=deliveries"}
        if not picture and st.get("picture"):
            extra["picture"] = f"/api/smart/pics/{st['picture']}"
        smart = self.hub.smart
        smart.publish(w, "parcel_waiting", title, msg, picture, extra)
        log.info("[%s] %s", w.id, title)
        return {"camera": w.id, "why": why, "title": title, "message": msg}

    # ---- for the viewer and the assistant ----

    def overview(self, now=None):
        now = now or datetime.datetime.now()
        pats = patterns(self.records, now)
        waiting = []
        for w, st in self.waiting():
            since = _dt(st["since"])
            waiting.append({"camera": w.id, "camera_name": getattr(w, "name", w.id), "since": st["since"],
                            "minutes": round((now - since).total_seconds() / 60) if since else None,
                            "picture": f"/api/smart/pics/{st['picture']}" if st.get("picture") else None})
        recent = []
        for r in reversed(self.records[-10:]):
            item = {k: r.get(k) for k in ("camera_name", "arrived", "taken", "taken_by", "clip")}
            if r.get("order"):
                item["order"] = r["order"].get("text")
            recent.append(item)
        mail = self.mail.public()
        expected = self.mail.expected(now) if mail["enabled"] else []
        return {"settings": self.settings, "patterns": pats, "left_minutes": left_threshold(self.settings, pats),
                "waiting": waiting, "recent": recent, "mail": mail, "expected": expected}

    def hint(self, now=None):
        """A short line for Today at a glance."""
        pats = patterns(self.records, now)
        expecting = ""
        try:
            if self.mail.settings["enabled"]:
                expecting = self.mail.today_text(now)
        except Exception:
            expecting = ""
        if pats["learning"]:
            return expecting
        return " ".join(x for x in (expecting, pats["today"].get("text") or "") if x)


def add_routes(app, hub):
    from fastapi import Request

    d = hub.deliveries
    from .mailorders import add_routes as add_mail_routes
    add_mail_routes(app, hub)

    @app.get("/api/deliveries")
    def deliveries():
        return d.overview()

    @app.put("/api/deliveries/settings")
    async def put_delivery_settings(request: Request):
        body = await request.json()
        hub.config.data["deliveries"] = clean_settings(body or {}, d.settings)
        hub.config.save()
        return hub.config.data["deliveries"]
