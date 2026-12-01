"""The animal and wildlife log: foxes, cats, birds and the rest, and keeping animals from
setting off person and motion alerts.

- The person detector also knows birds, cats, dogs, horses, sheep and cows. Whenever it sees
  one, the camera's analyser tells this log (seen). Each animal visit to a camera is one
  entry, with the best picture of it, how many were there at once, and the recording.
- What it is: the detector has no fox, so foxes come out as a "dog" or "cat". A closer look
  with the object model (objects.py) settles cat, dog or bird, and then: a reddish-orange
  coat by day, or a "dog" at night with nobody about (a dog out at night is with its owner),
  makes it a fox.
- You can correct any entry (it was a badger, a hedgehog, next door's cat...). Twice the same
  correction on a camera, such as a "cat" at night that was really a fox, and it learns to
  call that one the same way on that camera.
- Animals don't set off person alerts: a "person" box mostly over an animal is dropped, and a
  doubtful one shaped like an animal gets the closer look first (camera.py). Movement that is
  only an animal still records, but quietly ("animal" recording, no alert), unless you turn
  that off.
- Alerts for animals you choose (a fox in the garden, for the chickens), as smart alerts.
  Otherwise each visit is a quiet "animal" event, for the timeline and the assistant.

Everything stays on this PC: wildlife/log.json next to config.json, pictures in wildlife/pics.
Settings in config.json under "wildlife": {"enabled", "quiet", "alert": [species], "days"}.
"""
import collections
import copy
import datetime
import json
import logging
import os
import queue
import re
import secrets
import threading
import time

import cv2
import numpy as np

from . import objects as objmod

log = logging.getLogger("camhub.wildlife")

SPECIES = {
    "fox": "Fox", "cat": "Cat", "dog": "Dog", "bird": "Bird", "badger": "Badger",
    "hedgehog": "Hedgehog", "deer": "Deer", "squirrel": "Squirrel", "rabbit": "Rabbit",
    "horse": "Horse", "sheep": "Sheep", "cow": "Cow", "other": "Other animal",
}
DEFAULT_WILDLIFE = {
    "enabled": True,      # keep the log
    "quiet": True,        # movement that is only an animal records without an alert
    "alert": [],          # species that send an alert (e.g. ["fox"])
    "days": 90,           # entries older than this are deleted, with their pictures
}
VISIT_GAP = 90            # seconds without seeing an animal before its visit is over
LOOK_EVERY = 3.0          # seconds between closer looks during a visit
MAX_LOOKS = 6             # closer looks in one visit
KEEP = 3000               # entries kept at most
LEARN_AFTER = 2           # the same correction this many times is learnt
PERSON_GAP = 20           # a person seen this recently means a "dog" is someone's dog


def clean_settings(body, current=None):
    out = copy.deepcopy(DEFAULT_WILDLIFE)
    out.update(current or {})
    body = body if isinstance(body, dict) else {}
    for k in ("enabled", "quiet"):
        if k in body:
            out[k] = bool(body[k])
    if "alert" in body and isinstance(body["alert"], list):
        out["alert"] = [s for s in dict.fromkeys(str(x) for x in body["alert"]) if s in SPECIES]
    if "days" in body:
        try:
            out["days"] = max(1, min(730, int(body["days"])))
        except (TypeError, ValueError):
            pass
    return out


def is_night(img):
    """An infrared (black and white) picture: the camera's night mode."""
    if img is None or img.size == 0 or img.ndim < 3:
        return False
    small = cv2.resize(img, (64, 36))
    return float(cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1].mean()) < 14


