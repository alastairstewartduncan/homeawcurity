"""Vehicle safety recalls, from the DVSA.

Two official sources, both free:

- The MOT history API (already used for the MOT history, vehicleinfo.py) says whether this
  exact vehicle has a safety recall that hasn't been fixed: "Yes", "No", "Unknown" (its maker
  doesn't share this with the DVSA) or "Unavailable". That's the only check for one vehicle by
  its number plate the DVSA offers: their recalls API is for manufacturers, not the public.
- The DVSA's list of every vehicle recall since 1992 (RecallsFile.csv, the open data behind
  check-vehicle-recalls.service.gov.uk), downloaded to this PC once a week. It isn't per vehicle,
  so it gives the recalls for that make and model built around that year: "this model has had
  recalls", which the owner can check against the VIN with the maker.

Nothing about you or the vehicle is sent to download the list; matching it happens on this PC.
"""
import csv
import datetime
import io
import logging
import os
import re
import threading
import time
import urllib.request

log = logging.getLogger("camhub.recalls")

LIST_URL = "https://www.check-vehicle-recalls.service.gov.uk/documents/RecallsFile.csv"
CHECK_URL = "https://www.check-vehicle-recalls.service.gov.uk/recall-type/vehicle/make"
REFRESH_DAYS = 7
RETRY = 6 * 3600         # a failed download is tried again after 6 hours
TIMEOUT = 60
MOST = 6                 # recalls shown for a model at most (newest first)

# The list's column names have changed over the years; these cover the ones seen.
COLUMNS = {
    "date": ("launch date", "launchdate", "recall date", "date"),
    "ref": ("recalls number", "recall number", "recallsnumber", "dvsa ref", "reference"),
    "make": ("make",),
    "model": ("model",),
    "model_info": ("recalls model information", "model information", "models"),
    "concern": ("concern",),
    "defect": ("defect",),
    "remedy": ("remedy",),
    "count": ("vehicle numbers", "number of vehicles", "vehicles affected"),
    "build_start": ("build start", "build start date", "buildstart"),
    "build_end": ("build end", "build end date", "buildend"),
}


def norm(s):
    """'Mercedes-Benz' -> 'MERCEDES BENZ'."""
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", str(s or "").upper())).strip()


def parse_date(s):
    s = str(s or "").strip()
    for text in (s, s.split(" ")[0], s.split("T")[0]):
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y"):
            try:
                return datetime.datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def parse(text):
    """The recalls list (CSV text) -> [{"ref", "date", "make", "model", "concern", "defect", "remedy",
    "count", "from", "to"}]. Rows it can't use are skipped."""
    reader = csv.reader(io.StringIO(text))
    try:
        head = next(reader)
    except StopIteration:
        return []
    names = [h.strip().strip("﻿").lower() for h in head]
    where = {}
    for key, options in COLUMNS.items():
        for o in options:
            if o in names:
                where[key] = names.index(o)
                break
    if "make" not in where or ("model" not in where and "model_info" not in where):
        raise ValueError("The recalls list isn't in the shape expected")
    out = []
    for row in reader:
        def get(k):
            i = where.get(k)
            return row[i].strip() if i is not None and i < len(row) else ""
        make = norm(get("make"))
        if not make:
            continue
        start, end = parse_date(get("build_start")), parse_date(get("build_end"))
        launched = parse_date(get("date"))
        out.append({"ref": get("ref"), "date": launched.isoformat() if launched else None, "make": make,
                    "model": norm(get("model") or get("model_info")), "models": norm(get("model_info")),
                    "concern": get("concern")[:300], "defect": get("defect")[:600], "remedy": get("remedy")[:400],
                    "count": get("count"), "from": start.year if start else None, "to": end.year if end else None})
    return out


MAKE_SAME = {"VW": "VOLKSWAGEN", "MERCEDES": "MERCEDES BENZ", "LANDROVER": "LAND ROVER", "CITROEN": "CITROEN",
             "ALFA": "ALFA ROMEO", "MINI": "MINI", "BMW MINI": "MINI", "DS": "DS AUTOMOBILES"}


def same_make(a, b):
    a, b = norm(a), norm(b)
    a, b = MAKE_SAME.get(a, a), MAKE_SAME.get(b, b)
    return bool(a) and (a == b or a.startswith(b + " ") or b.startswith(a + " "))


def same_model(model, row):
    """'TRANSIT CUSTOM' matches a recall for 'TRANSIT CUSTOM' and for 'TRANSIT CUSTOM, TOURNEO';
    'FOCUS' doesn't match 'FOCUS RS' unless the recall says just 'FOCUS'."""
    m = norm(model)
    if not m:
        return False
    first = m.split()[0]
    if len(first) < 2:
        return False
    for text in (row.get("model"), row.get("models")):
        t = norm(text)
        if not t:
            continue
        if m in t or t in m:
            return True
        # The recall names several models: any of them being this one's first word.
        words = set(t.split())
        if first in words and len(first) >= 3:
            return True
    return False


