"""Writing on vans, and whether the business it names is a real company.

When a vehicle stops on your property, the writing on it (signwriting on a van: a business name,
phone number, website) is read on this PC with the same text models the number plate reader
falls back on (PP-OCRv3 to find writing, CRNN to read it, both from the OpenCV model zoo). No
picture leaves the PC.

The likeliest business name is then looked up on Companies House's free public data API, which
says whether a company by that name is registered, whether it's still active (or dissolved, in
liquidation...), when it started, where it's based, what it does and whether its accounts are
late. Only the name read off the van is sent.

Many genuine tradespeople are sole traders, who aren't on Companies House at all, so "no company
by that name" is shown as just that, never as a warning on its own. A name that matches a
dissolved company is the thing worth knowing.

The same writing is also checked on the Environment Agency's public register of waste carriers
(wastecarriers.py: free, no key), by any registration number painted on the van or by name.

Settings in config.json under "companies" (the key is never sent back to the web page):
  {"enabled": true, "pretend": false, "api_key": "", "read_vans": true, "waste_check": true}
A free key comes from developer.company-information.service.gov.uk (Register an application,
REST API key). It's sent as the user name of HTTP basic auth with a blank password.

  GET https://api.company-information.service.gov.uk/search/companies?q=NAME&items_per_page=8
  GET https://api.company-information.service.gov.uk/company/{number}
"""
import base64
import datetime
import difflib
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import wastecarriers as wastemod

log = logging.getLogger("camhub.companies")

API = "https://api.company-information.service.gov.uk"
REGISTER = "https://developer.company-information.service.gov.uk/get-started"
TIMEOUT = 12
CACHE_DAYS = 7
ERROR_RETRY = 600
KEEP_VANS = 500

DEFAULTS = {"enabled": True, "pretend": False, "api_key": "", "read_vans": True, "waste_check": True}

# Words that say a line of writing is a business name.
COMPANY_WORDS = {"LTD", "LIMITED", "PLC", "LLP", "CIC", "CO", "COMPANY", "GROUP", "SONS", "BROS", "BROTHERS",
                 "UK", "SERVICES", "SERVICE", "SOLUTIONS", "CONTRACTORS", "CONTRACTING", "CONSTRUCTION",
                 "BUILDING", "BUILDERS", "BUILDER", "PLUMBING", "HEATING", "GAS", "ELECTRICAL", "ELECTRICS",
                 "ELECTRICIAN", "ROOFING", "ROOFS", "LANDSCAPES", "LANDSCAPING", "GARDENS", "GARDENING",
                 "PAINTING", "DECORATING", "DECORATORS", "JOINERY", "CARPENTRY", "GLAZING", "WINDOWS",
                 "DOORS", "KITCHENS", "BATHROOMS", "FLOORING", "CARPETS", "TILING", "PLASTERING",
                 "DRAINAGE", "DRAINS", "CLEANING", "CLEANERS", "REMOVALS", "LOGISTICS", "DELIVERIES",
                 "COURIERS", "TRANSPORT", "HAULAGE", "MOTORS", "AUTOS", "GARAGE", "TREE", "TREES",
                 "SURGEONS", "FENCING", "DRIVEWAYS", "PAVING", "SCAFFOLDING", "SECURITY", "PEST", "LOCKSMITH",
                 "LOCKSMITHS", "MAINTENANCE", "PROPERTY", "HOMES", "INTERIORS", "ENGINEERING", "MECHANICAL",
                 "INSTALLATIONS", "HIRE", "SKIPS", "WASTE", "RECYCLING", "TRADE", "TRADES", "SUPPLIES"}
# Writing on vans that isn't the business name.
NOT_NAMES = {"CALL", "TEL", "PHONE", "MOB", "MOBILE", "FREE", "QUOTES", "QUOTE", "ESTIMATES", "WWW", "COM",
             "COUK", "EMAIL", "FOLLOW", "US", "ON", "FOR", "AND", "THE", "OF", "ALL", "YOUR", "NEEDS", "NO",
             "JOB", "TOO", "SMALL", "BIG", "LOCAL", "FAMILY", "RUN", "BUSINESS", "EST", "ESTABLISHED",
             "FULLY", "INSURED", "QUALIFIED", "APPROVED", "REGISTERED", "SAFE", "SPEED", "LIMIT", "KEEP",
             "CLEAR", "REVERSING", "CAUTION", "DIESEL", "ONLY", "HYBRID", "ELECTRIC", "TURBO", "SPORT",
             "TRANSIT", "SPRINTER", "VIVARO", "TRAFIC", "TRAFFIC", "CRAFTER", "TRANSPORTER", "CUSTOM", "CONNECT",
             "BERLINGO", "PARTNER", "DUCATO", "BOXER", "RELAY", "MASTER", "MOVANO", "PROACE", "HIACE",
             "FORD", "VAUXHALL", "MERCEDES", "BENZ", "VOLKSWAGEN", "VW", "PEUGEOT", "CITROEN", "RENAULT",
             "FIAT", "TOYOTA", "NISSAN", "IVECO", "MAN", "DAF", "SCANIA", "VOLVO", "ISUZU", "MAXUS"}
