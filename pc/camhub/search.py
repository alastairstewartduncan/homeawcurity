"""Search recordings by description: type "man in red coat", "white van" or "dog" and find the
recordings that look like it.

Everything runs on this PC. A CLIP model (it learnt from pictures and their captions to put a
picture and a sentence that describes it close together) turns a few pictures from each recording
into lists of numbers, and the words you type into the same kind of list. The recordings whose
pictures are closest to the words come first. Nothing is sent anywhere.

What is looked at in each recording: a few pictures spread through it, plus close-ups of each
person and vehicle the person detector finds in them, because a red coat is easier to spot in a
close-up than in the whole garden.

The model is the int8 ONNX export of OpenAI's CLIP ViT-B/32 (Xenova/clip-vit-base-patch32),
run with ONNX Runtime. Files in models/clip/: vision_model_quantized.onnx,
text_model_quantized.onnx and tokenizer.json.

Settings live in config.json under "search":
    {"enabled": true, "backfill_days": 30}
The index is <storage>/_search/index.db (SQLite). The folder name starts with "_" so it is never
mistaken for a camera. Small close-up pictures are kept in it to show with the results.
"""
import datetime
import html
import json
import logging
import os
import queue
import re
import sqlite3
import threading
import time

import numpy as np

from . import quiet
from .detector import MODEL_DIR

log = logging.getLogger("camhub.search")

CLIP_DIR = os.path.join(MODEL_DIR, "clip")
VISION = os.path.join(CLIP_DIR, "vision_model_quantized.onnx")
TEXT = os.path.join(CLIP_DIR, "text_model_quantized.onnx")
TOKENIZER = os.path.join(CLIP_DIR, "tokenizer.json")

DEFAULTS = {"enabled": True, "backfill_days": 30}
FOLDER = "_search"
SIZE = 224
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)
PROMPTS = ("a photo of {}.", "a security camera photo of {}.", "{}")
FRAMES_PER_CLIP = 3
MAX_CROPS = 8
# CLIP's similarity between a picture and a matching sentence is usually 0.25 to 0.35, and
# between unrelated ones 0.12 to 0.2. Below this a result isn't shown at all.
MIN_SCORE = 0.2
VERSION = 1   # bump to index every recording again (new model or new way of picking pictures)


def clean_settings(b):
    out = dict(DEFAULTS)
    if "enabled" in b:
        out["enabled"] = bool(b["enabled"])
    try:
        out["backfill_days"] = max(0, min(365, int(b.get("backfill_days", DEFAULTS["backfill_days"]))))
    except (TypeError, ValueError):
        pass
    return out


# ---- the CLIP tokenizer ---------------------------------------------------------------------

def _bytes_to_unicode():
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, map(chr, cs)))


# CLIP's own pattern uses \p{L} and \p{N}; Python's re has no \p, so: letters are word
# characters that aren't digits or "_", numbers are single digits, and anything else that
# isn't a space is punctuation.
_WORDS = re.compile(r"<\|startoftext\|>|<\|endoftext\|>|'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|\d|(?:[^\s\w]|_)+",
                    re.IGNORECASE)