def orange_share(crop):
    """How much of the picture is a fox's reddish-orange coat."""
    if crop is None or crop.size == 0 or crop.ndim < 3:
        return 0.0
    hsv = cv2.cvtColor(cv2.resize(crop, (48, 48)), cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    fur = (h >= 4) & (h <= 22) & (s >= 90) & (v >= 70)
    return float(fur.mean())


def guess_species(label, crop, night, person_near):
    """What the animal most likely is, from the model's word for it and the picture."""
    if label == "bird":
        return "bird"
    if label in ("dog", "cat"):
        if not night and orange_share(crop) >= 0.2:
            return "fox"
        if label == "dog":
            return "dog" if person_near or not night else "fox"
        return "cat"
    if label in ("horse", "sheep", "cow"):
        # Rare in a garden: by night more likely a fox or deer the model misjudged.
        return "other" if night else label
    if label == "bear":
        return "other"
    return label if label in SPECIES else "other"


def box_iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    area = lambda r: max(1e-9, (r[2] - r[0]) * (r[3] - r[1]))
    return inter / (area(a) + area(b) - inter)


def covered_by(a, b):
    """How much of box a lies inside box b."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy / max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))


def drop_animal_people(objects):
    """objects as the camera makes them ({"kind", "conf", "box", ...}): drops "people" that are
    really one of the animals seen in the same picture. Returns the list without them."""
    animals = [o for o in objects if o["kind"] == "animal"]
    if not animals:
        return objects
    out = []
    for o in objects:
        if o["kind"] == "person" and any(
                (box_iou(o["box"], a["box"]) >= 0.4 or covered_by(o["box"], a["box"]) >= 0.7)
                and a["conf"] >= o["conf"] - 0.15 for a in animals):
            continue
        out.append(o)
    return out


def animal_shaped(box, conf):
    """A doubtful "person" that's wider than tall: worth a closer look before alerting."""
    w, h = box[2] - box[0], box[3] - box[1]
    return conf < 0.65 and h < w * 1.25


class Wildlife:
    def __init__(self, hub, finder=None, threaded=True, clock=time.time):
        self.hub = hub
        self.config = hub.config
        self.events = hub.events
        self.clock = clock
        self.folder = os.path.join(os.path.dirname(self.config.path), "wildlife")
        self.pics = os.path.join(self.folder, "pics")
        os.makedirs(self.pics, exist_ok=True)
        shared = getattr(getattr(hub, "smart", None), "objects", None)
        self.finder = finder if finder is not None else shared if shared is not None else objmod.ObjectFinder()
        self._path = os.path.join(self.folder, "log.json")
        self._lock = threading.RLock()
        self.entries = []
        self.learnt = {}            # "cam|label|night" -> {species: count}
        self.visits = {}            # cam id -> live visit
        self._checks = {}           # cam id -> (time, box, answer) of the last doubtful person
        self._load()
        cur = self.config.data.get("wildlife")
        self.config.data["wildlife"] = clean_settings({}, cur if isinstance(cur, dict) else {})
        self._jobs = queue.Queue(maxsize=20)
        self.threaded = threaded
        if threaded:
            threading.Thread(target=self._work, name="wildlife", daemon=True).start()
        self._last_tidy = 0.0

    # ---- settings ----

    @property
    def settings(self):
        return self.config.data["wildlife"]

    def update_settings(self, body):
        with self._lock:
            self.config.data["wildlife"] = clean_settings(body, self.settings)
            self.config.save()
            return self.settings

    def quiet(self):
        return bool(self.settings["enabled"]) and bool(self.settings["quiet"])

    # ---- saved log ----

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                d = json.load(f)
            self.entries = [e for e in d.get("entries", []) if isinstance(e, dict) and e.get("id")]
            self.learnt = d.get("learnt") if isinstance(d.get("learnt"), dict) else {}
        except (OSError, ValueError):
            pass

    def _save(self):
        tmp = self._path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"entries": self.entries[:KEEP], "learnt": self.learnt}, f)
            os.replace(tmp, self._path)
        except OSError as e:
            log.warning("Couldn't save the wildlife log: %s", e)

    def _put_pic(self, jpeg):
        if not jpeg:
            return None
        name = f"w_{int(self.clock())}_{secrets.token_hex(4)}.jpg"
        with open(os.path.join(self.pics, name), "wb") as f:
            f.write(jpeg)
        return name

    def pic_path(self, name):
        name = os.path.basename(name or "")
        if not re.fullmatch(r"w_[\w.-]+\.jpg", name):
            return None
        p = os.path.join(self.pics, name)
        return p if os.path.isfile(p) else None

    def _drop_pic(self, name):
        p = self.pic_path(name)
        if p:
            try:
                os.remove(p)
            except OSError:
                pass

    # ---- from the camera ----

    def check_person(self, cam_id, frame, box, conf, now):
        """A doubtful "person" shaped like an animal: a closer look. Returns the animal's label
        if it's really an animal, else None. At most one look every 2 seconds per camera."""
        if not animal_shaped(box, conf) or not self.finder.available:
            return None
        last = self._checks.get(cam_id)
        if last and now - last[0] < 2.0 and box_iou(last[1], box) > 0.3:
            return last[2]
        found = self.finder.find_near(frame, box, pad=0.2, min_conf=0.3)
        answer = None
        near = [f for f in found if box_iou(f[2], box) >= 0.3 or covered_by(box, f[2]) >= 0.6]
        if near and near[0][0] in objmod.ANIMALS and not any(f[0] == "person" and f[1] >= 0.45 for f in near):
            answer = near[0][0]
        self._checks[cam_id] = (now, box, answer)
        return answer

    def seen(self, cam, frame, animals, now, person_recent=False):
        """The analyser saw animals: [{"label", "conf", "box"}] (0-1 boxes on frame)."""
        if not animals or not self.settings["enabled"]:
            return
        with self._lock:
            v = self.visits.get(cam.id)
            if v is not None and now - v["last"] > VISIT_GAP:
                self._end(cam.id)
                v = None
            if v is None:
                v = {"id": f"{int(self.clock() * 1000):x}{secrets.token_hex(2)}", "cam": cam.id,
                     "camera_name": cam.cfg.get("name") or cam.id, "start": self.clock(),
                     "first": now, "last": now, "count": 0, "votes": collections.Counter(),
                     "labels": collections.Counter(), "best": 0.0, "looks": 0, "next_look": 0.0,
                     "species": None, "announced": False, "night": False, "person": False}
                self.visits[cam.id] = v
            v["last"] = now
            v["end"] = self.clock()
            v["count"] = max(v["count"], len(animals))
            v["person"] = v["person"] or person_recent
            for a in animals:
                v["labels"][a["label"]] += 1
            clip = getattr(cam, "clip", None)
            if clip is not None and not v.get("clip"):
                v["clip"] = clip.clip_id
            best = max(animals, key=lambda a: a["conf"] * (a["box"][2] - a["box"][0]) * (a["box"][3] - a["box"][1]))
            score = best["conf"] * (best["box"][2] - best["box"][0]) * (best["box"][3] - best["box"][1])
            if v["looks"] >= MAX_LOOKS or now < v["next_look"]:
                return
            v["looks"] += 1
            v["next_look"] = now + LOOK_EVERY
            better = score > v["best"]
            if better:
                v["best"] = score
        job = (cam, v, frame.copy(), best, better)
        if self.threaded:
            try:
                self._jobs.put_nowait(job)
            except queue.Full:
                pass
        else:
            self._look(*job)

    def tick(self, now):
        """Ends visits that are over (called now and then by each camera)."""
        with self._lock:
            for cam_id, v in list(self.visits.items()):
                if now - v["last"] > VISIT_GAP:
                    self._end(cam_id)
        if self.clock() - self._last_tidy > 3600:
            self._last_tidy = self.clock()
            self.tidy()

    def _work(self):
        while True:
            job = self._jobs.get()
            try:
                self._look(*job)
            except Exception:
                log.exception("Wildlife look failed")

    def _look(self, cam, v, frame, best, better):
        label = best["label"]
        box = best["box"]
        H, W = frame.shape[:2]
        x1, y1, x2, y2 = box
        crop = frame[int(y1 * H):max(int(y2 * H), int(y1 * H) + 1), int(x1 * W):max(int(x2 * W), int(x1 * W) + 1)]
        if self.finder.available:
            found = [f for f in self.finder.find_near(frame, box, pad=0.25, min_conf=0.3, wanted=objmod.ANIMALS)
                     if box_iou(f[2], box) >= 0.25]
            if found:
                label = found[0][0]
        night = is_night(frame)
        species = guess_species(label, crop, night, v["person"])
        species = self._learnt(cam.id, label, night) or species
        with self._lock:
            v["night"] = v["night"] or night
            v["votes"][species] += 1
            v["label"] = label
            v["species"] = v["votes"].most_common(1)[0][0]
            if better or not v.get("pic"):
                old = (v.get("pic"), v.get("crop"))
                v["pic"] = self._put_pic(_jpeg(_draw(frame, box)))
                v["crop"] = self._put_pic(_jpeg(_crop(frame, box)))
                for n in old:
                    self._drop_pic(n)
            self._store(v)
            first = not v["announced"]
            v["announced"] = True
        if first:
            self._announce(cam, v)

    def _learnt(self, cam_id, label, night):
        votes = self.learnt.get(f"{cam_id}|{label}|{int(bool(night))}") or {}
        if not votes:
            return None
        sp, n = max(votes.items(), key=lambda kv: kv[1])
        return sp if n >= LEARN_AFTER and sum(votes.values()) - n < n else None

    def _store(self, v):
        rec = {"id": v["id"], "camera": v["cam"], "camera_name": v["camera_name"],
               "species": v["species"], "label": v.get("label"),
               "time": _iso(v["start"]), "end": _iso(v.get("end") or v["start"]),
               "count": v["count"], "night": bool(v["night"]), "pic": v.get("pic"),
               "crop": v.get("crop"), "clip": v.get("clip")}
        for i, e in enumerate(self.entries):
            if e["id"] == v["id"]:
                rec["corrected"] = e.get("corrected")
                if e.get("corrected"):
                    rec["species"] = e["species"]
                self.entries[i] = rec
                break
        else:
            self.entries.insert(0, rec)
        self._save()

    def _end(self, cam_id):
        self.visits.pop(cam_id, None)

    def _announce(self, cam, v):
        sp = v["species"]
        name = SPECIES.get(sp, "Animal")
        alert = sp in self.settings["alert"]
        what = "Some birds" if sp == "bird" and v["count"] > 1 else \
            f"{v['count']} {name.lower()}{'es' if sp == 'fox' else 's'}" if v["count"] > 1 else \
            ("An " if name[0] in "AEIOU" else "A ") + name.lower()
        when = datetime.datetime.fromtimestamp(v["start"]).strftime("%H:%M")
        event = {"type": "animal", "smart": True, "camera": cam.id, "camera_name": v["camera_name"],
                 "time": _iso(v["start"]), "title": f"{v['camera_name']}: {name.lower()}",
                 "message": f"{what} at {v['camera_name']} at {when}.", "species": sp,
                 "count": v["count"], "wildlife": v["id"], "person": False, "alert": alert,
                 "picture": f"/api/wildlife/pics/{v['pic']}" if v.get("pic") else None}
        if v.get("clip"):
            event["clip"] = v["clip"]
        try:
            cam.add_seen(name)
        except Exception:
            pass
        log.info("[%s] %s%s", cam.id, event["title"], " (alert)" if alert else "")
        self.events.publish(event)
        smart = getattr(self.hub, "smart", None)
        if alert and smart is not None:
            try:
                smart.remember(event)
            except Exception:
                pass

    # ---- the log ----

    def list(self, days=30, species=None, camera=None, limit=300):
        cutoff = _iso(self.clock() - days * 86400)
        with self._lock:
            rows = [e for e in self.entries if e["time"] >= cutoff
                    and (not species or e["species"] == species) and (not camera or e["camera"] == camera)]
        return rows[:limit]

    def summary(self):
        """Counts of visits per species for the last 7 and 30 days, and the latest of each."""
        week, month = _iso(self.clock() - 7 * 86400), _iso(self.clock() - 30 * 86400)
        out = {}
        with self._lock:
            for e in self.entries:
                if e["time"] < month:
                    continue
                s = out.setdefault(e["species"], {"species": e["species"], "name": SPECIES.get(e["species"], "Animal"),
                                                  "week": 0, "month": 0, "last": e["time"], "pic": e.get("crop") or e.get("pic"),
                                                  "night": 0})
                s["month"] += 1
                s["week"] += e["time"] >= week
                s["night"] += bool(e.get("night"))
        return sorted(out.values(), key=lambda s: (-s["month"], s["name"]))

    def correct(self, entry_id, species):
        if species not in SPECIES:
            raise ValueError("Unknown animal")
        with self._lock:
            for e in self.entries:
                if e["id"] == entry_id:
                    break
            else:
                raise KeyError("No such entry")
            old = e["species"]
            e["species"] = species
            e["corrected"] = True
            if e.get("label") and old != species:
                key = f"{e['camera']}|{e['label']}|{int(bool(e.get('night')))}"
                votes = self.learnt.setdefault(key, {})
                votes[species] = votes.get(species, 0) + 1
            for v in self.visits.values():
                if v["id"] == entry_id:
                    v["votes"] = collections.Counter({species: 99})
                    v["species"] = species
            self._save()
            return dict(e)

    def delete(self, entry_id):
        with self._lock:
            for i, e in enumerate(self.entries):
                if e["id"] == entry_id:
                    self.entries.pop(i)
                    self._drop_pic(e.get("pic"))
                    self._drop_pic(e.get("crop"))
                    self._save()
                    return True
        return False

    def tidy(self):
        cutoff = _iso(self.clock() - self.settings["days"] * 86400)
        with self._lock:
            keep = [e for e in self.entries if e["time"] >= cutoff][:KEEP]
            gone = [e for e in self.entries if e not in keep]
            if not gone:
                return 0
            self.entries = keep
            for e in gone:
                self._drop_pic(e.get("pic"))
                self._drop_pic(e.get("crop"))
            self._save()
        return len(gone)

    def state(self, days=30, species=None, camera=None):
        return {"settings": self.settings, "species": [{"id": k, "name": v} for k, v in SPECIES.items()],
                "summary": self.summary(), "entries": self.list(days, species, camera),
                "closer_look": bool(self.finder.available)}


