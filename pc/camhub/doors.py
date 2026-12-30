"""Doors, windows and rooms: Zigbee sensors, through a USB stick on this PC (zigbee.py).

What it does:
- shows each door, window and gate as open or shut, with its battery, live
- alerts when one opens while alerts are on (everyone's out, or alert hours), with a photo
  from the camera you link it to, and starts a recording on that camera
- "Post's arrived" when the letterbox flap opens
- motion at the end of the path is only an alert once the camera also sees someone there
  (optionally turning the camera to a saved position first), so cats and bushes don't count
- "left open" after a while, and "still open" when everyone has gone out
- low battery and a sensor gone quiet show up as health alerts
- finds the stick by itself when it's plugged in and turns this on (once turned off by hand, it
  stays off), and works out what each new sensor is as it joins
- temperature and humidity sensors become rooms: their readings go to rooms.py
- keeps a log of what opened and when (stats/doors.db, a few bytes per change)

Settings ("doors" in config.json):
  {"enabled": false, "auto_setup": true,       turn on when a Zigbee stick is plugged in
   "radio": "",                                "ezsp" or "znp": the sort of stick, once known
   "port": "auto",                             "auto", "COM3" ..., or "demo" for pretend sensors
   "left_open_minutes": 10,                     0: never
   "path_wait_seconds": 30,                     how long the camera has to see someone
   "low_battery": 15, "quiet_hours": 26,        sensor health
   "sensors": {ieee: {"name", "role", "camera", "alert", "record", "preset", "confirm"}}}
roles: door, window, gate, letterbox (contact sensors); path, motion (motion sensors);
  room (temperature and humidity sensors)
alert: "on" (when alerts are on: everyone out or alert hours), "always", "never"
"""
import collections
import datetime
import logging
import os
import queue
import re
import sqlite3
import threading
import time
import uuid

from .rooms import Rooms

log = logging.getLogger("camhub.doors")

CONTACT_ROLES = ("door", "window", "gate", "letterbox")
MOTION_ROLES = ("path", "motion")
ROOM_ROLES = ("room",)
ROLES = CONTACT_ROLES + MOTION_ROLES + ROOM_ROLES
KIND_ROLES = {"contact": CONTACT_ROLES + MOTION_ROLES, "motion": MOTION_ROLES + CONTACT_ROLES, "climate": ROOM_ROLES}
ALERT_MODES = ("on", "always", "never")
ROLE_NAMES = {"door": "Door", "window": "Window", "gate": "Gate", "letterbox": "Letterbox",
              "path": "Path motion", "motion": "Motion", "room": "Room"}

DEFAULTS = {"enabled": False, "auto_setup": True, "radio": "", "port": "auto", "baudrate": 115200, "flow_control": "software",
            "left_open_minutes": 10, "path_wait_seconds": 30, "low_battery": 15, "quiet_hours": 26,
            "sensors": {}}
SENSOR_DEFAULTS = {"name": "", "role": "door", "camera": "", "alert": "on", "record": True,
                   "preset": "", "confirm": True}
PERSON_TYPES = ("person", "stranger", "returning_stranger", "known_person")
SCAN_SECONDS = 20          # how often to look for a stick while this is off
PAIR_SECONDS = 180
PAIR_LONGEST = 900         # each sensor that joins gives time for the next, up to this
POST_COOLDOWN = 300        # one "post's arrived" per 5 minutes (the flap can bounce)
KEEP_DAYS = 180
PICS_KEEP = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS doorlog (
  t REAL NOT NULL, sensor TEXT NOT NULL, name TEXT, what TEXT NOT NULL, detail TEXT, picture TEXT, clip TEXT);
