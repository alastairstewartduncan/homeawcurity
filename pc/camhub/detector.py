"""Person detection: finding people, vehicles and animals in the camera's picture.

The main model is YOLOX (objects.py, object_detection_yolox_2022nov.onnx), which sees people
far better than the old MobileNet-SSD: small, far away, partly hidden or side on. On OpenCV's
street test video it finds about 6 people a picture where MobileNet-SSD found 1. MobileNet-SSD
is kept as a fallback for when the YOLOX file is missing.

A second, closer look is taken at a small area of movement (focus) when the whole picture
showed nobody there, so people at the far end of the garden or path aren't missed.

The model files are downloaded by the install script into pc/models/.
Runs on the CPU and only when motion has been seen, so the load stays small.
"""
import logging
import os
import threading
import time

import cv2
import numpy as np

from . import objects as objmod
from . import perf

log = logging.getLogger("camhub.detector")

MODEL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")
PROTO = os.path.join(MODEL_DIR, "deploy.prototxt")
WEIGHTS = os.path.join(MODEL_DIR, "mobilenet_iter_73000.caffemodel")
PERSON_CLASS = 15
# Other things the same model knows that matter here: bus, car and motorbike.
VEHICLE_CLASSES = (6, 7, 14)
# And animals (the wildlife log, wildlife.py). It has no fox: foxes come out as a dog or a cat.
ANIMAL_CLASSES = {3: "bird", 8: "cat", 10: "cow", 12: "dog", 13: "horse", 17: "sheep"}

# YOLOX names (objects.py) and what they count as here.
YOLO_VEHICLES = {"car", "bus", "truck", "motorcycle"}
# YOLOX's scores run lower than MobileNet-SSD's for the same certainty, so the person setting
# (0.5 by default) is eased by this much for it. Doubtful finds are checked again (camera.py).
YOLO_EASE = 0.1
# A second look is only taken at movement smaller than this share of the picture.
FOCUS_MAX_AREA = 0.25
# A "person" box much wider than tall is a car, a bench or a hedge.
MAX_PERSON_WIDTH = 2.5


def _iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _overlaps(box, area):
    """Some of box lies inside area."""
    return box[0] < area[2] and box[2] > area[0] and box[1] < area[3] and box[3] > area[1]


