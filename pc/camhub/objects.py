"""A second, sharper look at things: the YOLOX object model (80 everyday kinds of thing).

The person detector (detector.py) is quick but only knows a few things. This model is used,
on this PC, for a closer look when it matters:
- what animal it is (cat, dog, bird, horse, sheep, cow, bear), for the wildlife log, and
  whether a "person" is really an animal;
- whether someone is carrying a knife, a bat or scissors (behaviour.py, at night).

Model: object_detection_yolox_2022nov.onnx from the OpenCV model zoo (Apache 2.0), downloaded
with the other models into pc/models/. Without it, everything still works, just without
the closer look. Runs with onnxruntime (already used for the face model), on the CPU.
"""
import logging
import os
import threading

import cv2
import numpy as np

log = logging.getLogger("camhub.objects")

MODEL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")
MODEL = os.path.join(MODEL_DIR, "object_detection_yolox_2022nov.onnx")
SIZE = 640

COCO = ("person bicycle car motorcycle airplane bus train truck boat traffic_light fire_hydrant "
        "stop_sign parking_meter bench bird cat dog horse sheep cow elephant bear zebra giraffe "
        "backpack umbrella handbag tie suitcase frisbee skis snowboard sports_ball kite baseball_bat "
        "baseball_glove skateboard surfboard tennis_racket bottle wine_glass cup fork knife spoon bowl "
        "banana apple sandwich orange broccoli carrot hot_dog pizza donut cake chair couch potted_plant "
        "bed dining_table toilet tv laptop mouse remote keyboard cell_phone microwave oven toaster sink "
        "refrigerator book clock vase scissors teddy_bear hair_drier toothbrush").split()
NAMES = [n.replace("_", " ") for n in COCO]
ANIMALS = {"bird", "cat", "dog", "horse", "sheep", "cow", "bear"}
# Things that, carried at night, look like a tool or a weapon. (The model knows no crowbars or
# screwdrivers, but a bar or long tool is often taken for a bat, and a blade for a knife.)
TOOLS = {"knife", "baseball bat", "scissors"}


class ObjectFinder:
    def __init__(self, path=MODEL):
        self._sess = None
        self._input = None
        self._lock = threading.Lock()
        self._tried = False
        self.path = path
        self._grid = None

    def _load(self):
        if self._tried:
            return self._sess is not None
        self._tried = True
        if not os.path.exists(self.path):
            log.info("Object model not found (%s): no closer look at animals and tools", self.path)
            return False
        try:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            self._sess = ort.InferenceSession(self.path, opts, providers=["CPUExecutionProvider"])
            self._input = self._sess.get_inputs()[0].name
            self._grid = _grid(SIZE)
            log.info("Object model loaded")
        except Exception as e:     # a broken download, or onnxruntime missing
            log.warning("Couldn't load the object model: %s", e)
            self._sess = None
        return self._sess is not None

    @property
    def available(self):
        return self._load()

    def find(self, img, min_conf=0.35, wanted=None):
        """Everything it sees: [(name, confidence, (x1, y1, x2, y2))], coordinates 0 to 1 of img.
        wanted: only these names."""
        if img is None or img.size == 0 or not self._load():
            return []
        h, w = img.shape[:2]
        scale = min(SIZE / w, SIZE / h)
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        canvas = np.full((SIZE, SIZE, 3), 114, np.uint8)
        canvas[:nh, :nw] = cv2.resize(img, (nw, nh))
        blob = canvas.transpose(2, 0, 1)[None].astype(np.float32)
        with self._lock:
            out = self._sess.run(None, {self._input: blob})[0][0]
        grid, strides = self._grid
        xy = (out[:, :2] + grid) * strides
        wh = np.exp(np.clip(out[:, 2:4], -10, 10)) * strides
        scores = out[:, 5:] * out[:, 4:5]
        cls = scores.argmax(1)
        conf = scores[np.arange(len(cls)), cls]
        keep = conf >= min_conf
        if not keep.any():
            return []
        xy, wh, cls, conf = xy[keep], wh[keep], cls[keep], conf[keep]
        boxes = np.concatenate([xy - wh / 2, wh], 1) / scale
        found = []
        for c in np.unique(cls):
            name = NAMES[int(c)]
            if wanted is not None and name not in wanted:
                continue
            idx = np.where(cls == c)[0]
            picked = cv2.dnn.NMSBoxes(boxes[idx].tolist(), conf[idx].tolist(), min_conf, 0.45)
            for i in np.array(picked).reshape(-1):
                x, y, bw, bh = boxes[idx[i]]
                x1, y1 = max(0.0, float(x) / w), max(0.0, float(y) / h)
                x2, y2 = min(1.0, float(x + bw) / w), min(1.0, float(y + bh) / h)
                if x2 > x1 and y2 > y1:
                    found.append((name, float(conf[idx[i]]), (x1, y1, x2, y2)))
        found.sort(key=lambda f: -f[1])
        return found

    def find_near(self, frame, box, pad=0.35, min_conf=0.35, wanted=None):
        """Looks closely at the part of frame around box (0-1 coordinates), with some room
        around it. Returns finds in coordinates of the whole frame."""
        if frame is None or frame.size == 0:
            return []
        H, W = frame.shape[:2]
        x1, y1, x2, y2 = box
        bw, bh = x2 - x1, y2 - y1
        cx1, cy1 = max(0.0, x1 - bw * pad), max(0.0, y1 - bh * pad)
        cx2, cy2 = min(1.0, x2 + bw * pad), min(1.0, y2 + bh * pad)
        px1, py1, px2, py2 = int(cx1 * W), int(cy1 * H), int(cx2 * W), int(cy2 * H)
        if px2 - px1 < 16 or py2 - py1 < 16:
            return []
        crop = frame[py1:py2, px1:px2]
        cw, ch = cx2 - cx1, cy2 - cy1
        return [(n, c, (cx1 + a * cw, cy1 + b * ch, cx1 + d * cw, cy1 + e * ch))
                for n, c, (a, b, d, e) in self.find(crop, min_conf, wanted)]



_shared = None
_shared_lock = threading.Lock()


def shared():
    """One ObjectFinder for the whole program (person detection, the wildlife log and the smart
    rules all use it), so the model is in memory once."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = ObjectFinder()
        return _shared


def _grid(size):
    grids, strides = [], []
    for s in (8, 16, 32):
        n = size // s
        xv, yv = np.meshgrid(np.arange(n), np.arange(n))
        grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
        strides.append(np.full((n * n, 1), s))
    return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)
