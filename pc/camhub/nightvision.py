"""Seeing better in the dark, before faces and number plates are recognised.

Everything here is ordinary picture processing on this PC (OpenCV), with no model to download.

- brighten: lifts a dark picture's shadows by just enough (a gamma worked out from how dark it
  is), spreads the brightness out locally (CLAHE) so a face in shadow shows its features,
  smooths away the grain the camera adds in the dark, then sharpens a little.
- tame_glare: at night a number plate reflects the camera's infrared light and comes out as a
  white block. Darkening the bright end brings the letters back.
- stack: a vehicle standing still looks the same in each of the last few pictures, but the
  grain doesn't. Lining them up and averaging them takes most of the grain away (five pictures
  have less than half the grain of one), so a plate that is noise in one picture can be read.

The face finder and the plate reader try the picture as it is and as made better here, and keep
whichever they're surer of, so a picture that didn't need help loses nothing.
"""
import cv2
import numpy as np

DARK = 85           # average brightness (0 to 255) below which a picture counts as dark
TARGET = 120        # what brighten aims for


def brightness(img):
    if img is None or img.size == 0:
        return 0.0
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    small = cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA) if max(gray.shape) > 64 else gray
    return float(small.mean())


def is_night(img):
    """Black and white (the camera's infrared night mode)."""
    if img is None or img.size == 0 or img.ndim < 3:
        return True
    small = cv2.resize(img, (64, 36))
    return float(cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1].mean()) < 12


def is_dark(img):
    return brightness(img) < DARK


def _gamma_lut(gamma):
    return np.uint8([min(255, int(round(255 * (i / 255) ** gamma))) for i in range(256)])


def brighten(img, denoise=True):
    """A dark or grainy picture made easier to recognise faces and writing in. Pictures that
    aren't dark only get the local contrast and a light sharpen."""
    if img is None or img.size == 0:
        return img
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    light = lab[:, :, 0]
    mean = max(1.0, float(light.mean()))
    if mean < TARGET:
        # The gamma that takes the average up to TARGET, no stronger than 0.4 (beyond that
        # the grain is brightened more than the face).
        gamma = max(0.4, min(1.0, np.log(TARGET / 255.0) / np.log(mean / 255.0)))
        light = cv2.LUT(light, _gamma_lut(gamma))
    tiles = 4 if max(img.shape[:2]) < 400 else 8
    light = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(tiles, tiles)).apply(light)
    lab[:, :, 0] = light
    out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    if denoise and mean < DARK:
        h, w = out.shape[:2]
        if h * w <= 800_000:
            out = cv2.fastNlMeansDenoisingColored(out, None, 7, 7, 5, 15)
        else:   # a whole 5MP picture would take seconds: a gentler, quicker smoothing
            out = cv2.bilateralFilter(out, 5, 30, 5)
    blur = cv2.GaussianBlur(out, (0, 0), 1.2)
    return cv2.addWeighted(out, 1.45, blur, -0.45, 0)


def tame_glare(img):
    """For a plate glowing white in the infrared: the bright end darkened and spread out, so
    the letters stand out from the plate again."""
    if img is None or img.size == 0:
        return img
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = cv2.LUT(gray, _gamma_lut(2.2))
    gray = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4)).apply(gray)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def stack(frames, max_shift=0.04):
    """The pictures lined up on the newest and averaged. Pictures that moved too much to line up
    (someone walking past, the camera turning) are left out. One picture in, the same out."""
    frames = [f for f in frames or [] if f is not None and f.size]
    if not frames:
        return None
    ref = frames[-1]
    if len(frames) == 1:
        return ref
    h, w = ref.shape[:2]
    # Line up on a smaller grey copy: quicker, and grain doesn't throw it off.
    s = min(1.0, 640 / max(h, w))
    def small(f):
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f
        g = cv2.resize(g, (max(8, int(w * s)), max(8, int(h * s))), interpolation=cv2.INTER_AREA)
        return np.float32(g)
    ref_small = small(ref)
    win = cv2.createHanningWindow(ref_small.shape[::-1], cv2.CV_32F)
    total = ref.astype(np.float32)
    n = 1
    for f in frames[:-1]:
        if f.shape != ref.shape:
            continue
        (dx, dy), response = cv2.phaseCorrelate(small(f), ref_small, win)
        if response < 0.2 or abs(dx) > max_shift * ref_small.shape[1] or abs(dy) > max_shift * ref_small.shape[0]:
            continue
        m = np.float32([[1, 0, dx / s], [0, 1, dy / s]])
        total += cv2.warpAffine(f, m, (w, h), borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        n += 1
    return np.clip(total / n, 0, 255).astype(np.uint8)