class ClipTokenizer:
    """CLIP's byte-pair tokenizer, read from a Hugging Face tokenizer.json."""

    def __init__(self, path=TOKENIZER):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        model = data["model"]
        self.vocab = model["vocab"]
        merges = model["merges"]
        self.ranks = {}
        for i, m in enumerate(merges):
            pair = tuple(m.split(" ", 1)) if isinstance(m, str) else tuple(m)
            self.ranks[pair] = i
        self.byte_encoder = _bytes_to_unicode()
        self.bos = self.vocab.get("<|startoftext|>", 49406)
        self.eos = self.vocab.get("<|endoftext|>", 49407)
        self.cache = {}

    def _bpe(self, token):
        if token in self.cache:
            return self.cache[token]
        word = tuple(token[:-1]) + (token[-1] + "</w>",)
        while len(word) > 1:
            pairs = {(word[i], word[i + 1]) for i in range(len(word) - 1)}
            best = min(pairs, key=lambda p: self.ranks.get(p, float("inf")))
            if best not in self.ranks:
                break
            first, second = best
            out, i = [], 0
            while i < len(word):
                if i < len(word) - 1 and word[i] == first and word[i + 1] == second:
                    out.append(first + second)
                    i += 2
                else:
                    out.append(word[i])
                    i += 1
            word = tuple(out)
        self.cache[token] = word
        return word

    def encode(self, text, max_len=77):
        text = re.sub(r"\s+", " ", html.unescape(html.unescape(text))).strip().lower()
        ids = [self.bos]
        for tok in _WORDS.findall(text):
            tok = "".join(self.byte_encoder[b] for b in tok.encode("utf-8"))
            for piece in self._bpe(tok):
                if piece in self.vocab:
                    ids.append(self.vocab[piece])
        ids = ids[:max_len - 1] + [self.eos]
        return ids


# ---- the model --------------------------------------------------------------------------------

def square(img, size=SIZE):
    """The whole picture, shrunk to size x size with grey bars, so nothing at the edges is cut off
    (CLIP's usual centre crop would lose the sides of a wide camera picture)."""
    import cv2

    h, w = img.shape[:2]
    scale = size / max(h, w)
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    small = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    out = np.full((size, size, 3), 124, np.uint8)
    x, y = (size - nw) // 2, (size - nh) // 2
    out[y:y + nh, x:x + nw] = small
    return out


def to_pixels(imgs):
    """BGR pictures to CLIP's input: RGB, 224 x 224, scaled and normalised, channels first."""
    batch = []
    for img in imgs:
        rgb = square(img)[:, :, ::-1].astype(np.float32) / 255.0
        batch.append(((rgb - MEAN) / STD).transpose(2, 0, 1))
    return np.stack(batch).astype(np.float32)


def _unit(v):
    v = np.asarray(v, np.float32)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(n, 1e-8)


class ClipModel:
    """Loads the model the first time it is needed, so the recorder starts as quickly as ever."""

    def __init__(self, vision=VISION, text=TEXT, tokenizer=TOKENIZER, threads=2):
        self.paths = (vision, text, tokenizer)
        self.threads = threads
        self._lock = threading.Lock()
        self._vision = self._text = self._tok = None
        self.error = ""

    @property
    def available(self):
        return all(os.path.isfile(p) for p in self.paths) and not self.error

    def _load(self):
        if self._vision is not None:
            return True
        if not self.available:
            return False
        try:
            import onnxruntime as ort
        except ImportError:
            self.error = "ONNX Runtime isn't installed"
            return False
        try:
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self.threads
            opts.inter_op_num_threads = 1
            opts.log_severity_level = 3
            prov = ["CPUExecutionProvider"]
            self._vision = ort.InferenceSession(self.paths[0], opts, providers=prov)
            self._text = ort.InferenceSession(self.paths[1], opts, providers=prov)
            self._tok = ClipTokenizer(self.paths[2])
            log.info("Search model loaded")
            return True
        except Exception as e:   # a damaged or wrong file
            log.exception("Could not load the search model")
            self.error = f"Could not load the search model: {e}"
            self._vision = self._text = None
            return False

    @staticmethod
    def _embeds(sess, outputs):
        names = [o.name for o in sess.get_outputs()]
        for i, n in enumerate(names):
            if n.endswith("embeds"):
                return outputs[i]
        for out in outputs:
            if out.ndim == 2:
                return out
        return outputs[0]

    def images(self, imgs):
        """One unit-length row per picture (BGR numpy arrays)."""
        with self._lock:
            if not self._load():
                raise RuntimeError(self.error or "The search model isn't installed")
            name = self._vision.get_inputs()[0].name
            rows = []
            for i in range(0, len(imgs), 8):
                out = self._vision.run(None, {name: to_pixels(imgs[i:i + 8])})
                rows.append(self._embeds(self._vision, out))
            return _unit(np.concatenate(rows)) if rows else np.zeros((0, 512), np.float32)

    def text(self, words):
        """One unit-length row for some words, averaged over a few ways of saying them."""
        with self._lock:
            if not self._load():
                raise RuntimeError(self.error or "The search model isn't installed")
            rows = []
            for p in PROMPTS:
                ids = np.array([self._tok.encode(p.format(words))], np.int64)
                feed = {}
                for inp in self._text.get_inputs():
                    if "mask" in inp.name:
                        feed[inp.name] = np.ones_like(ids)
                    elif "position" in inp.name:
                        feed[inp.name] = np.arange(ids.shape[1], dtype=np.int64)[None]
                    else:
                        feed[inp.name] = ids
                rows.append(self._embeds(self._text, self._text.run(None, feed))[0])
            return _unit(_unit(np.stack(rows)).mean(axis=0))


