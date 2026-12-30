"""Talks to Zigbee sensors through a USB stick plugged into this PC. Nothing goes online.

Works with Sonoff's Zigbee sticks, driven by the zigpy libraries (the same ones Home Assistant uses):
- ZBDongle-E, Dongle Plus MG24, Dongle Lite MG21 (Silicon Labs chips, "ezsp"), through bellows
- ZBDongle-P (Texas Instruments chip, "znp"), through zigpy-znp
Which one it is gets worked out by itself (scan_ports, radio_order), and remembered.
The stick runs its own Zigbee network; this file only turns what sensors say into plain reports
for doors.py:

    on_report(ieee, what, value)    what is one of:
        "contact"   True when open (a door, window or letterbox flap)
        "motion"    True when movement is seen
        "battery"   percent left (0-100)
        "tamper"    True when the case is opened
        "temperature" (°C), "humidity" (%)   room sensors (Sonoff SNZB-02 family)
        "lux"       light, from some motion sensors
    on_device(info)                  a sensor joined ("joining": True), told us who it is, or
                                     couldn't be read ("failed": True)
    on_left(ieee)                    a sensor left the network

There is also DemoRadio, a pretend stick with pretend sensors, for trying the Sensors tab before
the kit arrives (and for the tests).

What sensors send, in Zigbee terms:
- contact sensors (Sonoff SNZB-04P): IAS Zone cluster 0x0500, "zone status" bit 0 = open. They only
  report once enrolled with this PC as their alarm panel (IAS CIE), done just after they join.
- motion sensors (Philips Hue outdoor SML002/SML004, IKEA): Occupancy cluster 0x0406, bit 0.
  Some motion sensors use IAS Zone instead; zone type 0x000D marks those as motion.
- room sensors (Sonoff SNZB-02B, 02P, 02D ...): Temperature 0x0402 and Relative Humidity 0x0405, both in
  hundredths. They report on a change, and at least every hour.
- batteries: Power Configuration 0x0001, "battery percentage remaining" in half percents.
"""
import asyncio
import logging
import os
import re
import subprocess
import sys
import threading
import time

log = logging.getLogger("camhub.zigbee")

IAS_ZONE = 0x0500
OCCUPANCY = 0x0406
POWER = 0x0001
TEMPERATURE = 0x0402
ILLUMINANCE = 0x0400
HUMIDITY = 0x0405
ON_OFF = 0x0006
THERMOSTAT = 0x0201
WATCHED = (IAS_ZONE, OCCUPANCY, POWER, TEMPERATURE, HUMIDITY, ILLUMINANCE)

MOTION_ZONE_TYPES = {0x000D, 0x002D}   # motion sensor, vibration/movement sensor

# USB serial chips on Zigbee sticks. The CH9102F is what the ZBDongle-E has; the others are also on
# plenty of things that aren't Zigbee (ESP32 boards, for one), so on their own they only mean "maybe".
LIKELY_USB = {(0x1A86, 0x55D4)}
MAYBE_USB = {(0x10C4, 0xEA60), (0x1A86, 0x7523)}
STICK_WORDS = ("zigbee", "sonoff", "itead")

