"""A light on someone it doesn't know at night, for a clear colour photo of their face.

At night the camera sees in black and white by infrared, and faces come out flat and grey.
When someone it doesn't recognise comes close (on your property, tall enough in the picture to
read a face), a light is switched on for a short while, and the next face check, a moment later,
takes the full 5MP picture in that light.

The light can be:
- "camera": the camera's own light output, switched over ONVIF (a relay output; on cameras
  with a white light this is often what drives it), or a Tapo camera's spotlight (tapo.py), or
- "link": a light from Smart home (a Sonoff, Hue or Home Assistant light), switched on for
  the set time and then off again.

Only at night, only once per visit, and at most once every COOLDOWN seconds per camera, so it
doesn't flash on and off. Off unless switched on (Smart tab > Family and friends).
Everything runs on this PC.

Settings (config.json smart.spotlight):
  {"enabled": false, "how": "camera", "device": "", "target": "", "seconds": 30,
   "near": 0.3, "unknown_only": true}
"""
import logging
import threading
import time

log = logging.getLogger("camhub.spotlight")

DEFAULT_SPOTLIGHT = {"enabled": False, "how": "camera", "device": "", "target": "", "seconds": 30,
                     "near": 0.3, "unknown_only": True}
HOWS = ("camera", "link")
COOLDOWN = 120.0
SETTLE = 1.5            # seconds for the light (and the camera's exposure) to settle


def clean(body, current=None):
    out = dict(DEFAULT_SPOTLIGHT)
    out.update(current or {})
    body = body if isinstance(body, dict) else {}
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if body.get("how") in HOWS:
        out["how"] = body["how"]
    for k in ("device", "target"):
        if k in body:
            out[k] = str(body[k] or "")[:80]
    if "unknown_only" in body:
        out["unknown_only"] = bool(body["unknown_only"])
    for k, lo, hi in (("seconds", 5, 300), ("near", 0.1, 0.9)):
        if k in body:
            try:
                out[k] = max(lo, min(hi, type(DEFAULT_SPOTLIGHT[k])(body[k])))
            except (TypeError, ValueError):
                pass
    return out


class Spotlight:
    def __init__(self, smart, clock=time.monotonic):
        self.smart = smart
        self.clock = clock
        self._last = {}          # camera id -> when it was last lit
        self._timers = {}
        self._lock = threading.Lock()
        self.last_result = None  # what happened last time, for Settings

    @property
    def settings(self):
        return self.smart.settings.get("spotlight") or DEFAULT_SPOTLIGHT

    def wanted(self, cam_id, box, night, now=None):
        """Should the light go on for a person at box (0-1) on this camera now?"""
        s = self.settings
        if not s.get("enabled") or not night:
            return False
        if box[3] - box[1] < float(s.get("near", 0.3)):
            return False        # too far off to read a face, even lit
        now = self.clock() if now is None else now
        return now - self._last.get(cam_id, -1e9) >= COOLDOWN

    def light(self, cam, reason="Unknown person at night", test=False):
        """Switches the light on now (in the background) and off after the set time."""
        s = self.settings
        with self._lock:
            self._last[cam.id] = self.clock()
        t = threading.Thread(target=self._run, args=(cam, s, reason, test), name="spotlight", daemon=True)
        t.start()
        return t

    def _run(self, cam, s, reason, test):
        seconds = float(s.get("seconds", 30))
        try:
            if s.get("how") == "link":
                said = self._link(s, seconds, reason)
            else:
                said = self._camera(cam, seconds)
            self.last_result = {"ok": True, "said": said, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "camera": cam.id, "test": test}
            log.info("Spotlight on at %s for %ds (%s): %s", cam.id, seconds, reason, said)
        except Exception as e:
            self.last_result = {"ok": False, "said": str(e) or "It didn't work", "camera": cam.id,
                                "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "test": test}
            log.warning("Spotlight at %s didn't work: %s", cam.id, e)

    def _camera(self, cam, seconds):
        tapo = getattr(cam, "tapo", None)
        if tapo is not None and tapo.suits:
            return tapo.light_for(seconds)        # a Tapo's spotlight, switched its own way (tapo.py)
        ptz = getattr(cam, "ptz", None)
        if ptz is None or not hasattr(ptz, "set_relay"):
            raise RuntimeError("This camera can't be controlled over ONVIF")
        token = ptz.set_relay(True)
        timer = threading.Timer(seconds, self._camera_off, args=(cam, token))
        timer.daemon = True
        with self._lock:
            old = self._timers.pop(cam.id, None)
            if old:
                old.cancel()
            self._timers[cam.id] = timer
        timer.start()
        return f"camera light on for {int(seconds)} seconds"

    def _camera_off(self, cam, token):
        try:
            cam.ptz.set_relay(False, token)
        except Exception as e:
            log.warning("Couldn't switch the camera light at %s off: %s", cam.id, e)

    def _link(self, s, seconds, reason):
        links = getattr(self.smart.hub, "home_links", None)
        if links is None:
            raise RuntimeError("Smart home links aren't running")
        dev = links.device(s.get("device")) if s.get("device") else None
        if dev is None:
            raise RuntimeError("Pick the light to use in the spotlight settings")
        rule = {"id": "spotlight", "name": "Night spotlight",
                "actions": [{"device": dev["id"], "do": "on", "target": s.get("target") or "",
                             "for_minutes": seconds / 60.0}]}
        recs = links.run_rule(rule, {"type": "spotlight", "camera_name": reason})
        bad = [r for r in recs if not r.get("ok")]
        if bad:
            raise RuntimeError(bad[0].get("message") or "The light didn't answer")
        return f"{dev.get('name') or 'light'} on for {int(seconds)} seconds"

    def stop(self):
        with self._lock:
            for t in self._timers.values():
                t.cancel()
            self._timers.clear()