CREATE INDEX IF NOT EXISTS doorlog_t ON doorlog(t);
"""
IEEE_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){7}$")


def clean_sensor(body, current=None):
    out = dict(SENSOR_DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in SENSOR_DEFAULTS})
    if "name" in body:
        out["name"] = str(body.get("name") or "").strip()[:40]
    if "role" in body:
        if body["role"] not in ROLES:
            raise ValueError("Unknown kind of sensor")
        out["role"] = body["role"]
    if "alert" in body:
        if body["alert"] not in ALERT_MODES:
            raise ValueError("Unknown alert choice")
        out["alert"] = body["alert"]
    for k in ("camera", "preset"):
        if k in body:
            out[k] = str(body.get(k) or "")[:64]
    for k in ("record", "confirm"):
        if k in body:
            out[k] = bool(body[k])
    return out


def clean_settings(body, current=None):
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
        out["auto_setup"] = out["enabled"]      # turned off by hand: leave it off
    if "radio" in body:
        out["radio"] = body["radio"] if body["radio"] in ("ezsp", "znp") else ""
    if "port" in body:
        port = str(body.get("port") or "auto").strip()
        if port not in ("auto", "demo") and not re.match(r"^(COM\d{1,3}|/dev/[\w./-]+|socket://[\w.:-]+)$", port, re.I):
            raise ValueError("The port should be auto, or like COM3")
        out["port"] = port
    if "flow_control" in body:
        fc = body.get("flow_control") or None
        if fc not in (None, "software", "hardware"):
            raise ValueError("Flow control is software, hardware or none")
        out["flow_control"] = fc
    for key, lo, hi in (("left_open_minutes", 0, 720), ("path_wait_seconds", 5, 120),
                        ("low_battery", 0, 60), ("quiet_hours", 2, 240), ("baudrate", 9600, 921600)):
        if key in body:
            try:
                out[key] = max(lo, min(hi, int(body[key])))
            except (TypeError, ValueError):
                raise ValueError(f"{key.replace('_', ' ').capitalize()} must be a number")
    out["sensors"] = {k: clean_sensor({}, v) for k, v in (out.get("sensors") or {}).items() if IEEE_RE.match(k)}
    return out


class Doors:
    def __init__(self, hub, folder=None, clock=time.time, radio_factory=None, start_worker=True):
        self.hub = hub
        self.config = hub.config
        self.events = hub.events
        self.clock = clock
        self.radio_factory = radio_factory
        base = os.path.dirname(os.path.abspath(self.config.path))
        self.folder = folder or os.path.join(base, "stats")
        self.pics = os.path.join(self.folder, "door-pics")
        os.makedirs(self.pics, exist_ok=True)
        self.config.data["doors"] = clean_settings({}, self.config.data.get("doors"))
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "doors.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()
        # Live state of each sensor, by ieee: open/motion, battery, last heard, model ...
        self.state = {}
        self.radio = None
        self._jobs = queue.Queue()
        self.found = []             # USB ports that are or may be a Zigbee stick (zigbee.scan_ports)
        self._not_stick = set()     # ports that were asked and aren't one
        self._asking = None         # the port being asked now
        self._pair_end = 0.0
        self.rooms = Rooms(self, self.folder, clock)
        self._paths = []            # path motion waiting for the camera: [deadline, ieee, seen]
        self._people = collections.deque(maxlen=30)   # (time, camera, type, event) from the cameras
        self._last_post = 0.0
        self._last_where = None
        self._radio_bad_since = None
        self._stop = threading.Event()
        self._sub = None
        self._start_worker = start_worker

    # ---- settings ----------------------------------------------------------------------------

    @property
    def settings(self):
        return self.config.data["doors"]

    def sensor_cfg(self, ieee):
        return self.settings["sensors"].get(ieee)

    def update_settings(self, body):
        with self._lock:
            old = dict(self.settings)
            new = clean_settings({k: v for k, v in body.items() if k != "sensors"}, self.settings)
            self.config.data["doors"] = new
            if old.get("port") == "demo" and new["port"] != "demo":
                self._drop_demo()
            self.config.save()
        radio_keys = ("enabled", "port", "baudrate", "flow_control")
        if any(old.get(k) != new.get(k) for k in radio_keys) and self._started:
            self.restart_radio()
        return self.settings

    def update_sensor(self, ieee, body):
        ieee = ieee.lower()
        if not IEEE_RE.match(ieee):
            raise ValueError("Unknown sensor")
        with self._lock:
            cur = self.settings["sensors"].get(ieee)
            if cur is None and ieee not in self.state:
                raise KeyError(ieee)
            st = self.state.get(ieee)
            new = clean_sensor(body, cur)
            allowed = KIND_ROLES.get((st or {}).get("kind"))
            if allowed and new["role"] not in allowed:
                raise ValueError("That sensor can't do that")
            self.settings["sensors"][ieee] = new
            self.config.save()
            if st is not None:
                st["name"] = self.name_of(ieee)
        self._announce(ieee)
        return self.settings["sensors"][ieee]

    def remove_sensor(self, ieee):
        ieee = ieee.lower()
        with self._lock:
            self.settings["sensors"].pop(ieee, None)
            self.state.pop(ieee, None)
            self.rooms.forget(ieee)
            self.config.save()
        if self.radio is not None:
            self._jobs.put(lambda: self.radio.remove(ieee))
        health = getattr(self.hub, "health", None)
        if health is not None:
            for k in ("battery", "quiet", "tamper"):
                health._clear(f"door_{k}:{ieee}", quiet=True)
        self.events.publish({"type": "door_state", "doors": True, "sensor": ieee, "removed": True})

    def name_of(self, ieee):
        cfg = self.sensor_cfg(ieee) or {}
        if cfg.get("name"):
            return cfg["name"]
        st = self.state.get(ieee) or {}
        role = cfg.get("role") or {"motion": "path", "climate": "room"}.get(st.get("kind"), "door")
        if not cfg and st.get("kind") in (None, "other", "plug"):
            return st.get("label") or st.get("model") or "New sensor"
        n = sorted(self.settings["sensors"]).index(ieee) + 1 if ieee in self.settings["sensors"] else ""
        return f"{ROLE_NAMES.get(role, 'Sensor')} {n}".strip()

    # ---- the stick ----------------------------------------------------------------------------

    _started = False

    def _make_radio(self):
        s = self.settings
        kw = {"on_report": self.on_report, "on_device": self.on_device, "on_left": self.on_left}
        if self.radio_factory:
            return self.radio_factory(s, **kw)
        from . import zigbee

        if s["port"] == "demo":
            return zigbee.DemoRadio(**kw)
        return zigbee.StickRadio(self.folder, port=s["port"], baudrate=s["baudrate"],
                                 flow_control=s["flow_control"], radio=s["radio"], on_radio=self._radio_is, **kw)

    def _radio_is(self, kind):
        with self._lock:
            self.settings["radio"] = kind
            self.config.save()

    def look_for_stick(self):
        """Looks at the USB ports while this is off (or trying pretend sensors). A Zigbee stick turns
        it on; a port that only might be one is offered on the Sensors tab instead."""
        s = self.settings
        if s["enabled"] and s["port"] != "demo":
            return
        from . import zigbee

        found = zigbee.scan_ports()
        self.found = found
        self._not_stick &= {f["port"] for f in found}      # unplugged: ask again next time
        if s["enabled"] or not s["auto_setup"] or not zigbee.available():
            return
        for f in found:
            if f["sure"] == "sure":
                self._stick_found(f)
                return
            if f["sure"] == "likely" and f["port"] not in self._not_stick and self._asking is None:
                self._asking = f["port"]
                threading.Thread(target=self._ask_port, args=(f,), name="zigbee-ask", daemon=True).start()
                return

    def _ask_port(self, f):
        from . import zigbee

        try:
            kind = zigbee.is_stick(f["port"], f["name"])
            if kind and not self.settings["enabled"] and self.settings["auto_setup"]:
                self._radio_is(kind)
                self._stick_found(f)
            elif not kind:
                self._not_stick.add(f["port"])
        except Exception:
            log.exception("Asking %s whether it's a Zigbee stick", f["port"])
            self._not_stick.add(f["port"])
        finally:
            self._asking = None

    def _stick_found(self, f):
        log.info("Zigbee stick found on %s (%s): turning on sensors", f["port"], f["name"])
        self.update_settings({"enabled": True, "port": "auto"})
        if not self.settings["sensors"]:
            self._send("zigbee_found", "", "Sensors", clean_sensor({}), "Sensor stick found",
                       "It's set up and ready. Open the Sensors tab in the app to add your room, door "
                       "and window sensors.", None, None, True)

    def _drop_demo(self):
        """The pretend sensors go when the real stick takes over."""
        from .zigbee import DemoRadio

        for ieee, *_ in DemoRadio.SENSORS:
            self.settings["sensors"].pop(ieee, None)
            self.state.pop(ieee, None)
            self.rooms.forget(ieee, history=True)

    def restart_radio(self):
        old, self.radio = self.radio, None
        if old is not None:
            try:
                old.stop()
            except Exception:
                log.exception("Stopping the Zigbee stick")
        if self.settings["enabled"]:
            self.radio = self._make_radio()
            self.radio.start()
            if self.settings["port"] == "demo":
                self._add_demo_sensors()

    def _add_demo_sensors(self):
        names = [("Front door", "door"), ("Back door", "door"), ("Letterbox", "letterbox"), ("Garden path", "path"),
                 ("Living room", "room"), ("Kitchen", "room"), ("Bedroom", "room")]
        for (ieee, *_), (name, role) in zip(self.radio.SENSORS, names):
            if ieee not in self.settings["sensors"]:
                cam = next(iter(getattr(self.hub, "cameras", {}) or {}), "")
                self.settings["sensors"][ieee] = clean_sensor({"name": name, "role": role, "camera": cam})
        self.config.save()
        self.radio.permit(5)

    def pair(self, seconds=PAIR_SECONDS):
        if self.radio is None:
            raise RuntimeError("Turn on sensors first")
        for ieee in [i for i, st in self.state.items() if st.get("failed")]:
            self.state.pop(ieee, None)
        self._pair_end = self.clock() + PAIR_LONGEST
        self.radio.permit(seconds)
        return self.radio.status()

    def _keep_pairing(self):
        """A sensor just joined: leave time for the next one, so a whole kit goes in one after another."""
        left = min(PAIR_SECONDS, int(self._pair_end - self.clock()))
        if self.radio is not None and left > self.radio.status()["pairing_seconds"] > 0:
            self.radio.permit(left)

    def radio_status(self):
        if not self.settings["enabled"]:
            return {"state": "off", "message": "Off", "port": None, "pairing_seconds": 0}
        if self.radio is None:
            return {"state": "starting", "message": "Starting", "port": None, "pairing_seconds": 0}
        return self.radio.status()

    # ---- from the stick (radio thread: keep it quick) ----------------------------------------

    def on_device(self, info):
        ieee = str(info.get("ieee") or "").lower()
        if not IEEE_RE.match(ieee):
            return
        new = False
        with self._lock:
            st = self.state.setdefault(ieee, {"ieee": ieee, "open": None, "battery": None, "heard": None})
            st["heard"] = self.clock()
            st.pop("left", None)
            if info.get("joining") or info.get("failed"):
                # Not known yet what it is: the page shows it's being looked up.
                if ieee not in self.settings["sensors"] and not st.get("kind"):
                    st["joining"], st["failed"] = not info.get("failed"), bool(info.get("failed"))
                st["name"] = self.name_of(ieee)
            else:
                st.pop("joining", None)
                st.pop("failed", None)
                for k in ("model", "manufacturer", "label", "kind", "lqi"):
                    if info.get(k) is not None:
                        st[k] = info[k]
                kind = st.get("kind")
                if kind == "plug":
                    st["repeater"] = True
                cfg = self.settings["sensors"].get(ieee)
                if cfg is None and kind in KIND_ROLES:
                    role = {"motion": "path", "climate": "room"}.get(kind, "door")
                    self.settings["sensors"][ieee] = clean_sensor({"role": role})
                    new = True
                elif cfg is not None and kind in KIND_ROLES and cfg["role"] not in KIND_ROLES[kind]:
                    cfg["role"] = {"climate": "room", "motion": "path"}.get(kind, "door")
                    new = True
                if new:
                    self.config.save()
                st["name"] = self.name_of(ieee)
        if new:
            log.info("New sensor paired: %s (%s %s)", ieee, info.get("manufacturer"), info.get("model"))
            self._log(ieee, "paired", info.get("label") or f"{info.get('manufacturer') or ''} {info.get('model') or ''}".strip())
        if new or st.get("repeater"):
            self._jobs.put(self._keep_pairing)
        self._announce(ieee, paired=new)

    def on_left(self, ieee):
        with self._lock:
            st = self.state.get(ieee)
            if st:
                st["left"] = True
        self._announce(ieee)

    def on_report(self, ieee, what, value):
        ieee = str(ieee).lower()
        now = self.clock()
        with self._lock:
            st = self.state.setdefault(ieee, {"ieee": ieee, "open": None, "battery": None, "heard": None})
            st["heard"] = now
            st.pop("left", None)
            if ieee not in self.settings["sensors"] and what in ("contact", "motion"):
                self.settings["sensors"][ieee] = clean_sensor({"role": "path" if what == "motion" else "door"})
                self.config.save()
            st["name"] = self.name_of(ieee)
            cfg = self.sensor_cfg(ieee) or clean_sensor({})
            changed = False
            if what == "contact":
                st["kind"] = st.get("kind") or "contact"
                value = bool(value)
                first = st.get("open") is None
                changed = st.get("open") is not value
                if changed:
                    st["open"] = value
                    st["since"] = None if first and not value else now
                # Just heard from for the first time (after pairing or a restart) and shut: nothing happened.
                changed = changed and not (first and not value)
            elif what == "motion":
                st["kind"] = "motion"
                value = bool(value)
                changed = st.get("open") is not value
                st["open"] = value
                if value:
                    st["since"] = now
            elif what == "battery":
                st["battery"] = int(value)
            elif what == "battery_volts":
                st["volts"] = float(value)
                if st.get("battery") is None:
                    st["battery"] = int(max(0, min(100, (float(value) - 2.3) / 0.7 * 100)))
            elif what == "battery_low":
                st["battery_low"] = bool(value)
            elif what in ("temperature", "humidity", "lux"):
                st[what] = value
            elif what == "tamper":
                was = st.get("tamper", False)
                st["tamper"] = bool(value)
                if bool(value) != was:
                    self._jobs.put(lambda: self._tamper(ieee, bool(value)))
        if what == "contact" and changed:
            self._jobs.put(lambda: self._contact(ieee, value, cfg, now))
        elif what == "motion" and value:
            self._jobs.put(lambda: self._motion(ieee, cfg, now))
        if what in ("temperature", "humidity") and cfg["role"] == "room":
            self.rooms.reading(ieee, what, value, now)
        if what in ("battery", "battery_volts", "battery_low"):
            self._jobs.put(lambda: self._check_battery(ieee))
        self._jobs.put(lambda: self._clear_quiet(ieee))
        self._announce(ieee)

    # ---- what happens (worker thread) --------------------------------------------------------

    def _contact(self, ieee, is_open, cfg, now):
        name = self.name_of(ieee)
        role = cfg["role"]
        if role in MOTION_ROLES:
            # A contact sensor set up as motion by mistake: treat an open as movement.
            if is_open:
                self._motion(ieee, cfg, now)
            return
        if not is_open:
            st = self.state.get(ieee) or {}
            self._log(ieee, "closed", "")
            with self._lock:
                st.pop("left_open_sent", None)
            self._publish_state_event("door_closed", ieee, name, cfg)
            return
        if role == "letterbox":
            self._post(ieee, name, cfg, now)
            return
        alert = self._should_alert(cfg)
        clip = self._record(cfg, "door") if cfg.get("record") else None
        pic = self._picture(cfg)
        title = f"{name} opened"
        when = datetime.datetime.fromtimestamp(now)
        message = f"{name} opened at {when:%H:%M}."
        self._log(ieee, "opened", "alert sent" if alert else "", pic, clip)
        self._send("door_opened", ieee, name, cfg, title, message, pic, clip, alert)

    def _post(self, ieee, name, cfg, now):
        if now - self._last_post < POST_COOLDOWN:
            self._log(ieee, "opened", "flap again")
            return
        self._last_post = now
        mode = cfg.get("alert", "on")
        alert = mode != "never"     # post is worth knowing about even when you're home
        pic = self._picture(cfg)
        when = datetime.datetime.fromtimestamp(now)
        self._log(ieee, "post", "", pic, None)
        self._send("post_arrived", ieee, name, cfg, "Post's arrived",
                   f"The letterbox opened at {when:%H:%M}.", pic, None, alert)

    def _motion(self, ieee, cfg, now):
        name = self.name_of(ieee)
        cam = self._camera(cfg)
        if cfg["role"] == "path" and cfg.get("confirm", True) and cam is not None:
            # Wait for the camera to see someone before alerting.
            if cfg.get("preset") and getattr(cam, "ptz", None):
                try:
                    cam.ptz_moved(manual=False, seconds=4)
                    cam.ptz.goto_preset(cfg["preset"])
                except Exception as err:
                    log.info("Couldn't turn %s to its path position: %s", cam.id, err)
            if hasattr(cam, "smart_look_now"):
                try:
                    cam.smart_look_now()
                except Exception:
                    pass
            with self._lock:
                if any(p[1] == ieee for p in self._paths):
                    return
                wait = self.settings["path_wait_seconds"]
                self._paths.append([now + wait, ieee, None, now])
            # The camera may already have seen them (the sensor can be slower than the camera).
            self._check_paths()
            return
        alert = self._should_alert(cfg)
        pic = self._picture(cfg)
        when = datetime.datetime.fromtimestamp(now)
        self._log(ieee, "motion", "alert sent" if alert else "", pic, None)
        self._send("path_motion", ieee, name, cfg, f"{name}: movement",
                   f"Movement at {when:%H:%M}.", pic, None, alert)

    def _check_paths(self):
        now = self.clock()
        done = []
        with self._lock:
            for p in self._paths:
                deadline, ieee, seen, started = p
                cfg = self.sensor_cfg(ieee) or clean_sensor({})
                cam_id = cfg.get("camera") or ""
                hits = [x for x in self._people if x[0] >= started - 10 and (not cam_id or x[1] == cam_id)]
                if hits:
                    # Wait a moment for the face check (stranger or family) if it might still come.
                    verdict = next((x for x in hits if x[2] in ("stranger", "returning_stranger", "known_person")), None)
                    if verdict or now >= hits[0][0] + 6 or now >= deadline:
                        done.append((p, verdict or hits[0]))
                elif now >= deadline:
                    done.append((p, None))
            for p, _ in done:
                self._paths.remove(p)
        for (deadline, ieee, _, started), hit in done:
            self._path_result(ieee, hit, started)

    def _path_result(self, ieee, hit, started):
        name = self.name_of(ieee)
        cfg = self.sensor_cfg(ieee) or clean_sensor({})
        if hit is None:
            self._log(ieee, "motion", "camera saw no one")
            self._publish_state_event("path_nobody", ieee, name, cfg)
            return
        t, cam_id, kind, e = hit
        when = datetime.datetime.fromtimestamp(started)
        if kind == "known_person":
            who = e.get("name") or e.get("person_name") or "Someone you know"
            self._log(ieee, "person", who, None, e.get("clip"))
            self._publish_state_event("path_person", ieee, name, cfg, person=who)
            return
        stranger = kind in ("stranger", "returning_stranger")
        alert = self._should_alert(cfg, person=True)
        pic = self._picture(cfg)
        who = "Someone you don't know" if stranger else "Someone"
        self._log(ieee, "person", "stranger" if stranger else "person", pic, e.get("clip"))
        self._send("path_person", ieee, name, cfg, f"{name}: {'stranger' if stranger else 'someone'} coming",
                   f"{name} picked up movement at {when:%H:%M} and the camera saw {who.lower()}.",
                   pic, e.get("clip"), alert)

    def _tamper(self, ieee, on):
        health = getattr(self.hub, "health", None)
        name = self.name_of(ieee)
        if health is None:
            return
        if on:
            health._raise(f"door_tamper:{ieee}", "sensor_tamper", None, f"{name}: sensor opened",
                          "The sensor's case has been opened or it was pulled off.")
        else:
            health._clear(f"door_tamper:{ieee}", title=f"{name}: sensor closed again")

    def _check_battery(self, ieee):
        health = getattr(self.hub, "health", None)
        st = self.state.get(ieee) or {}
        if health is None:
            return
        name = self.name_of(ieee)
        low = self.settings["low_battery"]
        b = st.get("battery")
        flat = (b is not None and b <= low) or (b is None and st.get("battery_low"))
        if flat:
            health._raise(f"door_battery:{ieee}", "sensor_battery", None, f"{name}: battery low",
                          f"The sensor's battery is at {b}%. Change it soon." if b is not None
                          else "The sensor says its battery is low. Change it soon.")
        elif b is not None and b > low + 5:
            health._clear(f"door_battery:{ieee}", title=f"{name}: new battery", quiet=True)

    def _clear_quiet(self, ieee):
        health = getattr(self.hub, "health", None)
        if health is not None and f"door_quiet:{ieee}" in getattr(health, "problems", {}):
            health._clear(f"door_quiet:{ieee}", title=f"{self.name_of(ieee)} is back")

    def check(self):
        """Every few seconds: path waits, doors left open, quiet sensors, leaving home."""
        self._check_paths()
        now = self.clock()
        s = self.settings
        health = getattr(self.hub, "health", None)
        with self._lock:
            items = list(self.state.items())
        for ieee, st in items:
            cfg = self.sensor_cfg(ieee)
            if cfg is None or st.get("repeater"):
                continue
            if (s["left_open_minutes"] and cfg["role"] in ("door", "window", "gate") and st.get("open")
                    and not st.get("left_open_sent") and now - (st.get("since") or now) >= s["left_open_minutes"] * 60):
                st["left_open_sent"] = True
                mins = int((now - st["since"]) // 60)
                name = self.name_of(ieee)
                alert = cfg["alert"] != "never"
                self._log(ieee, "left open", f"{mins} minutes")
                self._send("door_left_open", ieee, name, cfg, f"{name} left open",
                           f"{name} has been open for {mins} minutes.", None, None, alert)
            heard = st.get("heard")
            if health is not None and heard and now - heard > s["quiet_hours"] * 3600:
                name = self.name_of(ieee)
                health._raise(f"door_quiet:{ieee}", "sensor_quiet", None, f"{name}: no signal",
                              f"Nothing heard from this sensor for {int((now - heard) // 3600)} hours. "
                              "Its battery may be flat, or it's out of range of the stick.")
        # The stick stopped working (unplugged, or a driver problem) for 5 minutes.
        if health is not None and s["enabled"] and self.radio is not None:
            bad = self.radio.status()["state"] in ("no_stick", "error", "missing")
            if bad:
                self._radio_bad_since = self._radio_bad_since or now
                if now - self._radio_bad_since >= 300 and self.settings["sensors"]:
                    health._raise("door_stick", "zigbee_stick", None, "The sensors aren't working",
                                  self.radio.status()["message"])
            else:
                self._radio_bad_since = None
                if "door_stick" in getattr(health, "problems", {}):
                    health._clear("door_stick", title="The sensors are working again")
        # Everyone just went out: is anything still open?
        presence = getattr(self.hub, "presence", None)
        if presence is not None:
            where = presence.state()["where"]
            if self._last_where == "home" and where == "away":
                open_now = [self.name_of(i) for i, st in items if st.get("open") and
                            (self.sensor_cfg(i) or {}).get("role") in ("door", "window", "gate")]
                if open_now:
                    names = open_now[0] if len(open_now) == 1 else ", ".join(open_now[:-1]) + " and " + open_now[-1]
                    self._send("door_open_away", "", "Doors", clean_sensor({}),
                               f"{names} still open", f"Everyone has gone out, but {names} "
                               f"{'is' if len(open_now) == 1 else 'are'} still open.", None, None, True)
            self._last_where = where

    # ---- helpers -----------------------------------------------------------------------------

    def _should_alert(self, cfg, person=False):
        mode = cfg.get("alert", "on")
        if mode == "never":
            return False
        if mode == "always":
            return True
        presence = getattr(self.hub, "presence", None)
        if presence is None:
            return True
        alerts = presence.state()["alerts"]
        return alerts == "all" or (person and alerts == "people")

    def _camera(self, cfg):
        cams = getattr(self.hub, "cameras", None) or {}
        if cfg.get("camera"):
            return cams.get(cfg["camera"])
        return None

    def _record(self, cfg, trigger):
        cam = self._camera(cfg)
        if cam is None or not hasattr(cam, "record_for"):
            return None
        try:
            return cam.record_for(30, trigger)
        except Exception:
            log.exception("Couldn't start a recording for a door")
            return None

    def _picture(self, cfg):
        cam = self._camera(cfg)
        if cam is None:
            return None
        try:
            jpeg = cam.photo_jpeg(quality=88) if hasattr(cam, "photo_jpeg") else None
            if jpeg is None:
                jpeg, _ = cam.latest_jpeg(88)
        except Exception:
            jpeg = None
        if not jpeg:
            return None
        name = f"{int(self.clock())}-{uuid.uuid4().hex[:8]}.jpg"
        with open(os.path.join(self.pics, name), "wb") as f:
            f.write(jpeg)
        self._tidy_pics()
        return name

    def _tidy_pics(self):
        try:
            files = sorted(os.listdir(self.pics))
            for old in files[:-PICS_KEEP]:
                os.remove(os.path.join(self.pics, old))
        except OSError:
            pass

    def _send(self, kind, ieee, name, cfg, title, message, pic, clip, alert):
        cam = self._camera(cfg)
        e = {"type": kind, "smart": True, "doors": True, "sensor": ieee, "sensor_name": name,
             "role": cfg.get("role"), "camera": cam.id if cam is not None else (cfg.get("camera") or ""),
             "camera_name": name, "time": datetime.datetime.fromtimestamp(self.clock()).isoformat(timespec="seconds"),
             "title": title, "message": message, "alert": bool(alert),
             "picture": f"/api/doors/pics/{pic}" if pic else None, "clip": clip}
        log.info("Doors: %s (%s)", title, "alert" if alert else "no alert")
        self.events.publish(e)

    def _publish_state_event(self, kind, ieee, name, cfg, **extra):
        self.events.publish({"type": kind, "doors": True, "sensor": ieee, "sensor_name": name,
                             "role": cfg.get("role"), "camera_name": name, **extra})

    def _announce(self, ieee, paired=False):
        self.events.publish({"type": "door_state", "doors": True, "sensor": ieee, "paired": paired,
                             "state": self.sensor_view(ieee)})

    def _log(self, ieee, what, detail="", pic=None, clip=None):
        with self._lock:
            self.db.execute("INSERT INTO doorlog VALUES (?,?,?,?,?,?,?)",
                            (self.clock(), ieee, self.name_of(ieee), what, detail or "", pic, clip))
            self.db.commit()

    def on_event(self, e):
        """Everything on the event bus: people the cameras see (for path motion)."""
        t = e.get("type")
        if t in PERSON_TYPES or (t == "clip_started" and e.get("person")):
            with self._lock:
                self._people.append((self.clock(), e.get("camera") or "", "person" if t == "clip_started" else t, e))

    # ---- views -------------------------------------------------------------------------------

    def sensor_view(self, ieee):
        st = dict(self.state.get(ieee) or {"ieee": ieee})
        cfg = self.sensor_cfg(ieee) or {}
        st.update({"ieee": ieee, "name": self.name_of(ieee), "settings": cfg,
                   "role": cfg.get("role") or ("repeater" if st.get("repeater") else None)})
        if st["role"] == "room":
            st["room"] = self.rooms.view(ieee)
        return st

    def summary(self):
        with self._lock:
            ids = sorted(set(self.settings["sensors"]) | {i for i, s in self.state.items() if s.get("repeater") or s.get("kind") == "other"},
                         key=lambda i: (ROLES.index((self.sensor_cfg(i) or {}).get("role", "door"))
                                        if self.sensor_cfg(i) else 99, self.name_of(i).lower()))
            sensors = [self.sensor_view(i) for i in ids]
            joining = [{"ieee": i, "failed": bool(s.get("failed"))} for i, s in self.state.items()
                       if (s.get("joining") or s.get("failed")) and i not in ids]
        cams = []
        for cid, cam in (getattr(self.hub, "cameras", None) or {}).items():
            presets = [{"token": p["token"], "name": p["name"]} for p in (cam.cfg.get("ptz") or {}).get("presets", [])]
            cams.append({"id": cid, "name": cam.cfg.get("name") or cid, "presets": presets})
        settings = {k: v for k, v in self.settings.items() if k != "sensors"}
        opened = [s["name"] for s in sensors if s.get("open") and s.get("role") in ("door", "window", "gate")]
        return {"settings": settings, "radio": self.radio_status(), "sensors": sensors, "cameras": cams,
                "open": opened, "joining": joining, "found": self.found, "asking": self._asking,
                "rooms": self.rooms.settings}

    def history(self, limit=100, before=None):
        limit = max(1, min(500, int(limit)))
        q = "SELECT t, sensor, name, what, detail, picture, clip FROM doorlog"
        args = []
        if before:
            q += " WHERE t < ?"
            args.append(float(before))
        q += " ORDER BY t DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self.db.execute(q, args).fetchall()
        return [{"t": r[0], "sensor": r[1], "name": r[2], "what": r[3], "detail": r[4],
                 "picture": f"/api/doors/pics/{r[5]}" if r[5] else None, "clip": r[6]} for r in rows]

    def today(self):
        """For Today at a glance: how many openings and posts today."""
        start = datetime.datetime.combine(datetime.date.fromtimestamp(self.clock()), datetime.time()).timestamp()
        with self._lock:
            rows = self.db.execute("SELECT what, COUNT(*) FROM doorlog WHERE t >= ? GROUP BY what", (start,)).fetchall()
        return dict(rows)

    # ---- running -----------------------------------------------------------------------------

    def start(self):
        self._started = True
        self._sub = self.events.subscribe()
        threading.Thread(target=self._loop, name="doors", daemon=True).start()
        threading.Thread(target=self._listen, name="doors-events", daemon=True).start()
        try:
            self.restart_radio()
        except Exception:
            log.exception("Couldn't start the Zigbee stick")

    def stop(self):
        self._stop.set()
        if self._sub is not None:
            self.events.unsubscribe(self._sub)
        if self.radio is not None:
            try:
                self.radio.stop()
            except Exception:
                pass
        self.rooms.stop()

    def _listen(self):
        while not self._stop.is_set():
            try:
                e = self._sub.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self.on_event(e)
            except Exception:
                log.exception("Doors event handling failed")

    def run_jobs(self, timeout=None):
        """Does the waiting jobs (the worker thread calls this; tests call it directly)."""
        while True:
            try:
                job = self._jobs.get(timeout=timeout) if timeout else self._jobs.get_nowait()
            except queue.Empty:
                return
            try:
                job()
            except Exception:
                log.exception("Doors job failed")
            timeout = None

    def _loop(self):
        last_check = 0.0
        last_scan = None
        last_tidy = 0.0
        while not self._stop.is_set():
            self.run_jobs(timeout=1)
            if time.monotonic() - last_check >= 2:
                last_check = time.monotonic()
                try:
                    self.check()
                except Exception:
                    log.exception("Doors check failed")
            if last_scan is None or time.monotonic() - last_scan >= SCAN_SECONDS:
                last_scan = time.monotonic()
                try:
                    self.look_for_stick()
                except Exception:
                    log.exception("Looking for a Zigbee stick failed")
            try:
                self.rooms.tick()
            except Exception:
                log.exception("Saving the room temperatures failed")
            if time.monotonic() - last_tidy >= 86400:
                last_tidy = time.monotonic()
                with self._lock:
                    self.db.execute("DELETE FROM doorlog WHERE t < ?", (self.clock() - KEEP_DAYS * 86400,))
                    self.db.commit()


def add_routes(app, hub):
    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse

    d = hub.doors

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    @app.get("/api/doors")
    def get_doors():
        return d.summary()

    @app.get("/api/doors/log")
    def get_log(limit: int = 100, before: float = 0):
        return {"log": d.history(limit, before or None)}

    @app.put("/api/doors/settings")
    async def put_settings(request: Request):
        try:
            return d.update_settings(await body_of(request))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.put("/api/doors/sensors/{ieee}")
    async def put_sensor(ieee: str, request: Request):
        try:
            return d.update_sensor(ieee, await body_of(request))
        except KeyError:
            raise HTTPException(404, "No such sensor")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/doors/sensors/{ieee}")
    def delete_sensor(ieee: str):
        d.remove_sensor(ieee)
        return {"ok": True}

    @app.get("/api/rooms")
    def get_rooms():
        return d.rooms.summary()

    @app.get("/api/rooms/history")
    def get_room_history(sensor: str, hours: int = 24, end: int = 0):
        try:
            return d.rooms.history(sensor.lower(), hours, end or None)
        except KeyError:
            raise HTTPException(404, "No such room")

    @app.put("/api/rooms/settings")
    async def put_rooms(request: Request):
        try:
            return d.rooms.update_settings(await body_of(request))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/doors/pair")
    def pair():
        try:
            return d.pair()
        except Exception as e:
            raise HTTPException(409, str(e))

    @app.post("/api/doors/demo")
    async def demo(request: Request):
        """Pretend sensors only: open or shut one, or set off motion, to try the alerts."""
        body = await body_of(request)
        from .zigbee import DemoRadio

        if not isinstance(d.radio, DemoRadio):
            raise HTTPException(409, "Only for the demo sensors")
        what = body.get("what")
        if what not in ("contact", "motion", "battery", "temperature", "humidity"):
            raise HTTPException(400, "what: contact, motion, battery, temperature or humidity")
        d.radio.fake(str(body.get("sensor", "")).lower(), what, body.get("value"))
        return {"ok": True}

    @app.get("/api/doors/pics/{name}")
    def pic(name: str):
        if not re.match(r"^[\w-]+\.jpg$", name):
            raise HTTPException(404)
        p = os.path.join(d.pics, name)
        if not os.path.isfile(p):
            raise HTTPException(404)
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})
