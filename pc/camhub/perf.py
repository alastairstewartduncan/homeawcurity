"""Server performance: how hard this PC and the recorder are working, now and over time.

Every 5 seconds the recorder notes the PC's processor and memory use, its own processor and
memory use, how much video is coming in from the cameras and being written to disk, how long
person detection takes, and how quickly the viewer's pages are answered. The last 15 minutes are
kept in memory for the live graphs; a one-minute average goes into stats/perf.db (kept 8 days),
and an hourly average with its peaks is kept for 400 days.

"What's using the PC?" lists the programs using the most processor and memory right now, read
only when asked (it takes about a second).

Standard library only. Anything a PC can't tell us comes back as None.
"""
import collections
import ctypes
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

from . import pcstats

log = logging.getLogger("camhub.perf")

WINDOWS = sys.platform == "win32"
NO_WINDOW = 0x08000000 if WINDOWS else 0

TICK_SECONDS = 5
LIVE_SECONDS = 15 * 60
MINUTE_KEEP_DAYS = 8
HOUR_KEEP_DAYS = 400

# Averaged columns, in the order they are stored. cams is JSON: {camera id: [pictures a second, Mbit/s]}.
FIELDS = ("cpu", "mem", "app_cpu", "app_mem", "temp", "disk_free", "video_in", "rec_out",
          "detect_ms", "detects", "reqs", "resp_ms", "threads")

SCHEMA = """
CREATE TABLE IF NOT EXISTS minutes (t INTEGER PRIMARY KEY, %(cols)s, cams TEXT);
CREATE TABLE IF NOT EXISTS hours (t INTEGER PRIMARY KEY, %(cols)s, cams TEXT,
    cpu_max REAL, mem_max REAL, app_cpu_max REAL, temp_max REAL, resp_max REAL, detect_max REAL);
""" % {"cols": ", ".join(f"{f} REAL" for f in FIELDS)}

RANGES = {       # name -> (seconds, table, bucket seconds)
    "1h": (3600, "minutes", 60),
    "24h": (86400, "minutes", 300),
    "7d": (7 * 86400, "minutes", 1800),
    "30d": (30 * 86400, "hours", 3600),
    "1y": (365 * 86400, "hours", 86400),
}


# ---- counters the rest of the recorder adds to -------------------------------------------

class Counters:
    """Cheap running totals, added to from the camera, detector and web server threads."""

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        self.video = collections.Counter()      # camera id -> bytes received
        self.written = 0                        # bytes going into recordings
        self.detect_n = 0
        self.detect_s = 0.0
        self.detect_max = 0.0
        self.req_n = 0
        self.req_s = 0.0
        self.req_max = 0.0
        self.slow = collections.Counter()       # page -> total seconds (to find the slowest)
        self.slow_n = collections.Counter()

    def take(self):
        with self._lock:
            out = {"video": dict(self.video), "written": self.written, "detect_n": self.detect_n,
                   "detect_s": self.detect_s, "detect_max": self.detect_max, "req_n": self.req_n,
                   "req_s": self.req_s, "req_max": self.req_max,
                   "slow": dict(self.slow), "slow_n": dict(self.slow_n)}
            self.reset()
        return out


COUNTERS = Counters()


def note_video(cam_id, nbytes, recording=False):
    c = COUNTERS
    c.video[cam_id] += nbytes           # Counter += is quick; one chunk is ~48 KB, so a few a second
    if recording:
        c.written += nbytes


def note_detect(seconds):
    c = COUNTERS
    with c._lock:
        c.detect_n += 1
        c.detect_s += seconds
        if seconds > c.detect_max:
            c.detect_max = seconds


def page_name(path):
    """/api/clips/2026-12-07/abc.jpg -> /api/clips/…, so pages group together."""
    parts = [p for p in path.split("/") if p][:2]
    return "/" + "/".join(parts) + ("/…" if path.count("/") > 2 else "")


# Pages that stay open (live video, sound, event streams): their time isn't a slow answer.
LONG_LIVED = ("/stream", "/mjpeg", "/events", "/audio", "/listen", "/talk", "/ws", "/live")


def note_request(path, seconds):
    if any(k in path for k in LONG_LIVED) or path.startswith("/static/"):
        return
    c = COUNTERS
    name = page_name(path)
    with c._lock:
        c.req_n += 1
        c.req_s += seconds
        if seconds > c.req_max:
            c.req_max = seconds
        c.slow[name] += seconds
        c.slow_n[name] += 1


