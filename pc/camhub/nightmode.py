"""Sharper night pictures: a faster shutter at night so people walking past aren't a blur.

At night most cameras keep the shutter open longer to gather light (the WHC905 goes down to
1/25 s), which smears anything that moves. With this on, when night falls we tell the camera
never to go slower than, say, 1/100 s, and to keep the frame rate up rather than cut noise. The
picture is a little darker and grainier, but faces and number plates are sharp. When day comes
we put back exactly what the camera had before.

Night is when the camera's own night vision is on (its picture turns black and white), between
two set times, or from dusk to dawn worked out from your postcode (area.py). Everything is changed over ONVIF Imaging, so it works with any camera
that offers it; others show "not supported".

Settings, per camera (config.json "cameras"[n]["night"]):
  enabled      bool, off by default
  shutter      slowest shutter allowed at night, in microseconds (10000 = 1/100 s)
  when         "auto" (camera's night vision), "times" or "sun" (dusk to dawn)
  from, to     "HH:MM" for "times"
  day          the camera's own exposure settings, saved when night settings went on
  applied      True while our night settings are on the camera
"""
import datetime
import logging
import threading
import time

import numpy as np

log = logging.getLogger("camhub.nightmode")

SHUTTERS = {20000: "1/50 s", 10000: "1/100 s", 5000: "1/200 s", 2500: "1/400 s"}
DEFAULT_NIGHT = {"enabled": False, "shutter": 10000, "when": "auto", "from": "20:00", "to": "07:00",
                 "contrast": 75, "clearer": True, "day": None, "applied": False}
# The WHC905's own picture settings, as it came. Version 1.0.125 to 1.0.133 sent the camera only
# its exposure, and the camera set everything left out to 0: a flat grey picture. We put these back.
FACTORY_PICTURE = {"Brightness": 50.0, "ColorSaturation": 50.0, "Contrast": 50.0, "Sharpness": 50.0}
CONTRASTS = {0: "Camera's own", 65: "A little more", 75: "More", 85: "Much more"}
SWITCH_AFTER = 180    # the picture must look like night (or day) for 3 minutes before we switch
TRY_SECONDS = 300     # "Try it now" keeps night settings on for 5 minutes


def is_black_and_white(frame):
    """True if the picture has (almost) no colour: the camera's infrared night vision is on."""
    if frame is None or getattr(frame, "ndim", 0) != 3 or frame.shape[2] < 3:
        return None
    small = frame[::8, ::8, :3].astype(np.int16)
    spread = small.max(axis=2) - small.min(axis=2)
    return float(spread.mean()) < 6.0


def _minutes(hhmm):
    try:
        h, m = str(hhmm).split(":")
        return int(h) % 24 * 60 + int(m) % 60
    except ValueError:
        return None


def in_window(now, start, end):
    """Is the time `now` (datetime) between start and end ("HH:MM"), across midnight if need be?"""
    a, b = _minutes(start), _minutes(end)
    if a is None or b is None or a == b:
        return False
    t = now.hour * 60 + now.minute
    return a <= t < b if a < b else (t >= a or t < b)


def picture_flattened(cur):
    """True if the camera's contrast, colour and sharpness have all been set to 0."""
    try:
        return all(k in cur and float(cur[k]) <= 0 for k in ("Contrast", "ColorSaturation", "Sharpness"))
    except (TypeError, ValueError):
        return False


def clearer(frame):
    """Brings out detail in a grey, washed-out night vision picture (mist, rain, or the camera's
    infrared bouncing back): stretches the contrast locally. Colour pictures are left alone."""
    if not is_black_and_white(frame):
        return frame
    import cv2
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    out = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(grey)
    return cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)


def night_exposure(day, shutter, limits=None, contrast=0):
    """The exposure to use at night, built from the camera's own day settings."""
    limits = limits or {}
    lo, hi = limits.get("MaxExposureTime") or (0, 1e9)
    exp = {"Mode": "AUTO", "MaxExposureTime": max(lo, min(hi, float(shutter)))}
    if "FrameRate" in (limits.get("Priority") or ["FrameRate"]):
        exp["Priority"] = "FrameRate"
    if day.get("MinExposureTime") is not None:
        exp["MinExposureTime"] = min(float(day["MinExposureTime"]), exp["MaxExposureTime"])
    # A faster shutter lets in less light, so allow all the brightness boost the camera has.
    gain = limits.get("MaxGain")
    if gain:
        exp["MaxGain"] = gain[1]
    elif day.get("MaxGain") is not None:
        exp["MaxGain"] = day["MaxGain"]
    if day.get("MinGain") is not None:
        exp["MinGain"] = day["MinGain"]
    # More contrast cuts through the grey haze infrared pictures often have.
    if contrast and day.get("Contrast") is not None:
        exp["Contrast"] = max(float(day["Contrast"]), float(contrast))
    return exp