# ---- picking pictures from a recording ----------------------------------------------------------

SEEK_GAP = 15   # pictures: further than this ahead, seek instead of reading through


def clip_pictures(path, count=FRAMES_PER_CLIP, max_width=1920):
    """A few pictures spread through a recording: [(seconds into it, BGR picture)]."""
    import cv2

    cap = cv2.VideoCapture(path)
    out = []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = cap.get(cv2.CAP_PROP_FPS) or 15
        if not (1 <= fps <= 120):
            fps = 15
        if total <= 0:
            # Some files don't say how long they are: read through them instead.
            frames = []
            while len(frames) < 3000:
                ok = cap.grab()
                if not ok:
                    break
                frames.append(len(frames))
            total = len(frames)
            cap.release()
            cap = cv2.VideoCapture(path)
        spots = sorted({int(total * (i + 0.5) / count) for i in range(count)}) if total else []
        n = 0
        for pos in spots:
            if pos - n > 2 * SEEK_GAP:
                # Jump near it rather than decode every picture on the way: a full quality
                # recording costs seconds of processor time to read through.
                cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
                n = pos
            while n < pos:
                if not cap.grab():
                    break
                n += 1
            ok, frame = cap.read()
            n += 1
            if not ok or frame is None or frame.size == 0:
                continue
            h, w = frame.shape[:2]
            if w > max_width:
                frame = cv2.resize(frame, (max_width, round(h * max_width / w)), interpolation=cv2.INTER_AREA)
            out.append((pos / fps, frame))
    finally:
        cap.release()
    return out


def crop_box(img, box, pad=0.15):
    """A close-up of a box (0 to 1 coordinates) with a little room around it, or None if tiny."""
    h, w = img.shape[:2]
    x1, y1, x2, y2 = box
    bw, bh = (x2 - x1) * w, (y2 - y1) * h
    if bw < 24 or bh < 24:
        return None
    px, py = bw * pad, bh * pad
    a, b = max(0, int(x1 * w - px)), max(0, int(y1 * h - py))
    c, d = min(w, int(x2 * w + px)), min(h, int(y2 * h + py))
    return img[b:d, a:c]


