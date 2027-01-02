"""A full backup of everything A.S.D Home Security knows, and putting it back.

One encrypted file holds all the settings (cameras, alerts, smart home, sign-ins and keys), the
pairing of the Zigbee sensors, known faces and cars, and the whole history: garden, garage, fridge
and room temperatures, weather, noise, doors, visitors and statistics. Camera videos are not in it
(backup.py copies those off-site). Restoring it on another computer, or after a reinstall, makes
that one exactly as this one was.

The file works on any computer, not just this PC or Windows:
- Passwords that Windows had locked to this PC are unlocked before they go in, and locked to the
  new PC when restored. That's why the file is always encrypted (AES-256, with a key made from
  the backup password by scrypt). Without that password nobody can open it, us included.
- Folders and ports that don't exist on the new computer fall back to ones that do (fix_config).

Restoring happens in two steps. First the file is opened, checked and unpacked beside the live
data (stage). Then the recorder restarts, and swaps the folders over before anything has them open
(apply_pending, called from __main__). What was there before is kept for two weeks, to undo it.

Settings (config.json, "full_backup"): auto (off/daily/weekly), folder ("" = this PC), keep, and
the salt and key made from the backup password, so automatic backups can run by themselves.
What this computer has done (last backup, last restore) is in full-backup/state.json, which is
not part of a backup.
"""
import base64
import datetime
import hashlib
import hmac
import json
import logging
import os
import platform
import re
import secrets
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import zipfile

from . import __version__

log = logging.getLogger("camhub.fullbackup")

FORMAT = 1
MAGIC = b"ASDHOMEBACKUP\n"
EXT = ".asdbackup"
SUBFOLDER = "Home Security backups"      # made inside the chosen OneDrive, Google Drive or USB folder
WORK = "full-backup"                     # next to config.json
CHUNK = 1 << 20
SCRYPT = {"n": 1 << 16, "r": 8, "p": 1}
MIN_PASSWORD = 8
UNDO_DAYS = 14
PORTABLE = "portable:"                   # a password taken out of Windows' protection, inside a backup
TASK = "Home Camera Restart"

DEFAULTS = {"auto": "daily", "folder": "", "keep": 3, "salt": "", "key": ""}

# What the recorder keeps next to config.json. When adding a new folder or file there, add it here
# (or to SKIP): tests/test_fullbackup.py fails if one is missing.
KNOWN = {"area", "assistant", "bins", "guard", "remote", "ring", "smart", "stats", "wildlife",
         "config.json", "ai_activity.jsonl", "ai_digests.jsonl", "ai_usage.json", "deliveries.json",
         "mail_orders.json", "shrink-stats.json"}
# Not backed up, and left alone by a restore: logs, downloaded updates, this computer's own
# heartbeat, evidence zips (they hold videos) and the backups themselves.
SKIP = {"logs", "updates", "health", "evidence", WORK}
SKIP_ENDINGS = (".tmp", ".part", ".mp4", ".mkv", ".avi", "-wal", "-shm", "-journal")

# What the history is called on screen, and where to count it: (name, file, table, time column).
HISTORY = [
    ("Garden temperature and humidity", "stats/climate.db", "climate", "t"),
    ("Room sensors", "stats/rooms.db", "climate", "t"),
    ("Beer fridge, garage and other readings", "stats/extras.db", "readings", "t"),
    ("Daylight and weather", "stats/daylight.db", "minutes", "t"),
    ("Garden noise", "stats/noise.db", "minutes", "t"),
    ("Doors and windows", "stats/doors.db", "doorlog", "t"),
    ("People and cars seen", "smart/sightings.db", "sightings", "time"),
]


class BackupError(Exception):
    """Something to tell the person, in plain words."""


def _now():
    return datetime.datetime.now().replace(microsecond=0)


def _size(n):
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{max(1, round(n / 1024 ** 2))} MB"


# ---- the encrypted file ------------------------------------------------------------------------
#
# MAGIC, one line of JSON (how the key is made), then the zip in pieces of 1 MB, each sealed with
# AES-256-GCM. A piece's nonce holds its number and whether it's the last, so pieces can't be
# swapped, dropped or cut off the end without it showing.

def derive_key(password, salt, n=SCRYPT["n"], r=SCRYPT["r"], p=SCRYPT["p"]):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(password.encode("utf-8"))


def _file_key(key, file_salt):
    return hmac.new(key, b"file" + file_salt, hashlib.sha256).digest()


def _nonce(i, last):
    return struct.pack(">QHBB", i, 0, 0, 1 if last else 0)