def for_vehicle(rows, make, model, year, most=MOST):
    """The recalls for this make and model built around this year, newest first."""
    if not rows or not make or not model:
        return []
    found, seen = [], set()
    for r in rows:
        if not same_make(make, r["make"]) or not same_model(model, r):
            continue
        if year:
            if r["from"] and year < r["from"] - 1:
                continue
            if r["to"] and year > r["to"] + 1:
                continue
        key = r["ref"] or (r["defect"][:80], r["from"])
        if key in seen:
            continue
        seen.add(key)
        found.append(r)
    found.sort(key=lambda r: r["date"] or "", reverse=True)
    return [{k: r[k] for k in ("ref", "date", "concern", "defect", "remedy", "from", "to")} for r in found[:most]]


def recall_state(value):
    """The MOT history API's hasOutstandingRecall -> "yes", "no", "unknown" or None."""
    if value is True:
        return "yes"
    if value is False:
        return "no"
    v = str(value or "").strip().lower()
    if v in ("yes", "true"):
        return "yes"
    if v in ("no", "false"):
        return "no"
    if v in ("unknown", "unavailable"):
        return "unknown"
    return None


PRETEND = [{"ref": "R/2023/118", "date": "2023-05-12", "concern": "Seat belt may not hold in a crash",
            "defect": "The front seat belt buckle may not have been fitted correctly, so it may not lock.",
            "remedy": "Dealers will check and refit the buckle.", "from": 2019, "to": 2021},
           {"ref": "R/2021/044", "date": "2021-02-03", "concern": "Fire risk",
            "defect": "A fuel line may rub against the exhaust heat shield and leak.",
            "remedy": "Dealers will fit a clip to hold the fuel line away.", "from": 2017, "to": 2020}]


class RecallList:
    """The DVSA recalls list, kept on this PC and refreshed weekly in the background."""

    def __init__(self, folder, opener=None, clock=time.time, threaded=True):
        self.folder = folder
        self.path = os.path.join(folder, "recalls.csv")
        self.opener = opener or self._open
        self.clock = clock
        self.threaded = threaded
        self.rows = None
        self.loaded = 0.0
        self.error = None
        self._lock = threading.Lock()
        self._fetching = False
        self._next_try = 0.0

    @staticmethod
    def _open(url):
        req = urllib.request.Request(url, headers={"User-Agent": "home-camera/1.0", "Accept": "text/csv"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read()

    def _age(self):
        try:
            return self.clock() - os.path.getmtime(self.path)
        except OSError:
            return None

    def _load(self):
        try:
            with open(self.path, encoding="utf-8-sig", errors="replace") as f:
                self.rows = parse(f.read())
            self.loaded = self.clock()
        except (OSError, ValueError) as e:
            self.rows = None
            self.error = f"The recalls list couldn't be read ({e})"

    def fetch(self):
        """Downloads the list now. Returns True if it worked."""
        try:
            data = self.opener(LIST_URL)
            text = data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else str(data)
            rows = parse(text)
            if not rows:
                raise ValueError("it was empty")
            os.makedirs(self.folder, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, self.path)
            os.utime(self.path, (self.clock(), self.clock()))
            with self._lock:
                self.rows, self.loaded, self.error = rows, self.clock(), None
            log.info("DVSA recalls list downloaded: %d recalls", len(rows))
            return True
        except Exception as e:      # network, shape, disk: try again later
            self.error = f"Couldn't download the DVSA recalls list ({getattr(e, 'reason', e)})"
            self._next_try = self.clock() + RETRY
            log.warning(self.error)
            return False
        finally:
            self._fetching = False

    def ensure(self):
        """Loads the list from disk, and starts a download if it's missing or a week old."""
        with self._lock:
            if self.rows is None and os.path.isfile(self.path):
                self._load()
            age = self._age()
            stale = age is None or age > REFRESH_DAYS * 86400
            if not stale or self._fetching or self.clock() < self._next_try:
                return
            self._fetching = True
        if self.threaded:
            threading.Thread(target=self.fetch, name="recalls-list", daemon=True).start()
        else:
            self.fetch()

    def find(self, make, model, year):
        self.ensure()
        return for_vehicle(self.rows or [], make, model, year)

    def status(self):
        age = self._age()
        return {"have": self.rows is not None, "count": len(self.rows or []),
                "updated": (datetime.datetime.fromtimestamp(self.clock() - age).isoformat(timespec="minutes")
                            if age is not None else None), "error": self.error}
