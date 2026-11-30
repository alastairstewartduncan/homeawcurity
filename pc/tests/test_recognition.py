"""Better face, number plate and night recognition: the ArcFace face model (and moving saved
faces over to it), the plate finder and reader, and brightening and stacking dark pictures.
Run:  python -m pytest tests"""
import os
import sys
import time

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import bodies as bodymod  # noqa: E402
from camhub import faces as facemod  # noqa: E402
from camhub import nightvision as nv  # noqa: E402
from camhub import plates as platemod  # noqa: E402
from camhub import sightings as logmod  # noqa: E402
from camhub import visitors as visitmod  # noqa: E402


def onehot(i, n):
    v = np.zeros(n, np.float32)
    v[i] = 1
    return v


class NewModel:
    """A face model with 4 numbers a face: what's in the photo decides who it is (its brightness)."""
    available = True
    name = "New"
    dim = 4

    def faces(self, img, max_side=960):
        h, w = img.shape[:2]
        who = int(img.mean()) // 60          # 0 to 4
        if who >= 4:
            return []                        # "no face found" in a white photo
        return [{"box": (w * 0.25, h * 0.25, w * 0.5, h * 0.5), "size": w * 0.5, "score": 0.9,
                 "feature": onehot(who, 4), "crop": None}]

    def faces_sharpened(self, img):
        return []


def photo(level):
    return facemod.jpeg(np.full((160, 160, 3), level, np.uint8))


# ---- moving saved faces to a new face model ---------------------------------------------

def test_saved_faces_are_worked_out_again_with_a_new_model(tmp_path):
    store = facemod.KnownStore(str(tmp_path))
    ann = store.add_person("Ann")
    bob = store.add_person("Bob")
    # Saved by the old model (128 numbers), each with its photo.
    store.add_face(ann["id"], onehot(0, 128), photo(10))      # -> new model: [1, 0, 0, 0]
    store.add_face(bob["id"], onehot(1, 128), photo(70))      # -> [0, 1, 0, 0]
    lost = store.add_face(bob["id"], onehot(2, 128), photo(250))   # no face in it any more
    store.add_not_face(ann["id"], onehot(3, 128))
    store.add_seen("face", "front", "Front", photo(130), feature=onehot(4, 128))

    done, failed = store.upgrade_faces(NewModel())
    assert (done, failed) == (3, 1)
    who, like = store.match_face(onehot(0, 4), 0.4)
    assert who["name"] == "Ann" and like == pytest.approx(1.0)
    who, _ = store.match_face(onehot(1, 4), 0.4)
    assert who["name"] == "Bob"
    assert store.find_person(ann["id"])["not_faces"] == []          # no photo to redo them from
    assert store.seen[0]["feature"] == [0, 0, 1, 0]
    kept = next(f for f in store.find_person(bob["id"])["faces"] if f["id"] == lost["id"])
    assert kept.get("old_model") and len(kept["feature"]) == 128    # kept, but not compared
    # Saved for next time.
    again = facemod.KnownStore(str(tmp_path))
    assert again.find_person(bob["id"])["faces"][0]["feature"] == [0, 1, 0, 0]
    # Nothing left to do the second time.
    assert store.upgrade_faces(NewModel()) == (0, 0)


def test_a_face_from_before_the_update_is_redone_when_added(tmp_path):
    """A "Is this Ann?" question asked before the update, answered after it."""
    store = facemod.KnownStore(str(tmp_path))
    ann = store.add_person("Ann")
    store.upgrade_faces(NewModel())
    pic = store.put_pic(photo(70), "q")
    f = store.add_face(ann["id"], onehot(5, 128), pic=pic)
    assert f["feature"] == [0, 1, 0, 0]


def test_old_and_new_faces_never_get_compared(tmp_path):
    """Faces of both kinds side by side (part way through, or a photo that couldn't be redone):
    nothing breaks, and only faces of the same kind are compared."""
    store = facemod.KnownStore(str(tmp_path))
    ann = store.add_person("Ann")
    store.add_face(ann["id"], onehot(0, 128), photo(10))
    assert store.match_face(onehot(0, 4), 0.4) == (None, -1.0)
    store.add_face(ann["id"], onehot(0, 4), photo(10))
    who, _ = store.match_face(onehot(0, 4), 0.4)
    assert who["name"] == "Ann"
    assert facemod.best_like([onehot(0, 128), onehot(1, 4)], onehot(1, 4)) == pytest.approx(1.0)
    assert facemod.best_like([onehot(0, 128)], onehot(1, 4), None) is None

    # The Who's been log: an old sighting's face is skipped, not compared.
    slog = logmod.SightingLog(str(tmp_path), store, threaded=False)
    base = {"time": "2026-11-30T10:00:00", "camera": "front", "camera_name": "Front"}
    slog.add_person(dict(base, face=onehot(0, 128), face_crop=photo(10), face_size=60))
    slog.add_person(dict(base, time="2026-11-30T10:05:00", face=onehot(0, 4), face_crop=photo(10), face_size=60))
    assert len(slog.who("person")) == 2
    assert [m["by"] for m in slog.by_photo(face=onehot(0, 4))] == ["face"]

    # Remembered visitors: the same.
    vs = visitmod.VisitorStore(str(tmp_path), store)
    visitor = {"faces": [{"f": bodymod.pack(onehot(0, 128))}], "bodies": []}
    same, _ = vs.likeness(visitor, {"faces": [onehot(0, 4)], "bodies": []}, "normal")
    assert not same