class SealedWriter:
    """A file to write to (not seekable) whose contents end up encrypted in f."""

    def __init__(self, f, key, salt):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        file_salt = secrets.token_bytes(16)
        head = json.dumps({"format": FORMAT, "app": __version__, "created": _now().isoformat(),
                           "salt": salt.hex(), "file_salt": file_salt.hex(), "chunk": CHUNK, **SCRYPT})
        self._head = MAGIC + head.encode() + b"\n"
        f.write(self._head)
        self._f, self._aes = f, AESGCM(_file_key(key, file_salt))
        self._buf, self._i = bytearray(), 0

    def _seal(self, data, last):
        self._f.write(self._aes.encrypt(_nonce(self._i, last), bytes(data), self._head))
        self._i += 1

    def write(self, data):
        self._buf += data
        # Always keep something back, as the last piece is marked as the last.
        while len(self._buf) > CHUNK:
            self._seal(self._buf[:CHUNK], False)
            del self._buf[:CHUNK]
        return len(data)

    def flush(self):
        pass

    def finish(self):
        self._seal(self._buf, True)
        self._f.flush()
        os.fsync(self._f.fileno())


def read_head(f):
    """(header dict, its raw bytes) of an open backup file."""
    if f.read(len(MAGIC)) != MAGIC:
        raise BackupError("That isn't an A.S.D Home Security backup file.")
    line = f.readline(4096)
    try:
        h = json.loads(line)
        if int(h["format"]) > FORMAT:
            raise BackupError("This backup was made by a newer version of A.S.D Home Security. Update this "
                              "computer first (Settings > Updates and look), then restore it.")
        bytes.fromhex(h["salt"]), bytes.fromhex(h["file_salt"])
        n, r, p, chunk = (int(h[k]) for k in ("n", "r", "p", "chunk"))
        if not (1 < n <= 1 << 20 and 0 < r <= 16 and 0 < p <= 4 and 0 < chunk <= 1 << 24):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise BackupError("The start of this backup file is damaged, so it can't be opened.")
    return h, MAGIC + line


def unseal(src, dest, password):
    """Decrypts the backup file src into the zip file dest. Returns the header."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    with open(src, "rb") as f:
        h, head = read_head(f)
        key = derive_key(password, bytes.fromhex(h["salt"]), int(h["n"]), int(h["r"]), int(h["p"]))
        aes = AESGCM(_file_key(key, bytes.fromhex(h["file_salt"])))
        size = int(h["chunk"]) + 16
        with open(dest, "wb") as out:
            i, data = 0, f.read(size)
            while True:
                ahead = f.read(size)
                try:
                    out.write(aes.decrypt(_nonce(i, not ahead), data, head))
                except (InvalidTag, ValueError):
                    if i == 0:
                        raise BackupError("That password doesn't open this backup. It's the backup password you chose "
                                          "when it was made. (If you're sure of it, the file is damaged.)")
                    raise BackupError("This backup file is damaged or incomplete. Try an older one.")
                if not ahead:
                    return h
                i, data = i + 1, ahead


# ---- what goes in -------------------------------------------------------------------------------

def _holds(folder, path):
    """Is path the folder, or inside it?"""
    folder, path = (os.path.normcase(os.path.abspath(p)) for p in (folder, path))
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _ours(data_dir, name):
    # The installed app has a folder to itself, so anything unexpected in it is ours too. Run from
    # source, config.json can sit among other things: only touch what's known.
    return name in KNOWN or os.path.basename(os.path.normpath(data_dir)).lower() == "homecamera"


def entries(data_dir, storage_root=None):
    """The names next to config.json that belong to the recorder's settings and history."""
    out = []
    for name in sorted(os.listdir(data_dir)):
        if name in SKIP or name.endswith(SKIP_ENDINGS) or not _ours(data_dir, name):
            continue
        p = os.path.join(data_dir, name)
        if storage_root and _holds(p, storage_root):
            continue        # the recordings are kept in here: not part of this
        if os.path.isfile(p) or os.path.isdir(p):
            out.append(name)
    return out


def _walk(data_dir, names):
    """(path, name inside the backup) of every file to back up."""
    for name in names:
        p = os.path.join(data_dir, name)
        if os.path.isfile(p):
            yield p, name
            continue
        for folder, dirs, files in os.walk(p):
            dirs.sort()
            for f in sorted(files):
                if not f.endswith(SKIP_ENDINGS):
                    full = os.path.join(folder, f)
                    yield full, os.path.relpath(full, data_dir).replace(os.sep, "/")


def _is_sqlite(path):
    with open(path, "rb") as f:
        return f.read(16) == b"SQLite format 3\0"


def _copy_db(src, dest):
    """A sound copy of a database that's in use."""
    a = sqlite3.connect(src, timeout=30)
    try:
        b = sqlite3.connect(dest)
        try:
            a.backup(b, pages=4000, sleep=0.01)
        finally:
            b.close()
    finally:
        a.close()


def _map_strings(value, fn):
    if isinstance(value, dict):
        return {k: _map_strings(v, fn) for k, v in value.items()}
    if isinstance(value, list):
        return [_map_strings(v, fn) for v in value]
    return fn(value) if isinstance(value, str) else value