# ---- this program's own use ----------------------------------------------------------------

def _own_memory_mb():
    try:
        if WINDOWS:
            class PMC(ctypes.Structure):
                _fields_ = [("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            proc = ctypes.windll.kernel32.GetCurrentProcess()
            if not ctypes.windll.psapi.GetProcessMemoryInfo(proc, ctypes.byref(pmc), pmc.cb):
                return None
            return round(pmc.WorkingSetSize / 1048576, 1)
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError, AttributeError):
        pass
    return None


class OwnCpu:
    """This program's processor use since the last reading, as a percent of the whole PC."""

    def __init__(self):
        self._last = self._now()

    @staticmethod
    def _now():
        t = os.times()
        return t.user + t.system, time.monotonic()

    def read(self):
        now = self._now()
        (c0, w0), (c1, w1) = self._last, now
        self._last = now
        wall = (w1 - w0) * (os.cpu_count() or 1)
        if wall <= 0:
            return None
        return round(max(0.0, min(100.0, 100.0 * (c1 - c0) / wall)), 1)


# ---- what's using the PC ------------------------------------------------------------------

_WIN_PROCS = ("$a = Get-Process | Select-Object Id,ProcessName,CPU; Start-Sleep -Milliseconds 1000; "
              "Get-Process | Select-Object Id,ProcessName,CPU,WorkingSet64 | ForEach-Object { "
              "$p = $_; $b = ($a | Where-Object Id -eq $p.Id).CPU; "
              "[pscustomobject]@{pid=$p.Id; name=$p.ProcessName; cpu=$p.CPU; before=$b; mem=$p.WorkingSet64} } "
              "| ConvertTo-Json -Compress")

OURS = {"camhub", "camtray", "ffmpeg", "ffprobe", "ollama"}


def _linux_procs():
    def read_all():
        out = {}
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/stat") as f:
                    s = f.read()
                name = s[s.index("(") + 1:s.rindex(")")]
                rest = s[s.rindex(")") + 2:].split()
                ticks = int(rest[11]) + int(rest[12])
                rss = int(rest[21]) * os.sysconf("SC_PAGE_SIZE")
                out[int(pid)] = (name, ticks, rss)
            except (OSError, ValueError, IndexError):
                pass
        return out
    a = read_all()
    t0 = time.monotonic()
    time.sleep(1.0)
    b = read_all()
    secs = time.monotonic() - t0
    hz = os.sysconf("SC_CLK_TCK")
    return [{"pid": pid, "name": name, "cpu_s": (ticks - a[pid][1]) / hz if pid in a else 0.0,
             "secs": secs, "mem": rss} for pid, (name, ticks, rss) in b.items()]


def parse_windows_procs(text, secs=1.0):
    try:
        rows = json.loads(text or "[]")
    except ValueError:
        return []
    if isinstance(rows, dict):
        rows = [rows]
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        cpu, before = r.get("cpu"), r.get("before")
        used = (cpu - before) if isinstance(cpu, (int, float)) and isinstance(before, (int, float)) else 0.0
        out.append({"pid": r.get("pid"), "name": str(r.get("name") or "?"), "cpu_s": max(0.0, used),
                    "secs": secs, "mem": r.get("mem") or 0})
    return out


def group_procs(rows, cpus=None, own_pid=None, limit=8):
    """Programs grouped by name (every Chrome tab is one "chrome"), busiest first."""
    cpus = cpus or os.cpu_count() or 1
    groups = {}
    for r in rows:
        name = r["name"]
        if name.lower().endswith(".exe"):
            name = name[:-4]
        if name.lower() in ("idle", "system idle process") or r.get("pid") == 0:
            continue
        g = groups.setdefault(name.lower(), {"name": name, "count": 0, "cpu": 0.0, "mem_mb": 0.0, "ours": False})
        g["count"] += 1
        g["cpu"] += 100.0 * r["cpu_s"] / (max(r.get("secs") or 1.0, 0.1) * cpus)
        g["mem_mb"] += (r.get("mem") or 0) / 1048576
        if name.lower() in OURS or (own_pid and r.get("pid") == own_pid):
            g["ours"] = True
    out = sorted(groups.values(), key=lambda g: (g["cpu"], g["mem_mb"]), reverse=True)
    for g in out:
        g["cpu"] = round(min(100.0, g["cpu"]), 1)
        g["mem_mb"] = round(g["mem_mb"])
    by_cpu = out[:limit]
    by_mem = sorted(out, key=lambda g: g["mem_mb"], reverse=True)[:limit]
    return {"cpu": by_cpu, "memory": by_mem}


def processes():
    """{"cpu": [...], "memory": [...]} with the busiest programs, or {"error": ...}."""
    try:
        if WINDOWS:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _WIN_PROCS],
                               capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
            rows = parse_windows_procs(r.stdout)
        else:
            rows = _linux_procs()
    except (OSError, subprocess.SubprocessError) as e:
        return {"error": f"Couldn't list the programs: {e}"}
    if not rows:
        return {"error": "Couldn't list the programs on this PC."}
    out = group_procs(rows, own_pid=os.getpid())
    out["time"] = int(time.time())
    return out


