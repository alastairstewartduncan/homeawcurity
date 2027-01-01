"""The extra features of a TP-Link Tapo camera (C320WS and similar): its spotlight, siren, privacy
mode, night vision modes, status light, own alarm, speaker volume and talking through it.

Tapo cameras only offer video over RTSP and ONVIF, so these go through the camera's own control
port (443), and talking through port 8800, with the pytapo library. Everything stays on the home
network: this PC talks straight to the camera and TP-Link's servers aren't involved.

Signing in: older camera firmware takes the camera account already saved for the video. Newer
firmware wants the password of the TP-Link account the camera was set up with, and talking always
does. It's kept in config.json on this PC, like the camera's own password, and never shown again.

A camera locks its login for a while after a few wrong tries, so a refused login is never tried
again by itself: it waits until the login is changed or "Connect" is pressed ("blocked").

What a camera can do differs by model, version and firmware, so each feature is asked about once
connected, and only those that answer are shown.

Settings, per camera (config.json "cameras"[n]["tapo"]):
  enabled   bool, on by default (only tried on cameras that look like a Tapo)
  password  the TP-Link account password, or ""
  blocked   True after the camera refused the login
"""
import asyncio
import logging
import queue
import re
import threading
import time

log = logging.getLogger("camhub.tapo")

DEFAULT_TAPO = {"enabled": True, "password": "", "blocked": False}
POLL = 60                  # seconds between looks at what the camera's settings are
HOLD_POLL = 10             # ...while an automation is keeping the light on
SIREN_SECONDS = 30         # the siren always stops by itself after this long
SIREN_MAX = 120
LIGHT_MINUTES = (5, 10, 15, 30)
MAX_HOLD = 12 * 3600

# How it sees at night. Cameras without these modes have the plain day/night switch below.
NIGHT_STYLES = [
    ("inf_night_vision", "Infrared (black and white)"),
    ("wtl_night_vision", "Full colour (spotlight stays on)"),
    ("md_night_vision", "Smart (colour when it sees someone)"),
]
NIGHT_SWITCH = [("auto", "Automatic"), ("on", "Always night vision"), ("off", "Always daytime colour")]
VOLUMES = ("low", "normal", "high")


class TapoError(Exception):
    """Something the person can be shown."""


class Unsupported(TapoError):
    """This camera doesn't have that feature."""


def is_tapo(cfg):
    """Whether a camera looks like a Tapo: ONVIF on port 2020 and video at /stream1."""
    if re.match(r"rtsp://[^/]*(@|//)?[^/]*/stream1(\b|$)", cfg.get("main_url") or "", re.I):
        return True
    return int((cfg.get("onvif") or {}).get("port") or 0) == 2020


def _code(e):
    """The camera's own error number in an exception's text, as a string, or ""."""
    m = re.search(r"(?:error_code\W+|Error: )(-\d{4,6})", str(e))
    return m.group(1) if m else ""


def why(e):
    """(kind, words) for an error: kind is "login", "locked", "offline", "unsupported" or "other"."""
    import requests

    text = str(e)
    low = text.lower()
    m = re.search(r"try again in (\d+) seconds", low)
    if m:
        mins = max(1, round(int(m.group(1)) / 60))
        return "locked", (f"The camera has locked its login after too many wrong tries. It opens again in about "
                          f"{mins} minute{'' if mins == 1 else 's'}.")
    if "invalid auth" in low or "authentication" in low or "challenge" in low or "invalid stok" in low \
            or _code(e) in ("-40211", "-40209", "-40401", "-40414", "-40418"):
        return "login", "The camera didn't accept the login."
    if isinstance(e, (requests.RequestException, OSError, asyncio.TimeoutError)) \
            or (not _code(e) and any(w in low for w in ("timed out", "connection", "error communicating"))):
        return "offline", "The camera didn't answer. Check it's switched on and on the same network."
    if "-64324" in text:
        return "privacy", "The camera can't do that while privacy mode is on."
    if _code(e) in ("-40105", "-40101", "-40106", "-40210", "-60301") or isinstance(e, (KeyError, TypeError, IndexError)) \
            or "not supported" in low:
        return "unsupported", "This camera doesn't offer that."
    return "other", "The camera refused that" + (f" (error {_code(e)})." if _code(e) else ".")