# What each sensor is, looked up from the model it reports: (what to call it, what it does).
# Sensors that aren't listed still work: _kind_of goes by what they can measure.
MODELS = {
    "SNZB-02B": ("Sonoff temperature and humidity sensor", "climate"),
    "SNZT-02B": ("Sonoff temperature and humidity sensor", "climate"),
    "SNZB-02P": ("Sonoff temperature and humidity sensor", "climate"),
    "SNZB-02": ("Sonoff temperature and humidity sensor", "climate"),
    "TH01": ("Sonoff temperature and humidity sensor", "climate"),
    "SNZB-02M": ("Sonoff temperature, humidity and pressure sensor", "climate"),
    "SNZB-02D": ("Sonoff temperature and humidity sensor with a screen", "climate"),
    "SNZB-02DR2": ("Sonoff temperature and humidity sensor with a screen", "climate"),
    "SNZB-02UL": ("Sonoff temperature and humidity sensor", "climate"),
    "SNZB-02WD": ("Sonoff waterproof temperature and humidity sensor", "climate"),
    "SNZB-02LD": ("Sonoff temperature probe", "climate"),
    "SNZB-04": ("Sonoff door and window sensor", "contact"),
    "DS01": ("Sonoff door and window sensor", "contact"),
    "SNZB-04P": ("Sonoff door and window sensor", "contact"),
    "SNZB-04PR2": ("Sonoff door and window sensor", "contact"),
    "SNZT-04P": ("Sonoff door and window sensor", "contact"),
    "SNZB-03": ("Sonoff motion sensor", "motion"),
    "MS01": ("Sonoff motion sensor", "motion"),
    "SNZB-03P": ("Sonoff motion sensor", "motion"),
    "SNZB-03PR2": ("Sonoff motion sensor", "motion"),
    "SNZT-03P": ("Sonoff motion sensor", "motion"),
    "SNZB-06P": ("Sonoff presence sensor", "motion"),
    "SML001": ("Philips Hue motion sensor", "motion"),
    "SML002": ("Philips Hue outdoor motion sensor", "motion"),
    "SML003": ("Philips Hue motion sensor", "motion"),
    "SML004": ("Philips Hue outdoor motion sensor", "motion"),
    "S60ZBTPG": ("Sonoff smart plug", "plug"),
    "S60ZBTPF": ("Sonoff smart plug", "plug"),
    "SNZB-01": ("Sonoff button", "other"),
    "SNZB-01P": ("Sonoff button", "other"),
    "SNZB-01M": ("Sonoff button", "other"),
    "SNZB-05": ("Sonoff water leak sensor", "other"),
    "SNZB-05P": ("Sonoff water leak sensor", "other"),
}


def look_up(model, manufacturer=None):
    """(what to call a sensor, its kind or None) from the model it reports."""
    model = str(model or "").strip("\x00 ")
    hit = MODELS.get(model.upper())
    # Some old eWeLink door and motion sensors call themselves another model: go by what they do.
    if hit and str(manufacturer or "").lower() == "ewelink":
        return hit[0], None
    if hit:
        return hit
    return " ".join(x for x in (str(manufacturer or "").strip("\x00 "), model) if x), None


# ---- finding the stick ----------------------------------------------------------------------

# Windows calls these ports by their chip ("Silicon Labs CP210x USB to UART Bridge (COM4)"). What the
# stick calls itself ("SONOFF Zigbee 3.0 USB Dongle Plus V2") is kept in this property.
_WIN_NAMES = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "Get-PnpDevice -PresentOnly -Class Ports -ErrorAction SilentlyContinue | ForEach-Object { "
              "$n=(Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName "
              "'DEVPKEY_Device_BusReportedDeviceDesc' -ErrorAction SilentlyContinue).Data; "
              "\"$($_.FriendlyName)|$n\" }")
_win_names = (None, {})     # (the ports it was asked for, {port: name})


def parse_win_names(text):
    out = {}
    for line in (text or "").splitlines():
        friendly, _, name = line.partition("|")
        m = re.search(r"\((COM\d+)\)", friendly)
        if m and name.strip():
            out[m.group(1).upper()] = name.strip()
    return out


def _bus_names(devices):
    """{COM port: what the device calls itself} on Windows. Asked again only when the ports change."""
    global _win_names
    key = tuple(sorted(devices))
    if not sys.platform.startswith("win") or not key:
        return {}
    if _win_names[0] != key:
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _WIN_NAMES],
                               capture_output=True, encoding="utf-8", errors="replace", timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _win_names = (key, parse_win_names(r.stdout))
        except (OSError, subprocess.SubprocessError) as err:
            log.debug("Couldn't ask Windows what the ports are: %s", err)
            _win_names = (key, {})
    return _win_names[1]


def rate_port(vid, pid, words):
    """"sure" (it says it's a Zigbee stick), "likely" (the ZBDongle-E's chip), "maybe", or None."""
    words = words.lower()
    if any(w in words for w in STICK_WORDS):
        return "sure"
    if (vid, pid) in LIKELY_USB:
        return "likely"
    if (vid, pid) in MAYBE_USB:
        return "maybe"
    return None