def _portable_config(raw, skipped):
    """config.json with passwords that Windows locked to this PC unlocked."""
    from . import mailorders

    def unlock(s):
        if not s.startswith("dpapi:"):
            return s
        plain = mailorders.reveal(s)
        if not plain:
            skipped.append("the saved email password")
            return ""
        return PORTABLE + base64.b64encode(plain.encode("utf-8")).decode()

    return json.dumps(_map_strings(json.loads(raw), unlock), indent=2)


def _portable_ring(path, skipped):
    from .ring import TokenStore

    token = TokenStore(path).load()
    if not token:
        skipped.append("the Ring sign-in")
        return None
    return b"PLAIN1:" + base64.b64encode(json.dumps(token).encode())


def _count_history(copies):
    out = []
    for label, file, table, col in HISTORY:
        path = copies.get(file)
        if not path:
            continue
        try:
            db = sqlite3.connect(path)
            try:
                n, first = db.execute(f"SELECT COUNT(*), MIN({col}) FROM {table}").fetchone()
            finally:
                db.close()
        except sqlite3.Error:
            continue
        if n:
            if isinstance(first, (int, float)):
                first = datetime.datetime.fromtimestamp(first).date().isoformat()
            out.append({"name": label, "count": n, "since": str(first)[:10]})
    return out


def write_backup(data_dir, dest, key, salt, storage_root=None, config_bytes=None):
    """Writes the backup file dest. Returns its manifest."""
    work = os.path.join(data_dir, WORK, "making")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, mode=0o700)
    skipped, copies, total = [], {}, 0
    tmp = dest + ".tmp"
    try:
        with open(tmp, "wb") as f:
            sealed = SealedWriter(f, key, salt)
            with zipfile.ZipFile(sealed, "w", zipfile.ZIP_DEFLATED, allowZip64=True, strict_timestamps=False) as z:
                if config_bytes is None:
                    with open(os.path.join(data_dir, "config.json"), "rb") as c:
                        config_bytes = c.read()
                config = _portable_config(config_bytes, skipped)
                z.writestr("data/config.json", config)
                total += len(config)
                for path, name in _walk(data_dir, entries(data_dir, storage_root)):
                    if name == "config.json":
                        continue
                    if name == "ring/token.bin":
                        data = _portable_ring(path, skipped)
                        if data:
                            z.writestr("data/" + name, data)
                        continue
                    try:
                        src = path
                        if _is_sqlite(path):
                            src = os.path.join(work, f"{len(copies)}.db")
                            _copy_db(path, src)
                            copies[name] = src
                        z.write(src, "data/" + name, zipfile.ZIP_STORED if name.endswith((".jpg", ".png", ".pdf"))
                                else zipfile.ZIP_DEFLATED)
                        total += os.path.getsize(src)
                    except FileNotFoundError:
                        continue            # an old picture tidied away while we were at it
                    except (sqlite3.Error, PermissionError) as e:
                        log.warning("Full backup: left out %s: %s", name, e)
                        skipped.append(name)
                cams = json.loads(config).get("cameras") or []
                manifest = {"format": FORMAT, "app": __version__, "created": _now().isoformat(),
                            "computer": platform.node(), "system": platform.system(), "bytes": total,
                            "cameras": [str(c.get("name") or c.get("id")) for c in cams],
                            "history": _count_history(copies), "left_out": skipped}
                z.writestr("manifest.json", json.dumps(manifest, indent=2))
            sealed.finish()
        os.replace(tmp, dest)
        return manifest
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            os.remove(tmp)
        except OSError:
            pass


# ---- putting it back ----------------------------------------------------------------------------

def _safe_name(name):
    parts = name.split("/")
    return (parts[0] == "data" and len(parts) > 1 and "\\" not in name and ":" not in name and "\0" not in name
            and all(p and p not in (".", "..") for p in parts) and parts[1] not in SKIP)


