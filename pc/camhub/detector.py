"""Person detection with OpenCV's DNN module and the MobileNet-SSD model.

The model files are downloaded by the install script into pc/models/.
Runs on the CPU and only when motion has been seen, so the load stays small.
"""
import logging
import os
import threading
import time

import cv2
import numpy as np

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


class PersonDetector:
    def __init__(self):
        self._net = None
        self._lock = threading.Lock()
        if os.path.exists(PROTO) and os.path.exists(WEIGHTS):
            try:
                self._net = cv2.dnn.readNetFromCaffe(PROTO, WEIGHTS)
                log.info("Person detection model loaded")
            except cv2.error as e:
                log.error("Could not load the person detection model: %s", e)
        else:
            log.warning("Person detection model not found in %s, so every motion will record", MODEL_DIR)

    @property
    def available(self):
        return self._net is not None

    def detect(self, frame, min_confidence=0.5):
        """Returns a list of (confidence, (x1, y1, x2, y2)) in 0-1 coordinates."""
        return [(c, box) for kind, c, box in self.detect_objects(frame, min_confidence, min_confidence)
                if kind == "person"]

    def detect_objects(self, frame, person_confidence=0.5, vehicle_confidence=0.5):
        """People and vehicles in one go: a list of (kind, confidence, (x1, y1, x2, y2)),
        kind "person" or "vehicle", coordinates from 0 to 1."""
        return [(kind, c, box) for kind, _, c, box in
                self.detect_all(frame, person_confidence, vehicle_confidence, None)]

    def detect_all(self, frame, person_confidence=0.5, vehicle_confidence=0.5, animal_confidence=0.45):
        """People, vehicles and animals: a list of (kind, label, confidence, box), kind "person",
        "vehicle" or "animal", label the animal ("cat", "dog", "bird"...) or the kind.
        animal_confidence None: no animals."""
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
