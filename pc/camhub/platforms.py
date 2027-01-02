"""Where things live on each system: Windows (HomeCameraSetup.exe) and Linux (HomeSecurity-Linux.deb).

On Linux the package keeps the program in /opt/asd-home-security, and the recorder runs in the
background as its own user ("homecamera", not root), which owns:

    /var/lib/homecamera             settings, history and logs (C:\\ProgramData\\HomeCamera on Windows)
    /var/lib/homecamera-recordings  recordings. Kept apart, so restoring a backup never moves them.

Settings can be carried from one system to the other, so a folder that only makes sense on the
other one is replaced with this one's (fix_paths).
"""
import os
import re
import sys

LINUX_DATA = "/var/lib/homecamera"
LINUX_RECORDINGS = "/var/lib/homecamera-recordings"
WINDOWS_RECORDINGS = "C:/CameraRecordings"

_WINDOWS_PATH = re.compile(r"^(?:[A-Za-z]:(?:[\\/]|$)|\\\\)")


def packaged():
    """Running as the installed program (not from source)."""
    return bool(getattr(sys, "frozen", False))


def packaged_linux():
    return packaged() and sys.platform.startswith("linux")


def data_dir():
    """The installed program's settings folder."""
    if os.name == "nt":
        return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "HomeCamera")
    return LINUX_DATA


def recordings_dir(windows=None):
    """Where recordings go unless another folder is chosen."""
    windows = os.name == "nt" if windows is None else windows
    return WINDOWS_RECORDINGS if windows else LINUX_RECORDINGS


def foreign(path, windows=None):
    """True for a full path from the other system: C:\\... on Linux, /home/... on Windows."""
    windows = os.name == "nt" if windows is None else windows
    path = str(path or "").strip()
    if windows:
        return path.startswith("/") and not path.startswith("//")
    return bool(_WINDOWS_PATH.match(path))


def fix_paths(data, windows=None):
    """Replaces folders from the other system in the settings. Returns what was changed."""
    changed = []
    storage, server, backup = data.get("storage"), data.get("server"), data.get("backup")
    if isinstance(storage, dict) and foreign(storage.get("path"), windows):
        storage["path"] = recordings_dir(windows)
        changed.append("storage.path")
    if foreign(data.get("ffmpeg_path"), windows):
        data["ffmpeg_path"] = ""
        changed.append("ffmpeg_path")
    if isinstance(server, dict) and any(foreign(server.get(k), windows) for k in ("https_cert", "https_key")):
        server["https_cert"] = server["https_key"] = ""
        changed.append("server.https")
    if isinstance(backup, dict) and foreign(backup.get("folder"), windows):
        # Nowhere to copy to until a folder is chosen on this computer.
        backup["folder"], backup["enabled"] = "", False
        changed.append("backup.folder")
    doors = data.get("doors")
    port = str(doors.get("port") or "") if isinstance(doors, dict) else ""
    if (port.startswith("/dev/") if (os.name == "nt" if windows is None else windows)
            else re.match(r"^COM\d+$", port, re.I)):
        doors["port"] = "auto"      # the Zigbee stick is found again by itself
        changed.append("doors.port")
    return changed


def use_system_libraries(env=None, own=None):
    """The packaged Linux program points LD_LIBRARY_PATH at its own libraries. Programs it starts
    (ffmpeg) need the system's own instead, or they can fail to start."""
    env = os.environ if env is None else env
    own = own or os.path.dirname(os.path.abspath(sys.executable))
    before = env.pop("LD_LIBRARY_PATH_ORIG", "")
    # After restarting itself, "before" can hold our own folders too.
    keep = [p for p in before.split(":") if p and not os.path.abspath(p).startswith(own + os.sep)]
    env.pop("LD_LIBRARY_PATH", None)
    if keep:
        env["LD_LIBRARY_PATH"] = ":".join(keep)