# ---- verdict ------------------------------------------------------------------------------

def verdict(now, recent, usual_fps, settings):
    """("good" | "busy" | "bad", headline, [reasons]) from the last few minutes of readings."""
    def avg(key):
        vals = [r[key] for r in recent if r.get(key) is not None]
        return sum(vals) / len(vals) if vals else None
    reasons, level = [], 0

    def flag(lv, text):
        nonlocal level
        level = max(level, lv)
        reasons.append(text)

    cpu, mem = avg("cpu"), avg("mem")
    busy = float(settings.get("cpu_busy_percent") or 90)
    if cpu is not None:
        if cpu >= busy:
            flag(2, f"The processor is {cpu:.0f}% busy. Recordings may drop pictures.")
        elif cpu >= 70:
            flag(1, f"The processor is fairly busy ({cpu:.0f}%).")
    if mem is not None:
        if mem >= 95:
            flag(2, f"Memory is nearly full ({mem:.0f}%).")
        elif mem >= 85:
            flag(1, f"Memory is {mem:.0f}% used.")
    temp = now.get("temp")
    hot = float(settings.get("cpu_hot_c") or 85)
    if temp is not None:
        if temp >= hot:
            flag(2, f"The PC is hot ({temp:.0f}°C).")
        elif temp >= hot - 10:
            flag(1, f"The PC is warm ({temp:.0f}°C).")
    det = avg("detect_ms")
    if det is not None:
        if det >= 1000:
            flag(2, f"Person detection is slow ({det:.0f} ms a picture).")
        elif det >= 400:
            flag(1, f"Person detection is slower than usual ({det:.0f} ms a picture).")
    resp = avg("resp_ms")
    if resp is not None and resp >= 1500:
        flag(1, f"The viewer is slow to answer ({resp / 1000:.1f} s).")
    for cam in now.get("cameras") or []:
        usual = usual_fps.get(cam["id"])
        if cam.get("online") and usual and cam.get("fps") is not None and usual >= 2 and cam["fps"] < usual * 0.5:
            flag(1, f"{cam['name']} is sending {cam['fps']:.0f} pictures a second (usually {usual:.0f}).")
        if not cam.get("online"):
            flag(1, f"{cam['name']} is offline.")
    free = now.get("disk_free")
    if free is not None and free < 5:
        flag(2 if free < 2 else 1, f"Only {free:.1f} GB free on the recordings drive.")
    heads = ["Running smoothly", "Working hard", "Struggling"]
    keys = ["good", "busy", "bad"]
    return keys[level], heads[level], reasons


# ---- the monitor --------------------------------------------------------------------------

