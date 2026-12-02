"""Evidence export: a recording, with its photos, the people and number plates seen in it and a
summary sheet, as one zip file to hand to the police or an insurer.

What goes in the zip:
- recordings/  the video files exactly as the recorder saved them (not re-encoded)
- photos/      the full quality photo of each recording, and the alert pictures sent about it
- people/      the face or head-and-shoulders picture of each person seen (Who's been log)
- vehicles/    each vehicle seen, and a close-up of its number plate when one was read
- summary.html a sheet to read or print: camera, dates and times, what was seen, and every
               file's SHA-256 fingerprint. It has its pictures inside it, so it opens on its own.
- details.json the same details for a computer to read
- SHA256SUMS.txt  the fingerprint of every other file, in the usual format, so anyone can check
               that nothing has been changed since it was exported.

Each export is noted (with the zip's own fingerprint) in evidence/exports.jsonl next to
config.json, so you can later show that a zip is the one this PC made.
"""
import base64
import datetime
import hashlib
import html
import json
import logging
import os
import re
import tempfile
import threading
import zipfile

import cv2
import numpy as np

from . import __version__

log = logging.getLogger("camhub.evidence")

MAX_CLIPS = 25          # a person or plate seen many times: their newest recordings
PREVIEW_PX = 900        # pictures inside summary.html are shrunk to this (the files are full size)

_lock = threading.Lock()


