"""Talks to Zigbee sensors through a USB stick plugged into this PC. Nothing goes online.

Made for the Sonoff ZBDongle-E (Silicon Labs EFR32, EmberZNet firmware), driven by the bellows and
zigpy libraries (the same ones Home Assistant uses). The stick runs its own Zigbee network; this
file only turns what sensors say into plain reports for doors.py:

    on_report(ieee, what, value)    what is one of:
        "contact"   True when open (a door, window or letterbox flap)
        "motion"    True when movement is seen
        "battery"   percent left (0-100)
        "tamper"    True when the case is opened
        "temperature", "lux"   extras some sensors send (the Hue outdoor sensor does)
    on_device(info)                  a sensor joined or told us who it is
    on_left(ieee)                    a sensor left the network

There is also DemoRadio, a pretend stick with pretend sensors, for trying the Doors tab before
the kit arrives (and for the tests).

What sensors send, in Zigbee terms:
- contact sensors (Sonoff SNZB-04P): IAS Zone cluster 0x0500, "zone status" bit 0 = open. They only
  report once enrolled with this PC as their alarm panel (IAS CIE), done just after they join.
- motion sensors (Philips Hue outdoor SML002/SML004, IKEA): Occupancy cluster 0x0406, bit 0.
  Some motion sensors use IAS Zone instead; zone type 0x000D marks those as motion.
- batteries: Power Configuration 0x0001, "battery percentage remaining" in half percents.
"""
import asyncio
import logging
import os
import threading
import time

log = logging.getLogger("camhub.zigbee")

IAS_ZONE = 0x0500
OCCUPANCY = 0x0406
POWER = 0x0001
TEMPERATURE = 0x0402
ILLUMINANCE = 0x0400

MOTION_ZONE_TYPES = {0x000D, 0x002D}   # motion sensor, vibration/movement sensor

# USB serial chips seen on Zigbee sticks: the ZBDongle-E (CH9102F, or CP2102N on early ones).
KNOWN_USB = {(0x1A86, 0x55D4), (0x10C4, 0xEA60), (0x1A86, 0x7523)}


def find_port():
    """The COM port the Zigbee stick is on, or None. Picks one that says Zigbee or Sonoff first."""
    try:
        from serialx import list_serial_ports
        ports = list_serial_ports()
    except Exception as err:
        log.debug("Couldn't list serial ports: %s", err)
        return None
    def words(p):
        return " ".join(str(x or "") for x in (p.product, p.manufacturer, p.interface_description)).lower()
    for p in ports:
        if "zigbee" in words(p) or "sonoff" in words(p) or "itead" in words(p):
            return p.device
    for p in ports:
        if (p.vid, p.pid) in KNOWN_USB:
            return p.device
    return None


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
    ]

    def start(self):
        self.state, self.message, self.port = "running", "Pretend sensors (no stick needed)", "demo"

    def permit(self, seconds=120):
        self.permit_until = time.time() + seconds
        for ieee, model, maker, kind in self.SENSORS:
            self.on_device({"ieee": ieee, "model": model, "manufacturer": maker, "kind": kind, "lqi": 200})
            self.on_report(ieee, "battery", 100 if kind == "contact" else 87)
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
        elif cid == TEMPERATURE and attrid == 0x0000 and value is not None:
            self._report("temperature", round(int(value) / 100, 1))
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


class EzspRadio(BaseRadio):
    """The real stick, through bellows + zigpy, on its own thread with its own event loop."""

    RETRY_SECONDS = 60

    def __init__(self, folder, port="auto", baudrate=115200, flow_control="software", **kw):
        super().__init__(**kw)
        self.folder = folder
        self.want_port = port or "auto"
        self.baudrate = int(baudrate or 115200)
        self.flow_control = flow_control or None
        self.loop = None
        self.app = None
        self._thread = None
        self._stopping = False
        self._listened = set()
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
                        why = str(err) or ("it didn't answer. Is it the Sonoff ZBDongle-E with its usual "
                                           "firmware, and is nothing else using it?" if isinstance(err, (TimeoutError, asyncio.TimeoutError))
                                           else type(err).__name__)
                        self.message = f"Couldn't start the Zigbee stick on {self.port}: {why}"
                    log.warning("Zigbee: %s", self.message)
            await asyncio.sleep(self.RETRY_SECONDS)

    async def _connect(self):
        import bellows.zigbee.application as bz
        import zigpy.config as zc

        port = find_port() if self.want_port == "auto" else self.want_port
        if not port:
            self.state = "no_stick"
            self.message = "No Zigbee stick found. Plug in the Sonoff ZBDongle-E (a short USB extension lead helps)."
            raise RuntimeError(self.message)
        self.port = port
        self.state, self.message = "starting", f"Starting the Zigbee stick on {port}"
        os.makedirs(self.folder, exist_ok=True)
        config = {
            zc.CONF_DEVICE: {zc.CONF_DEVICE_PATH: port, zc.CONF_DEVICE_BAUDRATE: self.baudrate,
                             zc.CONF_DEVICE_FLOW_CONTROL: self.flow_control},
            zc.CONF_DATABASE: os.path.join(self.folder, "zigbee.db"),
            # Don't look for firmware updates online.
            zc.CONF_OTA: {zc.CONF_OTA_ENABLED: False} if hasattr(zc, "CONF_OTA_ENABLED") else {},
        }
        app = await bz.ControllerApplication.new(config, auto_form=True, start_radio=True)
        app.add_listener(self)
        self.app = app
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
        self.state, self.message = "error", f"Lost the Zigbee stick: {exc}"
        self.app = None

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
        ids = {cl.cluster_id for cl in self._clusters(dev)}
        if OCCUPANCY in ids:
            return "motion"
        if IAS_ZONE in ids:
            return self._kind.get(ieee_str(dev.ieee), "contact")
        if 0x0006 in ids and 0x0702 in ids or 0x0006 in ids and 0x0B04 in ids:
            return "plug"
        return "other"

    def _info(self, dev):
        return {"ieee": ieee_str(dev.ieee), "model": dev.model, "manufacturer": dev.manufacturer,
                "kind": self._kind_of(dev), "lqi": getattr(dev, "lqi", None)}

    def _seen(self, dev):
        pass

    def _listen(self, dev):
        key = ieee_str(dev.ieee)
        if key in self._listened:
            return
        self._listened.add(key)
        for cl in self._clusters(dev):
            if cl.cluster_id in (IAS_ZONE, OCCUPANCY, POWER, TEMPERATURE, ILLUMINANCE):
                _ClusterListener.attach(self, dev, cl)

    async def _configure(self, dev):
        """Just after joining (while battery sensors are still awake): enrol and ask for reports."""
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
                elif cl.cluster_id == TEMPERATURE:
                    await cl.bind()
                    await cl.configure_reporting("measured_value", 60, 1800, 50)
            except Exception as err:
                log.info("Zigbee: setting up %s cluster 0x%04X: %s", dev.ieee, cl.cluster_id, err)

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