class Performance:
    def __init__(self, hub, folder=None, threaded=True):
        self.hub = hub
        cfg_path = getattr(hub.config, "path", None) or "config.json"
        self.folder = folder or os.path.join(os.path.dirname(os.path.abspath(cfg_path)), "stats")
        os.makedirs(self.folder, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(self.folder, "perf.db"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        self.live = collections.deque(maxlen=LIVE_SECONDS // TICK_SECONDS)
        self._cpu = pcstats.CpuMeter()
        self._own = OwnCpu()
        self._frames = {}             # camera id -> (frame id, monotonic)
        self._minute = []             # ticks since the last minute row
        self._minute_slow = collections.Counter()
        self._minute_slow_n = collections.Counter()
        self._last_tick = time.monotonic()
        self._last_hour = None
        self._temp = None
        self._temp_at = 0.0
        self._started = time.time()
        self._stop = threading.Event()
        self._threaded = threaded
        self._procs = None
        self._procs_lock = threading.Lock()
        self.pages = collections.deque(maxlen=60)    # per-minute (slow totals, counts), the last hour

    # -- running --

    def start(self):
        COUNTERS.take()      # forget anything counted before we started
        threading.Thread(target=self._loop, name="perf", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(TICK_SECONDS):
            try:
                self.tick()
            except Exception:
                log.exception("Performance reading failed")

    # -- reading --

    def _temperature(self):
        health = getattr(self.hub, "health", None)
        t = getattr(health, "_temp", None) if health is not None else None
        if t is not None:
            return t
        # Health reads it every 5 minutes; without health, read it ourselves as often.
        if self._threaded and time.monotonic() - self._temp_at >= 300:
            self._temp_at = time.monotonic()
            self._temp = pcstats.temperature()
        return self._temp

    def _disk_free(self):
        storage = getattr(self.hub, "storage", None)
        root = getattr(storage, "root", None)
        if not root:
            return None
        try:
            return round(shutil.disk_usage(root).free / 1024 ** 3, 1)
        except OSError:
            return None

    def tick(self, now=None, counts=None):
        """One 5-second reading. Returns the reading."""
        mono = time.monotonic()
        secs = max(0.5, mono - self._last_tick)
        self._last_tick = mono
        now = int(now or time.time())
        c = counts if counts is not None else COUNTERS.take()
        mem = pcstats.memory()
        cams, video_total = [], 0
        for cam_id, cam in list(getattr(self.hub, "cameras", {}).items()):
            try:
                st = cam.status()
            except Exception:
                st = {}
            fid = getattr(cam, "_frame_id", 0)
            prev = self._frames.get(cam_id)
            self._frames[cam_id] = (fid, mono)
            fps = None
            online = bool(st.get("online"))
            if prev and online and mono - prev[1] > 0.5 and fid >= prev[0]:
                fps = round((fid - prev[0]) / (mono - prev[1]), 1)
            got = c["video"].get(cam_id, 0)
            video_total += got
            cams.append({"id": cam_id, "name": st.get("name") or cam.cfg.get("name") or cam_id,
                         "online": online, "recording": bool(st.get("recording")), "fps": fps,
                         "mbps": round(got * 8 / secs / 1e6, 2)})
        r = {
            "t": now,
            "cpu": self._cpu.read(),
            "mem": mem and mem["used_percent"],
            "mem_total": mem and mem["total_gb"],
            "app_cpu": self._own.read(),
            "app_mem": _own_memory_mb(),
            "temp": self._temperature(),
            "disk_free": self._disk_free(),
            "video_in": round(video_total * 8 / secs / 1e6, 2),
            "rec_out": round(c["written"] * 8 / secs / 1e6, 2),
            "detect_ms": round(1000 * c["detect_s"] / c["detect_n"]) if c["detect_n"] else None,
            "detects": round(c["detect_n"] * 60 / secs, 1),
            "reqs": round(c["req_n"] * 60 / secs, 1),
            "resp_ms": round(1000 * c["req_s"] / c["req_n"]) if c["req_n"] else None,
            "threads": threading.active_count(),
            "cameras": cams,
        }
        with self._lock:
            self.live.append(r)
            self._minute.append(r)
            for k, v in c["slow"].items():
                self._minute_slow[k] += v
            for k, v in c["slow_n"].items():
                self._minute_slow_n[k] += v
            if self._minute and now // 60 != self._minute[0]["t"] // 60:
                self._save_minute()
        return r

    def _save_minute(self):
        rows, self._minute = self._minute, []
        self.pages.append((dict(self._minute_slow), dict(self._minute_slow_n)))
        self._minute_slow, self._minute_slow_n = collections.Counter(), collections.Counter()
        t = rows[0]["t"] // 60 * 60
        vals = []
        for f in FIELDS:
            v = [r[f] for r in rows if r.get(f) is not None]
            if f in ("detect_ms", "resp_ms"):
                # Weighted by how many there were, so a quiet tick doesn't count the same as a busy one.
                n = [(r[f], r["detects" if f == "detect_ms" else "reqs"]) for r in rows if r.get(f) is not None]
                w = sum(x[1] for x in n)
                vals.append(round(sum(a * b for a, b in n) / w, 1) if w else None)
            else:
                vals.append(round(sum(v) / len(v), 2) if v else None)
        cams = {}
        for r in rows:
            for cm in r["cameras"]:
                cams.setdefault(cm["id"], []).append((cm["fps"], cm["mbps"]))
        cams = {k: [round(sum(a for a, _ in v if a is not None) / max(1, sum(1 for a, _ in v if a is not None)), 1)
                    if any(a is not None for a, _ in v) else None,
                    round(sum(b for _, b in v) / len(v), 2)] for k, v in cams.items()}
        self.db.execute(f"INSERT OR REPLACE INTO minutes (t, {', '.join(FIELDS)}, cams) VALUES "
                        f"(?, {', '.join('?' for _ in FIELDS)}, ?)", (t, *vals, json.dumps(cams)))
        hour = t // 3600 * 3600
        if self._last_hour is None:
            self._last_hour = hour
        if hour != self._last_hour:
            self._save_hour(self._last_hour)
            self._last_hour = hour
            self.tidy(t)
        self.db.commit()

    def _save_hour(self, hour):
        rows = [dict(r) for r in self.db.execute("SELECT * FROM minutes WHERE t >= ? AND t < ?", (hour, hour + 3600))]
        if not rows:
            return
        vals = []
        for f in FIELDS:
            v = [r[f] for r in rows if r[f] is not None]
            vals.append(round(sum(v) / len(v), 2) if v else None)
        cams = {}
        for r in rows:
            for k, (fps, mbps) in json.loads(r["cams"] or "{}").items():
                cams.setdefault(k, []).append((fps, mbps))
        cams = {k: [round(sum(a for a, _ in v if a is not None) / max(1, sum(1 for a, _ in v if a is not None)), 1),
                    round(sum(b for _, b in v) / len(v), 2)] for k, v in cams.items()}

        def peak(f):
            v = [r[f] for r in rows if r[f] is not None]
            return max(v) if v else None
        self.db.execute(f"INSERT OR REPLACE INTO hours (t, {', '.join(FIELDS)}, cams, cpu_max, mem_max, "
                        f"app_cpu_max, temp_max, resp_max, detect_max) VALUES "
                        f"(?, {', '.join('?' for _ in FIELDS)}, ?, ?, ?, ?, ?, ?, ?)",
                        (hour, *vals, json.dumps(cams), peak("cpu"), peak("mem"), peak("app_cpu"),
                         peak("temp"), peak("resp_ms"), peak("detect_ms")))

    def tidy(self, now=None):
        now = int(now or time.time())
        self.db.execute("DELETE FROM minutes WHERE t < ?", (now - MINUTE_KEEP_DAYS * 86400,))
        self.db.execute("DELETE FROM hours WHERE t < ?", (now - HOUR_KEEP_DAYS * 86400,))

    # -- answering --

    def usual_fps(self):
        """Each camera's usual pictures a second over the last day (from the minute rows)."""
        with self._lock:
            rows = self.db.execute("SELECT cams FROM minutes WHERE t >= ? ORDER BY t DESC LIMIT 1440",
                                   (int(time.time()) - 86400,)).fetchall()
        got = {}
        for r in rows:
            for k, v in json.loads(r["cams"] or "{}").items():
                if v and v[0]:
                    got.setdefault(k, []).append(v[0])
        return {k: sorted(v)[len(v) // 2] for k, v in got.items() if len(v) >= 10}

    def slowest_pages(self, limit=5):
        tot, n = collections.Counter(), collections.Counter()
        with self._lock:
            for s, c in list(self.pages) + [(dict(self._minute_slow), dict(self._minute_slow_n))]:
                tot.update(s)
                n.update(c)
        out = [{"page": k, "ms": round(1000 * tot[k] / n[k]), "count": n[k]} for k in n if n[k]]
        return sorted(out, key=lambda x: x["ms"], reverse=True)[:limit]

    def history(self, rng="24h", now=None):
        if rng not in RANGES:
            raise ValueError("Pick 1h, 24h, 7d, 30d or 1y")
        span, table, bucket = RANGES[rng]
        now = int(now or time.time())
        start = now - span
        cols = ", ".join(f"AVG({f}) AS {f}" for f in FIELDS)
        extra = ""
        if table == "hours":
            extra = ", MAX(cpu_max) AS cpu_max, MAX(mem_max) AS mem_max, MAX(temp_max) AS temp_max"
        else:
            extra = ", MAX(cpu) AS cpu_max, MAX(mem) AS mem_max, MAX(temp) AS temp_max"
        with self._lock:
            rows = self.db.execute(f"SELECT (t / {bucket}) * {bucket} AS t, {cols}{extra} FROM {table} "
                                   f"WHERE t >= ? GROUP BY t / {bucket} ORDER BY t", (start,)).fetchall()
            if table == "hours":
                # The hour so far isn't in the hours table yet: add it from the minutes.
                cur = now // 3600 * 3600
                more = self.db.execute(f"SELECT {cols}, MAX(cpu) AS cpu_max, MAX(mem) AS mem_max, "
                                       "MAX(temp) AS temp_max FROM minutes WHERE t >= ?", (cur,)).fetchone()
                rows = [dict(r) for r in rows]
                if more is not None and more["cpu"] is not None:
                    m = dict(more)
                    m["t"] = cur // bucket * bucket
                    if rows and rows[-1]["t"] == m["t"]:
                        rows[-1] = {k: (rows[-1][k] if rows[-1][k] is not None else m.get(k)) for k in rows[-1]}
                    else:
                        rows.append(m)
        points = []
        for r in rows:
            p = {"t": r["t"]}
            for f in FIELDS + ("cpu_max", "mem_max", "temp_max"):
                v = r[f]
                p[f] = round(v, 2) if isinstance(v, float) else v
            points.append(p)
        return {"range": rng, "start": start, "end": now, "bucket": bucket, "points": points,
                "summary": summarise(points)}

    def now(self):
        with self._lock:
            live = list(self.live)
        last = live[-1] if live else None
        recent = [r for r in live if last and r["t"] >= last["t"] - 180]
        health = getattr(self.hub, "health", None)
        settings = dict(getattr(health, "settings", {}) or {})
        level, head, reasons = verdict(last or {}, recent, self.usual_fps(), settings) if last else \
            ("good", "Starting up", ["The first readings arrive within a few seconds."])
        boot = pcstats.boot_time()
        try:
            from . import __version__ as version
        except Exception:
            version = None
        return {
            "now": last,
            "live": [{k: v for k, v in r.items() if k != "cameras"} for r in live],
            "level": level, "headline": head, "reasons": reasons,
            "pc_up_since": int(boot) if boot else None,
            "app_up_since": int(self._started),
            "cpus": os.cpu_count(),
            "version": version,
            "slow_pages": self.slowest_pages(),
            "tick_seconds": TICK_SECONDS,
        }

    def processes(self):
        # One at a time, and reuse a list made in the last 10 seconds.
        with self._procs_lock:
            if self._procs and time.time() - self._procs.get("time", 0) < 10:
                return self._procs
            self._procs = processes()
            return self._procs


def summarise(points):
    """Average and peak of the main readings over the points shown."""
    out = {}
    for f, peak_f in (("cpu", "cpu_max"), ("mem", "mem_max"), ("temp", "temp_max"), ("app_cpu", None),
                      ("app_mem", None), ("video_in", None), ("detect_ms", None), ("resp_ms", None)):
        vals = [p[f] for p in points if p.get(f) is not None]
        peaks = [p[peak_f] for p in points if peak_f and p.get(peak_f) is not None] or vals
        if not vals:
            continue
        top = max(peaks)
        at = next((p["t"] for p in points if (p.get(peak_f) if peak_f else p.get(f)) == top), None)
        out[f] = {"avg": round(sum(vals) / len(vals), 1), "max": round(top, 1), "max_at": at}
    return out


def add_routes(app, hub):
    from fastapi import HTTPException

    pf = hub.perf

    @app.get("/api/perf")
    def get_perf():
        return pf.now()

    @app.get("/api/perf/history")
    def get_history(range: str = "24h"):   # noqa: A002 - matches the query name
        try:
            return pf.history(range)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/perf/processes")
    def get_processes():
        return pf.processes()
