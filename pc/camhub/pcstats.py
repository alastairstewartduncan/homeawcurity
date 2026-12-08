"""How this PC is doing: processor load, temperature, memory and when it was last started.

Works on Windows (the real recorder) and Linux (tests and CI) with the standard library only.
Anything a PC can't tell us comes back as None, and the checks that need it are skipped.
"""
import ctypes
import glob
import json
import logging
import os
import subprocess
import sys
import time

log = logging.getLogger("camhub.pcstats")

WINDOWS = sys.platform == "win32"
NO_WINDOW = 0x08000000 if WINDOWS else 0


# ---- processor -------------------------------------------------------------------------

def _cpu_times():
    """(idle, total) time counters for the whole PC, or None."""
    if WINDOWS:
        class FT(ctypes.Structure):
            _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]
        idle, kernel, user = FT(), FT(), FT()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        v = lambda f: (f.hi << 32) | f.lo
        # Kernel time already includes idle time.
        return v(idle), v(kernel) + v(user)
    try:
        with open("/proc/stat") as f:
            parts = [int(x) for x in f.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
    return idle, sum(parts)


class CpuMeter:
    """Processor use since the last reading, in percent."""

    def __init__(self, times=_cpu_times):
        self._times = times
        self._last = times()

    def read(self):
        now = self._times()
        last, self._last = self._last, now
        if not now or not last:
            return None
        idle, total = now[0] - last[0], now[1] - last[1]
        if total <= 0:
            return None
        return round(max(0.0, min(100.0, 100.0 * (1 - idle / total))), 1)


# ---- memory ----------------------------------------------------------------------------

def memory():
    """{"total_gb", "free_gb", "used_percent"} or None."""
    if WINDOWS:
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                        ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                        ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                        ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                        ("ullAvailExtendedVirtual", ctypes.c_uint64)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return None
        total, free = m.ullTotalPhys, m.ullAvailPhys
    else:
        try:
            info = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.split()[0]) * 1024
            total, free = info["MemTotal"], info.get("MemAvailable", info.get("MemFree", 0))
        except (OSError, ValueError, KeyError):
            return None
    if not total:
        return None
    gb = 1024 ** 3
    return {"total_gb": round(total / gb, 1), "free_gb": round(free / gb, 1),
            "used_percent": round(100.0 * (total - free) / total, 1)}


# ---- temperature -----------------------------------------------------------------------

_WIN_TEMP = ("Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature "
             "-ErrorAction Stop | Select-Object -ExpandProperty CurrentTemperature | ConvertTo-Json")


def parse_kelvin_tenths(text):
    """MSAcpi_ThermalZoneTemperature gives tenths of a kelvin; returns the hottest in °C."""
    try:
        vals = json.loads(text)
    except ValueError:
        return None
    if not isinstance(vals, list):
        vals = [vals]
    temps = [v / 10.0 - 273.15 for v in vals if isinstance(v, (int, float)) and v > 0]
    # Some boards report a fixed dummy value (like 27.8 °C or over 120 °C): ignore those.
    temps = [t for t in temps if 1 < t < 120]
    return round(max(temps), 1) if temps else None


_temp_misses = 0
_temp_next = 0.0


def temperature():
    """The hottest temperature sensor the PC reports, in °C, or None if it has none we can read.

    On Windows this needs administrator rights, which the recorder has (it runs as SYSTEM).
    Many desktop PCs don't report a temperature this way at all.
    """
    if WINDOWS:
        # Starting PowerShell costs the best part of a second of processor. Most desktop PCs
        # never give a temperature this way, so after a few misses in a row only ask hourly.
        global _temp_misses, _temp_next
        now = time.monotonic()
        if _temp_misses >= 3 and now < _temp_next:
            return None
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _WIN_TEMP],
                               capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
            t = parse_kelvin_tenths(r.stdout) if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            t = None
        _temp_misses = 0 if t is not None else _temp_misses + 1
        _temp_next = now + 3600
        return t
    temps = []
    for path in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        try:
            with open(path) as f:
                temps.append(int(f.read().strip()) / 1000.0)
        except (OSError, ValueError):
            pass
    temps = [t for t in temps if 1 < t < 120]
    return round(max(temps), 1) if temps else None


# ---- start time ------------------------------------------------------------------------

def boot_time():
    """When the PC was last switched on or restarted, as a Unix time, or None."""
    try:
        if WINDOWS:
            k = ctypes.windll.kernel32
            k.GetTickCount64.restype = ctypes.c_uint64
            return time.time() - k.GetTickCount64() / 1000.0
        with open("/proc/uptime") as f:
            return time.time() - float(f.read().split()[0])
    except (OSError, ValueError, AttributeError):
        return None


def snapshot(cpu=None, temp=None):
    """Everything above for the viewer, in one dict."""
    boot = boot_time()
    return {"cpu_percent": cpu, "temperature_c": temp, "memory": memory(),
            "up_since": int(boot) if boot else None, "pid": os.getpid()}
