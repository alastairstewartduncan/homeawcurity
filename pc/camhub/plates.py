"""Reading number plates, on this PC.

Two models made for number plates (both MIT licensed, ONNX files in pc/models, run with ONNX
Runtime):
- A YOLOv9 plate finder (open-image-models, yolo-v9-t-640-license-plates-end2end.onnx, 8 MB)
  finds the plate on a vehicle, front or back, near or far, straight or at an angle.
- A plate reader (fast-plate-ocr's CCT-S v2 global model, cct_s_v2_global.onnx, 5 MB) reads
  the whole plate at once. It was trained on plates from 65 countries, the UK among them, so
  it knows plate fonts, and says how sure it is of each character.

In the dark each plate is also read from a brightened copy, and at night (when the plate glows
white in the camera's infrared light) from a copy with the glare toned down (nightvision.py);
the surest reading wins.

If those files are missing, the older general text models from the OpenCV model zoo are used:
- PP-OCRv3 (text_detection_en_ppocrv3_2023may.onnx, 2.4 MB) finds writing in the picture of a
  vehicle that has stopped.
- CRNN (text_recognition_CRNN_EN_2022oct_int8.onnx, 16 MB) reads each piece of writing it found.
They're also tried when the plate finder finds no plate.

What was read is then checked against the shapes UK plates come in (AB12 CDE, A123 BCD,
ABC 123D, and older or private ones), so badges, stickers and van signwriting don't count.
Characters the reader often mixes up on plates (0 and O, 1 and I, 5 and S, 8 and B, 2 and Z)
are put right using where letters and numbers go on a plate.

Nothing leaves the PC.
"""
import logging
import os
import re

import cv2
import numpy as np

from . import nightvision
from .detector import MODEL_DIR

log = logging.getLogger("camhub.plates")

TEXT_DETECT = os.path.join(MODEL_DIR, "text_detection_en_ppocrv3_2023may.onnx")
TEXT_READ = os.path.join(MODEL_DIR, "text_recognition_CRNN_EN_2022oct_int8.onnx")
PLATE_FIND = os.path.join(MODEL_DIR, "yolo-v9-t-640-license-plates-end2end.onnx")
PLATE_READ = os.path.join(MODEL_DIR, "cct_s_v2_global.onnx")

FIND_SIZE = 640
FIND_SURE = 0.2         # how sure the plate finder must be (the reader and plate shapes check the rest)
OCR_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_"     # "_" fills the unused places
OCR_SIZE = (128, 64)    # width x height the plate reader takes

CHARSET = "0123456789abcdefghijklmnopqrstuvwxyz"
READ_SIZE = (100, 32)

# Letters (L) and numbers (N) of the UK plate shapes, newest first.
UK_SHAPES = [
    "LLNNLLL",   # AB12 CDE (2001 on)
    "LNNNLLL",   # A123 BCD (1983 to 2001)
    "LNNLLL", "LNLLL",
    "LLLNNNL",   # ABC 123D (1963 to 1983)
    "LLLNNL", "LLLNL",
    "LLLNNN", "LLLNN", "LLLN",   # dateless
    "NNNLLL", "NNLLL", "NLLL",
    "NNNNLL", "NNNNL", "NNNLL", "NNLL",
    "LLNNNN", "LNNNN", "LLNNN",  # Northern Ireland and older dateless
]
TO_LETTER = {"0": "O", "1": "I", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
TO_NUMBER = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "G": "6", "B": "8", "T": "7"}
# How much each fix makes a reading less sure: O and 0 look the same on a plate, B and 8
# nearly, 1 and I less so.
FIX_COST = {"0": 0.08, "O": 0.08, "8": 0.1, "B": 0.1, "5": 0.15, "S": 0.15}
OTHER_FIX = 0.25


def clean(text):
    """Just the letters and numbers, in capitals: how plates are stored and searched."""
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def pretty(plate):
    """AB12CDE -> AB12 CDE, the way plates are written."""
    p = clean(plate)
    if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z]{3}", p):
        return f"{p[:4]} {p[4:]}"
    if re.fullmatch(r"[A-Z]\d{1,3}[A-Z]{3}", p):
        return f"{p[:-3]} {p[-3:]}"
    if re.fullmatch(r"[A-Z]{3}\d{1,3}[A-Z]", p):
        return f"{p[:3]} {p[3:]}"
    m = re.fullmatch(r"([A-Z]+)(\d+)", p) or re.fullmatch(r"(\d+)([A-Z]+)", p)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return p


