"""Start the recorder, or run a setup command.

    python -m camhub run [--config config.json]
    python -m camhub set-password
    python -m camhub find-stream <camera ip> [--user admin]
    camhub.exe setup --answers answers.json [--result result.txt]   (used by the Windows installer)
"""
import asyncio
import argparse
import getpass
import logging
import logging.handlers
import os
import re
import sys

from . import platforms
from .config import Config
from .discovery import find_streams

FROZEN = getattr(sys, "frozen", False)  # running as the installed camhub.exe
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if FROZEN:
    # The program's own folder is read-only for normal use, so settings and logs live elsewhere
    # (ProgramData on Windows, /var/lib on Linux).
    DATA_DIR = platforms.data_dir()
    DEFAULT_CONFIG = os.path.join(DATA_DIR, "config.json")
else:
    DEFAULT_CONFIG = os.path.join(HERE, "config.json")


def setup_logging(log_dir):
    os.makedirs(log_dir, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Small rotating log: at most 3 x 1 MB, so the disk is barely touched.
    fh = logging.handlers.RotatingFileHandler(os.path.join(log_dir, "camhub.log"), maxBytes=1_000_000,
                                              backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    root = logging.getLogger()
    if any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
        return
    root.setLevel(logging.INFO)
    root.addHandler(fh)
    if sys.stderr:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


class Hub:
    def __init__(self, config):
        from .backup import Backup
        from .detector import PersonDetector
        from .events import EventBus
        from .storage import Storage

        self.config = config
        self.storage = Storage(config)
        self.events = EventBus()
        from .health import HealthMonitor
        from .presence import Presence
        self.presence = Presence(config, self.events)
        self.events.enrich = self.presence.tag_event
        self.health = HealthMonitor(self)
        self.backup = Backup(config, self.storage, self.events)
        # Settings and history in one encrypted file, to restore on any computer (fullbackup.py).
        from .fullbackup import FullBackup
        self.full_backup = FullBackup(self)
        # Older recordings are made smaller after a few days (shrink.py).
        from .shrink import Shrinker
        self.shrinker = Shrinker(config, self.storage, busy=self._clip_busy, hub=self)
        self.detector = PersonDetector()
        # Smart alerts: strangers and family, your cars, parcels, lines and loitering.
        from .smart import SmartHub
        self.smart = SmartHub(self)
        # The animal and wildlife log, which also keeps animals from setting off alerts (wildlife.py).
        from .wildlife import Wildlife
        self.wildlife = Wildlife(self)
        # Thumbs up/down on alerts (feedback.py) holds back the ones marked "not useful".
        from .feedback import Feedback
        self.feedback = Feedback(self)
        self.events.enrich = lambda e: self.presence.tag_event(self.feedback.tag_event(self.smart.tag_event(e)))
        # Learns what's normal and alerts on what isn't (routine.py), and responds by itself
        # when it's sure something's wrong while you're away (autoresponse.py).
        from .autoresponse import AutoResponse
        from .routine import Routine
        self.routine = Routine(self)
        self.response = AutoResponse(self)
        # Stats: activity, visitors, hot spots, system health and the weekly report.
        from .stats import Stats
        self.stats = Stats(self)
        # Server performance: processor, memory, video in, detection speed, now and over time (perf.py).
        from .perf import Performance
        self.perf = Performance(self)
        self.cameras = {}
        self.started = False
        for c in config.cameras:
            self.cameras[c["id"]] = self._make(c)
        from .agents import AgentRunner
        self.agents = AgentRunner(self)
        from .localai import LocalAI
        self.localai = LocalAI(self)
        from .summaries import NightSummaries
        from .tv import TV
        self.summaries = NightSummaries(self)
        # Day timelapses (timelapse.py) and search by description (search.py), both on this PC.
        from .search import ClipSearch
        from .timelapse import Timelapses
        self.timelapse = Timelapses(self)
        self.search = ClipSearch(self)
        # A one-line caption for every recording, searchable (captions.py), and when parcels
        # usually come, with a warning if one is left out too long (deliveries.py).
        from .captions import Captioner
        from .deliveries import Deliveries
        self.captions = Captioner(self)
        self.deliveries = Deliveries(self)
        # Bin day: a nudge the evening before if the camera can't see the bins out (bins.py).
        from .bins import Bins
        self.bins = Bins(self)
        self.tv = TV(self)
        # The Samsung TV apps, and the TVs linked to this PC (tvapps.py).
        from .tvapps import TvApps
        self.tv_apps = TvApps(self)
        from .updater import Updater
        self.updater = Updater(config, os.path.dirname(config.path), hub=self)
        from .homelinks import HomeLinks
        self.home_links = HomeLinks(self)
        # Evidence export: a recording with its photos and a summary, as a zip (evidence.py).
        from .evidence import Evidence
        self.evidence = Evidence(self)
        self.evidence.tidy()
        # Garden temperature and humidity from Sonoff sensors, and frost alerts (climate.py).
        from .climate import Climate
        self.climate = Climate(self)
        # Daylight log: hours of daylight and darkness each day, as the camera sees it (daylight.py).
        from .daylight import Daylight
        self.daylight = Daylight(self)
        # The Weather tab: temperature history, trends and records (weather.py).
        from .weather import Weather
        self.weather = Weather(self)
        # Garden noise: loudness in decibels from the camera's microphone (noise.py).
        from .noise import NoiseLog
        self.noise = NoiseLog(self)
        # Extra readings from other gadgets (the beer fridge...), read from a web address (extras.py).
        from .extras import Extras
        self.extras = Extras(self)
        # The beer fridge and garage: alerts, graphs and records, and the beer stock (beerfridge.py).
        from .beerfridge import BeerFridge
        self.beer_fridge = BeerFridge(self)
        # The Beer Fridge app (/fridge): drinkability, compressor and door stats, history, and the
        # bartender locked in the fridge (fridgeapp.py, fridgebar.py).
        from .fridgeapp import FridgeApp
        from .fridgebar import Bartender
        self.fridge_app = FridgeApp(self)
        self.fridge_bar = Bartender(self)
        # The Room Climate app (/climate): temperature and humidity in every room (climateapp.py).
        from .climateapp import ClimateApp
        self.climate_app = ClimateApp(self)
        # The public weather website, on its own port (publicweather.py).
        from .publicweather import PublicWeather
        self.public_weather = PublicWeather(self)
        # The nightly AI weather review, and Ask about the weather (weatherai.py).
        from .weatherai import WeatherReview
        self.weather_review = WeatherReview(self)
        # The sky time-lapse: the weather camera's daylight hours as a video each evening (skylapse.py).
        from .skylapse import SkyLapse
        self.sky_lapse = SkyLapse(self)
        # Barbecue score: a 10-day outlook for eating outside each evening (bbq.py).
        from .bbq import Barbecue
        self.bbq = Barbecue(self)
        # Weather badges: milestones like first frost or warmest day of the year (badges.py).
        from .badges import Badges
        self.badges = Badges(self)
        # The garden against the Met Office, rain gauge, garden jobs, spoken warnings and on this
        # day (wxinsights.py).
        from .wxinsights import WeatherMore
        self.wx_more = WeatherMore(self)
        # Your area: local crime, Met Office warnings and wind, sunrise and sunset, flood warnings
        # (area.py). Off until a postcode is set.
        from .area import Area
        self.area = Area(self)
        # Scrape the windscreen: a warning the evening before an icy morning (windscreen.py).
        from .windscreen import Windscreen
        self.windscreen = Windscreen(self)
        # Room temperatures and door and window sensors, through a Zigbee USB stick on this PC
        # (rooms.py, doors.py, zigbee.py).
        from .doors import Doors
        self.doors = Doors(self)
        self.rooms = self.doors.rooms
        # Ring doorbell, through Ring's servers: off until you sign in (ring.py).
        from .ring import RingDoorbell
        self.ring = RingDoorbell(self)
        # Sharper night pictures: a faster shutter at night, put back by day (nightmode.py).
        from .nightmode import NightPictures
        self.night = NightPictures(self)
        # Event stories: related alerts told as one ("A courier left a parcel and drove off"), and
        # the security assistant's evening summary (stories.py, assistant.py).
        from .assistant import EveningSummary
        from .stories import StoryTeller
        self.stories = StoryTeller(self)
        self.evening = EveningSummary(self)
        enrich = self.events.enrich
        # Motion recordings that start in strong wind are marked (and maybe held back) first.
        self.events.enrich = lambda e: self.stories.tag(enrich(self.area.tag_event(e)) or e)
        # Away-from-home access: an encrypted port for paired phones (remote.py).
        from .remote import RemoteAccess
        self.remote = RemoteAccess(config, self.events)

    def _make(self, c):
        from .camera import Camera
        from .ptz import OnvifPtz

        on = c.get("onvif") or {}

        def save_port(port):
            # The camera answered on a different port from the saved one: remember it.
            on["port"] = port
            self.config.save()

        ptz = OnvifPtz(on["host"], int(on.get("port") or 8888), on.get("username", ""),
                       on.get("password", ""), on_port_found=save_port) if on.get("host") else None
        cam = Camera(c, self.storage, self.events, self.detector, ptz)
        cam.follower.on_save = self.config.save
        cam.tapo.save = self.config.save
        self.health.attach(cam)
        if getattr(self, "smart", None) is not None:
            cam.smart = self.smart.watcher(cam)
        if getattr(self, "wildlife", None) is not None:
            cam.wildlife = self.wildlife
        if getattr(self, "stats", None) is not None:
            self.stats.attach(cam)
        return cam

    def start(self):
        self.started = True
        self.health.start()
        self.storage.start_cleanup_thread()
        self.backup.start()
        self.full_backup.start()
        self.shrinker.start()
        self.agents.start()
        self.summaries.start()
        self.timelapse.start()
        self.search.start()
        self.captions.start()
        self.deliveries.start()
        self.bins.start()
        self.stats.start()
        self.perf.start()
        self.updater.start()
        self.home_links.start()
        self.routine.start()
        self.response.start()
        self.climate.start()
        self.daylight.start()
        self.noise.start()
        self.extras.start()
        self.beer_fridge.start()
        self.fridge_app.start()
        self.weather.start()
        self.weather_review.start()
        self.sky_lapse.start()
        self.bbq.start()
        self.wx_more.start()
        self.windscreen.start()
        self.area.start()
        self.night.start()
        self.doors.start()
        self.ring.start()
        self.stories.start()
        self.evening.start()
        for cam in self.cameras.values():
            cam.start()

    def save_logs(self):
        """Writes the weather logs kept in memory to disk now (before an update stops us)."""
        for name in ("climate", "rooms", "daylight", "noise"):
            part = getattr(self, name, None)
            if part is not None and hasattr(part, "flush"):
                try:
                    part.flush()
                except Exception:
                    logging.getLogger("camhub").exception("Couldn't save the %s log", name)
        w = getattr(self, "weather", None)
        if w is not None:
            try:
                w.finish_days()
            except Exception:
                pass

    def _clip_busy(self, clip_id):
        for cam in list(getattr(self, "cameras", {}).values()):
            clip = getattr(cam, "clip", None)
            if clip is not None and getattr(clip, "clip_id", None) == clip_id:
                return True
        return False

    def stop(self):
        self.health.stop()
        self.full_backup.stop()
        self.shrinker.stop()
        self.agents.stop()
        self.summaries.stop()
        self.timelapse.stop()
        self.search.stop()
        self.captions.stop()
        self.deliveries.stop()
        self.bins.stop()
        self.stats.stop()
        self.perf.stop()
        self.night.stop()
        self.tv.stop_all()
        self.updater.stop()
        self.home_links.stop()
        self.routine.stop()
        self.response.stop()
        self.climate.stop()
        self.daylight.stop()
        self.noise.stop()
        self.extras.stop()
        self.beer_fridge.stop()
        self.fridge_app.stop()
        self.weather.stop()
        self.public_weather.stop()
        self.weather_review.stop()
        self.sky_lapse.stop()
        self.bbq.stop()
        self.wx_more.stop()
        self.windscreen.stop()
        self.area.stop()
        self.doors.stop()
        self.ring.stop()
        self.stories.stop()
        self.evening.stop()
        self.remote.stop()
        for cam in self.cameras.values():
            cam.stop()

    def put_camera(self, cfg):
        """Adds a camera, or replaces one with the same id, and starts it straight away."""
        old = self.cameras.pop(cfg["id"], None)
        if old:
            old.stop()
        cams = [c for c in self.config.cameras if c["id"] != cfg["id"]]
        pos = next((i for i, c in enumerate(self.config.cameras) if c["id"] == cfg["id"]), len(cams))
        cams.insert(pos, cfg)
        self.config.data["cameras"] = cams
        self.config.save()
        cam = self._make(cfg)
        self.cameras[cfg["id"]] = cam
        if self.started:
            cam.start()
        return cam

    def remove_camera(self, cam_id):
        old = self.cameras.pop(cam_id, None)
        if old:
            old.stop()
        self.config.data["cameras"] = [c for c in self.config.cameras if c["id"] != cam_id]
        self.config.save()
        return old is not None


def use_ffmpeg_from(config):
    path = config.data.get("ffmpeg_path")
    if not path and FROZEN and os.name == "nt":
        # The Windows installer puts ffmpeg.exe next to camhub.exe (Linux uses the system's).
        path = os.path.join(os.path.dirname(sys.executable), "ffmpeg.exe")
    if path:
        os.environ["CAMHUB_FFMPEG"] = path


def prepare_linux(path):
    """First start after installing the Linux package: there is no wizard, so make the settings file."""
    import json

    from .config import DEFAULT_CONFIG as BASE
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(BASE, f, indent=2)


def share_port(port):
    """Leaves the viewer's port where the menu entry can read it (the settings file is private)."""
    folder = os.environ.get("RUNTIME_DIRECTORY")     # set by systemd
    if not folder:
        return
    try:
        name = os.path.join(folder, "port")
        with open(name, "w") as f:
            f.write(str(int(port)))
        os.chmod(name, 0o644)
    except (OSError, ValueError):
        logging.getLogger("camhub").warning("Couldn't save the port for the menu entry")


def cmd_run(args):
    import uvicorn

    if platforms.packaged_linux():
        prepare_linux(args.config)
    # A backup waiting to be restored goes in now, before anything opens the files it replaces.
    from .fullbackup import WORK, apply_pending
    data_dir = os.path.dirname(os.path.abspath(args.config))
    if os.path.exists(os.path.join(data_dir, WORK, "restore", "ready.json")):
        setup_logging(os.path.join(data_dir, "logs"))
        apply_pending(args.config)
    config = Config(args.config)
    use_ffmpeg_from(config)
    from .server import create_app

    for c in config.cameras:
        if not re.match(r"^[A-Za-z0-9-]+$", c["id"]):
            sys.exit(f"Camera id '{c['id']}' may only use letters, numbers and dashes.")
    setup_logging(os.path.join(data_dir, "logs"))
    log = logging.getLogger("camhub")
    if platforms.packaged_linux():
        share_port(config.server["port"])
        if not config.server.get("password_hash"):
            from .firstrun import wait_for_password
            if not wait_for_password(config):
                return
    if not config.server.get("password_hash"):
        sys.exit("No password set yet. Run:  python -m camhub set-password")
    hub = Hub(config)
    hub.start()
    app = create_app(hub)
    s = config.server
    ssl = {}
    if s.get("https_cert") and s.get("https_key"):
        ssl = {"ssl_certfile": s["https_cert"], "ssl_keyfile": s["https_key"]}
    log.info("A.S.D Home Security running on %s://%s:%s", "https" if ssl else "http", s["host"], s["port"])
    server = uvicorn.Server(uvicorn.Config(app, host=s["host"], port=int(s["port"]), log_level="warning",
                                           access_log=False, log_config=None,
                                           # A live picture left open must not hold up stopping.
                                           timeout_graceful_shutdown=5, **ssl))

    async def serve():
        # The away-access port runs in the same loop and can be switched on and off from Settings.
        hub.remote.attach(app, asyncio.get_running_loop())
        hub.public_weather.attach(asyncio.get_running_loop())
        await server.serve()

    try:
        # Same event loop as uvicorn.run would pick.
        factory = getattr(server.config, "get_loop_factory", lambda: None)()
        if factory is not None and sys.version_info >= (3, 12):
            asyncio.run(serve(), loop_factory=factory)
        else:
            asyncio.run(serve())
    finally:
        hub.stop()


def cmd_set_password(args):
    from .auth import hash_password
    import secrets

    config = Config(args.config)
    while True:
        p1 = getpass.getpass("New password for the viewer and phone app: ")
        if len(p1) < 8:
            print("Please use at least 8 characters.")
            continue
        if getpass.getpass("Type it again: ") != p1:
            print("Those didn't match, try again.")
            continue
        break
    config.server["password_hash"] = hash_password(p1)
    config.server["secret"] = secrets.token_hex(32)  # signs everyone out
    config.save()
    print("Password saved. Restart A.S.D Home Security for it to take effect.")


def cmd_find_stream(args):
    config = Config(args.config)
    use_ffmpeg_from(config)
    password = getpass.getpass(f"Camera password for '{args.user}' (leave empty if none): ")
    main_url, sub_url = find_streams(args.ip, args.user, password, args.port)
    if not main_url:
        print("\nNone worked. Check the IP address, password, and that RTSP is switched on in the camera's app.")
        sys.exit(1)
    if args.save:
        if not config.cameras:
            import copy

            from .config import DEFAULT_CAMERA
            config.cameras.append(copy.deepcopy(DEFAULT_CAMERA))
        cam = config.cameras[0]
        cam["main_url"], cam["sub_url"] = main_url, sub_url
        cam["onvif"].update(host=args.ip, username=args.user, password=password)
        config.save()
        print("\nSaved to the settings. Restart A.S.D Home Security to use it.")
        return
    print("\nPut these in config.json:")
    print(f'  "main_url": "{main_url}"')
    print(f'  "sub_url": "{sub_url}"' if sub_url else
          '  "sub_url": ""   (no smaller stream found; motion detection will use the main one)')


def cmd_setup(args):
    """Non-interactive setup used by the Windows installer.

    Reads a JSON answers file (deleted straight after, as it holds passwords):
      {"password": "...", "storage": "C:/CameraRecordings", "camera_ip": "192.168.1.50",
       "camera_user": "admin", "camera_password": "...", "camera_name": "Front", "port": 8080}
    Creates or updates config.json, then looks for the camera's streams.
    Exit code: 0 all done, 3 camera not found (config still written), 2 bad answers.
    """
    import json
    import secrets

    from .auth import hash_password
    from .config import DEFAULT_CAMERA, DEFAULT_CONFIG as BASE

    lines = []

    def report(text):
        lines.append(text)
        print(text)

    def finish(code):
        if args.result:
            with open(args.result, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        sys.exit(code)

    try:
        with open(args.answers, "r", encoding="utf-8-sig") as f:
            ans = json.load(f)
    except (OSError, ValueError) as e:
        report(f"Could not read the setup answers: {e}")
        finish(2)
    finally:
        try:
            os.remove(args.answers)
        except OSError:
            pass

    os.makedirs(os.path.dirname(os.path.abspath(args.config)), exist_ok=True)
    if not os.path.exists(args.config):
        with open(args.config, "w", encoding="utf-8") as f:
            json.dump(BASE, f, indent=2)
    config = Config(args.config)
    use_ffmpeg_from(config)

    if ans.get("password"):
        config.server["password_hash"] = hash_password(ans["password"])
        config.server["secret"] = secrets.token_hex(32)
    if ans.get("port"):
        config.server["port"] = int(ans["port"])
    if ans.get("storage"):
        config.storage["path"] = ans["storage"].replace("\\", "/")

    code = 0
    ip = (ans.get("camera_ip") or "").strip()
    if ip:
        user = ans.get("camera_user") or "admin"
        cam_pw = ans.get("camera_password") or ""
        if not config.cameras:
            import copy
            config.cameras.append(copy.deepcopy(DEFAULT_CAMERA))
        cam = config.cameras[0]
        if ans.get("camera_name"):
            cam["name"] = ans["camera_name"]
        cam["onvif"] = {"host": ip, "port": int(ans.get("onvif_port") or 8888), "username": user, "password": cam_pw}
        main_url, sub_url = find_streams(ip, user, cam_pw, report=report)
        if main_url:
            cam["main_url"], cam["sub_url"] = main_url, sub_url
            report("Camera found and saved.")
        else:
            report("The camera's video wasn't found. Check its IP address and password in")
            report("A.S.D Home Security > Settings > Cameras, then press Find and save.")
            code = 3
    config.save()
    finish(code)


def main():
    if platforms.packaged_linux():
        platforms.use_system_libraries()
    p = argparse.ArgumentParser(prog="camhub")
    p.add_argument("--config", default=DEFAULT_CONFIG)
    from . import __version__
    p.add_argument("--version", action="version", version=f"A.S.D Home Security {__version__}")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("run")
    sub.add_parser("set-password")
    f = sub.add_parser("find-stream", help="find the camera's stream addresses")
    f.add_argument("ip")
    f.add_argument("--user", default="admin")
    f.add_argument("--port", type=int, default=554)
    f.add_argument("--save", action="store_true", help="save the result as the first camera's settings")
    st = sub.add_parser("setup", help="non-interactive setup used by the Windows installer")
    st.add_argument("--answers", required=True)
    st.add_argument("--result")
    args = p.parse_args()
    {"set-password": cmd_set_password, "find-stream": cmd_find_stream,
     "setup": cmd_setup}.get(args.cmd, cmd_run)(args)


if __name__ == "__main__":
    main()