# ---- the real face models ---------------------------------------------------------------

@pytest.mark.skipif(not os.path.exists(facemod.FACE_ARCFACE) or not os.path.exists(facemod.FACE_DETECT),
                    reason="face models not downloaded")
def test_arcface_loads_and_gives_512_numbers():
    engine = facemod.FaceEngine()
    assert engine.available and engine.name == "ArcFace" and engine.dim == 512
    face = np.random.default_rng(0).integers(0, 255, (112, 112, 3), dtype=np.uint8)
    f = engine._feature(face, size=40)
    assert f.shape == (512,) and abs(float(np.linalg.norm(f)) - 1) < 1e-4
    # Read mirrored too for a small face; a mirrored face then reads the same.
    assert float(engine._feature(face[:, ::-1].copy(), size=40) @ f) > 0.999
    assert engine.faces(np.full((240, 240, 3), 128, np.uint8)) == []
    # Without the ArcFace file: SFace, as before.
    old = facemod.FaceEngine(arcface_path=None)
    assert old.name == "SFace" and old.dim == 128


# ---- number plates ----------------------------------------------------------------------

def rear_of_car(text="AB12 CDE", plate_w=260):
    """A picture of the back of a car with a yellow plate."""
    try:        # a plate-like font when there is one
        from PIL import Image, ImageDraw, ImageFont
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 80)
    except (ImportError, OSError):
        font = None
    if font is None:
        pl = np.full((111, 520, 3), (0, 210, 255), np.uint8)
        cv2.putText(pl, text, (18, 92), cv2.FONT_HERSHEY_DUPLEX, 2.8, (0, 0, 0), 7)
    else:
        pl = Image.new("RGB", (520, 111), (255, 210, 0))
        ImageDraw.Draw(pl).text((22, 8), text, font=font, fill=(0, 0, 0))
        pl = cv2.cvtColor(np.array(pl), cv2.COLOR_RGB2BGR)
    cv2.rectangle(pl, (0, 0), (519, 110), (0, 0, 0), 3)
    img = np.full((720, 1280, 3), (90, 90, 90), np.uint8)
    cv2.rectangle(img, (300, 200), (980, 600), (30, 30, 160), -1)        # body
    cv2.rectangle(img, (330, 230), (950, 380), (50, 40, 40), -1)         # rear window
    cv2.rectangle(img, (320, 430), (420, 480), (0, 0, 220), -1)          # lights
    cv2.rectangle(img, (860, 430), (960, 480), (0, 0, 220), -1)
    cv2.rectangle(img, (290, 560), (990, 620), (20, 20, 20), -1)         # bumper
    h = int(plate_w * 111 / 520)
    img[500 - h // 2:500 - h // 2 + h, 640 - plate_w // 2:640 - plate_w // 2 + plate_w] = cv2.resize(pl, (plate_w, h))
    return img


def in_the_dark(img, seed=1, level=0.15, grain=5):
    rng = np.random.default_rng(seed)
    return np.clip(img.astype(np.float32) * level + rng.normal(0, grain, img.shape), 0, 255).astype(np.uint8)


have_plate_models = os.path.exists(platemod.PLATE_FIND) and os.path.exists(platemod.PLATE_READ)


@pytest.mark.skipif(not have_plate_models, reason="number plate finder and reader not downloaded")
def test_plate_finder_and_reader():
    reader = platemod.PlateReader()
    assert reader.available and reader.finder is not None
    assert reader.name.startswith("YOLOv9")
    for text, width in (("AB12 CDE", 520), ("LO05 XYZ", 300), ("WR68 KTN", 160)):
        found = reader.read(rear_of_car(text, width))
        assert found and found["plate"] == text.replace(" ", ""), (text, width, found)
    # In the dark too (brightened first).
    found = reader.read(in_the_dark(rear_of_car("AB12 CDE", 300)))
    assert found and found["plate"] == "AB12CDE"
    assert reader.read(np.full((300, 400, 3), 128, np.uint8)) is None


@pytest.mark.skipif(not have_plate_models, reason="number plate finder and reader not downloaded")
def test_plate_reader_reads_a_plate_on_its_own():
    ocr = platemod.PlateOCR(platemod.PLATE_READ)
    pl = np.full((111, 520, 3), (0, 210, 255), np.uint8)
    cv2.putText(pl, "AB12 CDE", (18, 92), cv2.FONT_HERSHEY_DUPLEX, 2.8, (0, 0, 0), 7)
    text, sure = ocr.read(pl)
    assert text == "AB12CDE" and sure > 0.9
    text, _ = ocr.read(cv2.resize(pl, (130, 28)))       # far away
    assert text == "AB12CDE"


def test_plate_reader_without_any_models(tmp_path):
    reader = platemod.PlateReader(str(tmp_path / "a"), str(tmp_path / "b"), str(tmp_path / "c"), str(tmp_path / "d"))
    assert not reader.available and reader.name is None
    assert reader.read(np.zeros((100, 100, 3), np.uint8)) is None


# ---- seeing in the dark -----------------------------------------------------------------

def test_brighten_lifts_a_dark_picture_and_leaves_a_bright_one_be():
    dark = in_the_dark(rear_of_car(), level=0.12)
    assert nv.is_dark(dark)
    out = nv.brighten(dark)
    assert out.shape == dark.shape
    assert nv.brightness(out) > nv.brightness(dark) + 25
    assert not nv.is_dark(np.full((100, 100, 3), 150, np.uint8))
    bright = np.full((100, 100, 3), 180, np.uint8)
    assert abs(nv.brightness(nv.brighten(bright)) - 180) < 15


def test_tame_glare_brings_back_letters_on_a_glowing_plate():
    plate = np.full((60, 240), 250, np.uint8)
    cv2.putText(plate, "AB12", (10, 48), cv2.FONT_HERSHEY_DUPLEX, 1.6, 225, 4)     # barely darker
    out = cv2.cvtColor(nv.tame_glare(cv2.cvtColor(plate, cv2.COLOR_GRAY2BGR)), cv2.COLOR_BGR2GRAY)
    before = float(plate.max()) - float(plate.min())
    after = float(out.max()) - float(out.min())
    assert after >= before * 1.8


def test_stacking_still_pictures_takes_the_grain_away():
    rng = np.random.default_rng(0)
    base = np.full((480, 640, 3), 60, np.uint8)
    cv2.putText(base, "AB12 CDE", (100, 250), cv2.FONT_HERSHEY_DUPLEX, 2.5, (200, 200, 200), 5)
    frames = []
    for dx, dy in [(3, 1), (2, -2), (-1, 2), (1, 0), (0, 0)]:     # the camera shakes a little
        f = cv2.warpAffine(base, np.float32([[1, 0, dx], [0, 1, dy]]), (640, 480), borderMode=cv2.BORDER_REPLICATE)
        frames.append(np.clip(f.astype(np.float32) + rng.normal(0, 12, f.shape), 0, 255).astype(np.uint8))
    clean = base.astype(np.float32)
    one = np.abs(frames[-1].astype(np.float32) - clean).mean()
    stacked = nv.stack(frames)
    assert stacked.shape == base.shape
    assert np.abs(stacked.astype(np.float32) - clean).mean() < one * 0.55
    # Lined up: better than just averaging them.
    assert np.abs(stacked.astype(np.float32) - clean).mean() < np.abs(np.mean(np.float32(frames), 0) - clean).mean()
    # A picture that moved a lot (someone walked past) is left out rather than smeared in.
    moved = np.roll(frames[0], 200, axis=1)
    assert np.abs(nv.stack([moved, frames[-1]]).astype(np.float32) - frames[-1]).mean() < 1
    assert nv.stack([]) is None and nv.stack([frames[0]]) is frames[0]


# ---- today's clothes --------------------------------------------------------------------

def test_todays_clothes_count_for_more():
    def body(i, noise):
        v = np.zeros(768, np.float32)
        v[0], v[i] = 1.0, noise
        return facemod.unit(v)
    obs = {"feature": body(1, 0.0), "clothes": None, "night": False}
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 3 * 86400))
    sample = {"feature": body(2, 0.5), "clothes": None, "night": False}
    then = bodymod.likeness(obs, [dict(sample, time=old)])
    today = bodymod.likeness(obs, [dict(sample, time=now)])
    assert today == pytest.approx(then + bodymod.RECENT_BONUS, abs=1e-4)
    assert bodymod._recent(None) == 0 and bodymod._recent("rubbish") == 0
