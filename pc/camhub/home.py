"""The home screen: one clear status at the top of the Live tab, and today's events under it.

- The status is "All quiet", or "2 things to check" with the list of them:
  - problems the health checks found (a camera offline, the disk nearly full, a tampered camera),
  - doors, windows and gates open while everyone is out, or late at night,
  - a parcel still waiting on the doorstep,
  - bins not put out, once the reminder time has come (bins.py),
  - today's alerts (a stranger, a car parked, loitering, a parcel delivered ...) not yet seen.
  Alerts can be marked as seen (one at a time, or all at once); problems and open doors go away
  when they're fixed or shut.
- Today's events: what happened today, newest first, each a person, car, parcel, animal, door or
  other movement, so the colours match the timeline under the picture. A recording and the alert
  it set off are one event.
"""
import datetime
import json
import logging
import os
import threading
import time

from . import glance

log = logging.getLogger("camhub.home")

# Alerts that never need checking: family coming home, and notes the system made for itself.
QUIET_TYPES = {"known_person", "auto_evidence", "auto_response", "test", "who_is_this", "animal"}
NIGHT_FROM, NIGHT_TO = 22, 6     # doors open between these hours are worth a look even when home
DOOR_ROLES = ("door", "window", "gate")
KIND_OF_TYPE = {
    "stranger": "person", "returning_stranger": "person", "person": "person", "loitering": "person",
    "suspicious": "person", "line_crossed": "person", "path_person": "person", "doorbell": "person",
    "vehicle": "vehicle", "vehicle_parked": "vehicle", "plate_watch": "vehicle", "car_security": "vehicle",
    "parcel_arrived": "parcel", "parcel_waiting": "parcel", "parcel_left": "parcel",
    "animal": "animal", "bins_not_out": "bin",
}
KEEP_DISMISSED = 300


def kind_of_clip(c):
    """The one colour a recording gets on the timeline: parcel, person, car, animal or movement."""
    for k in ("parcel", "person", "vehicle", "animal"):
        if c.get(k):
            return k
    return "motion"


def _now_iso(t):
    return datetime.datetime.fromtimestamp(t).isoformat(timespec="seconds")