def sign_in(host, user, password, tapo_password, port=443):
    """A connected pytapo controller. Raises whatever pytapo does."""
    import urllib3
    from pytapo import Tapo

    # The camera's certificate is one it made itself, so there's nothing to check it against.
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def connect(u, p):
        return Tapo(host, u, p, cloudPassword=tapo_password, controlPort=port, printDebugInformation=False, printWarnInformation=False)

    if not tapo_password:
        return connect(user, password)
    try:
        # On newer firmware this signs in with the TP-Link password, on older with the camera account.
        return connect(user, password)
    except Exception as e:
        if why(e)[0] != "login":
            raise
    return connect("admin", tapo_password)


def _on(v):
    return str(v).lower() in ("on", "1", "true")


def _num(v, default=None):
    try:
        return int(float(str(v).strip().rstrip("%")))
    except (TypeError, ValueError):
        return default


def siren_sound(seconds):
    """A two-tone siren as 8 kHz 16-bit sound, for cameras whose own siren can't be switched."""
    import numpy as np

    t = np.arange(int(seconds * 8000)) / 8000
    freq = np.where((t % 1.0) < 0.5, 960.0, 770.0)
    wave = np.sign(np.sin(2 * np.pi * np.cumsum(freq) / 8000))
    return (wave * 26000).astype("<i2").tobytes()


class TapoTalk:
    """Sound going out of the camera's speaker. The same shape as talk.TalkSession: feed it 8 kHz
    16-bit sound with `put`, and `close` it when done."""

    FRAME = 320          # 40 ms

    def __init__(self, api, wait=12):
        self.api = api
        self.closed = False
        self.last_put = time.monotonic()
        self.play_end = time.monotonic()
        self.q = queue.Queue(maxsize=700)
        self._ready = threading.Event()
        self._error = None
        threading.Thread(target=self._run, name="tapo-talk", daemon=True).start()
        if not self._ready.wait(wait):
            self.closed = True
            raise TapoError("The camera's speaker didn't answer")
        if self._error is not None:
            kind, words = why(self._error)
            raise TapoError("Talking needs your TP-Link account password (Settings > Cameras)." if kind == "login"
                            else words if kind != "other" else f"The camera's speaker said no ({self._error})")
        self.last_put = self.play_end = time.monotonic()

    def put(self, pcm_bytes):
        now = time.monotonic()
        self.last_put = now
        self.play_end = max(now, self.play_end) + len(pcm_bytes) / 2 / 8000
        try:
            self.q.put_nowait(pcm_bytes)
        except queue.Full:
            pass

    def close(self):
        self.closed = True

    def _run(self):
        try:
            asyncio.run(self._main())
        except Exception as e:
            if not self._ready.is_set():
                self._error = e
            else:
                log.warning("Talking through the Tapo camera stopped: %s", why(e)[1])
        self.closed = True
        self._ready.set()

    async def _main(self):
        import numpy as np
        from pytapo.media_stream.talk import Talk

        from .talk import alaw_encode

        async with Talk(self.api) as t:
            self._ready.set()
            pending = b""
            due = time.monotonic()
            while not self.closed:
                try:
                    pending += self.q.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.02)
                while len(pending) >= self.FRAME * 2 and not self.closed:
                    chunk, pending = pending[:self.FRAME * 2], pending[self.FRAME * 2:]
                    now = time.monotonic()
                    if due > now:
                        await asyncio.sleep(due - now)
                    elif now - due > 0.5:
                        due = now          # a pause in speaking: start the clock again
                    await t.write(alaw_encode(np.frombuffer(chunk, dtype="<i2")))
                    due += self.FRAME / 8000