def _fit(text, shape):
    """The text made to fit a plate shape, or None if it can't."""
    if len(text) != len(shape):
        return None
    out = []
    fixes = 0
    cost = 0.0
    for ch, want in zip(text, shape):
        if want == "L":
            if ch.isalpha():
                out.append(ch)
                continue
            if ch not in TO_LETTER:
                return None
            out.append(TO_LETTER[ch])
        else:
            if ch.isdigit():
                out.append(ch)
                continue
            if ch not in TO_NUMBER:
                return None
            out.append(TO_NUMBER[ch])
        fixes += 1
        cost += FIX_COST.get(ch, OTHER_FIX)
    # A plate needs a letter as read. It needs a number as read too, except the newest shape
    # (AB12 CDE) with its two numbers misread as letters (LO05 read as LOOS).
    if not any(c.isalpha() for c in text):
        return None
    if not any(c.isdigit() for c in text) and not (shape == UK_SHAPES[0] and fixes <= 2):
        return None
    return "".join(out), fixes, cost


def as_plate(text):
    """(plate, how sure 0 to 1) if the text could be a UK plate, else (None, 0)."""
    t = clean(text)
    best = None
    for i, shape in enumerate(UK_SHAPES):
        r = _fit(t, shape)
        if r is None:
            continue
        plate, fixes, cost = r
        # The newest shape is by far the most common now (older plates are over 25 years old),
        # so a reading that fits it with a likely fix beats an old shape as read.
        score = max(0.1, (1.0 if i == 0 else 0.8 - 0.02 * i) - cost)
        if best is None or score > best[1]:
            best = (plate, score)
    return best if best else (None, 0.0)


def similar(a, b):
    """How alike two plates are, 0 to 1, allowing for a misread character or two."""
    a, b = clean(a), clean(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # Edit distance.
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return max(0.0, 1.0 - prev[-1] / max(len(a), len(b)))


def _session(path):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    return ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])