# Ending words a company search ignores when comparing names.
ENDINGS = {"LTD", "LIMITED", "PLC", "LLP", "CIC", "UK", "THE", "CO", "COMPANY", "AND", "GROUP"}

STATUS_WORDS = {"active": "Active", "dissolved": "Dissolved", "liquidation": "In liquidation",
                "receivership": "In receivership", "administration": "In administration",
                "voluntary-arrangement": "In a voluntary arrangement", "converted-closed": "Closed",
                "insolvency-proceedings": "In insolvency proceedings", "registered": "Registered",
                "removed": "Removed", "closed": "Closed", "open": "Open"}
TYPE_WORDS = {"ltd": "Private limited company", "plc": "Public limited company", "llp": "Limited liability partnership",
              "private-unlimited": "Private unlimited company", "limited-partnership": "Limited partnership",
              "uk-establishment": "Overseas company's UK branch"}


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    for k in ("enabled", "pretend", "read_vans", "waste_check"):
        if k in body:
            out[k] = bool(body[k])
    if "api_key" in body and body["api_key"] is not None:
        v = str(body["api_key"]).strip()
        if v != "saved":
            if v and not re.fullmatch(r"[A-Za-z0-9-]{8,80}", v):
                raise ValueError("That doesn't look like a Companies House API key (letters, numbers and dashes)")
            out["api_key"] = v
    return out


def words(text):
    return re.findall(r"[A-Z0-9]+", str(text or "").upper())


def name_key(name):
    """'J. Smith & Sons Ltd' -> 'J SMITH SONS': for comparing names and keeping answers."""
    return " ".join(w for w in words(name.replace("&", " ")) if w not in ENDINGS)