def stage(data_dir, src, password):
    """Opens and checks a backup file, and unpacks it ready to restore. Nothing live is touched."""
    base = os.path.join(data_dir, WORK, "restore")
    shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base, mode=0o700)
    plain = os.path.join(base, "backup.zip")
    try:
        if shutil.disk_usage(base).free < os.path.getsize(src) * 1.1:
            raise BackupError("There isn't enough free space on this computer to open the backup.")
        unseal(src, plain, password)
        with zipfile.ZipFile(plain) as z:
            manifest = json.loads(z.read("manifest.json"))
            members = [m for m in z.infolist() if m.filename != "manifest.json"]
            if not all(_safe_name(m.filename) for m in members):
                raise BackupError("This backup has something unexpected in it, so it wasn't used.")
            members = [m for m in members if _ours(data_dir, m.filename.split("/")[1])]
            need = sum(m.file_size for m in members)
            if shutil.disk_usage(base).free < need * 1.1:
                raise BackupError(f"There isn't enough free space on this computer: the backup needs {_size(need)}.")
            for m in members:
                dest = os.path.join(base, *m.filename.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with z.open(m) as a, open(dest, "wb") as b:
                    shutil.copyfileobj(a, b, CHUNK)
        os.remove(plain)
        data = os.path.join(base, "data")
        with open(os.path.join(data, "config.json"), encoding="utf-8") as f:
            if not json.load(f).get("server", {}).get("password_hash"):
                raise BackupError("The settings in this backup are incomplete, so it wasn't used.")
        for path, name in _walk(data, os.listdir(data)):
            if _is_sqlite(path):
                db = sqlite3.connect(path)
                try:
                    good = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                except sqlite3.Error:
                    good = False
                finally:
                    db.close()
                if not good:
                    raise BackupError(f"Part of this backup is damaged ({name}). Try an older one.")
        with open(os.path.join(base, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f)
        return manifest
    except BackupError:
        shutil.rmtree(base, ignore_errors=True)
        raise
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        log.exception("Couldn't open the backup")
        shutil.rmtree(base, ignore_errors=True)
        raise BackupError(f"The backup couldn't be opened: {getattr(e, 'strerror', None) or e}")


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _usable_folder(path):
    """Can recordings be kept here? A Windows path means nothing on a Raspberry Pi, nor D: on a PC without one."""
    if not path or not os.path.isabs(path):
        return False
    try:
        os.makedirs(path, exist_ok=True)
        return os.access(path, os.W_OK)
    except OSError:
        return False


def fix_config(config, current):
    """Changes the few settings that can't be the same on this computer, so the recorder always starts.
    current: this computer's settings before the restore. Returns what to tell the person."""
    from . import mailorders
    from .zigbee import scan_ports

    notes = []

    def lock(s):
        if s.startswith(PORTABLE):
            return mailorders.hide(base64.b64decode(s[len(PORTABLE):]).decode("utf-8"))
        return s

    for k, v in list(config.items()):
        config[k] = _map_strings(v, lock)
    storage = config.setdefault("storage", {})
    if not _usable_folder(storage.get("path")):
        new = (current.get("storage") or {}).get("path")
        if not _usable_folder(new):
            new = os.path.join(os.path.expanduser("~"), "CameraRecordings")
        notes.append(f"Recordings are kept in {new}, because {storage.get('path') or 'the old folder'} can't be used on this computer.")
        storage["path"] = new
    if config.get("ffmpeg_path") and not os.path.isfile(config["ffmpeg_path"]):
        config["ffmpeg_path"] = current.get("ffmpeg_path") or ""
    server = config.setdefault("server", {})
    if server.get("https_cert") and not (os.path.isfile(server["https_cert"]) and os.path.isfile(server.get("https_key") or "")):
        server["https_cert"] = server["https_key"] = ""
        notes.append("Your own https certificate isn't on this computer, so the address starts with http:// for now.")
    if server.get("host") not in (None, "", "0.0.0.0", "127.0.0.1"):
        server["host"] = "0.0.0.0"          # the old computer's own address
    clips = config.get("backup") or {}
    if clips.get("enabled") and not os.path.isdir(clips.get("folder") or ""):
        clips["enabled"] = False
        notes.append("Off-site backup of recordings is off, because its folder isn't on this computer. Choose a new one "
                     "under Recordings and backup.")
    full = config.get("full_backup") or {}
    if full.get("folder") and not os.path.isdir(full["folder"]):
        full["folder"] = ""
        notes.append("Full backups are kept on this computer for now, because their old folder isn't here. Choose a new one.")
    doors = config.get("doors") or {}
    port = str(doors.get("port") or "auto")
    if port not in ("auto", "demo") and not port.startswith("socket:"):
        if port not in {s["port"] for s in scan_ports()}:
            doors["port"] = "auto"          # it finds the stick wherever it's plugged in
    return notes


def _relock_ring(path):
    from .ring import TokenStore

    store = TokenStore(path)
    token = store.load()
    if token:
        store.save(token)


def _move(src, dest):
    for i in range(20):
        try:
            os.rename(src, dest)
            return
        except PermissionError:             # a virus checker or the tray icon has it open for a moment
            if i == 19:
                raise
            time.sleep(0.5)


def apply_pending(config_path):
    """Swaps in a restore that was asked for. Called at start, before anything is open. Never raises."""
    data_dir = os.path.dirname(os.path.abspath(config_path))
    work = os.path.join(data_dir, WORK)
    base = os.path.join(work, "restore")
    ready_path = os.path.join(base, "ready.json")
    ready = _read_json(ready_path)
    if not ready:
        return None
    new, old = os.path.join(base, "data"), os.path.join(work, "before-restore")
    state_path = os.path.join(work, "state.json")
    state = _read_json(state_path) or {}
    manifest = _read_json(os.path.join(base, "manifest.json")) or {}
    result = {"at": _now().isoformat(), "undo": bool(ready.get("undo")), "from": manifest, "ok": True, "notes": []}
    try:
        # Each step is a rename, and the step we're on is written down first, so a power cut half
        # way carries on where it stopped.
        if ready["step"] == "prepare":
            current = _read_json(config_path) or {}
            if not ready.get("undo"):
                staged = os.path.join(new, "config.json")
                with open(staged, encoding="utf-8") as f:
                    config = json.load(f)
                ready["notes"] = fix_config(config, current)
                _write_json(staged, config)
                _relock_ring(os.path.join(new, "ring", "token.bin"))
            shutil.rmtree(old, ignore_errors=True)
            if os.path.exists(old):
                raise OSError("the last restore's old settings couldn't be cleared")
            os.makedirs(old)
            ready["names"] = sorted(set(entries(data_dir, (current.get("storage") or {}).get("path")))
                                    | {n for n in os.listdir(new) if os.path.exists(os.path.join(data_dir, n))})
            ready["step"] = "out"
            _write_json(ready_path, ready)
        if ready["step"] == "out":
            for name in ready["names"]:
                if os.path.exists(os.path.join(data_dir, name)):
                    _move(os.path.join(data_dir, name), os.path.join(old, name))
            ready["step"] = "in"
            _write_json(ready_path, ready)
        for name in sorted(os.listdir(new)):
            if os.path.exists(os.path.join(data_dir, name)):
                raise OSError(f"{name} is in the way")
            _move(os.path.join(new, name), os.path.join(data_dir, name))
        result["notes"] = ready.get("notes") or []
        log.info("Restored the backup from %s", manifest.get("created"))
    except Exception as e:
        log.exception("The restore didn't work; putting everything back as it was")
        result.update(ok=False, error=str(getattr(e, "strerror", None) or e))
        if ready.get("step") in ("out", "in"):
            if ready["step"] == "in":
                # Anything that isn't waiting to go in any more has gone in: take it out again.
                for name in ready.get("staged") or []:
                    if not os.path.exists(os.path.join(new, name)) and os.path.exists(os.path.join(data_dir, name)):
                        try:
                            _move(os.path.join(data_dir, name), os.path.join(new, name))
                        except OSError:
                            log.exception("Couldn't take %s out again", name)
            for name in os.listdir(old):
                if not os.path.exists(os.path.join(data_dir, name)):
                    try:
                        _move(os.path.join(old, name), os.path.join(data_dir, name))
                    except OSError:
                        log.exception("Couldn't put %s back", name)
        if ready.get("undo") and os.path.isdir(new) and not (os.path.isdir(old) and os.listdir(old)):
            # Keep what was being gone back to, for another try.
            shutil.rmtree(old, ignore_errors=True)
            try:
                _move(new, old)
            except OSError:
                log.exception("Couldn't keep the old settings")
    state["restored"] = result
    try:
        os.remove(ready_path)
        _write_json(state_path, state)
    except OSError:
        log.exception("Couldn't note the restore")
    shutil.rmtree(base, ignore_errors=True)
    return result


# ---- restarting the recorder ----------------------------------------------------------------------

def restart(hub):
    """Restarts the recorder a moment from now. Raises if it can't be done from here."""
    health = getattr(hub, "health", None)
    if health is not None and getattr(health, "folder", None):
        # So coming back doesn't send a "restarted" alert.
        os.makedirs(health.folder, exist_ok=True)
        with open(os.path.join(health.folder, "planned-restart"), "w") as f:
            f.write("planned")
    if hasattr(hub, "save_logs"):
        hub.save_logs()
    if sys.platform == "win32":
        if not getattr(sys, "frozen", False):
            raise RuntimeError("not the installed app")
        # From a one-off task, like updates (updater.py): it has to outlive camhub.exe.
        cmd = os.path.join(os.path.dirname(sys.executable), "restart-quiet.cmd")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "ONCE", "/ST", "00:00", "/SD", "01/01/2030",
                        "/RU", "SYSTEM", "/RL", "HIGHEST", "/TR", f'"{cmd}"'],
                       check=True, capture_output=True, creationflags=flags, timeout=60)
        subprocess.run(["schtasks", "/Run", "/TN", TASK], check=True, capture_output=True, creationflags=flags, timeout=60)
        return

    def again():
        time.sleep(1.5)                     # let the page get its answer
        stopper = threading.Thread(target=hub.stop, daemon=True)
        stopper.start()
        stopper.join(15)
        if getattr(sys, "frozen", False):
            os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"      # start afresh, not as a part of this one
            os.execv(sys.executable, [sys.executable] + sys.argv[1:])
        os.execv(sys.executable, [sys.executable] + sys.orig_argv[1:])

    threading.Thread(target=again, name="restart", daemon=True).start()