def scan_ports():
    """USB ports that are or may be a Zigbee stick, best first:
    [{"port", "name", "sure": "sure"|"likely"|"maybe"}]"""
    try:
        from serialx import list_serial_ports
        ports = [p for p in list_serial_ports() if p.vid is not None]
    except Exception as err:
        log.debug("Couldn't list serial ports: %s", err)
        return []
    names = _bus_names([str(p.device).upper() for p in ports])
    out = []
    for p in ports:
        own = names.get(str(p.device).upper()) or ""
        sure = rate_port(p.vid, p.pid, " ".join(str(x or "") for x in (
            own, p.product, p.manufacturer, p.interface_description)))
        if sure:
            out.append({"port": str(p.device), "name": own or str(p.product or "") or "USB serial device", "sure": sure})
    rank = {"sure": 0, "likely": 1, "maybe": 2}
    return sorted(out, key=lambda x: (rank[x["sure"]], x["port"]))


def radio_order(name="", known=""):
    """Which way to talk to the stick, likeliest first. Silicon Labs ("ezsp") goes first when it's
    not known: trying "znp" flips the port's control lines, which can upset the other sort."""
    if known in ("ezsp", "znp"):
        first = known
    else:
        first = "znp" if re.search(r"cc\d{4}|dongle-p\b", name or "", re.I) else "ezsp"
    return [first, "znp" if first == "ezsp" else "ezsp"]


def radio_app(kind):
    """The zigpy driver for a sort of stick."""
    if kind == "znp":
        from zigpy_znp.zigbee.application import ControllerApplication
    else:
        from bellows.zigbee.application import ControllerApplication
    return ControllerApplication


def _device_config(port, baudrate=115200, flow_control="software", kind="ezsp"):
    import zigpy.config as zc

    # The TI stick has no flow control.
    return {zc.CONF_DEVICE_PATH: port, zc.CONF_DEVICE_BAUDRATE: int(baudrate or 115200),
            zc.CONF_DEVICE_FLOW_CONTROL: None if kind == "znp" else flow_control}


async def probe(port, name="", known="", baudrate=115200, flow_control="software", timeout=45):
    """(sort of stick, its settings) when a Zigbee stick answers on this port, else (None, None)."""
    for kind in radio_order(name, known):
        try:
            found = await asyncio.wait_for(
                radio_app(kind).probe(_device_config(port, baudrate, flow_control, kind)), timeout)
        except Exception as err:
            log.debug("Zigbee: no %s stick on %s: %s", kind, port, err or type(err).__name__)
            continue
        if found:
            return kind, found if isinstance(found, dict) else _device_config(port, baudrate, flow_control, kind)
    return None, None


def is_stick(port, name=""):
    """Asks the port whether it's a Zigbee stick (takes up to a minute or so)."""
    return asyncio.run(probe(port, name))[0]


def available():
    """True when the Zigbee libraries are installed (they are in the Windows installer)."""
    try:
        import bellows.zigbee.application  # noqa: F401
        return True
    except Exception:
        return False


def zone_report(zone_status, motion=False):
    """IAS zone status bits -> reports."""
    zs = int(zone_status)
    out = [("motion" if motion else "contact", bool(zs & 0x0001)), ("tamper", bool(zs & 0x0004))]
    if zs & 0x0008:
        out.append(("battery_low", True))
    return out


def sane(what, value):
    """False for readings that can't be real (sensors send these when they have no reading)."""
    return -40 <= value <= 100 if what == "temperature" else 0 <= value <= 100


def ieee_str(ieee):
    return str(ieee).lower()


class BaseRadio:
    """What doors.py needs from a stick. Callbacks are called from the radio's own thread."""

    def __init__(self, on_report, on_device=None, on_left=None):
        self.on_report = on_report
        self.on_device = on_device or (lambda info: None)
        self.on_left = on_left or (lambda ieee: None)
        self.state = "off"          # off, starting, running, no_stick, error, missing
        self.message = ""
        self.port = None
        self.permit_until = 0.0

    def status(self):
        left = max(0, int(self.permit_until - time.time()))
        return {"state": self.state, "message": self.message, "port": self.port, "pairing_seconds": left}

    def start(self):
        pass

    def stop(self):
        pass

    def permit(self, seconds=120):
        raise NotImplementedError

    def remove(self, ieee):
        pass