def _iso(t):
    return datetime.datetime.fromtimestamp(t).isoformat(timespec="seconds")


def _jpeg(img, quality=85):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else None


def _draw(frame, box, max_w=1280):
    img = frame
    if img.shape[1] > max_w:
        img = cv2.resize(img, (max_w, int(img.shape[0] * max_w / img.shape[1])))
    else:
        img = img.copy()
    H, W = img.shape[:2]
    x1, y1, x2, y2 = box
    cv2.rectangle(img, (int(x1 * W), int(y1 * H)), (int(x2 * W), int(y2 * H)), (60, 200, 140), max(2, W // 400))
    return img


def _crop(frame, box, pad=0.3):
    H, W = frame.shape[:2]
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    a, b = max(0, int((x1 - bw * pad) * W)), max(0, int((y1 - bh * pad) * H))
    c, d = min(W, int((x2 + bw * pad) * W)), min(H, int((y2 + bh * pad) * H))
    crop = frame[b:max(d, b + 2), a:max(c, a + 2)]
    if crop.shape[1] < 240:
        f = 240 / crop.shape[1]
        crop = cv2.resize(crop, (240, max(2, int(crop.shape[0] * f))), interpolation=cv2.INTER_CUBIC)
    return crop


def add_routes(app, hub):
    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse

    w = hub.wildlife

    @app.get("/api/wildlife")
    def get_wildlife(days: int = 30, species: str = "", camera: str = ""):
        return w.state(max(1, min(730, days)), species or None, camera or None)

    @app.put("/api/wildlife/settings")
    async def put_settings(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return w.update_settings(body)

    @app.put("/api/wildlife/{entry_id}")
    async def put_entry(entry_id: str, request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        try:
            return w.correct(entry_id, body.get("species"))
        except KeyError:
            raise HTTPException(404, "No such entry")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/wildlife/{entry_id}")
    def delete_entry(entry_id: str):
        if not w.delete(entry_id):
            raise HTTPException(404, "No such entry")
        return {"ok": True}

    @app.get("/api/wildlife/pics/{name}")
    def get_pic(name: str):
        p = w.pic_path(name)
        if not p:
            raise HTTPException(404, "No such picture")
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