# ---- the feature -----------------------------------------------------------------------------------

class FullBackup:
    HOUR = 3                    # automatic backups run at the first chance after 3 am
    RETRY_SECONDS = 3600

    def __init__(self, hub, clock=time.time, cloud=None, restarter=restart):
        from .backup import cloud_folders

        self.hub, self.config = hub, hub.config
        self.data_dir = os.path.dirname(os.path.abspath(hub.config.path))
        self.work = os.path.join(self.data_dir, WORK)
        self.clock, self.cloud, self.restarter = clock, cloud or cloud_folders, restarter
        cur = self.config.data.get("full_backup")
        self.config.data["full_backup"] = {**DEFAULTS, **(cur if isinstance(cur, dict) else {})}
        self.state = _read_json(os.path.join(self.work, "state.json")) or {}
        self._lock = threading.Lock()       # one backup or restore at a time
        self._stop = threading.Event()
        self.busy = ""                      # "backup" or "check" while one runs
        self.error = ""                     # why the last one asked for by hand didn't work
        self.staged = None                  # the manifest of a checked backup, waiting for a yes
        self._tried = 0.0

    @property
    def settings(self):
        return self.config.data["full_backup"]

    def _save_state(self):
        _write_json(os.path.join(self.work, "state.json"), self.state)

    # ---- settings ----

    def update(self, body):
        s = dict(self.settings)
        if "auto" in body:
            if body["auto"] not in ("off", "daily", "weekly"):
                raise BackupError("Choose off, daily or weekly.")
            s["auto"] = body["auto"]
        if "keep" in body:
            try:
                s["keep"] = max(1, min(60, int(body["keep"])))
            except (TypeError, ValueError):
                raise BackupError("Use a whole number of backups to keep.")
        if "folder" in body:
            folder = str(body["folder"] or "").strip()
            if re.match(r"^[A-Za-z]:$", folder):
                folder += "\\"
            if folder:
                problem = self._check_folder(folder)
                if problem:
                    raise BackupError(problem)
            s["folder"] = folder
        if body.get("password"):
            pw = str(body["password"])
            if len(pw) < MIN_PASSWORD:
                raise BackupError(f"Use at least {MIN_PASSWORD} characters for the backup password.")
            salt = secrets.token_bytes(16)
            s["salt"], s["key"] = salt.hex(), derive_key(pw, salt).hex()
        self.config.data["full_backup"] = s
        self.config.save()
        self._tried = 0.0

    def _check_folder(self, folder):
        if not os.path.isabs(folder):
            return "Enter the full path of the folder, for example E:\\ for a USB drive."
        if not os.path.isdir(folder):
            return "That folder can't be found on this computer."
        if _holds(self.hub.storage.root, folder):
            return "Choose a folder that isn't inside the recordings folder."
        if _holds(self.data_dir, folder):
            return "Choose a folder outside A.S.D Home Security's own settings folder."
        try:
            target = os.path.join(folder, SUBFOLDER)
            os.makedirs(target, exist_ok=True)
            test = os.path.join(target, "write-test.tmp")
            with open(test, "w") as f:
                f.write("ok")
            os.remove(test)
        except OSError as e:
            return f"Files couldn't be saved there ({e.strerror or e})."
        return None

    def _here(self):
        return os.path.join(self.work, "files")

    def target(self):
        """(folder to save in, why it isn't the chosen one)."""
        folder = self.settings["folder"]
        if not folder:
            return self._here(), ""
        if os.path.isdir(folder):
            return os.path.join(folder, SUBFOLDER), ""
        return self._here(), f"{folder} couldn't be found, so the backup was only saved on this computer."

    # ---- making one ----

    def make(self):
        """Makes a backup now. Returns its path."""
        s = self.settings
        if not s["key"]:
            raise BackupError("Choose a backup password first.")
        with self._lock:
            self.busy = "backup"
            try:
                folder, warning = self.target()
                os.makedirs(folder, exist_ok=True)
                # Readings are kept in memory for a few minutes: write them down first.
                if hasattr(self.hub, "save_logs"):
                    self.hub.save_logs()
                self.config.save()
                with self.config._lock, open(self.config.path, "rb") as f:
                    raw = f.read()
                stamp = datetime.datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d %H%M%S")
                path = os.path.join(folder, f"Home Security {stamp}{EXT}")
                m = write_backup(self.data_dir, path, bytes.fromhex(s["key"]), bytes.fromhex(s["salt"]),
                                 self.hub.storage.root, raw)
                if m["left_out"]:
                    warning = (warning + " " if warning else "") + "Left out, because it couldn't be read: " + ", ".join(m["left_out"][:5]) + "."
                self.state["last"] = {"at": self.clock(), "path": path, "size": os.path.getsize(path),
                                      "history": m["history"], "warning": warning}
                # Only ever tidy away backups this computer made: a fresh install must not push out
                # the old computer's backups, which may be the ones that matter.
                made = [p for p in self.state.get("made", []) if os.path.exists(p)] + [path]
                while len(made) > s["keep"]:
                    gone = made.pop(0)
                    try:
                        os.remove(gone)
                    except OSError:
                        log.warning("Couldn't remove the old backup %s", gone)
                self.state["made"] = made
                self._problem(None)
                self._save_state()
                log.info("Full backup saved to %s", path)
                return path
            except OSError as e:
                raise BackupError("The backup drive is full." if e.errno == 28 else
                                  f"The backup couldn't be saved ({e.strerror or e}).")
            finally:
                self.busy = ""

    def _problem(self, message):
        was = self.state.get("problem")
        self.state["problem"] = message
        if bool(was) == bool(message):
            return
        self.hub.events.publish({
            "type": "health", "state": "problem" if message else "ok", "key": "full-backup", "kind": "backup", "camera": None,
            "title": "The automatic backup didn't work" if message else "Automatic backups are working again",
            "message": message or ""})

    def due(self):
        s = self.settings
        if s["auto"] == "off" or not s["key"] or self.clock() - self._tried < self.RETRY_SECONDS:
            return False
        now = datetime.datetime.fromtimestamp(self.clock())
        last = datetime.datetime.fromtimestamp((self.state.get("last") or {}).get("at") or 0)
        days = (now.date() - last.date()).days
        return days >= (7 if s["auto"] == "weekly" else 1) and (now.hour >= self.HOUR or days > 7)

    def tick(self):
        if self.due():
            self._tried = self.clock()
            try:
                self.make()
            except Exception as e:
                log.exception("Automatic full backup")
                self._problem(str(e) if isinstance(e, BackupError) else "Something went wrong. Details are in the log.")
                self._save_state()
        old = os.path.join(self.work, "before-restore")
        at = (self.state.get("restored") or {}).get("at")
        if os.path.isdir(old) and at and \
                self.clock() - datetime.datetime.fromisoformat(at).timestamp() > UNDO_DAYS * 86400:
            shutil.rmtree(old, ignore_errors=True)

    def start(self):
        # Left over from a restore nobody went ahead with (apply_pending has already dealt with one they did).
        for name in ("restore", "making", "upload" + EXT):
            p = os.path.join(self.work, name)
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.path.exists(p) and os.remove(p)

        def loop():
            while not self._stop.wait(300):
                try:
                    self.tick()
                except Exception:
                    log.exception("Full backup")

        threading.Thread(target=loop, name="fullbackup", daemon=True).start()

    def stop(self):
        self._stop.set()

    # ---- finding them ----

    def files(self, cloud=None):
        """Backup files on this PC, in the chosen folder, and in any OneDrive or Google Drive folder."""
        places = [(self._here(), "This computer")]
        cloud = self.cloud() if cloud is None else cloud
        if self.settings["folder"]:
            label = next((c["label"] for c in cloud if c["path"] == self.settings["folder"]), self.settings["folder"])
            places.append((os.path.join(self.settings["folder"], SUBFOLDER), label))
        places += [(os.path.join(c["path"], SUBFOLDER), c["label"]) for c in cloud]
        out = {}
        for folder, label in places:
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for n in names:
                p = os.path.join(folder, n)
                fid = hashlib.sha256(os.path.normcase(p).encode("utf-8", "replace")).hexdigest()[:16]
                if not n.endswith(EXT) or fid in out:
                    continue
                try:
                    # From the name, without opening it: that would make OneDrive download the whole file.
                    m = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2})(\d{2})(\d{2})", n)
                    created = (f"{m[1]}T{m[2]}:{m[3]}:{m[4]}" if m else
                               datetime.datetime.fromtimestamp(os.path.getmtime(p)).isoformat(timespec="seconds"))
                    out[fid] = {"id": fid, "name": n, "where": label, "size": os.path.getsize(p), "created": created, "path": p}
                except OSError:
                    continue
        return sorted(out.values(), key=lambda x: str(x["created"]), reverse=True)

    def path_of(self, fid):
        if fid == "upload":
            p = os.path.join(self.work, "upload" + EXT)
            if os.path.isfile(p):
                return p
        p = next((f["path"] for f in self.files() if f["id"] == fid), None)
        if not p:
            raise BackupError("That backup isn't there any more.")
        return p

    def delete(self, fid):
        os.remove(self.path_of(fid))

    # ---- restoring ----

    def check(self, fid, password):
        """Opens a backup and gets it ready. Returns what's in it."""
        with self._lock:
            self.busy, self.staged = "check", None
            try:
                self.staged = stage(self.data_dir, self.path_of(fid), password)
                return self.staged
            finally:
                self.busy = ""

    def cancel(self):
        with self._lock:
            self.staged = None
            shutil.rmtree(os.path.join(self.work, "restore"), ignore_errors=True)

    def go(self, undo=False):
        """Restarts the recorder into the checked backup (or back to before the last restore)."""
        with self._lock:
            base = os.path.join(self.work, "restore")
            data = os.path.join(base, "data")
            if undo:
                old = os.path.join(self.work, "before-restore")
                if not os.path.isfile(os.path.join(old, "config.json")):
                    raise BackupError("There's nothing to go back to.")
                shutil.rmtree(base, ignore_errors=True)
                os.makedirs(base)
                os.rename(old, data)
            elif not self.staged:
                raise BackupError("Choose a backup and open it first.")
            _write_json(os.path.join(base, "ready.json"),
                        {"step": "prepare", "undo": undo, "staged": sorted(os.listdir(data))})
            try:
                self.restarter(self.hub)
                return True
            except Exception:
                # It's applied at the next start, however that comes about.
                log.exception("Couldn't restart by itself")
                return False

    def status(self):
        s = self.settings
        cloud = self.cloud()
        restored = self.state.get("restored")
        return {"auto": s["auto"], "folder": s["folder"], "keep": s["keep"], "has_password": bool(s["key"]),
                "busy": self.busy, "error": self.error, "last": self.state.get("last"), "problem": self.state.get("problem"),
                "files": [{k: v for k, v in f.items() if k != "path"} for f in self.files(cloud)],
                "suggestions": cloud, "staged": self.staged,
                "restored": None if not restored or self.state.get("restored_seen") == restored["at"] else restored,
                "can_undo": os.path.isfile(os.path.join(self.work, "before-restore", "config.json"))}


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse

    fb = getattr(hub, "full_backup", None)
    if fb is None:
        return

    async def run(fn, *args):
        try:
            return await asyncio.to_thread(fn, *args)
        except BackupError as e:
            raise HTTPException(400, str(e))

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    @app.get("/api/fullbackup")
    def get_full():
        return fb.status()

    @app.put("/api/fullbackup")
    async def put_full(request: Request):
        await run(fb.update, await body_of(request))
        return await run(fb.status)

    def in_background(kind, fn, *args):
        """Big backups take a while: the page asks how it's going (GET /api/fullbackup)."""
        if fb.busy:
            raise HTTPException(409, "A backup is already being made or opened. Try again in a moment.")
        fb.busy, fb.error = kind, ""

        def work():
            try:
                fn(*args)
            except BackupError as e:
                fb.error = str(e)
            except Exception:
                log.exception("Full backup")
                fb.error = "Something went wrong. Details are in the log."
            finally:
                fb.busy = ""

        threading.Thread(target=work, name="fullbackup-now", daemon=True).start()
        return {"ok": True}

    @app.post("/api/fullbackup/run")
    def run_full():
        if not fb.settings["key"]:
            raise HTTPException(400, "Choose a backup password first.")
        return in_background("backup", fb.make)

    @app.get("/api/fullbackup/files/{fid}")
    def get_file(fid: str):
        try:
            p = fb.path_of(fid)
        except BackupError as e:
            raise HTTPException(404, str(e))
        return FileResponse(p, media_type="application/octet-stream", filename=os.path.basename(p),
                            headers={"Cache-Control": "no-store"})

    @app.delete("/api/fullbackup/files/{fid}")
    async def delete_file(fid: str):
        try:
            await run(fb.delete, fid)
        except OSError as e:
            raise HTTPException(409, f"It couldn't be deleted ({e.strerror or e}).")
        return {"ok": True}

    @app.post("/api/fullbackup/upload")
    async def upload(request: Request):
        """The backup file itself as the body, for restoring one from another computer."""
        os.makedirs(fb.work, exist_ok=True)
        tmp = os.path.join(fb.work, "upload-" + secrets.token_hex(4) + ".part")
        try:
            with open(tmp, "wb") as f:
                async for chunk in request.stream():
                    if chunk:
                        await asyncio.to_thread(f.write, chunk)
            with open(tmp, "rb") as f:
                read_head(f)
            os.replace(tmp, os.path.join(fb.work, "upload" + EXT))
        except BackupError as e:
            raise HTTPException(400, str(e))
        except OSError as e:
            raise HTTPException(400, f"The file couldn't be saved on the computer ({e.strerror or e}).")
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return {"id": "upload"}

    @app.post("/api/fullbackup/check")
    async def check(request: Request):
        body = await body_of(request)
        return in_background("check", fb.check, str(body.get("id") or ""), str(body.get("password") or ""))

    @app.post("/api/fullbackup/cancel")
    async def cancel():
        await run(fb.cancel)
        return {"ok": True}

    @app.post("/api/fullbackup/restore")
    async def restore(request: Request):
        """Body: {"undo": true} goes back to how things were before the last restore."""
        undo = bool((await body_of(request)).get("undo"))
        if fb.busy:
            raise HTTPException(409, "A backup is already being made or opened. Try again in a moment.")
        return {"restarting": await run(fb.go, undo)}

    @app.post("/api/fullbackup/seen")
    def seen():
        """The person has read what the last restore said."""
        fb.state["restored_seen"] = (fb.state.get("restored") or {}).get("at")
        fb._save_state()
        return {"ok": True}