class DemoRadio(BaseRadio):
    """A pretend stick for trying things out. Sensors 'join' when pairing starts."""

    SENSORS = [
        ("00:12:4b:00:aa:00:00:01", "SNZB-04P", "SONOFF", "contact"),
        ("00:12:4b:00:aa:00:00:02", "SNZB-04P", "SONOFF", "contact"),
        ("00:12:4b:00:aa:00:00:03", "SNZB-04P", "SONOFF", "contact"),
        ("00:17:88:01:aa:00:00:04", "SML002", "Signify Netherlands B.V.", "motion"),
        ("00:12:4b:00:aa:00:00:05", "SNZB-02B", "SONOFF", "climate"),
        ("00:12:4b:00:aa:00:00:06", "SNZB-02B", "SONOFF", "climate"),
        ("00:12:4b:00:aa:00:00:07", "SNZB-02B", "SONOFF", "climate"),
    ]
    ROOMS = {"00:12:4b:00:aa:00:00:05": (20.4, 48), "00:12:4b:00:aa:00:00:06": (18.9, 55),
             "00:12:4b:00:aa:00:00:07": (17.2, 63)}

    def start(self):
        self.state, self.message, self.port = "running", "Pretend sensors (no stick needed)", "demo"

    def permit(self, seconds=120):
        self.permit_until = time.time() + seconds
        for ieee, model, maker, kind in self.SENSORS:
            self.on_device({"ieee": ieee, "model": model, "manufacturer": maker, "kind": kind, "lqi": 200,
                            "label": look_up(model, maker)[0]})
            self.on_report(ieee, "battery", 87 if kind == "motion" else 100)
            if kind == "climate":
                temp, hum = self.ROOMS[ieee]
                self.on_report(ieee, "temperature", temp)
                self.on_report(ieee, "humidity", hum)
            else:
                self.on_report(ieee, kind, False)

    def fake(self, ieee, what, value):
        self.on_report(ieee, what, value)


class _ClusterListener:
    """Gets attribute reports and commands from one cluster of one sensor."""

    def __init__(self, radio, device, cluster, motion_zone=False):
        self.radio, self.device, self.cluster = radio, device, cluster
        self.motion_zone = motion_zone
        self.legacy = True
        self._last = None

    @classmethod
    def attach(cls, radio, device, cluster):
        """Listens to a zigpy cluster. zigpy 2 tells of reported values through on_event (its old
        attribute_updated listener call misses most reports), commands through the old listener."""
        me = cls(radio, device, cluster)
        if hasattr(cluster, "on_event"):
            me.legacy = False
            for name in ("attribute_report", "attribute_updated"):
                cluster.on_event(name, me._event)
        cluster.add_listener(me)
        return me

    def _event(self, data):
        attrid, value = getattr(data, "attribute_id", None), getattr(data, "value", None)
        if attrid is None:
            return
        # A report can arrive as both "reported" and "updated": take it once.
        key = (attrid, repr(value), round(time.monotonic(), 0))
        if key == self._last:
            return
        self._last = key
        self._attr(attrid, value)

    @property
    def ieee(self):
        return ieee_str(self.device.ieee)

    def _report(self, what, value):
        self.radio._seen(self.device)
        try:
            self.radio.on_report(self.ieee, what, value)
        except Exception:
            log.exception("Sensor report handler failed")

    def attribute_updated(self, attrid, value, *rest):
        if self.legacy:
            self._attr(attrid, value)

    def _attr(self, attrid, value):
        cid = self.cluster.cluster_id
        if cid == IAS_ZONE and attrid == 0x0002:
            for what, v in zone_report(value, self.motion_zone):
                self._report(what, v)
        elif cid == IAS_ZONE and attrid == 0x0001:
            self.motion_zone = int(value) in MOTION_ZONE_TYPES
            self.radio._kind[self.ieee] = "motion" if self.motion_zone else "contact"
        elif cid == OCCUPANCY and attrid == 0x0000:
            self._report("motion", bool(int(value) & 1))
        elif cid == POWER and attrid == 0x0021 and value is not None and int(value) != 0xFF:
            self._report("battery", max(0, min(100, round(int(value) / 2))))
        elif cid == POWER and attrid == 0x0020 and value:
            # Only voltage: CR2032 / AAA pairs run from about 3.0 V (full) to 2.3 V (flat).
            self._report("battery_volts", int(value) / 10)
        elif cid in (TEMPERATURE, HUMIDITY) and attrid == 0x0000 and value is not None:
            what, v = "temperature" if cid == TEMPERATURE else "humidity", int(value) / 100
            if sane(what, v):
                self._report(what, round(v, 1))
        elif cid == ILLUMINANCE and attrid == 0x0000 and value is not None:
            self._report("lux", round(10 ** ((int(value) - 1) / 10000)) if int(value) else 0)

    def cluster_command(self, tsn, command_id, args):
        if self.cluster.cluster_id != IAS_ZONE:
            return
        if command_id == 0x00 and args:           # zone status change notification
            for what, v in zone_report(args[0], self.motion_zone):
                self._report(what, v)
        elif command_id == 0x01:                  # enroll request: say yes
            if args:
                self.motion_zone = int(args[0]) in MOTION_ZONE_TYPES
            self.radio._spawn(self.radio._enroll_response(self.cluster))

    def general_command(self, *a):
        pass

    def device_last_seen_updated(self, *a):
        pass