class PlateFinder:
    """YOLOv9 trained to find number plates. find(img) -> [(x1, y1, x2, y2, sure)] in pixels."""

    def __init__(self, path):
        self.sess = _session(path)
        self.input = self.sess.get_inputs()[0].name

    def find(self, img, sure=FIND_SURE):
        h, w = img.shape[:2]
        r = min(FIND_SIZE / h, FIND_SIZE / w)
        nw, nh = int(round(w * r)), int(round(h * r))
        im = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR) if (nw, nh) != (w, h) else img
        dw, dh = (FIND_SIZE - nw) / 2, (FIND_SIZE - nh) / 2
        top, left = int(round(dh - 0.1)), int(round(dw - 0.1))
        im = cv2.copyMakeBorder(im, top, FIND_SIZE - nh - top, left, FIND_SIZE - nw - left,
                                cv2.BORDER_CONSTANT, value=(114, 114, 114))
        blob = (im[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0)
        try:
            out = self.sess.run(None, {self.input: np.ascontiguousarray(blob)})[0]
        except Exception:       # no plate at all can upset the model's own box sorting
            return []
        found = []
        for row in np.asarray(out).reshape(-1, 7):
            score = float(row[6])
            if score < sure:
                continue
            x1, y1, x2, y2 = ((row[1] - dw) / r, (row[2] - dh) / r, (row[3] - dw) / r, (row[4] - dh) / r)
            x1, y1, x2, y2 = max(0.0, x1), max(0.0, y1), min(float(w), x2), min(float(h), y2)
            if x2 - x1 >= 8 and y2 - y1 >= 4:
                found.append((x1, y1, x2, y2, score))
        return sorted(found, key=lambda b: -b[4])


class PlateOCR:
    """fast-plate-ocr: reads a whole plate picture at once. read(crop) -> (text, how sure)."""

    def __init__(self, path):
        self.sess = _session(path)
        self.input = self.sess.get_inputs()[0].name

    def read(self, crop):
        img = cv2.resize(crop, OCR_SIZE, interpolation=cv2.INTER_LINEAR)
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        out = self.sess.run(None, {self.input: np.ascontiguousarray(img[:, :, ::-1][None])})[0][0]
        idx = out.argmax(axis=-1)
        probs = out.max(axis=-1)
        text, confs = [], []
        for i, p in zip(idx, probs):
            ch = OCR_ALPHABET[int(i)]
            if ch == "_":
                continue
            text.append(ch)
            confs.append(float(p))
        if not text:
            return "", 0.0
        # The weakest character counts as much as the rest together: one unsure character is
        # enough to make the reading unsure.
        return "".join(text), 0.5 * float(np.mean(confs)) + 0.5 * min(confs)


def _variants(img):
    """The picture as it is, and as made better for reading in the dark (nightvision)."""
    out = [img]
    if nightvision.is_night(img) or nightvision.is_dark(img):
        out.append(nightvision.brighten(img))
    return out


def _plate_variants(crop, night):
    out = [crop]
    if night or nightvision.is_dark(crop):
        out.append(nightvision.brighten(crop))
    if night or nightvision.brightness(crop) > 170:
        out.append(nightvision.tame_glare(crop))   # glowing in the infrared
    return out


class PlateReader:
    def __init__(self, detect_path=TEXT_DETECT, read_path=TEXT_READ, find_path=PLATE_FIND, ocr_path=PLATE_READ):
        self.det = self.rec = None
        self.finder = self.ocr = None
        if find_path and ocr_path and os.path.isfile(find_path) and os.path.isfile(ocr_path):
            try:
                self.finder, self.ocr = PlateFinder(find_path), PlateOCR(ocr_path)
                log.info("Number plate finder and reader loaded")
            except Exception:
                log.exception("Couldn't load the number plate finder and reader")
                self.finder = self.ocr = None
        if not (os.path.isfile(detect_path) and os.path.isfile(read_path)):
            if self.finder is None:
                log.info("Number plate models not found, so plates won't be read")
            return
        try:
            self.det = cv2.dnn_TextDetectionModel_DB(detect_path)
            self.det.setBinaryThreshold(0.3)
            self.det.setPolygonThreshold(0.5)
            self.det.setMaxCandidates(40)
            self.det.setUnclipRatio(2.0)
            self.rec = cv2.dnn.readNet(read_path)
        except cv2.error:
            log.exception("Couldn't load the number plate models")
            self.det = self.rec = None

    @property
    def available(self):
        return self.finder is not None or (self.det is not None and self.rec is not None)

    @property
    def name(self):
        if self.finder is not None:
            return "YOLOv9 plate finder + CCT plate reader"
        return "PP-OCR text reader" if self.available else None

    def read(self, img):
        """The number plate in a picture of a vehicle: {"plate", "sure", "box"} or None.
        box is (x1, y1, x2, y2) in pixels of img."""
        if not self.available or img is None or img.size == 0:
            return None
        if self.finder is not None:
            found = self._read_plates(img)
            if found is not None or self.det is None:
                return found
        best = None
        for pic in _variants(img):
            found = self._read_text(pic)
            if found and (best is None or found["sure"] > best["sure"]):
                best = found
        return best

    # ---- the plate finder and reader ----

    def _read_plates(self, img):
        night = nightvision.is_night(img)
        best = None
        H, W = img.shape[:2]
        for pic in _variants(img):
            for x1, y1, x2, y2, found_sure in self.finder.find(pic)[:3]:
                # A little room round the plate, as the reader was trained on.
                mx, my = (x2 - x1) * 0.04, (y2 - y1) * 0.1
                a, b = int(max(0, x1 - mx)), int(max(0, y1 - my))
                c, d = int(min(W, x2 + mx)), int(min(H, y2 + my))
                crop = img[b:d, a:c]
                if crop.size == 0:
                    continue
                for v in _plate_variants(crop, night):
                    text, conf = self.ocr.read(v)
                    plate, shape_score = as_plate(text)
                    if not plate:
                        continue
                    score = conf * shape_score * (0.85 + 0.15 * min(1.0, found_sure / 0.6))
                    if conf < 0.4 or score < 0.3:
                        continue
                    if best is None or score > best[1]:
                        best = (plate, score, (float(x1), float(y1), float(x2), float(y2)))
            if best is not None and best[1] >= 0.8:
                break       # clear enough as it is: no need for the brightened copy
        if best is None:
            return None
        return {"plate": best[0], "sure": round(best[1], 3), "box": best[2]}

    # ---- the older general text models ----

    def _texts(self, img):
        """[(quad, text, confidence)] for each bit of writing found."""
        h, w = img.shape[:2]
        scale = min(1.0, 960 / max(h, w))
        if max(h, w) * scale < 320:
            scale = 320 / max(h, w)   # small vehicle crops are made bigger so the writing shows
        W = max(32, int(round(w * scale / 32)) * 32)
        H = max(32, int(round(h * scale / 32)) * 32)
        self.det.setInputParams(1.0 / 255.0, (W, H), (122.67891434, 116.66876762, 104.00698793))
        try:
            quads, _ = self.det.detect(img)
        except cv2.error:
            return []
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        target = np.float32([[0, READ_SIZE[1] - 1], [0, 0], [READ_SIZE[0] - 1, 0],
                             [READ_SIZE[0] - 1, READ_SIZE[1] - 1]])
        out = []
        for q in quads:
            q = np.float32(q).reshape(4, 2)
            if self.ocr is not None:
                # The plate reader reads plate fonts far better than the general text reader.
                tw = int(max(np.linalg.norm(q[2] - q[1]), np.linalg.norm(q[3] - q[0])))
                th = int(max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3])))
                if tw < 8 or th < 4:
                    continue
                dst = np.float32([[0, th - 1], [0, 0], [tw - 1, 0], [tw - 1, th - 1]])
                crop = cv2.warpPerspective(img, cv2.getPerspectiveTransform(q, dst), (tw, th))
                text, conf = self.ocr.read(crop)
                if text:
                    out.append((q, text, conf))
                continue
            m = cv2.getPerspectiveTransform(q, target)
            crop = cv2.warpPerspective(gray, m, READ_SIZE)
            text, conf = self._read(crop)
            if text:
                out.append((q, text, conf))
        return out

    def _read(self, crop):
        blob = cv2.dnn.blobFromImage(crop, 1 / 127.5, READ_SIZE, 127.5)
        self.rec.setInput(blob)
        out = self.rec.forward()            # [steps, 1, 37]
        probs = out[:, 0, :]
        e = np.exp(probs - probs.max(axis=1, keepdims=True))
        probs = e / e.sum(axis=1, keepdims=True)
        idx = probs.argmax(axis=1)
        text, confs, last = [], [], 0
        for i, c in enumerate(idx):
            if c != 0 and c != last:
                text.append(CHARSET[c - 1])
                confs.append(float(probs[i, c]))
            last = c
        if not text:
            return "", 0.0
        return "".join(text).upper(), float(np.mean(confs))

    def _read_text(self, img):
        texts = self._texts(img)
        if not texts:
            return None
        cands = []
        for q, t, c in texts:
            cands.append((t, c, [q]))
        # Plates are often found as two pieces ("AB12" and "CDE"): try neighbours together.
        for i, (qa, ta, ca) in enumerate(texts):
            for qb, tb, cb in texts[i + 1:]:
                (qa2, ta2), (qb2, tb2) = sorted([(qa, ta), (qb, tb)], key=lambda x: x[0][:, 0].min())
                ha = qa2[:, 1].max() - qa2[:, 1].min()
                hb = qb2[:, 1].max() - qb2[:, 1].min()
                if ha <= 0 or hb <= 0 or max(ha, hb) / min(ha, hb) > 1.5:
                    continue
                if abs(qa2[:, 1].mean() - qb2[:, 1].mean()) > 0.5 * max(ha, hb):
                    continue
                gap = qb2[:, 0].min() - qa2[:, 0].max()
                if -0.5 * ha <= gap <= 2.0 * max(ha, hb):
                    cands.append((ta2 + tb2, min(ca, cb), [qa2, qb2]))
        best = None
        for text, conf, quads in cands:
            plate, shape_score = as_plate(text)
            if not plate:
                continue
            score = conf * shape_score
            if conf < 0.4 or score < 0.3:
                continue
            if best is None or score > best[1]:
                pts = np.concatenate(quads)
                box = (float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max()))
                best = (plate, score, box)
        if best is None:
            return None
        return {"plate": best[0], "sure": round(best[1], 3), "box": best[2]}