class TapoControl:
    """One Tapo camera's extra features. Every call to the camera goes through one lock, as it
    only keeps track of one conversation at a time."""

    def __init__(self, cam_id, cfg, save=lambda: None, connect=sign_in, talk=TapoTalk, clock=time.monotonic,
                 sleep=time.sleep):
        self.cam_id = cam_id
        self.cfg = cfg
        self.save = save
        self._connect = connect
        self._talk = talk
        self.clock = clock
        self._sleep = sleep
        self.api = None
        self.error = None          # {"kind", "text"} while not connected
        self.values = {}           # feature -> what the camera last said
        self.info = {}
        self.on_change = None      # called when the light is switched by hand (the picture jumps)
        self._light_how = None     # "timed" (the C320WS) or "plain"
        self._light_at = 0.0
        self._siren_how = None
        self._siren_until = 0.0
        self._siren_talk = None
        self._was_ending = False   # its own timer was about to run out at the last look
        self._hold_until = 0.0     # an automation wants the light kept on until then
        self._timers = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._retry_at = 0.0

    # ---- settings and state ----------------------------------------------------------

    @property
    def settings(self):
        s = self.cfg.get("tapo")
        if not isinstance(s, dict):
            s = self.cfg["tapo"] = dict(DEFAULT_TAPO)
        for k, v in DEFAULT_TAPO.items():
            s.setdefault(k, v)
        return s

    @property
    def suits(self):
        return is_tapo(self.cfg)

    @property
    def ready(self):
        return self.api is not None

    @property
    def can_talk(self):
        return self.ready and bool(self.settings["password"]) and not getattr(self.api, "isKLAP", False)

    @property
    def privacy(self):
        """Privacy mode is on: the camera's picture is switched off on purpose."""
        return self.ready and bool(self.values.get("privacy"))

    def light_left(self):
        """Seconds until the camera switches its light off by itself, or None."""
        v = self.values.get("light") or {}
        if not v.get("on") or not v.get("left"):
            return None
        return max(0, int(v["left"] - (self.clock() - self._light_at)))

    def brief(self):
        """For the live page, asked for every few seconds: no calls to the camera."""
        if not self.suits:
            return None
        out = {"ready": self.ready}
        if self.ready:
            light = self.values.get("light")
            out.update(light=None if light is None else bool(light.get("on")), light_left=self.light_left(),
                       siren=self.clock() < self._siren_until, privacy=self.values.get("privacy"))
        return out

    def status(self):
        s = self.settings
        return {"suits": self.suits, "enabled": bool(s["enabled"]), "has_password": bool(s["password"]),
                "ready": self.ready, "blocked": bool(s["blocked"]), "error": self.error, "info": self.info,
                "values": dict(self.values), "light_left": self.light_left(), "can_talk": self.can_talk,
                "siren": self.clock() < self._siren_until, "siren_seconds": SIREN_SECONDS,
                "night_styles": [{"value": v, "label": t} for v, t in NIGHT_STYLES],
                "night_switch": [{"value": v, "label": t} for v, t in NIGHT_SWITCH],
                "light_minutes": list(LIGHT_MINUTES)}

    def update(self, body):
        """Saves the settings and connects again with them."""
        s = self.settings
        if "enabled" in body:
            s["enabled"] = bool(body["enabled"])
        if body.get("password"):
            s["password"] = str(body["password"])[:128]
        elif body.get("clear_password"):
            s["password"] = ""
        s["blocked"] = False
        self.save()
        self.disconnect()
        return self.connect() if s["enabled"] else None

    # ---- running ---------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._loop, name=f"tapo-{self.cam_id}", daemon=True).start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        for t in list(self._timers.values()):
            t.cancel()
        if self.clock() < self._siren_until:
            try:
                self.siren(False)
            except TapoError:
                pass
        self.disconnect()

    def _loop(self):
        wait = 5
        while not self._stop.is_set():
            self._wake.wait(wait)
            self._wake.clear()
            if self._stop.is_set():
                return
            wait = POLL
            try:
                if not self.suits or not self.settings["enabled"]:
                    continue
                if not self.ready:
                    if self.settings["blocked"] or self.clock() < self._retry_at:
                        continue
                    self.connect()
                else:
                    self.refresh()
                    self._keep_light()
                if self.clock() < self._hold_until:
                    wait = HOLD_POLL
            except TapoError:
                pass           # self.error says why
            except Exception:
                log.exception("[%s] Tapo check failed", self.cam_id)

    def connect(self):
        """Signs in and finds out what the camera can do. Raises TapoError."""
        on = self.cfg.get("onvif") or {}
        s = self.settings
        if not on.get("host"):
            raise TapoError("This camera has no address saved.")
        with self._lock:
            if self._stop.is_set():
                raise TapoError("This camera's settings were just changed.")
            self.disconnect()
            try:
                self.api = self._connect(on["host"], on.get("username", ""), on.get("password", ""), s["password"])
                self._find_features()
            except Exception as e:
                self.disconnect()
                kind, words = why(e)
                # Not the exception itself: it can hold the whole conversation with the camera.
                log.warning("[%s] Tapo features not available: %s %s", self.cam_id, words, _code(e))
                if kind == "login":
                    words = ("The camera didn't accept that TP-Link account password." if s["password"] else
                             "This camera needs your TP-Link account password for its extra features.")
                    s["blocked"] = True
                    self.save()
                self._retry_at = self.clock() + (1800 if kind == "locked" else 300)
                self.error = {"kind": kind, "text": words}
                raise TapoError(words)
            self.error = None
            if s["blocked"]:
                s["blocked"] = False
                self.save()
            log.info("[%s] Tapo features ready on %s (%s): %s", self.cam_id, self.info.get("model") or "the camera",
                     self.info.get("firmware") or "?", ", ".join(sorted(self.values)) or "none")

    def disconnect(self):
        with self._lock:
            api, self.api = self.api, None
            self.values = {}
            if api is not None and hasattr(api, "close"):
                try:
                    api.close()
                except Exception:
                    pass

    def _find_features(self):
        """Asks about everything once. Features the camera doesn't know are left out."""
        self.info = {}
        try:
            b = self.api.getBasicInfo()
            b = (b.get("device_info") or {}).get("basic_info") or b
            self.info = {"model": b.get("device_model") or b.get("model"), "hardware": b.get("hw_version") or b.get("hw_ver"),
                         "firmware": b.get("sw_version") or b.get("fw_ver")}
        except (AttributeError, TypeError, KeyError):
            pass
        self.values = {}
        for name in self.READERS:
            self._read(name)

    def _read(self, name):
        """Reads one feature into self.values. Only a camera that can't be reached raises."""
        try:
            v = self.READERS[name](self)
        except Exception as e:
            kind, _ = why(e)
            if kind in ("offline", "login", "locked"):
                raise
            if kind != "privacy":      # with privacy on some features don't answer: keep what we knew
                log.debug("[%s] No %s on this camera: %s", self.cam_id, name, _code(e))
                self.values.pop(name, None)
            return None
        if v is None:
            self.values.pop(name, None)
        else:
            self.values[name] = v
        return v

    def refresh(self):
        """Looks at the settings again, as they can be changed in the Tapo app too."""
        with self._lock:
            if not self.ready:
                return
            try:
                was = self.values.get("privacy")
                self._read("privacy")
                if was and not self.values.get("privacy"):
                    for name in self.READERS:      # some may not have answered while it was on
                        self._read(name)
                else:
                    for name in list(self.values):
                        if name != "privacy":
                            self._read(name)
            except Exception as e:
                self._lost(e)

    def _lost(self, e):
        kind, words = why(e)
        log.warning("[%s] Lost the Tapo camera's controls: %s", self.cam_id, words)
        self.disconnect()
        self._retry_at = self.clock() + (1800 if kind == "locked" else 30)
        self.error = {"kind": kind, "text": words}

    def _need(self):
        if not self.ready:
            raise TapoError((self.error or {}).get("text") or "Not connected to the camera's extra features yet.")
        return self.api

    def _do(self, fn, *args):
        """Runs one change on the camera, turning its errors into words."""
        self._need()
        try:
            return fn(*args)
        except TapoError:
            raise
        except Exception as e:
            kind, words = why(e)
            log.warning("[%s] Tapo: %s %s", self.cam_id, words, _code(e))
            if kind in ("offline", "login", "locked"):
                self._lost(e)
            raise (Unsupported if kind == "unsupported" else TapoError)(words)

    # ---- reading features ------------------------------------------------------------

    def _read_light(self):
        try:
            st = self.api.getWhitelampStatus()
            out = {"on": _on(st["status"]), "left": _num(st.get("rest_time"), 0)}
            self._light_how = "timed"
        except Exception as e:
            if why(e)[0] != "unsupported" or self._light_how == "timed":
                raise
            # Older firmware: a plain switch, and no timer.
            on = self.api.getForceWhitelampState()
            if on is None:
                raise Unsupported("No spotlight")
            out = {"on": bool(on), "left": 0}
            self._light_how = "plain"
        self._light_at = self.clock()
        if self._light_how == "timed":
            try:
                c = self.api.getWhitelampConfig()
                level, secs = _num(c.get("wtl_intensity_level")), _num(c.get("wtl_force_time"))
                if level is not None and 1 <= level <= 5:
                    out["brightness"] = level
                if secs:
                    out["minutes"] = round(secs / 60)
            except Exception as e:
                if why(e)[0] in ("offline", "login", "locked"):
                    raise
        return out

    def _read_privacy(self):
        return _on(self.api.getPrivacyMode()["enabled"])

    def _read_night(self):
        try:
            mode = self.api.getNightVisionModeConfig()["image"]["switch"]["night_vision_mode"]
            return {"kind": "style", "mode": mode}
        except Exception as e:
            if why(e)[0] != "unsupported":
                raise
        return {"kind": "switch", "mode": self.api.getDayNightMode()}

    def _read_led(self):
        return _on(self.api.getLED()["enabled"])

    def _read_alarm(self):
        a = self.api.getAlarm()
        modes = a.get("alarm_mode") or []
        out = {"on": _on(a["enabled"]), "sound": "sound" in modes or "siren" in modes, "light": "light" in modes}
        if a.get("alarm_volume") in VOLUMES:
            out["volume"] = a["alarm_volume"]
        return out

    def _read_volume(self):
        return _num(self.api.getAudioConfig()["audio_config"]["speaker"]["volume"])

    def _read_card(self):
        for entry in self.api.getSDCard():
            d = entry if "status" in entry else next(iter(entry.values()))
            return {"status": str(d.get("status") or ""), "total": str(d.get("total_space") or ""),
                    "free": str(d.get("free_space") or "")}
        return None

    READERS = {"light": _read_light, "privacy": _read_privacy, "night": _read_night, "led": _read_led,
               "alarm": _read_alarm, "volume": _read_volume, "card": _read_card}

    # ---- changing things -------------------------------------------------------------

    def light(self, on, by_hand=True):
        """Switches the spotlight, and checks that it did."""
        with self._lock:
            self._need()
            if not on or by_hand:
                self._cancel("light")
                self._hold_until = 0.0
            now = self._do(self._read_light)
            self.values["light"] = now
            if now["on"] != bool(on):
                if by_hand and self.on_change:
                    self.on_change()
                if self._light_how == "timed":
                    self._do(self.api.reverseWhitelampStatus)       # the camera only offers "the other way"
                else:
                    self._do(self.api.setForceWhitelampState, bool(on))
                for _ in range(4):
                    self._sleep(0.5)
                    now = self._do(self._read_light)
                    if now["on"] == bool(on):
                        break
                self.values["light"] = now
                if now["on"] != bool(on):
                    raise TapoError("The camera didn't switch its spotlight.")
            return "spotlight on" if on else "spotlight off"

    def light_for(self, seconds):
        """Lights up for a while, for an automation. Left alone if someone already switched it on."""
        with self._lock:
            ours = "light" in self._timers
            if (self.values.get("light") or {}).get("on") and not ours and self._do(self._read_light)["on"]:
                return "the spotlight was already on"
            self.light(True, by_hand=False)
            self._later("light", seconds, lambda: self.light(False, by_hand=False))
            return f"spotlight on for {int(seconds)} seconds"

    def light_hold(self, minutes):
        """On for a smart home rule, which switches it off again itself. The camera has its own, often
        shorter, timer, so it's switched on again when that runs out (_keep_light)."""
        with self._lock:
            said = self.light(True, by_hand=False)
            self._was_ending = False
            self._hold_until = self.clock() + min(MAX_HOLD, float(minutes or 0) * 60)
        self._wake.set()
        return said

    def _keep_light(self):
        with self._lock:
            left, lit = self.light_left(), (self.values.get("light") or {}).get("on")
            if self.clock() < self._hold_until:
                if not lit and self._was_ending:
                    self.light(True, by_hand=False)
                # Off while there was plenty of time left means someone switched it off: leave it.
                elif not lit:
                    self._hold_until = 0.0
                self._was_ending = left is not None and left <= HOLD_POLL * 2

    def set_light(self, brightness=None, minutes=None):
        with self._lock:
            v = self.values.get("light") or {}
            kw = {}
            if brightness is not None:
                if "brightness" not in v or not 1 <= int(brightness) <= 5:
                    raise Unsupported("This camera's spotlight brightness can't be changed.")
                kw["intensityLevel"] = int(brightness)
            if minutes is not None:
                if "minutes" not in v or int(minutes) not in LIGHT_MINUTES:
                    raise Unsupported("Choose 5, 10, 15 or 30 minutes.")
                kw["forceTime"] = int(minutes) * 60
            if kw:
                self._do(lambda: self.api.setWhitelampConfig(**kw))
                self._after("light")

    def siren(self, on, seconds=SIREN_SECONDS):
        """Sounds the siren, for `seconds` at most, or stops it."""
        if not on:
            return self._siren_off()
        seconds = max(3, min(SIREN_MAX, int(seconds)))
        with self._lock:
            self._need()
            # The stop comes first, so that whatever happens next it can't be left sounding.
            self._later("siren", seconds, self._siren_off)
            try:
                ways = [self._siren_how] if self._siren_how else ["alarm", "switch", "speaker"]
                for how in ways:
                    try:
                        self._siren_start(how, seconds)
                        self._siren_how = how
                        break
                    except Unsupported:
                        continue
                else:
                    raise Unsupported("This camera's siren can't be switched from here"
                                      + ("." if self.can_talk else ". Add your TP-Link account password in Settings > "
                                         "Cameras and the siren sound can be played through its speaker instead."))
            except TapoError as e:
                self._siren_until = 0.0
                if isinstance(e, Unsupported):       # anything else may have started it: still stop it
                    self._cancel("siren")
                raise
            self._siren_until = self.clock() + seconds
            return f"siren on for {seconds} seconds"

    def _siren_start(self, how, seconds):
        if how == "alarm":
            self._do(self.api.startManualAlarm)
        elif how == "switch":
            self._do(self.api.setSirenStatus, True)
        else:
            if not self.can_talk:
                raise Unsupported("No speaker")
            t = self._talk(self.api)
            self._siren_talk = t
            sound = siren_sound(seconds)
            for i in range(0, len(sound), 3200):       # a fifth of a second each, as the pages send
                t.put(sound[i:i + 3200])

    def _siren_off(self):
        self._cancel("siren")
        t, self._siren_talk = self._siren_talk, None
        if t is not None:
            t.close()
            self._siren_until = 0.0
            return "siren off"
        last = None
        for i in range(3):
            try:
                with self._lock:
                    self._do(self.api.setSirenStatus if self._siren_how == "switch" else self._manual_stop,
                             *([False] if self._siren_how == "switch" else []))
                self._siren_until = 0.0
                return "siren off"
            except Unsupported:            # never started this way, so there's nothing to stop
                self._siren_until = 0.0
                return "siren off"
            except TapoError as e:
                last = e
                self._sleep(2)
                if not self.ready and not self._stop.is_set():
                    try:
                        self.connect()
                    except TapoError:
                        pass
        log.error("[%s] Couldn't stop the siren: %s", self.cam_id, last)
        raise TapoError(f"Couldn't stop the siren: {last} Stop it in the Tapo app.")

    def _manual_stop(self):
        return self.api.stopManualAlarm()

    def set_privacy(self, on):
        with self._lock:
            self._do(lambda: self.api.setPrivacyMode(bool(on)))
            self.values["privacy"] = bool(on)
        self.refresh()

    def set_night(self, mode):
        with self._lock:
            cur = self.values.get("night")
            if not cur:
                raise Unsupported("This camera's night vision can't be changed from here.")
            style = cur["kind"] == "style"
            if mode not in [v for v, _ in (NIGHT_STYLES if style else NIGHT_SWITCH)]:
                raise TapoError("Choose one of the night vision modes.")
            self._do(self.api.setNightVisionModeConfig if style else self.api.setDayNightMode, mode)
            self._after("night")

    def set_led(self, on):
        with self._lock:
            self._do(self.api.setLEDEnabled, bool(on))
            self._after("led")

    def set_volume(self, volume):
        with self._lock:
            self._do(self.api.setSpeakerVolume, max(0, min(100, int(volume))))
            self._after("volume")

    def set_alarm(self, body):
        """The camera's own alarm, which it sets off by itself when it sees movement."""
        with self._lock:
            cur = self.values.get("alarm")
            if not cur:
                raise Unsupported("This camera has no alarm of its own.")
            new = dict(cur, **{k: bool(body[k]) for k in ("on", "sound", "light") if k in body})
            if not new["sound"] and not new["light"]:
                raise TapoError("Choose sound, light or both.")
            vol = body.get("volume") if body.get("volume") in VOLUMES and "volume" in cur else None
            self._do(lambda: self.api.setAlarm(new["on"], new["sound"], new["light"], alarmVolume=vol))
            self._after("alarm")

    def reboot(self):
        with self._lock:
            self._do(self.api.reboot)
            self.disconnect()
            self._retry_at = self.clock() + 60
            self.error = {"kind": "offline", "text": "The camera is restarting. This takes a minute or two."}

    def _after(self, name):
        """Reads a feature back after changing it, so the page shows what the camera really did."""
        try:
            self._read(name)
        except Exception as e:
            self._lost(e)

    def open_talk(self):
        if not self.can_talk:
            raise TapoError("Talking needs your TP-Link account password (Settings > Cameras).")
        return self._talk(self.api)

    # ---- timers ----

    def _later(self, name, seconds, fn):
        self._cancel(name)

        def fire():
            if self._timers.get(name) is not t:
                return
            try:
                fn()
            except TapoError as e:
                log.warning("[%s] Couldn't switch the %s off: %s", self.cam_id, name, e)
            except Exception:
                log.exception("[%s] Couldn't switch the %s off", self.cam_id, name)

        t = threading.Timer(seconds, fire)
        t.daemon = True
        self._timers[name] = t
        t.start()

    def _cancel(self, name):
        t = self._timers.pop(name, None)
        if t is not None:
            t.cancel()