class StickRadio(BaseRadio):
    """The real stick, through zigpy, on its own thread with its own event loop."""

    RETRY_SECONDS = 60
    PLUG_SECONDS = 15           # with no stick in, look for one this often
    SETUP_AGAIN = 300           # a sensor that slept through its set-up is asked again this often ...
    SETUP_TRIES = 6             # ... and this many times: most report well enough without it

    def __init__(self, folder, port="auto", baudrate=115200, flow_control="software", radio="",
                 on_radio=None, **kw):
        super().__init__(**kw)
        self.known = radio              # "ezsp" or "znp" once it has been found out
        self.on_radio = on_radio or (lambda kind: None)
        self._unset = {}                # sensors not fully set up yet: ieee -> (when last tried, tries)
        self.folder = folder
        self.want_port = port or "auto"
        self.baudrate = int(baudrate or 115200)
        self.flow_control = flow_control or None
        self.loop = None
        self.app = None
        self._thread = None
        self._stopping = False
        self._listened = set()
        self._tries = 0
        self._kind = {}

    # ---- thread and loop ----

    def start(self):
        if self._thread:
            return
        if not available():
            self.state, self.message = "missing", "The Zigbee part of the app isn't installed. Update to the latest version."
            return
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="zigbee", daemon=True)
        self._thread.start()

    def stop(self):
        self._stopping = True
        loop = self.loop
        if loop and loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown(), loop)
            try:
                fut.result(10)
            except Exception:
                pass
            def end():
                for task in asyncio.all_tasks(loop):
                    task.cancel()
                loop.call_soon(loop.stop)
            loop.call_soon_threadsafe(end)
        if self._thread:
            self._thread.join(12)
        self._thread = None
        self.state = "off"

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.loop.create_task(self._keep_connected())
        try:
            self.loop.run_forever()
        finally:
            try:
                self.loop.close()
            except Exception:
                pass

    def _spawn(self, coro):
        if self.loop:
            return asyncio.run_coroutine_threadsafe(coro, self.loop) if threading.current_thread() is not self._thread \
                else self.loop.create_task(coro)

    def _call(self, coro, timeout=30):
        if not self.loop or not self.loop.is_running():
            raise RuntimeError("The Zigbee stick isn't running")
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def _keep_connected(self):
        while not self._stopping:
            if self.app is None:
                try:
                    await self._connect()
                except Exception as err:
                    self.app = None
                    if self.state != "no_stick":
                        self.state = "error"
                        why = str(err) or ("it didn't answer. Is it a Sonoff Zigbee stick with its usual "
                                           "firmware, and is nothing else using it?" if isinstance(err, (TimeoutError, asyncio.TimeoutError))
                                           else type(err).__name__)
                        self.message = f"Couldn't start the Zigbee stick on {self.port}: {why}"
                    log.warning("Zigbee: %s", self.message)
            await asyncio.sleep(self.PLUG_SECONDS if self.state == "no_stick" else self.RETRY_SECONDS)

    async def _connect(self):
        import zigpy.config as zc

        name = ""
        port = self.want_port
        if port == "auto":
            found = await asyncio.get_running_loop().run_in_executor(None, scan_ports)
            if not found:
                self.port, self.state = None, "no_stick"
                self.message = ("No Zigbee stick found. Plug the Sonoff stick into this PC (a short USB "
                                "extension lead helps) and it's picked up by itself.")
                raise RuntimeError(self.message)
            # Usually there's one. With more, one that says it's a Zigbee stick is tried first.
            port, name = found[self._tries % len(found)]["port"], found[self._tries % len(found)]["name"]
            self._tries += 1
        self.port = port
        self.state, self.message = "starting", f"Starting the Zigbee stick on {port}"
        os.makedirs(self.folder, exist_ok=True)
        kind, device = await probe(port, name, self.known, self.baudrate, self.flow_control)
        if kind is None:
            raise TimeoutError()
        config = {
            zc.CONF_DEVICE: device,
            zc.CONF_DATABASE: os.path.join(self.folder, "zigbee.db"),
            # Don't look for firmware updates online.
            zc.CONF_OTA: {zc.CONF_OTA_ENABLED: False} if hasattr(zc, "CONF_OTA_ENABLED") else {},
        }
        app = await radio_app(kind).new(config, auto_form=True, start_radio=True)
        app.add_listener(self)
        self.app = app
        self._tries = 0
        self._listened.clear()
        if kind != self.known:
            self.known = kind
            self.on_radio(kind)
        self.state, self.message = "running", f"Zigbee stick running on {port}"
        log.info("Zigbee stick running on %s (%d sensors known)", port, len(app.devices) - 1)
        for dev in list(app.devices.values()):
            if dev.nwk != 0x0000:
                self._listen(dev)
                self.on_device(self._info(dev))

    async def _shutdown(self):
        if self.app is not None:
            try:
                await self.app.shutdown()
            except Exception:
                pass
            self.app = None

    # ---- zigpy application listener ----

    def device_joined(self, dev):
        log.info("Zigbee: %s joined", dev.ieee)
        self.on_device({"ieee": ieee_str(dev.ieee), "joining": True})

    def device_init_failure(self, dev):
        log.info("Zigbee: %s joined but couldn't be read", dev.ieee)
        self.on_device({"ieee": ieee_str(dev.ieee), "failed": True})

    def device_initialized(self, dev):
        log.info("Zigbee: %s is %s %s", dev.ieee, dev.manufacturer, dev.model)
        self._listen(dev)
        self.on_device(self._info(dev))
        self._spawn(self._configure(dev))

    def device_left(self, dev):
        self.on_left(ieee_str(dev.ieee))

    def device_removed(self, dev):
        self._listened.discard(ieee_str(dev.ieee))
        self.on_left(ieee_str(dev.ieee))

    def connection_lost(self, exc):
        self.state, self.message = "error", "Lost the Zigbee stick. Is it still plugged in? Trying again every minute."
        log.warning("Zigbee: lost the stick: %s", exc)
        old, self.app = self.app, None
        self.permit_until = 0
        if old is not None:
            self._spawn(self._close(old))       # lets go of the port, so it can be opened again

    async def _close(self, app):
        try:
            await app.shutdown()
        except Exception as err:
            log.debug("Zigbee: closing the lost stick: %s", err)

    def __getattr__(self, name):
        # zigpy calls other listener methods we don't need (device_init_failure and so on).
        if name.startswith("device_") or name.startswith("raw_") or name.startswith("group_"):
            return lambda *a, **k: None
        raise AttributeError(name)

    # ---- sensors ----

    def _clusters(self, dev):
        for ep_id, ep in getattr(dev, "endpoints", {}).items():
            if ep_id == 0:
                continue
            for cl in getattr(ep, "in_clusters", {}).values():
                yield cl

    def _kind_of(self, dev):
        known = look_up(dev.model, dev.manufacturer)[1]
        if known:
            return known
        ids = {cl.cluster_id for cl in self._clusters(dev)}
        if OCCUPANCY in ids:
            return "motion"
        if IAS_ZONE in ids:
            return self._kind.get(ieee_str(dev.ieee), "contact")
        # Plugs, and sticks set up as repeaters: always on, so they pass messages along.
        node = getattr(dev, "node_desc", None)
        if ON_OFF in ids and (0x0702 in ids or 0x0B04 in ids) or getattr(node, "is_router", None) is True:
            return "plug"
        if ids & {TEMPERATURE, HUMIDITY} and THERMOSTAT not in ids:
            return "climate"
        return "other"

    def _info(self, dev):
        return {"ieee": ieee_str(dev.ieee), "model": dev.model, "manufacturer": dev.manufacturer,
                "label": look_up(dev.model, dev.manufacturer)[0],
                "kind": self._kind_of(dev), "lqi": getattr(dev, "lqi", None)}

    def _seen(self, dev):
        """A sensor just spoke, so it's awake: finish setting it up if it slept through that."""
        key = ieee_str(dev.ieee)
        tried, times = self._unset.get(key, (0, self.SETUP_TRIES))
        if times < self.SETUP_TRIES and time.monotonic() - tried >= self.SETUP_AGAIN:
            self._unset[key] = (time.monotonic(), times)
            self._spawn(self._configure(dev))

    def _listen(self, dev):
        key = ieee_str(dev.ieee)
        if key in self._listened:
            return
        self._listened.add(key)
        for cl in self._clusters(dev):
            if cl.cluster_id in WATCHED:
                _ClusterListener.attach(self, dev, cl)

    async def _configure(self, dev):
        """Just after joining (while battery sensors are still awake): enrol and ask for reports."""
        missed = False
        for cl in self._clusters(dev):
            try:
                if cl.cluster_id == IAS_ZONE:
                    await cl.bind()
                    await cl.write_attributes({"cie_addr": self.app.state.node_info.ieee})
                    await self._enroll_response(cl)
                    res = await cl.read_attributes(["zone_type", "zone_status"], allow_cache=False)
                    zt = (res[0] if isinstance(res, (list, tuple)) else {}).get("zone_type")
                    if zt is not None:
                        self._kind[ieee_str(dev.ieee)] = "motion" if int(zt) in MOTION_ZONE_TYPES else "contact"
                        self.on_device(self._info(dev))
                elif cl.cluster_id == OCCUPANCY:
                    await cl.bind()
                    await cl.configure_reporting("occupancy", 0, 600, 1)
                elif cl.cluster_id == POWER:
                    await cl.bind()
                    await cl.configure_reporting("battery_percentage_remaining", 3600, 21600, 2)
                    res = await cl.read_attributes(["battery_percentage_remaining"], allow_cache=False)
                elif cl.cluster_id in (TEMPERATURE, HUMIDITY):
                    await cl.bind()
                    # At least every half hour, and sooner for a change of 0.2°C or 1%. Then read it
                    # now, so the room shows straight away.
                    await cl.configure_reporting("measured_value", 30, 1800, 20 if cl.cluster_id == TEMPERATURE else 100)
                    await cl.read_attributes(["measured_value"], allow_cache=False)
            except Exception as err:
                missed = True
                log.info("Zigbee: setting up %s cluster 0x%04X: %s", dev.ieee, cl.cluster_id, err)

        key = ieee_str(dev.ieee)
        if missed:
            self._unset[key] = (time.monotonic(), self._unset.get(key, (0, 0))[1] + 1)
        else:
            self._unset.pop(key, None)

    async def _enroll_response(self, cl):
        try:
            await cl.enroll_response(0, 1)
        except Exception as err:
            log.debug("Zigbee: enroll response to %s: %s", cl.endpoint.device.ieee, err)

    # ---- asked from the web page ----

    def permit(self, seconds=120):
        seconds = max(10, min(254, int(seconds)))
        self._call(self.app.permit(seconds) if self.app else _fail())
        self.permit_until = time.time() + seconds

    def stop_permit(self):
        if self.app:
            self._call(self.app.permit(0))
        self.permit_until = 0

    def remove(self, ieee):
        import zigpy.types as zt

        if not self.app:
            return
        addr = zt.EUI64.convert(ieee)
        self._listened.discard(ieee)
        try:
            self._call(self.app.remove(addr), timeout=40)
        except Exception as err:
            log.info("Zigbee: removing %s: %s", ieee, err)


async def _fail():
    raise RuntimeError("The Zigbee stick isn't running")