def _jpeg(img, height=200, quality=80):
    import cv2

    h, w = img.shape[:2]
    if h > height:
        img = cv2.resize(img, (max(1, round(w * height / h)), height), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else b""


# ---- the index ----------------------------------------------------------------------------------

class ClipSearch:
    def __init__(self, hub, model=None):
        self.hub = hub
        self.config = hub.config
        self.config.data["search"] = clean_settings(self.config.data.get("search") or {})
        self.model = model or ClipModel()
        self._db = None
        self._db_lock = threading.RLock()
        self._queue = queue.Queue()
        self._queued = set()
        self._stop = threading.Event()
        self._events = None
        self._matrix = None      # (rows, ids, clip ids) kept in memory between searches
        self.busy = None
        self.last_error = ""

    @property
    def settings(self):
        return self.config.data["search"]

    @property
    def folder(self):
        return os.path.join(self.hub.storage.root, FOLDER)

    @property
    def available(self):
        return self.model.available

    # ---- database ----

    def db(self):
        with self._db_lock:
            if self._db is None:
                os.makedirs(self.folder, exist_ok=True)
                self._db = sqlite3.connect(os.path.join(self.folder, "index.db"), check_same_thread=False)
                self._db.executescript("""
                    CREATE TABLE IF NOT EXISTS clips (id TEXT PRIMARY KEY, camera TEXT, start TEXT,
                        version INTEGER, items INTEGER, done TEXT);
                    CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY AUTOINCREMENT, clip TEXT,
                        kind TEXT, at REAL, box TEXT, emb BLOB, crop BLOB);
                    CREATE INDEX IF NOT EXISTS items_clip ON items(clip);
                """)
                self._db.commit()
            return self._db

    def is_indexed(self, clip_id):
        with self._db_lock:
            row = self.db().execute("SELECT version FROM clips WHERE id=?", (clip_id,)).fetchone()
        return bool(row) and row[0] == VERSION

    def forget(self, clip_ids):
        with self._db_lock:
            db = self.db()
            for cid in clip_ids:
                db.execute("DELETE FROM items WHERE clip=?", (cid,))
                db.execute("DELETE FROM clips WHERE id=?", (cid,))
            db.commit()
            self._matrix = None

    def counts(self):
        with self._db_lock:
            db = self.db()
            n = db.execute("SELECT COUNT(*) FROM clips WHERE version=?", (VERSION,)).fetchone()[0]
            first = db.execute("SELECT MIN(start) FROM clips").fetchone()[0]
        return {"indexed": n, "since": first}

    # ---- background ----

    def start(self):
        self._events = self.hub.events.subscribe()
        threading.Thread(target=self._work, name="search-index", daemon=True).start()

    def stop(self):
        self._stop.set()
        if self._events is not None:
            self.hub.events.unsubscribe(self._events)

    def add(self, clip_id):
        if clip_id and clip_id not in self._queued:
            self._queued.add(clip_id)
            self._queue.put(clip_id)

    @property
    def pending(self):
        return len(self._queued)

    def _drain_events(self):
        while self._events is not None:
            try:
                e = self._events.get_nowait()
            except queue.Empty:
                return
            if e.get("type") == "clip_saved" and e.get("clip"):
                self.add(e["clip"])

    def _work(self):
        quiet.background_thread()
        # Wait a little first, so the cameras are up before the model loads.
        if self._stop.wait(90):
            return
        next_backfill = 0.0
        while not self._stop.is_set():
            try:
                self._drain_events()
                if not self.settings["enabled"] or not self.available:
                    self._stop.wait(30)
                    continue
                if time.monotonic() >= next_backfill and self._queue.empty():
                    self.backfill()
                    self.tidy()
                    next_backfill = time.monotonic() + 6 * 3600
                try:
                    clip_id = self._queue.get(timeout=5)
                except queue.Empty:
                    continue
                if self.is_indexed(clip_id):
                    self._queued.discard(clip_id)
                    continue
                quiet.wait_until_quiet(self.hub, self._stop, "search indexing")
                try:
                    self.index_clip(clip_id)
                except Exception as e:
                    log.warning("Couldn't index %s for search: %s", clip_id, e)
                    self.last_error = str(e)
                finally:
                    self._queued.discard(clip_id)
                    self.busy = None
                # Give the PC a breather between recordings while catching up.
                self._stop.wait(0.5)
            except Exception:
                log.exception("Search indexing failed")
                self._stop.wait(30)

    def backfill(self, today=None):
        """Queues recordings from the last few days that aren't in the index yet, newest first."""
        days = self.settings["backfill_days"]
        today = today or datetime.date.today()
        added = 0
        for d in self.hub.storage.days():
            if days and d["date"] < (today - datetime.timedelta(days=days)).isoformat():
                continue
            for c in self.hub.storage.clips(d["date"]):
                if not self.is_indexed(c["id"]):
                    self.add(c["id"])
                    added += 1
        if added:
            log.info("Search: %d recording(s) to look through", added)
        return added

    def tidy(self):
        """Forgets recordings that have been deleted."""
        with self._db_lock:
            ids = [r[0] for r in self.db().execute("SELECT id FROM clips")]
        gone = []
        for cid in ids:
            base = self.hub.storage.clip_base(cid)
            if not base or not os.path.isfile(base + ".mp4"):
                gone.append(cid)
        if gone:
            self.forget(gone)
        return len(gone)

    # ---- indexing one recording ----

    def index_clip(self, clip_id):
        self._queued.discard(clip_id)
        base = self.hub.storage.clip_base(clip_id)
        if not base or not os.path.isfile(base + ".mp4"):
            self.forget([clip_id])
            return 0
        self.busy = clip_id
        meta = self.hub.storage.clip_meta(clip_id) or {}
        pics = clip_pictures(base + ".mp4")
        if not pics and os.path.isfile(base + ".jpg"):
            import cv2
            img = cv2.imread(base + ".jpg")
            if img is not None:
                pics = [(0.0, img)]
        imgs, rows = [], []
        crops = 0
        det = getattr(self.hub, "detector", None)
        for at, frame in pics:
            imgs.append(frame)
            rows.append(("scene", at, None, frame))
            found = []
            if det is not None and getattr(det, "available", False):
                try:
                    found = det.detect_objects(frame, 0.4, 0.45)
                except Exception:
                    found = []
            found.sort(key=lambda f: -f[1])
            for kind, conf, box in found:
                if crops >= MAX_CROPS:
                    break
                crop = crop_box(frame, box)
                if crop is None:
                    continue
                imgs.append(crop)
                rows.append((kind, at, box, crop))
                crops += 1
        embs = self.model.images(imgs) if imgs else np.zeros((0, 512), np.float32)
        cam = clip_id.rsplit("_", 2)[0]
        start = meta.get("start") or ""
        with self._db_lock:
            db = self.db()
            db.execute("DELETE FROM items WHERE clip=?", (clip_id,))
            for (kind, at, box, img), emb in zip(rows, embs):
                db.execute("INSERT INTO items (clip, kind, at, box, emb, crop) VALUES (?,?,?,?,?,?)",
                           (clip_id, kind, round(float(at), 2), json.dumps(box) if box else None,
                            emb.astype(np.float16).tobytes(), _jpeg(img, 240 if kind == "scene" else 200)))
            db.execute("INSERT OR REPLACE INTO clips (id, camera, start, version, items, done) VALUES (?,?,?,?,?,?)",
                       (clip_id, cam, start, VERSION, len(rows),
                        datetime.datetime.now().isoformat(timespec="seconds")))
            db.commit()
            self._matrix = None
        return len(rows)

    # ---- searching ----

    def _load_matrix(self):
        with self._db_lock:
            if self._matrix is None:
                rows = self.db().execute(
                    "SELECT items.id, items.clip, items.emb, clips.start, clips.camera FROM items "
                    "JOIN clips ON clips.id = items.clip").fetchall()
                if rows:
                    m = np.stack([np.frombuffer(r[2], np.float16) for r in rows]).astype(np.float32)
                else:
                    m = np.zeros((0, 512), np.float32)
                self._matrix = (m, [r[0] for r in rows], [r[1] for r in rows], [r[3] or "" for r in rows],
                                [r[4] for r in rows])
            return self._matrix

    def search(self, words, days=30, camera=None, limit=40, today=None):
        words = re.sub(r"\s+", " ", str(words or "")).strip()[:120]
        if not words:
            return []
        q = self.model.text(words)
        m, item_ids, clip_ids, starts, cams = self._load_matrix()
        if not len(item_ids):
            return []
        scores = m @ q
        since = ""
        if days:
            since = ((today or datetime.date.today()) - datetime.timedelta(days=int(days))).isoformat()
        best = {}
        for i in np.argsort(-scores):
            s = float(scores[i])
            if s < MIN_SCORE:
                break
            cid = clip_ids[i]
            if cid in best or (camera and cams[i] != camera) or (since and starts[i] and starts[i][:10] < since):
                continue
            best[cid] = (s, item_ids[i])
            if len(best) >= limit * 2:
                break
        if not best:
            return []
        top = max(s for s, _ in best.values())
        # Keep the clear matches: those close to the best one.
        keep = [(cid, s, item) for cid, (s, item) in best.items() if s >= top - 0.05]
        keep.sort(key=lambda x: -x[1])
        out = []
        with self._db_lock:
            db = self.db()
            for cid, s, item in keep[:limit]:
                base = self.hub.storage.clip_base(cid)
                if not base or not os.path.isfile(base + ".mp4"):
                    continue
                kind, at = db.execute("SELECT kind, at FROM items WHERE id=?", (item,)).fetchone()
                meta = self.hub.storage.clip_meta(cid) or {}
                out.append({"id": cid, "camera": cid.rsplit("_", 2)[0], "start": meta.get("start") or "",
                            "duration": meta.get("duration"), "person": bool(meta.get("person")),
                            "score": round(s, 3), "match": match_label(s, top), "item": item,
                            "kind": kind, "at": at})
        return out

    def crop(self, item_id):
        with self._db_lock:
            row = self.db().execute("SELECT crop FROM items WHERE id=?", (int(item_id),)).fetchone()
        return row[0] if row and row[0] else None

    def status(self):
        out = {"settings": self.settings, "available": self.available, "error": self.model.error,
               "pending": self.pending, "busy": self.busy, "last_error": self.last_error}
        try:
            out.update(self.counts())
        except sqlite3.Error as e:
            out["error"] = str(e)
        return out


def match_label(score, top):
    """How sure to call a result, in plain words."""
    if score >= 0.27 and score >= top - 0.015:
        return "Good match"
    if score >= 0.24:
        return "Likely"
    return "Possible"


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request
    from fastapi.responses import Response

    cs = hub.search

    @app.get("/api/search")
    async def search(q: str = "", days: int = 30, camera: str = None):
        # Recordings whose one-line caption says it (captions.py) come first, then the ones that
        # look like it. Either works without the other.
        from . import captions as capmod
        caps = getattr(hub, "captions", None)
        caps_on = caps is not None and caps.settings["enabled"]
        if not cs.settings["enabled"] and not caps_on:
            raise HTTPException(409, "Search by description is switched off in Settings")
        if not cs.available and not caps_on:
            raise HTTPException(503, cs.model.error or "The search model isn't installed on this PC")
        try:
            results, _ = await asyncio.to_thread(capmod.find_all, hub, q, max(0, min(365, days)), camera or None)
        except RuntimeError as e:
            raise HTTPException(503, str(e))
        st = cs.status()
        return {"q": q, "results": results, "indexed": st.get("indexed", 0), "pending": st["pending"]}

    @app.get("/api/search/status")
    def search_status():
        return cs.status()

    @app.put("/api/search/settings")
    async def put_search_settings(request: Request):
        body = await request.json()
        merged = dict(cs.settings)
        merged.update(body or {})
        hub.config.data["search"] = clean_settings(merged)
        hub.config.save()
        return hub.config.data["search"]

    @app.post("/api/search/catch-up")
    def search_catch_up():
        return {"queued": cs.backfill()}

    @app.get("/api/search/items/{item_id}.jpg")
    def search_crop(item_id: int):
        data = cs.crop(item_id)
        if not data:
            raise HTTPException(404, "Not found")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