# ---------- smart home (homelinks.py) -----------------------------------------------------------

TARGETS = [{"id": "light", "name": "Spotlight"}, {"id": "siren", "name": f"Siren ({SIREN_SECONDS} seconds)"}]


def link_action(hub, dev, do, target, minutes=0):
    """A smart home step on a Tapo camera: its spotlight (the usual one) or siren."""
    cam = hub.cameras.get(dev.get("camera"))
    ctl = getattr(cam, "tapo", None) if cam is not None else None
    if ctl is None:
        raise TapoError("Choose which Tapo camera to use.")
    if target == "siren":
        return ctl.siren(do != "off")
    if do == "off":
        return ctl.light(False, by_hand=False)
    return ctl.light_hold(minutes) if minutes else ctl.light(True, by_hand=False)


# ---------- web routes --------------------------------------------------------------------------

def add_routes(app, hub):
    from fastapi import HTTPException, Request

    def control(cam_id):
        cam = hub.cameras.get(cam_id)
        ctl = getattr(cam, "tapo", None) if cam is not None else None
        if ctl is None:
            raise HTTPException(404, "No such camera")
        return ctl

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    async def run(ctl, fn, *args, **kw):
        try:
            said = await asyncio.to_thread(fn, *args, **kw)
        except TapoError as e:
            raise HTTPException(409, str(e))
        except (TypeError, ValueError):
            raise HTTPException(400, "That value doesn't look right")
        return dict(ctl.status(), said=said)

    @app.get("/api/cameras/{cam_id}/tapo")
    def get_tapo(cam_id: str):
        return control(cam_id).status()

    @app.put("/api/cameras/{cam_id}/tapo")
    async def put_tapo(cam_id: str, request: Request):
        ctl = control(cam_id)
        return await run(ctl, ctl.update, await body_of(request))

    @app.post("/api/cameras/{cam_id}/tapo")
    async def do_tapo(cam_id: str, request: Request):
        """{"do": "light" | "siren" | "privacy" | "led", "on": bool}, or
        {"do": "brightness" | "light_minutes" | "night" | "volume", "value": ...},
        {"do": "alarm", "on", "sound", "light", "volume"}, {"do": "reboot"}."""
        ctl = control(cam_id)
        b = await body_of(request)
        do = b.get("do")
        if do in ("light", "siren", "privacy", "led") and not isinstance(b.get("on"), bool):
            raise HTTPException(400, "Say whether to switch it on or off")
        calls = {"light": lambda: ctl.light(b["on"]), "siren": lambda: ctl.siren(b["on"]),
                 "privacy": lambda: ctl.set_privacy(b["on"]), "led": lambda: ctl.set_led(b["on"]),
                 "brightness": lambda: ctl.set_light(brightness=b.get("value")),
                 "light_minutes": lambda: ctl.set_light(minutes=b.get("value")),
                 "night": lambda: ctl.set_night(b.get("value")), "volume": lambda: ctl.set_volume(b.get("value")),
                 "alarm": lambda: ctl.set_alarm(b), "reboot": ctl.reboot}
        if do not in calls:
            raise HTTPException(400, "Unknown action")
        return await run(ctl, calls[do])