def alike(a, b):
    """How alike two business names are, 0 to 1, ignoring Ltd, The, & and so on."""
    a, b = name_key(a), name_key(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    whole = difflib.SequenceMatcher(None, a, b).ratio()
    # Every word read on the van is in the company's name (vans often leave words out).
    wa, wb = set(a.split()), set(b.split())
    inside = len(wa & wb) / len(wa) if wa else 0.0
    return max(whole, 0.9 * inside if len(wa) >= 2 else 0.0)


# ---- what the writing on a van says -----------------------------------------------------------

PHONE = re.compile(r"(?:0|44)(?:\d{9,10})")


def phones_in(text):
    """UK phone numbers in a line of writing: 07700 900123 -> 07700900123."""
    digits = re.sub(r"[^0-9]", "", text)
    out = []
    for m in PHONE.finditer(digits):
        n = m.group(0)
        if n.startswith("44"):
            n = "0" + n[2:]
        if len(n) == 11 and n[1] in "123789":
            out.append(n)
    return out


def website_in(text):
    """'WWWSMITHPLUMBINGCOUK' (the reader drops dots) -> 'smithplumbing.co.uk'."""
    t = re.sub(r"[^A-Z0-9.]", "", text.upper())
    # The dots are often misread as a letter (WWWSSMITHSCOUK), so "WW" and one more character
    # start it, and one stray character before the ending goes.
    if t.startswith("WW") and "." not in t:
        t = "WWW." + t[3:]
        t = re.sub(r"[SIL1]?(COUK|COM)$", r".\1", t)
    m = re.search(r"(?:WWW\.?)?([A-Z0-9-]{3,40}?)\.?(COUK|CO\.UK|COM|UK|ORG\.?UK|NET)$", t)
    if m and (t.startswith("WWW") or "." in t):
        ending = {"COUK": "co.uk", "CO.UK": "co.uk", "COM": "com", "UK": "uk", "NET": "net"}.get(
            m.group(2), "org.uk")
        return m.group(1).lower().strip("-") + "." + ending
    return None


AMPERSANDS = {"8", "8C", "BC", "B", "E", "AND", "N"}


def with_ands(ws):
    """'SMITH 8C SONS' -> 'SMITH & SONS': the reader has no '&' and reads it as 8, 8C or B."""
    out = []
    for w in ws:
        # A word read in two pieces ("BUIL DERS") is put back together when it's a trade word.
        if out and out[-1] + w in COMPANY_WORDS and out[-1] not in COMPANY_WORDS:
            out[-1] += w
        else:
            out.append(w)
    return [("&" if 0 < i < len(out) - 1 and w in AMPERSANDS else w) for i, w in enumerate(out)]


def names_in(lines):
    """The likeliest business names in the lines of writing read on a vehicle, best first.
    lines: [{"text", "sure", "height"}] (height: how tall the writing is, 0 to 1 of the picture)."""
    from . import plates as platemod
    tallest = max((ln.get("height") or 0 for ln in lines), default=0) or 1
    cands = []
    for ln in lines:
        ws = with_ands(words(ln["text"]))
        if not ws or website_in(ln["text"]) or phones_in(ln["text"]):
            continue
        if len(ws) == 1 and platemod.as_plate(ws[0])[0] and any(c.isdigit() for c in ws[0]):
            continue        # the number plate
        letters = sum(c.isalpha() for c in "".join(ws))
        if letters < 4 or letters < 0.7 * len("".join(ws)):
            continue
        useful = [w for w in ws if w not in NOT_NAMES]
        if not useful:
            continue
        score = 0.4 * (ln.get("height") or 0) / tallest + 0.4 * float(ln.get("sure") or 0)
        if any(w in COMPANY_WORDS for w in ws):
            score += 0.5
        if any(w in ("LTD", "LIMITED", "PLC", "LLP") for w in ws):
            score += 0.3
        if len(useful) >= 2:
            score += 0.1
        cands.append((score, " ".join(ws), ln))
    # Two lines on top of each other are often one name ("SMITH & SONS" over "PLUMBING LTD"):
    # the biggest line with the line just under it, when that one ends the name.
    if len(cands) >= 2:
        top = max(cands, key=lambda c: c[2].get("height") or 0)
        below = [c for c in cands if c is not top and (c[2].get("y") or 0) > (top[2].get("y") or 0)]
        if below and top[2].get("y") is not None:
            nxt = min(below, key=lambda c: c[2]["y"])
            close = (nxt[2].get("height") or 0) >= 0.5 * (top[2].get("height") or 1)
            ends = ("LTD", "LIMITED", "PLC", "LLP")
            top_w, nxt_w = top[1].split(), nxt[1].split()
            if close and not any(w in ends for w in top_w) and (
                    any(w in ends for w in nxt_w) or
                    (not any(w in COMPANY_WORDS for w in top_w) and any(w in COMPANY_WORDS for w in nxt_w))):
                cands.append((max(top[0], nxt[0]) + 0.2, top[1] + " " + nxt[1], None))
    out, seen = [], set()
    for score, text, _ in sorted(cands, key=lambda c: -c[0]):
        k = name_key(text)
        if k and k not in seen:
            seen.add(k)
            out.append(text.title().replace("Plc", "PLC").replace("Llp", "LLP"))
    return out[:3]


def describe_writing(lines):
    """{"names", "phones", "websites", "text"} from the lines read on a vehicle."""
    phones, sites = [], []
    for ln in lines:
        for p in phones_in(ln["text"]):
            if p not in phones:
                phones.append(p)
        w = website_in(ln["text"])
        if w and w not in sites:
            sites.append(w)
    return {"names": names_in(lines), "phones": phones[:3], "websites": sites[:2],
            "text": [ln["text"] for ln in lines[:12]]}


class VanReader:
    """Reads the writing on a vehicle (PP-OCRv3 finds it, CRNN reads it). Borrows the models
    the number plate reader has already loaded when it can."""

    def __init__(self, plate_reader=None):
        self.det = getattr(plate_reader, "det", None)
        self.rec = getattr(plate_reader, "rec", None)
        self._reader = plate_reader
        self._lock = threading.Lock()
        if self.det is None or self.rec is None:
            from . import plates as platemod
            if os.path.isfile(platemod.TEXT_DETECT) and os.path.isfile(platemod.TEXT_READ):
                try:
                    import cv2
                    self.det = cv2.dnn_TextDetectionModel_DB(platemod.TEXT_DETECT)
                    self.det.setBinaryThreshold(0.3)
                    self.det.setPolygonThreshold(0.5)
                    self.det.setMaxCandidates(60)
                    self.det.setUnclipRatio(1.6)
                    self.rec = cv2.dnn.readNet(platemod.TEXT_READ)
                except Exception:
                    log.exception("Couldn't load the text models for reading vans")
                    self.det = self.rec = None

    @property
    def available(self):
        return self.det is not None and self.rec is not None

    def read(self, img):
        """[{"text", "sure", "height"}], one per line of writing, biggest writing first."""
        if not self.available or img is None or getattr(img, "size", 0) == 0:
            return []
        import cv2
        import numpy as np
        from . import plates as platemod
        h, w = img.shape[:2]
        scale = min(1.0, 1280 / max(h, w))
        W = max(32, int(round(w * scale / 32)) * 32)
        H = max(32, int(round(h * scale / 32)) * 32)
        with self._lock:
            self.det.setInputParams(1.0 / 255.0, (W, H), (122.67891434, 116.66876762, 104.00698793))
            try:
                quads, _ = self.det.detect(img)
            except cv2.error:
                return []
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
            found = []
            for q in quads:
                q = np.float32(q).reshape(4, 2)
                qh = float(max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3])))
                qw = float(max(np.linalg.norm(q[2] - q[1]), np.linalg.norm(q[3] - q[0])))
                if qh < 10 or qw < 10:
                    continue        # too small to read
                tw, th = int(round(qw)), int(round(qh))
                dst = np.float32([[0, th - 1], [0, 0], [tw - 1, 0], [tw - 1, th - 1]])
                piece = cv2.warpPerspective(gray, cv2.getPerspectiveTransform(q, dst), (tw, th))
                # The reader takes 100 x 32 pixels, so a whole line squashed in reads badly:
                # it's cut into words at the gaps between them, and each word read on its own.
                texts, joined = [], False
                for a, b, more in word_spans(piece):
                    t, conf = self._read(piece[:, a:b])
                    if t:
                        if joined and texts:
                            texts[-1] = (texts[-1][0] + t, (texts[-1][1] + conf) / 2)
                        else:
                            texts.append((t, conf))
                    joined = more
                if not texts:
                    continue
                conf = sum(c for _, c in texts) / len(texts)
                if conf < 0.5:
                    continue
                found.append({"text": " ".join(t for t, _ in texts), "sure": conf, "x": float(q[:, 0].min()),
                              "x2": float(q[:, 0].max()), "y": float(q[:, 1].mean()), "h": qh})
        return lines_of(found, h)

    def _read(self, crop):
        import cv2
        import numpy as np
        from . import plates as platemod
        if crop.shape[1] < 4:
            return "", 0.0
        size = platemod.READ_SIZE
        pad = max(2, crop.shape[0] // 8)
        crop = cv2.copyMakeBorder(crop, 0, 0, pad, pad, cv2.BORDER_REPLICATE)
        blob = cv2.dnn.blobFromImage(cv2.resize(crop, size), 1 / 127.5, size, 127.5)
        self.rec.setInput(blob)
        out = self.rec.forward()
        probs = out[:, 0, :]
        e = np.exp(probs - probs.max(axis=1, keepdims=True))
        probs = e / e.sum(axis=1, keepdims=True)
        idx = probs.argmax(axis=1)
        text, confs, last = [], [], 0
        for i, c in enumerate(idx):
            if c != 0 and c != last:
                text.append(platemod.CHARSET[c - 1])
                confs.append(float(probs[i, c]))
            last = c
        if not text:
            return "", 0.0
        return "".join(text).upper(), float(np.mean(confs))


def word_spans(piece):
    """Where the words are in a straightened line of writing: [(left, right)] in pixels, split at
    gaps wider than about half the writing's height."""
    import cv2
    import numpy as np
    h, w = piece.shape[:2]
    if w < 3 * h:
        return [(0, w, False)]
    _, ink = cv2.threshold(piece, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if np.mean(ink) > 127:          # dark writing on light: make the writing the white part
        ink = 255 - ink
    cols = (ink[int(h * 0.15):int(h * 0.85) + 1] > 0).sum(axis=0)
    empty = cols <= max(1, int(0.02 * h))
    gap = max(3, int(h * 0.5))
    spans, start, run = [], None, 0
    for x in range(w):
        if not empty[x]:
            if start is None:
                start = x
            run = 0
        else:
            run += 1
            if start is not None and run >= gap:
                spans.append((start, x - run + 1))
                start = None
    if start is not None:
        spans.append((start, w))
    spans = [(max(0, a - 2), min(w, b + 2)) for a, b in spans if b - a >= max(3, h // 5)]
    # A long word (a website) is cut where there's least ink, between letters, into pieces the
    # reader can take; the pieces' readings are put back together with no space.
    out = []
    for a, b in spans or [(0, w)]:
        while b - a > 5 * h:
            lo, hi = a + int(2.5 * h), min(b - h, a + int(4 * h))
            cut = lo + int(np.argmin(cols[lo:hi])) if hi > lo else a + 4 * h
            out.append((a, cut, True))
            a = cut
        out.append((a, b, False))
    return out


def lines_of(found, height):
    """Words found -> lines of writing: words at the same height and size, left to right."""
    found = sorted(found, key=lambda f: (f["y"], f["x"]))
    lines = []
    for f in found:
        for ln in lines:
            if abs(ln["y"] - f["y"]) < 0.5 * max(ln["h"], f["h"]) and max(ln["h"], f["h"]) / min(ln["h"], f["h"]) < 1.6:
                ln["words"].append(f)
                ln["y"] = (ln["y"] + f["y"]) / 2
                break
        else:
            lines.append({"y": f["y"], "h": f["h"], "words": [f]})
    out = []
    for ln in lines:
        ws = sorted(ln["words"], key=lambda f: f["x"])
        out.append({"text": " ".join(w["text"] for w in ws), "sure": round(sum(w["sure"] for w in ws) / len(ws), 3),
                    "height": round(ln["h"] / max(1, height), 4), "y": round(ln["y"] / max(1, height), 4)})
    out.sort(key=lambda ln: -ln["height"])
    return out


# ---- Companies House ---------------------------------------------------------------------------

class LookupFailed(Exception):
    pass


def nice_date(s):
    try:
        d = datetime.date.fromisoformat(str(s)[:10])
        return f"{d.day} {d.strftime('%b %Y')}"
    except ValueError:
        return None


def from_item(it):
    """A search result -> what's shown."""
    status = str(it.get("company_status") or "").lower()
    return {"name": str(it.get("title") or "")[:160], "number": str(it.get("company_number") or "")[:12],
            "status": status, "status_words": STATUS_WORDS.get(status, status.replace("-", " ").capitalize()),
            "type": TYPE_WORDS.get(str(it.get("company_type") or ""), str(it.get("company_type") or "").replace("-", " ").capitalize()),
            "started": it.get("date_of_creation"), "ended": it.get("date_of_cessation"),
            "address": str(it.get("address_snippet") or "")[:200]}


def verdict(name, best):
    """The one-line answer, and whether it's worth a warning."""
    if not best:
        return ("No registered company by that name. Many tradespeople are sole traders, who aren't on "
                "Companies House, so this isn't a warning on its own.", None)
    since = nice_date(best.get("started"))
    if best["status"] == "active":
        txt = f"{best['name']} is a registered company, active{f' since {since}' if since else ''}"
        if best.get("address_area"):
            txt += f", based in {best['address_area']}"
        txt += "."
        if best.get("late"):
            txt += " Its " + " and ".join(best["late"]) + " overdue."
            return txt, "late"
        return txt, "ok"
    ended = nice_date(best.get("ended"))
    return (f"{best['name']} is {best['status_words'].lower()}{f' (since {ended})' if ended else ''}. "
            "A van with this name may not belong to a trading company.", "closed")


def area_of(address):
    """'1 High Street, Leeds, LS1 1AA' -> 'Leeds'."""
    parts = [p.strip() for p in str(address or "").split(",") if p.strip()]
    if len(parts) >= 2 and re.fullmatch(r"[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}", parts[-1].upper()):
        parts = parts[:-1]
    return parts[-1] if parts else None


SIC = {"43": "building work", "41": "building", "42": "civil engineering", "49": "road transport",
       "53": "post and couriers", "81": "cleaning and gardening services", "45": "motor trade",
       "47": "shop", "46": "wholesale", "56": "food and drink", "80": "security", "95": "repairs",
       "96": "personal services", "71": "architecture and engineering", "68": "property", "77": "hire",
       "38": "waste collection", "33": "repair and installation of machinery", "35": "energy supply",
       "36": "water supply", "37": "sewerage", "61": "telecoms", "62": "IT", "82": "office support"}


def what_it_does(codes):
    out = []
    for c in codes or []:
        w = SIC.get(str(c)[:2])
        if w and w not in out:
            out.append(w)
    return ", ".join(out[:2]) or None


PRETEND_NAMES = ["Smith & Sons Plumbing Ltd", "Brightside Electrical Ltd", "Green Leaf Landscapes",
                 "A1 Roofing Services Ltd", "Northway Builders Ltd"]


def pretend(name):
    k = name_key(name)
    n = int(hashlib.sha1(k.encode()).hexdigest(), 16)
    if n % 5 == 0:
        best = None
    else:
        status = "dissolved" if n % 4 == 0 else "active"
        start = datetime.date(2004 + n % 18, 1 + n % 12, 1 + n % 27)
        best = {"name": name.upper().replace(" LTD", "") + " LIMITED", "number": f"{n % 10**8:08d}",
                "status": status, "status_words": STATUS_WORDS[status], "type": TYPE_WORDS["ltd"],
                "started": start.isoformat(), "ended": "2023-06-30" if status == "dissolved" else None,
                "address": "12 High Street, Leeds, LS1 1AA", "address_area": "Leeds",
                "does": "building work", "late": ["accounts are"] if n % 7 == 0 and status == "active" else [],
                "alike": 0.95}
    text, flag = verdict(name, best)
    return {"name": name, "found": best is not None, "best": best, "others": [], "verdict": text, "flag": flag,
            "pretend": True, "link": search_link(name)}


def search_link(name):
    return "https://find-and-update.company-information.service.gov.uk/search/companies?q=" + urllib.parse.quote(name)


class Companies:
    """Companies House lookups, and the writing read on vans (kept in smart/vans.json)."""

    def __init__(self, config, folder, opener=None, clock=time.time, waste_opener=None):
        self.config = config
        self.waste = wastemod.WasteRegister(
            opener=waste_opener,
            today=lambda: datetime.date.fromtimestamp(self.clock()))
        self.waste_error = None
        self.folder = folder
        self.clock = clock
        self.opener = opener or self._open
        self.last_error = None
        self._lock = threading.RLock()
        self._pause_until = 0.0
        self._cache_path = os.path.join(folder, "companies.json")
        self._vans_path = os.path.join(folder, "vans.json")
        self.cache, self.vans = {}, []
        for attr, path, kind in (("cache", self._cache_path, dict), ("vans", self._vans_path, list)):
            try:
                with open(path, encoding="utf-8") as f:
                    v = json.load(f)
                    if isinstance(v, kind):
                        setattr(self, attr, v)
            except (OSError, ValueError):
                pass
        self.config.data["companies"] = clean_settings({}, self.config.data.get("companies"))

    @property
    def settings(self):
        return self.config.data["companies"]

    def on(self):
        s = self.settings
        return bool(s["enabled"]) and (bool(s["pretend"]) or bool(s["api_key"]))

    def waste_on(self):
        return bool(self.settings["waste_check"])

    def reading_vans(self):
        """Vans are read when either check is on (the waste register needs no key)."""
        return bool(self.settings["read_vans"]) and (self.on() or self.waste_on())

    def public(self):
        s = self.settings
        return {"enabled": s["enabled"], "pretend": s["pretend"], "read_vans": s["read_vans"], "on": self.on(),
                "waste_check": s["waste_check"], "reading": self.reading_vans(), "waste_error": self.waste_error,
                "saved": bool(s["api_key"]), "last_error": self.last_error, "register": REGISTER,
                "waste_register": wastemod.PUBLIC_SEARCH, "vans": len(self.vans)}

    def update_settings(self, body):
        with self._lock:
            old = dict(self.settings)
            new = clean_settings(body, old)
            self.config.data["companies"] = new
            self.config.save()
            if new["api_key"] != old["api_key"]:
                self.last_error = None
                self._pause_until = 0.0
                self.cache = {k: v for k, v in self.cache.items() if not v.get("info", {}).get("error")}
            return self.public()

    # ---- looking a name up ----

    def check(self, name, fresh=False):
        """Is there a company by this name? {"name", "found", "best", "others", "verdict", "flag"}
        flag: "ok" (active), "late" (active, accounts or confirmation statement overdue),
        "closed" (dissolved, liquidation...), None (no company by that name), or "error"."""
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:100]
        key = name_key(name)
        if len(key) < 3:
            raise ValueError("Type a business name")
        if not self.on():
            return {"name": name, "found": False, "off": True, "link": search_link(name)}
        if self.settings["pretend"]:
            return pretend(name)
        with self._lock:
            c = self.cache.get(key)
        if c and not fresh:
            age = self.clock() - c.get("t", 0)
            if age < (ERROR_RETRY if c["info"].get("error") else CACHE_DAYS * 86400):
                return c["info"]
        if self.clock() < self._pause_until:
            return {"name": name, "found": False, "error": "Asked too often; trying again in a few minutes.",
                    "flag": "error", "link": search_link(name)}
        try:
            info = self._check(name)
            self.last_error = None
        except LookupFailed as e:
            self.last_error = str(e)
            info = {"name": name, "found": False, "error": str(e), "flag": "error"}
        info["link"] = search_link(name)
        info["checked"] = datetime.datetime.fromtimestamp(self.clock()).isoformat(timespec="seconds")
        self._keep(key, info)
        return info

    def _check(self, name):
        d = self._get("/search/companies?" + urllib.parse.urlencode({"q": name, "items_per_page": 8}))
        items = [from_item(it) for it in (d or {}).get("items") or [] if isinstance(it, dict)]
        for it in items:
            it["alike"] = round(alike(name, it["name"]), 3)
        items.sort(key=lambda it: (-it["alike"], it["status"] != "active"))
        close = [it for it in items if it["alike"] >= 0.8]
        best = close[0] if close else None
        if best:
            best["address_area"] = area_of(best["address"])
            try:
                prof = self._get("/company/" + urllib.parse.quote(best["number"])) or {}
                best["does"] = what_it_does(prof.get("sic_codes"))
                late = []
                if (prof.get("accounts") or {}).get("overdue"):
                    late.append("accounts are")
                if (prof.get("confirmation_statement") or {}).get("overdue"):
                    late.append("confirmation statement is")
                best["late"] = late
                if prof.get("has_insolvency_history"):
                    best["insolvency_history"] = True
            except LookupFailed:
                pass
        text, flag = verdict(name, best)
        return {"name": name, "found": best is not None, "best": best,
                "others": [it for it in close[1:4]] + ([] if close else items[:3]),
                "verdict": text, "flag": flag, "pretend": False}

    @staticmethod
    def _open(req):
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read()

    def _get(self, path):
        auth = base64.b64encode((self.settings["api_key"] + ":").encode()).decode()
        req = urllib.request.Request(API + path, headers={"Authorization": "Basic " + auth, "Accept": "application/json"})
        try:
            status, body = self.opener(req)
        except urllib.error.HTTPError as e:
            status, body = e.code, b""
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise LookupFailed(f"Couldn't reach Companies House ({getattr(e, 'reason', e)})")
        if status == 404:
            return None
        if status == 429:
            self._pause_until = self.clock() + 300
            raise LookupFailed("Companies House says it's been asked too often; trying again in 5 minutes.")
        if status in (401, 403):
            raise LookupFailed("Companies House didn't accept the API key. Check it in Settings > Company check.")
        if status >= 300:
            raise LookupFailed(f"Companies House answered {status}")
        try:
            return json.loads(body or b"{}")
        except ValueError:
            raise LookupFailed("Companies House's answer wasn't readable")

    def _keep(self, key, info):
        with self._lock:
            self.cache[key] = {"t": self.clock(), "info": info}
            if len(self.cache) > 1000:
                for k, _ in sorted(self.cache.items(), key=lambda kv: kv[1].get("t", 0))[:len(self.cache) - 1000]:
                    del self.cache[k]
            self._save(self._cache_path, self.cache)

    def _save(self, path, data):
        try:
            os.makedirs(self.folder, exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(path + ".tmp", path)
        except OSError:
            log.exception("Couldn't save %s", os.path.basename(path))

    # ---- the waste carrier register ----

    def check_waste(self, name=None, number=None, waste_trade=True, region="england", fresh=False):
        """Is this business (or registration number) on the waste carrier register?
        {"name", "number", "found", "best", "others", "verdict", "flag", "link"}; see wastecarriers.verdict."""
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:100] or None
        number = re.sub(r"\s+", "", str(number or "")).upper()[:20] or None
        if region != "england":
            text, flag = wastemod.verdict(None, waste_trade, number, region)
            return {"name": name, "number": number, "found": False, "best": None, "others": [], "region": region,
                    "waste_trade": waste_trade, "verdict": text, "flag": flag,
                    "link": wastemod.link_for(number, name, region)}
        if not number and len(name_key(name or "")) < 3:
            raise ValueError("Type a business name or a registration number such as CBDU123456")
        if self.settings["pretend"]:
            return wastemod.pretend(name, number, waste_trade, datetime.date.fromtimestamp(self.clock()))
        key = "waste:" + (number or name_key(name))
        with self._lock:
            c = self.cache.get(key)
        info = None
        if c and not fresh:
            age = self.clock() - c.get("t", 0)
            if age < (ERROR_RETRY if c["info"].get("error") else CACHE_DAYS * 86400):
                info = dict(c["info"])
        if info is None:
            try:
                if number:
                    best, others = self.waste.by_number(number), []
                else:
                    best, others = self.waste.by_name(name, alike)
                info = {"name": name, "number": number, "found": best is not None, "best": best, "others": others}
                self.waste_error = None
            except wastemod.LookupFailed as e:
                self.waste_error = str(e)
                info = {"name": name, "number": number, "found": False, "error": str(e)}
            info["checked"] = datetime.datetime.fromtimestamp(self.clock()).isoformat(timespec="seconds")
            self._keep(key, info)
        info["link"] = wastemod.link_for((info.get("best") or {}).get("number") or number, name)
        info["waste_trade"] = waste_trade
        if info.get("error"):
            info["flag"], info["verdict"] = "error", None
        else:
            info["verdict"], info["flag"] = wastemod.verdict(info.get("best"), waste_trade, number)
        info["pretend"] = False
        return info

    def _waste_for_van(self, names, numbers, texts):
        trade = wastemod.is_waste_trade(texts + names) or bool(numbers)
        if numbers:
            region, num = numbers[0]
            return self.check_waste(name=names[0] if names else None, number=num, waste_trade=True, region=region)
        info = None
        for name in names[:2]:
            try:
                got = self.check_waste(name=name, waste_trade=trade)
            except ValueError:
                continue
            if got.get("found") or got.get("error") or info is None:
                info = got
            if got.get("found") or got.get("error"):
                break
        return info

    def forget(self):
        with self._lock:
            self.cache, self.vans = {}, []
            self._save(self._cache_path, self.cache)
            self._save(self._vans_path, self.vans)

    # ---- vans seen ----

    def van_seen(self, lines, plate=None, clip=None, sighting=None, camera=None):
        """The writing read on a vehicle that stopped: works out the business name and checks it.
        Returns the entry kept (or None if nothing useful was read)."""
        w = describe_writing(lines)
        texts = [ln["text"] for ln in lines]
        numbers = []
        for t in texts:
            for n in wastemod.numbers_in(t):
                if n not in numbers:
                    numbers.append(n)
        if not (w["names"] or w["phones"] or w["websites"] or numbers):
            return None
        entry = {"time": datetime.datetime.fromtimestamp(self.clock()).isoformat(timespec="seconds"),
                 "plate": plate, "clip": clip, "sighting": sighting, "camera": camera, **w, "company": None,
                 "carrier_numbers": [n for _, n in numbers], "waste": None}
        if self.waste_on():
            try:
                entry["waste"] = self._waste_for_van(w["names"], numbers, texts)
            except Exception:
                log.exception("Couldn't check the waste carrier register")
        for name in w["names"][:2] if self.on() else []:
            try:
                info = self.check(name)
            except ValueError:
                continue
            if info.get("error") or info.get("off"):
                entry["company"] = info
                break
            if info.get("found") or entry["company"] is None:
                entry["company"] = info
            if info.get("found"):
                break
        with self._lock:
            self.vans.append(entry)
            self.vans = self.vans[-KEEP_VANS:]
            self._save(self._vans_path, self.vans)
        return entry

    def van_for(self, plate=None, clip=None, sightings=()):
        """The most recent van writing for a plate, a recording or a sighting."""
        from . import plates as platemod
        p = platemod.clean(plate) if plate else None
        ids = set(sightings or ())
        with self._lock:
            for v in reversed(self.vans):
                if (clip and v.get("clip") == clip) or (p and v.get("plate") and platemod.clean(v["plate"]) == p) \
                        or (ids and v.get("sighting") in ids):
                    return v
        return None


def compact(entry):
    """What goes on a vehicle alert."""
    if not entry:
        return None
    c = entry.get("company") or {}
    b = c.get("best") or {}
    w = entry.get("waste") or {}
    wb = w.get("best") or {}
    return {"name": entry["names"][0] if entry.get("names") else None, "phones": entry.get("phones") or [],
            "websites": entry.get("websites") or [], "company": b.get("name"), "number": b.get("number"),
            "status": b.get("status"), "flag": c.get("flag"), "verdict": c.get("verdict"),
            "pretend": bool(c.get("pretend") or w.get("pretend")),
            "waste": {"flag": w.get("flag"), "verdict": w.get("verdict"), "number": wb.get("number") or w.get("number"),
                      "name": wb.get("name"), "tier": wb.get("tier"), "expires": wb.get("expires")}
            if w.get("flag") and w.get("flag") != "error" else None}


def alert_words(v):
    """' The van says "Smith Plumbing Ltd": a registered company, active since 2012.'"""
    if not v or not (v.get("name") or v.get("waste")):
        return ""
    if not v.get("name"):
        w = v["waste"]
        return (" ⚠ " if w.get("flag") in WASTE_WARN else " ") + (w.get("verdict") or "")
    out = f' The van says "{v["name"]}".'
    if v.get("verdict") and v.get("flag") in ("ok", "late", "closed", None):
        out += " " + v["verdict"]
    w = v.get("waste") or {}
    if w.get("verdict"):
        out += (" ⚠ " if w.get("flag") in WASTE_WARN else " ") + w["verdict"]
    return out


# Waste carrier answers worth a warning.
WASTE_WARN = ("expired", "bad_number", "missing")


# ---- web routes ---------------------------------------------------------------------------------

def add_routes(app, hub):
    from fastapi import HTTPException, Request

    co = hub.smart.companies

    @app.get("/api/companies")
    def get_settings():
        return co.public()

    @app.put("/api/companies")
    async def put_settings(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return co.update_settings(body)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/companies/check")
    def check(name: str, fresh: int = 0):
        try:
            return co.check(name, fresh=bool(fresh))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/companies/van")
    def van(plate: str = "", clip: str = "", sightings: str = ""):
        """The writing read on a van: for a plate (Who's been), a recording or sightings."""
        ids = [s for s in sightings.split(",") if s][:200]
        return {"on": co.on(), "van": co.van_for(plate or None, clip or None, ids)}

    @app.get("/api/companies/waste")
    def waste(q: str, fresh: int = 0):
        """Check a business name or registration number on the waste carrier register."""
        try:
            found = wastemod.numbers_in(q)
            if found:
                region, number = found[0]
                return co.check_waste(number=number, region=region, fresh=bool(fresh))
            return co.check_waste(name=q, fresh=bool(fresh))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/companies/cache")
    def clear():
        co.forget()
        return co.public()