def _safe(text, limit=60):
    """A file name part that Windows, Macs and phones all accept."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(text or "")).strip(" .")
    return re.sub(r"\s+", " ", text)[:limit].strip() or "unknown"


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _when(iso):
    """'2026-11-30T08:12:05' (the PC's local time) -> (local text, UTC text, datetime)."""
    try:
        d = datetime.datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return str(iso or ""), "", None
    if d.tzinfo is None:
        d = d.astimezone()      # the PC's time zone on that date (so summer time is right)
    local = d.strftime("%A %d %B %Y, %H:%M:%S ") + (d.tzname() or d.strftime("%z"))
    utc = d.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return local, utc, d


def _preview(path):
    """A small JPEG of a picture, as a data: URL for summary.html."""
    try:
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    except (OSError, ValueError):
        img = None
    if img is None:
        return None
    h, w = img.shape[:2]
    s = min(1.0, PREVIEW_PX / max(h, w))
    if s < 1:
        img = cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode() if ok else None


class Evidence:
    def __init__(self, hub):
        self.hub = hub
        self.folder = os.path.join(os.path.dirname(os.path.abspath(hub.config.path)), "evidence")

    # ---- what to export ----

    def camera_name(self, cam_id):
        for c in self.hub.config.cameras:
            if c.get("id") == cam_id:
                return c.get("name") or cam_id
        ring = getattr(self.hub, "ring", None)
        if ring is not None:
            try:
                for c in ring.camera_list():
                    if c["id"] == cam_id:
                        return c["name"]
            except Exception:
                pass
        return cam_id

    def _slog(self):
        smart = getattr(self.hub, "smart", None)
        return getattr(smart, "log", None) if smart is not None else None

    def _pic_path(self, name):
        smart = getattr(self.hub, "smart", None)
        if not name or smart is None:
            return None
        return smart.store.pic_path(name)

    def _sightings(self, clip_ids):
        slog = self._slog()
        if slog is None or not clip_ids:
            return []
        return slog.for_clips(clip_ids)

    def _alerts(self, clip_ids):
        smart = getattr(self.hub, "smart", None)
        if smart is None:
            return []
        wanted = set(clip_ids)
        with smart._lock:
            items = list(smart.activity)
        return sorted((a for a in items if a.get("clip") in wanted), key=lambda a: a.get("time") or "")

    def clip_export(self, clip_id):
        """(zip path, file name, zip sha256) for one recording. KeyError if there's no such recording."""
        if not self._clip_exists(clip_id):
            raise KeyError(clip_id)
        return self.build([clip_id], self._sightings([clip_id]), title=None)

    def sighting_export(self, sid):
        """One Who's been entry: its recording, and everyone seen in it."""
        slog = self._slog()
        entry = slog.get(sid) if slog is not None else None
        if entry is None:
            raise KeyError(sid)
        clips = [entry["clip"]] if entry.get("clip") and self._clip_exists(entry["clip"]) else []
        seen = {e["id"]: e for e in self._sightings(clips)}
        seen.setdefault(entry["id"], entry)
        return self.build(clips, list(seen.values()), title=entry.get("name"), focus=entry.get("group"))

    def group_export(self, grp):
        """Everything about one person or vehicle: every sighting, and their newest recordings."""
        slog = self._slog()
        if slog is None:
            raise KeyError(grp)
        entries = slog.search(group=grp, limit=1000)
        if not entries:
            raise KeyError(grp)
        clips = []
        for e in entries:     # newest first
            if e.get("clip") and e["clip"] not in clips and self._clip_exists(e["clip"]):
                clips.append(e["clip"])
        clips = clips[:MAX_CLIPS]
        return self.build(clips, entries, title=entries[0].get("name"), focus=grp)

    def _clip_exists(self, clip_id):
        base = self.hub.storage.clip_base(clip_id)
        return bool(base) and os.path.isfile(base + ".mp4")

    # ---- making the zip ----

    def build(self, clip_ids, sightings, title=None, focus=None):
        now = datetime.datetime.now().astimezone()
        storage = self.hub.storage
        clip_ids = sorted(set(clip_ids), key=lambda c: c.split("_", 1)[-1])   # oldest first
        files = []          # (name in zip, path on disk or bytes)
        names = set()

        def add(name, src):
            stem, ext = os.path.splitext(name)
            n = 2
            while name.lower() in names:
                name = f"{stem} ({n}){ext}"
                n += 1
            names.add(name.lower())
            files.append((name, src))
            return name

        recordings = []
        for cid in clip_ids:
            base = storage.clip_base(cid)
            meta = storage.clip_meta(cid) or {}
            if not meta.get("evidence"):
                # Exported recordings keep their original video (shrink.py leaves them alone).
                storage.update_meta(cid, {"evidence": True})
            cam = meta.get("camera") or cid.rsplit("_", 2)[0]
            start = meta.get("start") or ""
            local, utc, d = _when(start)
            label = f"{_safe(self.camera_name(cam))} {d.strftime('%Y-%m-%d %H%M%S') if d else _safe(cid)}"
            rec = {"id": cid, "camera": cam, "camera_name": self.camera_name(cam), "start": start,
                   "start_local": local, "start_utc": utc, "duration_seconds": meta.get("duration"),
                   "trigger": meta.get("trigger", "motion"), "person": bool(meta.get("person")),
                   "seen": meta.get("seen", []), "ai_summary": meta.get("ai_summary", ""),
                   "privacy_masked": bool(meta.get("privacy_masked")), "source": meta.get("source", "camera")}
            if d is not None and isinstance(meta.get("duration"), (int, float)):
                end = d + datetime.timedelta(seconds=float(meta["duration"]))
                rec["end_local"] = end.strftime("%H:%M:%S")
            rec["video"] = add(f"recordings/{label}.mp4", base + ".mp4")
            if os.path.isfile(base + ".jpg"):
                rec["photo"] = add(f"photos/{label} - recording photo.jpg", base + ".jpg")
            recordings.append(rec)

        alerts = []
        for i, a in enumerate(self._alerts(clip_ids), 1):
            item = {k: a.get(k) for k in ("time", "camera", "camera_name", "title", "message", "clip")}
            item["time_local"] = _when(a.get("time"))[0]
            name = (a.get("picture") or "").rsplit("/", 1)[-1]
            p = self._pic_path(name)
            if p:
                d = _when(a.get("time"))[2]
                item["picture"] = add(f"photos/{d.strftime('%Y-%m-%d %H%M%S') if d else i} - alert - "
                                      f"{_safe(a.get('title'), 40)}.jpg", p)
            alerts.append(item)

        people, vehicles = [], []
        for e in sorted(sightings, key=lambda e: e.get("time") or ""):
            d = _when(e.get("time"))[2]
            stamp = d.strftime("%Y-%m-%d %H%M%S") if d else ""
            item = {"time": e.get("time"), "time_local": _when(e.get("time"))[0], "name": e.get("name"),
                    "camera": e.get("camera"), "camera_name": e.get("camera_name"), "clip": e.get("clip"),
                    "known": bool(e.get("known")), "recognised_by": e.get("by"),
                    "focus": bool(focus and e.get("group") == focus)}
            if e.get("kind") == "vehicle":
                item["plate"] = e.get("plate")
                item["plate_sure"] = e.get("plate_sure")
                p = self._pic_path(e.get("pic"))
                if p:
                    item["picture"] = add(f"vehicles/{stamp} - {_safe(e.get('plate') or e.get('name'), 30)}.jpg", p)
                p = self._pic_path(e.get("plate_pic"))
                if p:
                    item["plate_picture"] = add(f"vehicles/{stamp} - {_safe(e.get('plate'), 30)} - plate.jpg", p)
                vehicles.append(item)
            else:
                item["face_seen"] = bool(e.get("face"))
                p = self._pic_path(e.get("pic"))
                if p:
                    item["picture"] = add(f"people/{stamp} - {_safe(e.get('name'), 30)}.jpg", p)
                people.append(item)

        # Fingerprints of everything, read from disk now (so they match exactly what goes in the zip).
        hashes = {}
        sizes = {}
        for name, src in files:
            hashes[name] = _sha256_file(src)
            sizes[name] = os.path.getsize(src)

        first = recordings[0] if recordings else None
        if title:
            heading = f"Evidence: {title}"
        elif first:
            heading = f"Evidence: {first['camera_name']}"
        else:
            heading = "Evidence"
        info = {
            "title": heading,
            "exported": now.isoformat(timespec="seconds"),
            "exported_local": _when(now.isoformat(timespec="seconds"))[0],
            "exported_by": f"A.S.D Home Security {__version__}",
            "time_zone": now.tzname() or now.strftime("%z"),
            "recordings": recordings,
            "alerts": alerts,
            "people": people,
            "vehicles": vehicles,
            "files": [{"name": n, "bytes": sizes[n], "sha256": hashes[n]} for n, _ in files],
        }
        details = json.dumps(info, indent=1).encode()
        summary = self._summary(info, dict(files)).encode()
        hashes["details.json"] = hashlib.sha256(details).hexdigest()
        hashes["summary.html"] = hashlib.sha256(summary).hexdigest()
        sums = "".join(f"{hashes[n]} *{n}\n" for n in ["summary.html", "details.json"] + [n for n, _ in files])

        # The zip's name: camera and date of the (first) recording, or who it is about.
        if title:
            zname = f"Evidence - {_safe(title, 40)}"
        elif first:
            zname = f"Evidence - {_safe(first['camera_name'], 30)}"
        else:
            zname = "Evidence"
        d = _when(first["start"])[2] if first else None
        zname += f" - {(d or now).strftime('%Y-%m-%d %H%M')}"
        # Plain characters only: phones and some browsers mangle spaces in a download's name.
        zname = re.sub(r"[^A-Za-z0-9]+", "-", zname).strip("-") + ".zip"

        os.makedirs(self.folder, exist_ok=True)
        fd, path = tempfile.mkstemp(prefix="export-", suffix=".zip", dir=self.folder)
        os.close(fd)
        try:
            with zipfile.ZipFile(path, "w", allowZip64=True) as z:
                z.writestr("summary.html", summary, zipfile.ZIP_DEFLATED)
                z.writestr("details.json", details, zipfile.ZIP_DEFLATED)
                z.writestr("SHA256SUMS.txt", sums, zipfile.ZIP_DEFLATED)
                z.writestr("HOW TO CHECK.txt", HOW_TO_CHECK, zipfile.ZIP_DEFLATED)
                for name, src in files:
                    # Video and photos are already compressed: stored as they are.
                    z.write(src, name, zipfile.ZIP_STORED)
            zip_sha = _sha256_file(path)
        except BaseException:
            try:
                os.remove(path)
            except OSError:
                pass
            raise
        self._note({"exported": info["exported"], "file": zname, "sha256": zip_sha,
                    "bytes": os.path.getsize(path), "recordings": clip_ids,
                    "people": len(people), "vehicles": len(vehicles)})
        log.info("Evidence export %s (%d recording(s), %.1f MB)", zname, len(clip_ids), os.path.getsize(path) / 1e6)
        return path, zname, zip_sha

    def _note(self, rec):
        try:
            with _lock, open(os.path.join(self.folder, "exports.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            log.exception("Couldn't note the export")

    def exports(self, limit=50):
        try:
            with open(os.path.join(self.folder, "exports.jsonl"), encoding="utf-8") as f:
                lines = f.readlines()[-limit:]
        except OSError:
            return []
        out = []
        for ln in reversed(lines):
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out

    def tidy(self):
        """Leftover zips from an export that was never collected (the PC restarted)."""
        try:
            for n in os.listdir(self.folder):
                if n.startswith("export-") and n.endswith(".zip"):
                    try:
                        os.remove(os.path.join(self.folder, n))
                    except OSError:
                        pass
        except OSError:
            pass

    # ---- the summary sheet ----

    def _summary(self, info, sources):
        e = html.escape
        files = {f["name"]: f for f in info["files"]}

        def img(name, cls=""):
            if not name or name not in sources:
                return ""
            src = _preview(sources[name])
            if not src:
                return ""
            return (f'<figure class="{cls}"><img src="{src}" alt=""><figcaption>{e(name)}</figcaption></figure>')

        def fp(name):
            f = files.get(name)
            return f'<code class="hash">{e(f["sha256"])}</code>' if f else ""

        out = [f"""<!doctype html><html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(info['title'])}</title>
<style>
body{{font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;color:#111;background:#fff;margin:0 auto;padding:24px 16px;max-width:900px}}
h1{{font-size:24px;margin:0 0 4px}} h2{{font-size:19px;margin:28px 0 8px;border-bottom:2px solid #1b2a4a;padding-bottom:4px}}
h3{{font-size:16px;margin:18px 0 6px}} .muted{{color:#555}} table{{border-collapse:collapse;width:100%;margin:6px 0}}
th,td{{text-align:left;vertical-align:top;padding:5px 8px;border-bottom:1px solid #ddd}} th{{width:34%;font-weight:600;color:#333}}
figure{{margin:8px 0;break-inside:avoid}} img{{max-width:100%;border:1px solid #ccc;border-radius:4px}}
figcaption{{font-size:12px;color:#555;word-break:break-all}} .grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px}}
.grid img{{max-height:260px;object-fit:contain;background:#f4f4f4;width:100%}}
code.hash{{font:12px ui-monospace,Consolas,monospace;word-break:break-all}} .box{{background:#f3f5f9;border:1px solid #d5dbe6;border-radius:6px;padding:10px 12px;margin:10px 0}}
.focus{{outline:3px solid #c0392b;outline-offset:2px;border-radius:4px}} .files td{{font-size:13px}} .files td:first-child{{word-break:break-all}}
@media print{{body{{padding:0}} h2{{break-after:avoid}} .rec{{break-inside:avoid}}}}
</style></head><body>
<h1>{e(info['title'])}</h1>
<p class="muted">Exported {e(info['exported_local'])} by {e(info['exported_by'])}.
All times are the recording PC's clock, in its time zone ({e(info['time_zone'])}), with UTC shown alongside.</p>
<div class="box">The video files in this export are exactly as the recorder saved them: they have not been edited,
cut or re-encoded for this export. Every file's SHA-256 fingerprint is listed at the end and in SHA256SUMS.txt,
so anyone can check that nothing has changed (see HOW TO CHECK.txt).</div>
"""]
        recs = info["recordings"]
        out.append(f"<h2>Recordings ({len(recs)})</h2>")
        if not recs:
            out.append('<p class="muted">The recording has been deleted from the PC (by the automatic clean-up, '
                       'or by hand), so only the pictures are included.</p>')
        for r in recs:
            seen = ", ".join(r["seen"]) or ("Person" if r["person"] else "Movement")
            dur = r.get("duration_seconds")
            rows = [("Camera", r["camera_name"]),
                    ("Started", f"{r['start_local']} ({r['start_utc']})"),
                    ("Ended", r.get("end_local") or ""),
                    ("Length", f"{int(dur // 60)} min {int(round(dur % 60))} s" if isinstance(dur, (int, float)) else ""),
                    ("Started by", {"doorbell": "Doorbell pressed", "motion": "Movement",
                                    "manual": "Recorded by hand"}.get(r["trigger"], r["trigger"])),
                    ("What was seen", seen),
                    ("Description", r["ai_summary"]),
                    ("Source", "Ring doorbell (downloaded from Ring)" if r["source"] == "ring" else "Camera, recorded on this PC"),
                    ("Video file", r["video"]),
                    ("Video SHA-256", None)]
            out.append('<div class="rec"><h3>' + e(r["camera_name"]) + " · " + e(r["start_local"]) + "</h3><table>")
            for k, v in rows:
                if k == "Video SHA-256":
                    out.append(f"<tr><th>{k}</th><td>{fp(r['video'])}</td></tr>")
                elif v:
                    out.append(f"<tr><th>{e(k)}</th><td>{e(str(v))}</td></tr>")
            out.append("</table>")
            if r["privacy_masked"]:
                out.append('<p class="muted">Privacy areas (for example a neighbour\'s window) were blacked out by the '
                           'recorder as it saved this video, as set up by the owner.</p>')
            out.append(img(r.get("photo")))
            out.append("</div>")

        def who_rows(items, kind):
            parts = ['<div class="grid">']
            for p in items:
                cap = [p.get("name") or ""]
                if kind == "vehicle" and p.get("plate"):
                    sure = p.get("plate_sure")
                    cap.append(f"Plate {p['plate']}" + (f" (read with {round(sure * 100)}% certainty)" if sure else ""))
                cap.append(p.get("time_local") or "")
                cap.append(p.get("camera_name") or "")
                if kind == "person":
                    cap.append("Face seen" if p.get("face_seen") else "Face not seen")
                    if p.get("known"):
                        cap.append("Recognised as family" + (" by build" if p.get("recognised_by") == "body" else ""))
                pics = img(p.get("picture"), "focus" if p.get("focus") else "")
                if kind == "vehicle":
                    pics += img(p.get("plate_picture"))
                parts.append(f"<div>{pics}<div>{'<br>'.join(e(c) for c in cap if c)}</div></div>")
            parts.append("</div>")
            return "".join(parts)

        if info["people"]:
            out.append(f"<h2>People seen ({len(info['people'])})</h2>")
            out.append('<p class="muted">Names like "Person 3" are labels the recorder gives to someone it has seen '
                       'before; they are not identities. Faces are matched by computer and may be wrong.</p>')
            out.append(who_rows(info["people"], "person"))
        if info["vehicles"]:
            out.append(f"<h2>Vehicles seen ({len(info['vehicles'])})</h2>")
            out.append('<p class="muted">Number plates are read by computer and may have a character wrong: check '
                       'them against the plate picture.</p>')
            out.append(who_rows(info["vehicles"], "vehicle"))
        if info["alerts"]:
            out.append(f"<h2>Alerts sent ({len(info['alerts'])})</h2><table>")
            for a in info["alerts"]:
                out.append(f"<tr><th>{e(a.get('time_local') or '')}</th><td><b>{e(a.get('title') or '')}</b><br>"
                           f"{e(a.get('message') or '')}</td></tr>")
            out.append("</table>")
            out.append('<div class="grid">' + "".join(img(a.get("picture")) for a in info["alerts"]) + "</div>")

        out.append("<h2>Files and fingerprints (SHA-256)</h2><table class=\"files\"><tr><th>File</th><th>Size</th>"
                   "<th>SHA-256</th></tr>")
        for f in info["files"]:
            out.append(f"<tr><td>{e(f['name'])}</td><td>{f['bytes']:,} bytes</td><td>{fp(f['name'])}</td></tr>")
        out.append("</table><p class=\"muted\">summary.html (this page) and details.json are fingerprinted in "
                   "SHA256SUMS.txt.</p></body></html>")
        return "\n".join(x for x in out if x)


HOW_TO_CHECK = """How to check that these files haven't been changed
=====================================================

Every file in this export has a SHA-256 fingerprint, listed in SHA256SUMS.txt (and, for the
pictures and videos, in summary.html). If even one byte of a file changes, its fingerprint is
completely different. Unzip the export first, then:

Windows (Command Prompt, in the unzipped folder):
    certutil -hashfile "recordings\\<file name>.mp4" SHA256

Windows (PowerShell, in the unzipped folder), every file at once:
    Get-ChildItem -Recurse -File | Get-FileHash -Algorithm SHA256

Mac or Linux (Terminal, in the unzipped folder), checks them all against the list:
    shasum -a 256 -c SHA256SUMS.txt

The fingerprint shown should be the same as the one in SHA256SUMS.txt.

The recording PC also keeps a note of the fingerprint of this whole zip file
(evidence\\exports.jsonl next to its settings), so it can show that this zip is the one it made.
"""


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException
    from fastapi.responses import FileResponse, JSONResponse
    from starlette.background import BackgroundTask

    ev = hub.evidence

    async def send(make, *args):
        try:
            path, name, sha = await asyncio.to_thread(make, *args)
        except KeyError:
            raise HTTPException(404, "Not found. It may have been deleted.")

        def gone():
            try:
                os.remove(path)
            except OSError:
                pass
        return FileResponse(path, media_type="application/zip", filename=name,
                            headers={"X-Evidence-SHA256": sha, "Cache-Control": "no-store"},
                            background=BackgroundTask(gone))

    @app.get("/api/evidence/clip/{clip_id}")
    async def export_clip(clip_id: str):
        return await send(ev.clip_export, clip_id)

    @app.get("/api/evidence/sighting/{sid}")
    async def export_sighting(sid: str):
        return await send(ev.sighting_export, sid)

    @app.get("/api/evidence/group/{grp}")
    async def export_group(grp: str):
        return await send(ev.group_export, grp)

    @app.get("/api/evidence/exports")
    def exports():
        return JSONResponse({"exports": ev.exports()})