class PersonDetector:
    def __init__(self, finder=None, use_yolo=True):
        self._finder = (finder if finder is not None else objmod.shared()) if use_yolo else None
        self._net = None
        self._lock = threading.Lock()
        self.cost = 0.0     # seconds a look takes, averaged (camera.py spaces looks out by it)
        if os.path.exists(PROTO) and os.path.exists(WEIGHTS):
            try:
                self._net = cv2.dnn.readNetFromCaffe(PROTO, WEIGHTS)
                log.info("Person detection model loaded")
            except cv2.error as e:
                log.error("Could not load the person detection model: %s", e)
        elif self._finder is not None and os.path.exists(getattr(self._finder, "path", "") or ""):
            log.info("MobileNet-SSD not found; person detection uses YOLOX")
        else:
            log.warning("Person detection model not found in %s, so every motion will record", MODEL_DIR)
        if self._net is not None and self._finder is not None and os.path.exists(getattr(self._finder, "path", "") or ""):
            log.info("Person detection uses YOLOX (MobileNet-SSD kept as a fallback)")

    @property
    def yolo(self):
        return self._finder is not None and self._finder.available

    @property
    def available(self):
        return self._net is not None or self.yolo

    @property
    def model(self):
        """The model in use, for Settings and the logs."""
        return "YOLOX" if self.yolo else "MobileNet-SSD" if self._net is not None else None

    def detect(self, frame, min_confidence=0.5):
        """Returns a list of (confidence, (x1, y1, x2, y2)) in 0-1 coordinates."""
        return [(c, box) for kind, c, box in self.detect_objects(frame, min_confidence, min_confidence)
                if kind == "person"]

    def detect_objects(self, frame, person_confidence=0.5, vehicle_confidence=0.5, focus=None):
        """People and vehicles in one go: a list of (kind, confidence, (x1, y1, x2, y2)),
        kind "person" or "vehicle", coordinates from 0 to 1."""
        return [(kind, c, box) for kind, _, c, box in
                self.detect_all(frame, person_confidence, vehicle_confidence, None, focus)]

    def detect_all(self, frame, person_confidence=0.5, vehicle_confidence=0.5, animal_confidence=0.45,
                   focus=None):
        """People, vehicles and animals: a list of (kind, label, confidence, box), kind "person",
        "vehicle" or "animal", label the animal ("cat", "dog", "bird"...) or the kind.
        animal_confidence None: no animals. focus: where something small moved (0-1 box): if
        the whole picture shows nobody there, that part is looked at again, enlarged."""
        if frame is None or frame.size == 0:
            return []
        if self.yolo:
            return self._yolo_all(frame, person_confidence, vehicle_confidence, animal_confidence, focus)
        return self._ssd_all(frame, person_confidence, vehicle_confidence, animal_confidence)

    def _yolo_all(self, frame, pc, vc, ac, focus):
        need_p = max(0.25, pc - YOLO_EASE)
        low = min(need_p, vc, ac if ac is not None else 1.0)
        t0 = time.perf_counter()
        found = self._sort_yolo(self._finder.find(frame, low), need_p, vc, ac)
        if focus is not None:
            x1, y1, x2, y2 = focus
            if (x2 - x1) * (y2 - y1) < FOCUS_MAX_AREA and not any(
                    k == "person" and _overlaps(b, focus) for k, _, _, b in found):
                for f in self._sort_yolo(self._finder.find_near(frame, focus, pad=0.5, min_conf=low),
                                         need_p, vc, ac):
                    if not any(f[0] == g[0] and _iou(f[3], g[3]) > 0.4 for g in found):
                        found.append(f)
        took = time.perf_counter() - t0
        perf.note_detect(took)
        self.cost = took if not self.cost else 0.8 * self.cost + 0.2 * took
        h, w = frame.shape[:2]
        return [f for f in found if f[0] != "person" or _shape_ok(f[3], w, h)]

    @staticmethod
    def _sort_yolo(finds, pc, vc, ac):
        out = []
        for name, conf, box in finds:
            if name == "person":
                kind, need = "person", pc
            elif name in YOLO_VEHICLES:
                kind, need = "vehicle", vc
            elif name in objmod.ANIMALS and ac is not None:
                kind, need = "animal", ac
            else:
                continue
            if conf >= need:
                out.append((kind, name if kind == "animal" else kind, conf, box))
        return out

    def _ssd_all(self, frame, person_confidence, vehicle_confidence, animal_confidence):
        if self._net is None:
            return []
        blob = cv2.dnn.blobFromImage(cv2.resize(frame, (300, 300)), 0.007843, (300, 300), 127.5)
        with self._lock:
            t0 = time.perf_counter()
            self._net.setInput(blob)
            out = self._net.forward()
            perf.note_detect(time.perf_counter() - t0)
        found = []
        for i in range(out.shape[2]):
            cls = int(out[0, 0, i, 1])
            conf = float(out[0, 0, i, 2])
            label = None
            if cls == PERSON_CLASS:
                kind, need = "person", person_confidence
            elif cls in VEHICLE_CLASSES:
                kind, need = "vehicle", vehicle_confidence
            elif cls in ANIMAL_CLASSES and animal_confidence is not None:
                kind, need, label = "animal", animal_confidence, ANIMAL_CLASSES[cls]
            else:
                continue
            if conf < need:
                continue
            x1, y1, x2, y2 = (float(v) for v in np.clip(out[0, 0, i, 3:7], 0, 1))
            if x2 - x1 <= 0 or y2 - y1 <= 0:
                continue
            found.append((kind, label or kind, conf, (x1, y1, x2, y2)))
        return found


def _shape_ok(box, w, h):
    bw, bh = (box[2] - box[0]) * w, (box[3] - box[1]) * h
    return bh > 0 and bw / bh <= MAX_PERSON_WIDTH