def day_exposure(day):
    """What to send to put the camera's own settings back."""
    keep = ("Mode", "Priority", "MinExposureTime", "MaxExposureTime", "MinGain", "MaxGain", "Contrast")
    return {k: day[k] for k in keep if day.get(k) not in (None, "")}


def looks_like_ours(exp, cfg):
    """True if the camera already has our night settings (so they mustn't be saved as its 'day' ones)."""
    try:
        return (exp.get("Priority") == "FrameRate"
                and abs(float(exp.get("MaxExposureTime") or 0) - float(cfg.get("shutter") or 0)) < 1)
    except (TypeError, ValueError):
        return False


class NightPictures:
    CHECK_SECONDS = 30

    def __init__(self, hub, clock=time.monotonic, now=datetime.datetime.now):
        self.hub = hub
        self.config = hub.config
        self.clock = clock
        self.now = now
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._seen = {}       # camera id -> (looks like night?, since clock)
        self._try_until = {}  # camera id -> clock time "Try it now" ends
        self._limits = {}
        self._picture_checked = set()
        self.errors = {}
        for cam in (self.config.cameras or []):
            self.cfg_of(cam)
        self.hook_cameras()

    def hook_cameras(self):
        """Lets each camera brighten up grey night vision pictures in the live view and photos."""
        for cam_id, cam in list(self.hub.cameras.items()):
            if getattr(cam, "enhance", None) is None:
                try:
                    cam.enhance = lambda frame, cid=cam_id: self.enhance(cid, frame)
                except AttributeError:
                    pass

    def enhance(self, cam_id, frame):
        c = self._cam_cfg(cam_id)
        if c is None or not self.cfg_of(c).get("clearer", True):
            return frame
        try:
            return clearer(frame)
        except Exception:
            log.exception("[%s] Couldn't clear up the night picture", cam_id)
            return frame

    # ---- settings ------------------------------------------------------------------

    def cfg_of(self, cam_cfg):
        cur = cam_cfg.get("night")
        merged = dict(DEFAULT_NIGHT)
        if isinstance(cur, dict):
            merged.update({k: v for k, v in cur.items() if k in DEFAULT_NIGHT})
        if int(merged.get("shutter") or 0) not in SHUTTERS:
            merged["shutter"] = 10000
        if merged["when"] not in ("auto", "times", "sun"):
            merged["when"] = "auto"
        if merged.get("contrast") not in CONTRASTS:
            merged["contrast"] = 75
        cam_cfg["night"] = merged
        return merged

    def _cam_cfg(self, cam_id):
        for c in self.config.cameras or []:
            if c.get("id") == cam_id:
                return c
        return None

    def _ptz(self, cam_id):
        cam = self.hub.cameras.get(cam_id)
        ptz = getattr(cam, "ptz", None) if cam else None
        return ptz if ptz is not None and getattr(ptz, "imaging", False) else None

    # ---- running ---------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._loop, name="night", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            self.hook_cameras()
            for cam_id in list(self.hub.cameras):
                try:
                    self.check(cam_id)
                except Exception:
                    log.exception("[%s] Night picture check failed", cam_id)
            self._stop.wait(self.CHECK_SECONDS)

    def wants_night(self, cam_id, cfg):
        """Should the night settings be on now? None means "can't tell yet, leave as is"."""
        now = self.clock()
        if self._try_until.get(cam_id, 0) > now:
            return True
        if cfg["when"] == "times":
            return in_window(self.now(), cfg["from"], cfg["to"])
        if cfg["when"] == "sun":
            # Dusk to dawn at home; until a postcode is set, the camera's own night vision decides.
            area = getattr(self.hub, "area", None)
            dark = area.is_dark(self.now()) if area is not None else None
            if dark is not None:
                return dark
        cam = self.hub.cameras.get(cam_id)
        if cam is None or not cam.status().get("online"):
            return None
        bw = is_black_and_white(getattr(cam, "_raw", None))
        if bw is None:
            return None
        last = self._seen.get(cam_id)
        if last is None or last[0] != bw:
            self._seen[cam_id] = (bw, now)
            # At start-up, trust the first look rather than waiting.
            return bw if last is None and not cfg["applied"] else None
        return bw if now - last[1] >= SWITCH_AFTER else None

    def check(self, cam_id):
        # One check at a time: update() starts one in the background, and two at once could
        # each record a different look at the picture and undo the other's wait.
        with self._lock:
            self._check(cam_id)

    def _check(self, cam_id):
        c = self._cam_cfg(cam_id)
        if c is None:
            return
        cfg = self.cfg_of(c)
        if cam_id not in self._picture_checked and self._ptz(cam_id) is not None:
            self.reset_picture(cam_id, only_if_flat=True)
        if not cfg["enabled"] and self._try_until.get(cam_id, 0) <= self.clock():
            if cfg["applied"]:
                self.put_back(cam_id)
            return
        want = self.wants_night(cam_id, cfg)
        if want is None or want == cfg["applied"]:
            return
        if want:
            self.apply_night(cam_id)
        else:
            self.put_back(cam_id)

    def apply_night(self, cam_id):
        ptz = self._ptz(cam_id)
        c = self._cam_cfg(cam_id)
        if ptz is None or c is None:
            return False
        cfg = self.cfg_of(c)
        with self._lock:
            try:
                current = ptz.get_exposure()
                if picture_flattened(current) and self.reset_picture(cam_id):
                    current = ptz.get_exposure()
                if cam_id not in self._limits:
                    self._limits[cam_id] = ptz.exposure_limits()
                # Remember the camera's own settings, unless what it has now is ours from before.
                ours = (cfg["applied"] and cfg.get("day")) or looks_like_ours(current, cfg)
                if not ours:
                    cfg["day"] = day_exposure(current)
                elif cfg.get("day") is not None and "Contrast" not in cfg["day"] and "Contrast" in current:
                    # Saved by an older version, which never changed the contrast.
                    cfg["day"]["Contrast"] = current["Contrast"]
                exp = night_exposure(cfg["day"] or current, cfg["shutter"], self._limits[cam_id],
                                     contrast=cfg.get("contrast") or 0)
                ptz.set_exposure(exp)
            except Exception as e:
                self.errors[cam_id] = f"The camera didn't accept the night settings: {e}"
                log.warning("[%s] %s", cam_id, self.errors[cam_id])
                return False
            cfg["applied"] = True
            self.errors.pop(cam_id, None)
            self.config.save()
        log.info("[%s] Night pictures: shutter no slower than %s", cam_id, SHUTTERS.get(cfg["shutter"]))
        self._publish(cam_id, True)
        return True

    def put_back(self, cam_id):
        """Gives the camera back its own exposure settings."""
        ptz = self._ptz(cam_id)
        c = self._cam_cfg(cam_id)
        if c is None:
            return False
        cfg = self.cfg_of(c)
        self._try_until.pop(cam_id, None)
        if not cfg.get("day"):
            cfg["applied"] = False
            self.config.save()
            return True
        if ptz is None:
            return False   # try again when the camera answers
        with self._lock:
            try:
                ptz.set_exposure(day_exposure(cfg["day"]))
            except Exception as e:
                self.errors[cam_id] = f"Couldn't put the camera's own settings back: {e}"
                log.warning("[%s] %s", cam_id, self.errors[cam_id])
                return False
            cfg["applied"] = False
            self.errors.pop(cam_id, None)
            self.config.save()
        log.info("[%s] Night pictures: camera's own day settings back", cam_id)
        self._publish(cam_id, False)
        return True

    def reset_picture(self, cam_id, only_if_flat=False):
        """Puts the camera's brightness, contrast, colour and sharpness back to normal (50)."""
        ptz = self._ptz(cam_id)
        c = self._cam_cfg(cam_id)
        if ptz is None or c is None:
            return False
        cfg = self.cfg_of(c)
        with self._lock:
            try:
                cur = ptz.get_exposure()
                self._picture_checked.add(cam_id)
                if only_if_flat and not picture_flattened(cur):
                    return False
                ptz.set_exposure(dict(FACTORY_PICTURE))
            except Exception as e:
                self.errors[cam_id] = f"Couldn't reset the camera's picture: {e}"
                log.warning("[%s] %s", cam_id, self.errors[cam_id])
                return False
            day = cfg.get("day")
            if isinstance(day, dict) and float(day.get("Contrast") or 0) <= 0:
                day["Contrast"] = FACTORY_PICTURE["Contrast"]
            if cfg["applied"] and cfg.get("contrast"):
                # Night settings are on: keep the extra night contrast.
                try:
                    ptz.set_exposure({"Contrast": max(FACTORY_PICTURE["Contrast"], float(cfg["contrast"]))})
                except Exception:
                    pass
            self.errors.pop(cam_id, None)
            self.config.save()
        if only_if_flat:
            log.warning("[%s] The camera's picture settings were flat (contrast, colour and sharpness at 0): "
                        "put back to normal", cam_id)
        else:
            log.info("[%s] Picture reset to normal", cam_id)
        return True

    def _publish(self, cam_id, on):
        try:
            self.hub.events.publish({"type": "night_pictures", "camera": cam_id, "on": on})
        except Exception:
            pass

    # ---- viewer --------------------------------------------------------------------

    def status(self, cam_id):
        c = self._cam_cfg(cam_id)
        if c is None:
            return None
        cfg = self.cfg_of(c)
        ptz = self._ptz(cam_id)
        cam = self.hub.cameras.get(cam_id)
        bw = is_black_and_white(getattr(cam, "_raw", None)) if cam else None
        out = {k: cfg[k] for k in ("enabled", "shutter", "when", "from", "to", "applied", "contrast", "clearer")}
        out.update({
            "supported": ptz is not None,
            "why_not": None if ptz is not None else (
                "The camera hasn't answered yet, or doesn't let other programs change its exposure (ONVIF Imaging)."),
            "night_vision": bw,
            "trying": max(0, int(self._try_until.get(cam_id, 0) - self.clock())),
            "error": self.errors.get(cam_id),
            "day": cfg.get("day"),
            "shutters": [{"value": k, "label": v} for k, v in SHUTTERS.items()],
            "contrasts": [{"value": k, "label": v} for k, v in CONTRASTS.items()],
        })
        area = getattr(self.hub, "area", None)
        try:
            out["sun"] = area.sun() if area is not None else None
        except Exception:
            out["sun"] = None
        try:
            out["camera_now"] = ptz.get_exposure() if ptz is not None else None
            out["picture_flat"] = bool(out["camera_now"]) and picture_flattened(out["camera_now"])
        except Exception as e:
            out["camera_now"] = None
            out["error"] = out["error"] or f"Couldn't read the camera's settings: {e}"
        return out

    def update(self, cam_id, body):
        c = self._cam_cfg(cam_id)
        if c is None:
            raise KeyError(cam_id)
        cfg = self.cfg_of(c)
        if "enabled" in body:
            cfg["enabled"] = bool(body["enabled"])
        if "shutter" in body:
            try:
                v = int(body["shutter"])
            except (TypeError, ValueError):
                v = 0
            if v not in SHUTTERS:
                raise ValueError("Choose one of the shutter speeds offered")
            changed = v != cfg["shutter"]
            cfg["shutter"] = v
        else:
            changed = False
        if "contrast" in body:
            try:
                v = int(body["contrast"])
            except (TypeError, ValueError):
                v = -1
            if v not in CONTRASTS:
                raise ValueError("Choose one of the contrast levels offered")
            changed = changed or v != cfg["contrast"]
            cfg["contrast"] = v
        if "clearer" in body:
            cfg["clearer"] = bool(body["clearer"])
        if "when" in body:
            if body["when"] not in ("auto", "times", "sun"):
                raise ValueError("Choose automatic, dusk to dawn or set times")
            cfg["when"] = body["when"]
        for k in ("from", "to"):
            if k in body:
                if _minutes(body[k]) is None:
                    raise ValueError("Times look like 20:00")
                cfg[k] = "%02d:%02d" % divmod(_minutes(body[k]), 60)
        self.config.save()
        self._seen.pop(cam_id, None)
        if cfg["applied"] and (changed or not cfg["enabled"]):
            # New speed: send it now. Turned off: put the camera's own settings back now.
            if cfg["enabled"]:
                self.apply_night(cam_id)
            else:
                self.put_back(cam_id)
        else:
            threading.Thread(target=self.check, args=(cam_id,), daemon=True).start()
        return self.status(cam_id)

    def try_now(self, cam_id):
        self._try_until[cam_id] = self.clock() + TRY_SECONDS
        if not self.apply_night(cam_id):
            self._try_until.pop(cam_id, None)
            raise RuntimeError(self.errors.get(cam_id) or "The camera's exposure can't be changed")
        return self.status(cam_id)

    def reset(self, cam_id):
        if not self.reset_picture(cam_id):
            raise RuntimeError(self.errors.get(cam_id) or "The camera isn't answering. Try again in a minute.")
        return self.status(cam_id)

    def revert(self, cam_id):
        if not self.put_back(cam_id):
            raise RuntimeError(self.errors.get(cam_id) or "The camera isn't answering. Try again in a minute.")
        return self.status(cam_id)


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    def night():
        n = getattr(hub, "night", None)
        if n is None:
            raise HTTPException(404, "Night pictures aren't available")
        return n

    @app.get("/api/cameras/{cam_id}/night")
    def get_night(cam_id: str):
        st = night().status(cam_id)
        if st is None:
            raise HTTPException(404, "No such camera")
        return st

    @app.put("/api/cameras/{cam_id}/night")
    async def put_night(cam_id: str, request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        try:
            return night().update(cam_id, body)
        except KeyError:
            raise HTTPException(404, "No such camera")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/cameras/{cam_id}/night/try")
    def try_night(cam_id: str):
        try:
            return night().try_now(cam_id)
        except RuntimeError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/cameras/{cam_id}/night/reset-picture")
    def reset_picture(cam_id: str):
        try:
            return night().reset(cam_id)
        except RuntimeError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/cameras/{cam_id}/night/revert")
    def revert_night(cam_id: str):
        try:
            return night().revert(cam_id)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