class Home:
    def __init__(self, hub, clock=time.time):
        self.hub = hub
        self.clock = clock
        self.folder = os.path.join(os.path.dirname(os.path.abspath(hub.config.path)), "guard")
        self._path = os.path.join(self.folder, "home.json")
        self._lock = threading.RLock()
        self.data = self._load()

    # ---- what's been marked as seen ----

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                d.setdefault("seen_until", "")
                d.setdefault("dismissed", [])
                return d
        except (OSError, ValueError):
            pass
        return {"seen_until": "", "dismissed": []}

    def _save(self):
        try:
            os.makedirs(self.folder, exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            os.replace(tmp, self._path)
        except OSError as e:
            log.warning("Couldn't save what's been seen: %s", e)

    def dismiss(self, key=None):
        """Marks one alert as seen, or (key None) everything there is to check now."""
        with self._lock:
            if key is None:
                self.data["seen_until"] = _now_iso(self.clock())
                self.data["dismissed"] = [k for k in self.data["dismissed"] if not k.startswith("alert:")]
                for c in self.checks():
                    if c.get("dismiss") and c["key"] not in self.data["dismissed"]:
                        self.data["dismissed"].append(c["key"])
            elif key not in self.data["dismissed"]:
                self.data["dismissed"].append(str(key)[:200])
            self.data["dismissed"] = self.data["dismissed"][-KEEP_DISMISSED:]
            self._save()

    # ---- the things to check ----

    def _health(self):
        h = getattr(self.hub, "health", None)
        try:
            problems = h.status() if h is not None else []
        except Exception:
            return []
        out = []
        for p in problems:
            out.append({"key": "health:" + str(p.get("key")), "kind": "health", "title": p.get("title") or "Problem",
                        "message": p.get("message") or "", "time": _now_iso(p.get("since") or self.clock()),
                        "picture": p.get("picture") if str(p.get("picture") or "").startswith("/api/") else None,
                        "camera": p.get("camera"), "tab": "settings", "dismiss": False})
        return out

    def _away(self):
        pr = getattr(self.hub, "presence", None)
        try:
            return pr.state().get("where") == "away" if pr is not None else False
        except Exception:
            return False

    def _doors(self):
        d = getattr(self.hub, "doors", None)
        if d is None:
            return []
        try:
            sensors = d.summary().get("sensors") or []
        except Exception:
            return []
        hour = datetime.datetime.fromtimestamp(self.clock()).hour
        night = hour >= NIGHT_FROM or hour < NIGHT_TO
        away = self._away()
        if not (night or away):
            return []
        out = []
        for s in sensors:
            if not s.get("open") or s.get("role") not in DOOR_ROLES:
                continue
            why = "while everyone is out" if away else "late at night"
            out.append({"key": "door:" + str(s.get("ieee")), "kind": "door",
                        "title": f"{s.get('name') or 'A door'} is open",
                        "message": f"It's open {why}.",
                        "time": _now_iso(s["since"] if isinstance(s.get("since"), (int, float)) else self.clock()),
                        "tab": "doors", "dismiss": False})
        return out

    def _parcels(self):
        d = getattr(self.hub, "deliveries", None)
        if d is None:
            return []
        try:
            waiting = d.waiting()
        except Exception:
            return []
        out = []
        for w, st in waiting:
            since = st.get("since")
            when = _now_iso(since) if isinstance(since, (int, float)) else str(since or "")[:19]
            out.append({"key": f"parcel:{w.id}:{when}", "kind": "parcel", "title": f"Parcel waiting at {w.name}",
                        "message": "It's still on the doorstep.", "time": when, "camera": w.id,
                        "dismiss": True})
        return out

    def _bins(self):
        b = getattr(self.hub, "bins", None)
        try:
            c = b.waiting() if b is not None else None
        except Exception:
            log.exception("Couldn't check the bins")
            return []
        if c is None:
            return []
        return [{"key": "bins:" + c["date"].isoformat(), "kind": "bin", "title": f"Put the {c['names']} out",
                 "message": f"Bin day is {c['words']}.", "time": c["since"], "hash": "smart=bins",
                 "dismiss": True}]

    def _bin_hint(self):
        """ "Bin day tomorrow: Blue bin." for the quiet status."""
        b = getattr(self.hub, "bins", None)
        try:
            return b.hint() if b is not None else ""
        except Exception:
            return ""

    def _alerts(self, day):
        smart = getattr(self.hub, "smart", None)
        try:
            activity = list(smart.activity)
        except (AttributeError, TypeError):
            return []
        seen_until = self.data.get("seen_until") or ""
        out = []
        for a in activity:
            if not isinstance(a, dict):
                continue
            t = str(a.get("time") or "")
            if not t.startswith(day) or t <= seen_until:
                continue
            if a.get("type") == "bins_not_out":
                continue        # _bins lists it, and clears it once they're out
            if a.get("alert") is False or a.get("type") in QUIET_TYPES and a.get("alert") is not True:
                continue
            out.append({"key": f"alert:{t}:{a.get('camera')}:{a.get('type')}",
                        "kind": KIND_OF_TYPE.get(a.get("type"), "alert"), "type": a.get("type"),
                        "title": a.get("title") or "Alert", "message": a.get("message") or "", "time": t,
                        "picture": a.get("picture"), "clip": a.get("clip"), "camera": a.get("camera"),
                        "dismiss": True})
        return out

    def checks(self, day=None):
        day = day or datetime.date.fromtimestamp(self.clock()).isoformat()
        with self._lock:
            dismissed = set(self.data["dismissed"])
            alerts = [c for c in self._alerts(day) + self._parcels() + self._bins() if c["key"] not in dismissed]
        return self._health() + self._doors() + sorted(alerts, key=lambda c: c["time"], reverse=True)

    # ---- today's events ----

    def events(self, day=None, limit=60):
        day = day or datetime.date.fromtimestamp(self.clock()).isoformat()
        try:
            clips = self.hub.storage.clips(day)
        except Exception:
            clips = []
        glance.annotate(self.hub, day, clips)
        by_clip = {}
        out = []
        for c in clips:
            if c.get("trigger") == "continued":
                continue
            what = c.get("caption") or c.get("summary") or ", ".join(c.get("seen") or [])
            e = {"time": str(c.get("start") or "")[:19], "kind": kind_of_clip(c), "clip": c["id"],
                 "camera": c.get("camera"), "title": what, "duration": c.get("duration"),
                 "kinds": [k for k in ("person", "vehicle", "parcel", "animal") if c.get(k)]}
            by_clip[c["id"]] = e
            out.append(e)
        smart = getattr(self.hub, "smart", None)
        try:
            activity = list(smart.activity)
        except (AttributeError, TypeError):
            activity = []
        for a in activity:
            if not isinstance(a, dict) or not str(a.get("time") or "").startswith(day):
                continue
            if a.get("type") in ("auto_evidence", "test"):
                continue
            kind = KIND_OF_TYPE.get(a.get("type"), "alert")
            e = by_clip.get(a.get("clip"))
            if e is not None:
                # The alert says better what the recording shows.
                if not e.get("alert_title"):
                    e["alert_title"] = a.get("title")
                    if kind != "alert" and kind != e["kind"] and e["kind"] == "motion":
                        e["kind"] = kind
                continue
            out.append({"time": str(a.get("time"))[:19], "kind": kind, "clip": a.get("clip"),
                        "camera": a.get("camera"), "title": a.get("title") or "", "picture": a.get("picture")})
        doors = getattr(self.hub, "doors", None)
        if doors is not None:
            start = datetime.datetime.fromisoformat(day + "T00:00:00").timestamp()
            try:
                rows = doors.history(limit=100)
            except Exception:
                rows = []
            for r in rows:
                if r.get("t", 0) < start or r.get("what") not in ("opened", "post", "left open"):
                    continue
                if r.get("clip") in by_clip:
                    continue
                title = {"opened": f"{r.get('name')} opened", "post": "Post arrived",
                         "left open": f"{r.get('name')} left open"}[r["what"]]
                out.append({"time": _now_iso(r["t"]), "kind": "door", "clip": r.get("clip"),
                            "title": title, "picture": r.get("picture")})
        out.sort(key=lambda e: e["time"], reverse=True)
        return out[:limit]

    # ---- all of it ----

    def state(self):
        day = datetime.date.fromtimestamp(self.clock()).isoformat()
        checks = self.checks(day)
        events = self.events(day)
        n = len(checks)
        if n == 0:
            headline = "All quiet"
        else:
            headline = f"{n} thing{'s' if n != 1 else ''} to check"
        recs = [e for e in events if e.get("clip") and e.get("duration") is not None]
        if n:
            detail = checks[0]["title"] + (f", and {n - 1} more" if n > 1 else "")
        elif events:
            detail = (f"Nothing needs you. {len(recs)} recording{'s' if len(recs) != 1 else ''} today, "
                      f"the last at {events[0]['time'][11:16]}.") if recs else \
                     f"Nothing needs you. Last activity at {events[0]['time'][11:16]}."
        else:
            detail = "Nothing has happened today."
        hint = "" if n else self._bin_hint()
        if hint:
            detail += " " + hint
        return {"date": day, "state": "check" if n else "quiet", "headline": headline, "detail": detail,
                "checks": checks, "events": events, "away": self._away(), "climate": self._climate()}

    def _climate(self):
        """Garden temperature (Sonoff sensors) shown on the status card."""
        cl = getattr(self.hub, "climate", None)
        if cl is None:
            return []
        try:
            return cl.current()
        except Exception as err:
            log.debug("No garden temperature: %s", err)
            return []


def add_routes(app, hub):
    from fastapi import Request

    home = Home(hub)
    hub.home = home

    @app.get("/api/home")
    def get_home():
        return home.state()

    @app.post("/api/home/seen")
    async def post_seen(request: Request):
        """{"key": "..."} marks one alert as seen; {} (or {"all": true}) marks everything."""
        try:
            body = await request.json()
        except ValueError:
            body = {}
        key = (body or {}).get("key")
        home.dismiss(str(key) if key else None)
        return home.state()
