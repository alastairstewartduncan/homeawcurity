"""Car tax and MOT: what the government holds about a number plate the camera has read.

When a vehicle stops on your property and its plate is read clearly, the plate is looked up with
two official UK government services, and the answer is shown on the vehicle alert, in the Who's
been log and on the recording:

- DVLA Vehicle Enquiry Service (VES): make, colour, year, fuel, tax status and when it's due,
  MOT status and when it runs out. Needs a free API key from the DVLA.
  POST https://driver-vehicle-licensing.api.gov.uk/vehicle-enquiry/v1/vehicles, header x-api-key,
  body {"registrationNumber": "AB12CDE"}.
- DVSA MOT history API (optional): model, every MOT test with its mileage, result, failures and
  advisories, and any outstanding recall. Needs its own free registration, which gives a client
  ID, client secret, API key and token URL (Microsoft Entra, client credentials).
  GET https://history.mot.api.gov.uk/v1/trade/vehicles/registration/AB12CDE

Safety recalls (recalls.py): the MOT history API says whether this exact vehicle has a recall
that hasn't been fixed, and the DVSA's open list of every recall (downloaded weekly, matched on
this PC) gives the recalls for that make and model built around that year.

Only the number plate is sent, nothing else (no pictures, no times, nothing about you). Answers
are kept for 24 hours per plate (smart/vehicle-info.json), so a car parked all day is looked up
once. Nothing happens until a key is entered in Settings > Car tax and MOT; "pretend" makes up
believable answers to try it without one.

Settings in config.json under "vehicle_info" (the keys are never sent back to the web page):
  {"enabled": true, "pretend": false, "cache_hours": 24, "dvla_key": "",
   "mot_client_id": "", "mot_client_secret": "", "mot_api_key": "", "mot_token_url": ""}
"""
import datetime
import hashlib
import json
import logging
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import recalls as recallmod

log = logging.getLogger("camhub.vehicleinfo")

DVLA_URL = "https://driver-vehicle-licensing.api.gov.uk/vehicle-enquiry/v1/vehicles"
MOT_URL = "https://history.mot.api.gov.uk/v1/trade/vehicles/registration/"
MOT_SCOPE = "https://tapi.dvsa.gov.uk/.default"
TIMEOUT = 12
ERROR_RETRY = 600          # a failed lookup is tried again after 10 minutes, not straight away
KEEP = 1000                # plates remembered at most
KEEP_DAYS = 30

DVLA_REGISTER = "https://register-for-ves.driver-vehicle-licensing.api.gov.uk/"
MOT_REGISTER = "https://documentation.history.mot.api.gov.uk/mot-history-api/register"

SECRETS = ("dvla_key", "mot_client_id", "mot_client_secret", "mot_api_key")
DEFAULTS = {"enabled": True, "pretend": False, "cache_hours": 24, "recall_list": True, "dvla_key": "",
            "mot_client_id": "", "mot_client_secret": "", "mot_api_key": "", "mot_token_url": ""}


def clean_plate(plate):
    return "".join(ch for ch in str(plate or "").upper() if ch.isalnum())[:8]


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    for k in ("enabled", "pretend", "recall_list"):
        if k in body:
            out[k] = bool(body[k])
    if "cache_hours" in body:
        try:
            out["cache_hours"] = int(max(1, min(168, int(body["cache_hours"]))))
        except (TypeError, ValueError):
            raise ValueError("Keep answers for a number of hours, 1 to 168")
    for k in SECRETS:
        if k in body and body[k] is not None:
            v = str(body[k]).strip()
            # The page shows a placeholder for a saved key; only something new replaces it.
            if v != "saved":
                out[k] = v[:400]
    if "mot_token_url" in body and body["mot_token_url"] is not None:
        url = str(body["mot_token_url"]).strip()[:400]
        if url and not url.startswith("https://login.microsoftonline.com/"):
            raise ValueError("The token URL should start with https://login.microsoftonline.com/ "
                             "(it's in the email from the DVSA)")
        out["mot_token_url"] = url
    return out


# ---- making the answers readable ------------------------------------------------------------

def _date(s):
    """'2025-03-01' or '2025-03-01T10:44:25.000Z' -> date, or None."""
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(str(s)[:10])
    except ValueError:
        try:
            return datetime.datetime.strptime(str(s)[:10], "%Y.%m.%d").date()
        except ValueError:
            return None


def nice_date(s):
    d = _date(s)
    return f"{d.day} {d.strftime('%b %Y')}" if d else None


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _title(s):
    s = str(s or "").strip()
    if not s:
        return ""
    # DVLA sends capitals (FORD, SILVER); keep short ones like BMW, VW, MG as they are.
    return " ".join(w if len(w) <= 3 and w.isalpha() and w.isupper() else w.capitalize() for w in s.split())


def from_dvla(d):
    tax, mot = d.get("taxStatus"), d.get("motStatus")
    return {"make": _title(d.get("make")), "colour": _title(d.get("colour")),
            "year": _int(d.get("yearOfManufacture")) or _int(d.get("yearOfFirstRegistration")),
            "first_registered": d.get("monthOfFirstRegistration"),
            "fuel": _title(d.get("fuelType")), "engine_cc": _int(d.get("engineCapacity")),
            "co2": _int(d.get("co2Emissions")),
            "tax": tax or None, "tax_due": d.get("taxDueDate"),
            "mot": mot or None, "mot_expiry": d.get("motExpiry") or d.get("motExpiryDate"),
            "export": bool(d.get("markedForExport")), "v5c": d.get("dateOfLastV5CIssued"),
            "wheelplan": d.get("wheelplan") or d.get("wheelPlan")}


def from_mot(d):
    tests = []
    for t in d.get("motTests") or []:
        if not isinstance(t, dict):
            continue
        defects = [{"text": str(x.get("text") or "")[:300], "type": str(x.get("type") or "").upper(),
                    "dangerous": bool(x.get("dangerous"))}
                   for x in (t.get("defects") or t.get("rfrAndComments") or []) if isinstance(x, dict)]
        miles = _int(t.get("odometerValue"))
        unit = str(t.get("odometerUnit") or "MI").upper()
        if miles is not None and unit.startswith("K"):
            miles = int(miles * 0.621371)
        tests.append({"date": str(t.get("completedDate") or "")[:10], "result": str(t.get("testResult") or "").upper(),
                      "expiry": str(t.get("expiryDate") or "")[:10] or None,
                      "miles": miles if t.get("odometerResultType", "READ") in ("READ", None) else None,
                      "defects": defects})
    tests.sort(key=lambda t: t["date"], reverse=True)
    out = {"make": _title(d.get("make")), "model": _title(d.get("model")),
           "colour": _title(d.get("primaryColour")), "fuel": _title(d.get("fuelType")),
           "first_used": str(d.get("firstUsedDate") or d.get("registrationDate") or "")[:10] or None,
           "recall": d.get("hasOutstandingRecall"), "mot_due": d.get("motTestDueDate"), "tests": tests}
    miles = next((t["miles"] for t in tests if t["miles"]), None)
    out["miles"] = miles
    return out


def finish(info):
    """Adds the warnings and the one-line summary to an answer."""
    warn = []
    tax, mot = (info.get("tax") or ""), (info.get("mot") or "")
    if tax.lower() == "untaxed":
        warn.append("Not taxed")
    elif tax.lower() == "sorn":
        warn.append("SORN (declared off the road)")
    if mot.lower() == "not valid":
        warn.append("No valid MOT")
    if info.get("recall") == "yes":
        warn.append("Outstanding safety recall")
    if info.get("export"):
        warn.append("Marked for export")
    info["warnings"] = warn
    info["summary"] = summary(info)
    return info


def describe(info):
    """'Silver Ford Focus, 2019'"""
    h = info.get("history") or {}
    model = h.get("model")
    make = info.get("make") or h.get("make") or ""
    name = " ".join(x for x in (info.get("colour") or h.get("colour"), make, model) if x)
    return f"{name}, {info['year']}" if name and info.get("year") else name


def summary(info):
    if not info or not info.get("found"):
        return ""
    parts = []
    d = describe(info)
    if d:
        parts.append(d + ".")
    tax = info.get("tax")
    if tax:
        due = nice_date(info.get("tax_due"))
        parts.append(f"Taxed until {due}." if tax.lower() == "taxed" and due else
                     "Not taxed." if tax.lower() == "untaxed" else f"Tax: {tax}.")
    mot = info.get("mot")
    exp = nice_date(info.get("mot_expiry"))
    if mot:
        parts.append(f"MOT until {exp}." if mot.lower() == "valid" and exp else
                     "No valid MOT." if mot.lower() == "not valid" else
                     "No MOT needed yet." if "no details" in mot.lower() or "no results" in mot.lower() else f"MOT: {mot}.")
    miles = (info.get("history") or {}).get("miles")
    if miles:
        parts.append(f"{miles:,} miles at last MOT.")
    if info.get("recall") == "yes":
        parts.append("Has a safety recall that hasn't been fixed.")
    elif info.get("recalls"):
        n = len(info["recalls"])
        parts.append(f"{n} safety recall{'s' if n != 1 else ''} for this model"
                     f"{' (this one is fixed or not affected)' if info.get('recall') == 'no' else ''}.")
    text = " ".join(parts)
    return ("Pretend: " + text) if info.get("pretend") else text


def compact(info):
    """The bits that go on an alert."""
    if not info or not info.get("found"):
        return None
    h = info.get("history") or {}
    return {"plate": info.get("plate"), "make": info.get("make") or h.get("make"), "model": h.get("model"),
            "colour": info.get("colour") or h.get("colour"), "year": info.get("year"),
            "tax": info.get("tax"), "tax_due": info.get("tax_due"), "mot": info.get("mot"),
            "mot_expiry": info.get("mot_expiry"), "miles": h.get("miles"),
            "recall": info.get("recall"), "recalls": len(info.get("recalls") or []),
            "warnings": info.get("warnings") or [], "summary": info.get("summary"),
            "pretend": bool(info.get("pretend"))}


def links(plate):
    p = clean_plate(plate)
    return {"tax": "https://vehicleenquiry.service.gov.uk/",
            "mot": f"https://www.check-mot.service.gov.uk/results?registration={urllib.parse.quote(p)}",
            "recalls": recallmod.CHECK_URL,
            "value": "https://www.parkers.co.uk/pricing/"}


# ---- pretend answers, to try it without a key ----------------------------------------------

MAKES = [("Ford", "Focus", "Petrol"), ("Vauxhall", "Corsa", "Petrol"), ("Volkswagen", "Golf", "Diesel"),
         ("Toyota", "Yaris", "Hybrid Electric"), ("BMW", "3 Series", "Diesel"), ("Nissan", "Qashqai", "Petrol"),
         ("Kia", "Sportage", "Petrol"), ("Tesla", "Model 3", "Electricity"), ("Ford", "Transit Custom", "Diesel")]
COLOURS = ["Silver", "Black", "White", "Grey", "Blue", "Red"]
ADVISORIES = ["Nearside front tyre worn close to legal limit", "Front brake discs slightly worn",
              "Oil leak, but not excessive", "Offside rear suspension arm pin or bush has slight play",
              "Windscreen damage but not adversely affecting driver's view"]


def year_of(plate):
    """The year from a current-style UK plate (AB12 CDE: 12 -> 2012, 62 -> 2012)."""
    p = clean_plate(plate)
    if len(p) == 7 and p[2:4].isdigit():
        n = int(p[2:4])
        n = n - 50 if n > 50 else n
        if 1 <= n <= 30:
            return 2000 + n
    return None


def pretend(plate, today=None):
    p = clean_plate(plate)
    today = today or datetime.date.today()
    n = int(hashlib.sha1(p.encode()).hexdigest(), 16)
    make, model, fuel = MAKES[n % len(MAKES)]
    year = year_of(p) or (today.year - 2 - n % 12)
    untaxed, no_mot = n % 7 == 0, n % 11 == 0
    tax_due = today.replace(day=1) + datetime.timedelta(days=40 + n % 300)
    mot_exp = today + datetime.timedelta(days=(-30 if no_mot else 20 + n % 330))
    tests, miles = [], 6000 + n % 4000
    for y in range(max(year + 3, today.year - 5), today.year + 1):
        when = datetime.date(y, mot_exp.month, min(mot_exp.day, 28)) - datetime.timedelta(days=365)
        if when > today:
            continue
        miles += 6000 + (n >> y % 16) % 5000
        failed = (n >> (y % 20)) % 6 == 0
        adv = [{"text": ADVISORIES[(n + y) % len(ADVISORIES)], "type": "ADVISORY", "dangerous": False}]
        if failed:
            adv.insert(0, {"text": "Headlamp aim too high", "type": "MAJOR", "dangerous": False})
        tests.append({"date": when.isoformat(), "result": "FAILED" if failed else "PASSED",
                      "expiry": None if failed else (when + datetime.timedelta(days=365)).isoformat(),
                      "miles": miles, "defects": adv})
    tests.sort(key=lambda t: t["date"], reverse=True)
    info = {"plate": p, "found": True, "pretend": True, "make": make, "colour": COLOURS[n % len(COLOURS)],
            "year": year, "first_registered": f"{year}-{(n % 12) + 1:02d}", "fuel": fuel,
            "engine_cc": None if fuel == "Electricity" else 1000 + (n % 10) * 100,
            "tax": "Untaxed" if untaxed else "Taxed", "tax_due": tax_due.isoformat(),
            "mot": "Not valid" if no_mot else "Valid", "mot_expiry": mot_exp.isoformat(), "export": False,
            "history": {"make": make.upper(), "model": model, "colour": None, "fuel": fuel, "recall": n % 13 == 0,
                        "tests": tests, "miles": tests[0]["miles"] if tests else None},
            "checked": datetime.datetime.now().isoformat(timespec="seconds"), "sources": ["pretend"]}
    info["recall"] = "yes" if n % 13 == 0 else "unknown" if n % 5 == 0 else "no"
    info["recalls"] = [r for r in recallmod.PRETEND if r["from"] - 1 <= year <= r["to"] + 1] if n % 3 == 0 else []
    if info["recall"] == "yes" and not info["recalls"]:
        info["recalls"] = recallmod.PRETEND[:1]
    return finish(info)


# ---- the lookups ----------------------------------------------------------------------------

class LookupFailed(Exception):
    pass


class VehicleInfo:
    def __init__(self, config, folder, threaded=True, opener=None, clock=time.time):
        self.config = config
        self.folder = folder
        self.clock = clock
        self.opener = opener or self._open
        self._path = os.path.join(folder, "vehicle-info.json")
        self._lock = threading.RLock()
        self._token = (None, 0.0)
        self._pause_until = 0.0
        self.last_error = None
        self.threaded = threaded
        self._jobs = queue.Queue(maxsize=50)
        self._worker = None
        self._waiting = set()
        self.cache = {}
        try:
            with open(self._path, encoding="utf-8") as f:
                c = json.load(f)
                self.cache = c if isinstance(c, dict) else {}
        except (OSError, ValueError):
            pass
        self.config.data["vehicle_info"] = clean_settings({}, self.config.data.get("vehicle_info"))
        # The DVSA's list of recalls, downloaded weekly once lookups are on (recalls.py).
        self.recalls = recallmod.RecallList(folder, threaded=threaded)

    # ---- settings ----

    @property
    def settings(self):
        return self.config.data["vehicle_info"]

    def has_dvla(self):
        return bool(self.settings["dvla_key"])

    def has_mot(self):
        s = self.settings
        return bool(s["mot_client_id"] and s["mot_client_secret"] and s["mot_api_key"] and s["mot_token_url"])

    def on(self):
        s = self.settings
        return bool(s["enabled"]) and (bool(s["pretend"]) or self.has_dvla() or self.has_mot())

    def public(self):
        s = self.settings
        return {"enabled": s["enabled"], "pretend": s["pretend"], "cache_hours": s["cache_hours"],
                "recall_list": s["recall_list"], "recall_status": self.recalls.status(),
                "on": self.on(), "dvla": self.has_dvla(), "mot": self.has_mot(),
                "mot_token_url": s["mot_token_url"],
                "saved": {k: bool(s[k]) for k in SECRETS}, "last_error": self.last_error,
                "remembered": len(self.cache), "register": {"dvla": DVLA_REGISTER, "mot": MOT_REGISTER}}

    def update_settings(self, body):
        with self._lock:
            old = dict(self.settings)
            new = clean_settings(body, old)
            self.config.data["vehicle_info"] = new
            self.config.save()
            if any(new[k] != old[k] for k in SECRETS + ("mot_token_url",)):
                self._token = (None, 0.0)
                self._pause_until = 0.0
                self.last_error = None
                # New keys: what failed before may work now.
                self.cache = {k: v for k, v in self.cache.items() if not (v.get("info") or {}).get("error")}
            return self.public()

    # ---- the cache ----

    def cached(self, plate):
        """A recent answer for this plate, or None. Pretend answers are never kept."""
        p = clean_plate(plate)
        if self.settings["pretend"]:
            return pretend(p) if len(p) >= 2 else None
        with self._lock:
            c = self.cache.get(p)
        if not c:
            return None
        info = c.get("info") or {}
        age = self.clock() - c.get("t", 0)
        if age > (ERROR_RETRY if info.get("error") else self.settings["cache_hours"] * 3600):
            return None
        return info

    def _keep(self, p, info):
        with self._lock:
            self.cache[p] = {"t": self.clock(), "info": info}
            cut = self.clock() - KEEP_DAYS * 86400
            self.cache = {k: v for k, v in self.cache.items() if v.get("t", 0) >= cut}
            if len(self.cache) > KEEP:
                for k, _ in sorted(self.cache.items(), key=lambda kv: kv[1].get("t", 0))[:len(self.cache) - KEEP]:
                    del self.cache[k]
            try:
                os.makedirs(self.folder, exist_ok=True)
                tmp = self._path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.cache, f)
                os.replace(tmp, self._path)
            except OSError:
                log.exception("Couldn't save the car tax and MOT answers")

    def forget(self, plate=None):
        with self._lock:
            if plate:
                self.cache.pop(clean_plate(plate), None)
            else:
                self.cache = {}
            self._keep_all()

    def _keep_all(self):
        try:
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump(self.cache, f)
        except OSError:
            pass

    # ---- looking up ----

    def lookup(self, plate, fresh=False):
        """What the DVLA (and DVSA, with a key) hold about this plate. Uses the answer from the
        last 24 hours if there is one. Returns {"plate", "found", ...} or {"error": "..."}."""
        p = clean_plate(plate)
        if len(p) < 2:
            raise ValueError("That isn't a number plate")
        if not self.on():
            return {"plate": p, "found": False, "error": "Car tax and MOT lookups are off: add a DVLA key in Settings."}
        if self.settings["pretend"]:
            return pretend(p)
        if not fresh:
            c = self.cached(p)
            if c is not None:
                return c
        if self.clock() < self._pause_until:
            return {"plate": p, "found": False, "error": "Asked too often; trying again in a minute."}
        info = {"plate": p, "found": False, "pretend": False, "sources": [],
                "checked": datetime.datetime.fromtimestamp(self.clock()).isoformat(timespec="seconds")}
        errors, not_found = [], 0
        if self.has_dvla():
            try:
                d = self._dvla(p)
                if d is None:
                    not_found += 1
                else:
                    info.update(from_dvla(d))
                    info["found"] = True
                    info["sources"].append("dvla")
            except LookupFailed as e:
                errors.append(f"DVLA: {e}")
        if self.has_mot():
            try:
                d = self._mot(p)
                if d is None:
                    not_found += 1
                else:
                    h = from_mot(d)
                    info["history"] = h
                    info["found"] = True
                    info["sources"].append("mot")
                    for k in ("make", "colour", "fuel"):
                        if not info.get(k) and h.get(k):
                            info[k] = h[k]
                    if not info.get("year") and h.get("first_used"):
                        info["year"] = _int(h["first_used"][:4])
                    if not info.get("mot") and h["tests"]:
                        t = h["tests"][0]
                        exp = next((x["expiry"] for x in h["tests"] if x["expiry"]), None)
                        info["mot_expiry"] = exp
                        info["mot"] = "Valid" if exp and _date(exp) and _date(exp) >= datetime.date.today() else "Not valid"
                        if t["result"] == "FAILED" and not exp:
                            info["mot"] = "Not valid"
            except LookupFailed as e:
                errors.append(f"MOT history: {e}")
        if info["found"]:
            self._add_recalls(info)
        if errors and not info["found"]:
            info["error"] = " ".join(errors)
            self.last_error = info["error"]
        else:
            self.last_error = " ".join(errors) or None
        finish(info)
        self._keep(p, info)
        return info

    def _add_recalls(self, info):
        """Whether this vehicle has a recall not yet fixed (MOT history), and the recalls for its
        make and model around its year (the DVSA list; needs the model, which only the MOT
        history gives)."""
        h = info.get("history") or {}
        info["recall"] = recallmod.recall_state(h.get("recall"))
        info["recalls"] = []
        if not self.settings["recall_list"]:
            return
        make, model = info.get("make") or h.get("make"), h.get("model")
        if make and model:
            try:
                info["recalls"] = self.recalls.find(make, model, info.get("year"))
            except Exception:
                log.exception("Couldn't match the recalls list")

    def lookup_async(self, plate, done=None):
        """Looks the plate up in the background, then calls done(info). Several asks for the same
        plate at once make one lookup."""
        p = clean_plate(plate)
        if len(p) < 2 or not self.on():
            return
        c = self.cached(p)
        if c is not None:
            if done:
                done(c)
            return
        if not self.threaded:
            info = self.lookup(p)
            if done:
                done(info)
            return
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._work, name="vehicle-info", daemon=True)
                self._worker.start()
        try:
            self._jobs.put_nowait((p, done))
        except queue.Full:
            pass

    def _work(self):
        while True:
            p, done = self._jobs.get()
            try:
                info = self.lookup(p)
                if done:
                    done(info)
            except Exception:
                log.exception("Couldn't look up a number plate")

    # ---- the two services ----

    @staticmethod
    def _open(req):
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read()

    def _call(self, req, who):
        try:
            status, body = self.opener(req)
        except urllib.error.HTTPError as e:
            status, body = e.code, (e.read() if hasattr(e, "read") else b"")
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise LookupFailed(f"couldn't reach the service ({getattr(e, 'reason', e)})")
        if status == 404:
            return None
        if status == 429:
            self._pause_until = self.clock() + 60
            raise LookupFailed("asked too often, trying again shortly")
        if status in (401, 403):
            raise LookupFailed(f"the {who} wasn't accepted. Check it in Settings > Car tax and MOT.")
        if status == 400:
            return None     # not a plate they know the shape of
        if status >= 300:
            raise LookupFailed(f"the service answered {status}")
        try:
            return json.loads(body or b"{}")
        except ValueError:
            raise LookupFailed("the answer wasn't readable")

    def _dvla(self, p):
        req = urllib.request.Request(DVLA_URL, data=json.dumps({"registrationNumber": p}).encode(), method="POST",
                                     headers={"x-api-key": self.settings["dvla_key"],
                                              "Content-Type": "application/json", "Accept": "application/json"})
        return self._call(req, "DVLA API key")

    def _mot_token(self):
        tok, until = self._token
        if tok and self.clock() < until - 60:
            return tok
        s = self.settings
        form = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": s["mot_client_id"],
                                       "client_secret": s["mot_client_secret"], "scope": MOT_SCOPE}).encode()
        req = urllib.request.Request(s["mot_token_url"], data=form, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        d = self._call(req, "MOT history client ID or secret")
        if not d or not d.get("access_token"):
            raise LookupFailed("the MOT history sign-in didn't give a token. Check the client ID, secret and token URL.")
        self._token = (d["access_token"], self.clock() + float(d.get("expires_in") or 3600))
        return d["access_token"]

    def _mot(self, p):
        req = urllib.request.Request(MOT_URL + urllib.parse.quote(p), method="GET",
                                     headers={"Authorization": f"Bearer {self._mot_token()}",
                                              "X-API-Key": self.settings["mot_api_key"],
                                              "Accept": "application/json"})
        return self._call(req, "MOT history API key")


# ---- web routes -----------------------------------------------------------------------------

def add_routes(app, hub):
    from fastapi import HTTPException, Request

    vi = hub.smart.vehicle_info

    def with_links(info):
        info = dict(info or {})
        if info.get("plate"):
            info["links"] = links(info["plate"])
        return info

    @app.get("/api/vehicle-info")
    def get_settings():
        return vi.public()

    @app.put("/api/vehicle-info")
    async def put_settings(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return vi.update_settings(body)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/vehicle-info/plate/{plate}")
    def plate_info(plate: str, look: int = 1, fresh: int = 0):
        """What's known about a plate. look=0 only gives an answer already kept."""
        p = clean_plate(plate)
        if len(p) < 2:
            raise HTTPException(400, "That isn't a number plate")
        if not vi.on():
            return {"plate": p, "found": False, "off": True, "links": links(p)}
        info = vi.lookup(p, fresh=bool(fresh)) if look else (vi.cached(p) or {"plate": p, "found": False})
        return with_links(info)

    @app.get("/api/vehicle-info/clip/{clip_id}")
    def clip_info(clip_id: str):
        """The number plates read in a recording, each with what's known about it."""
        plates = hub.smart.plates_in_clip(clip_id)
        out = []
        for p in plates:
            info = (vi.lookup(p) if vi.on() else {"plate": p, "found": False, "off": True})
            out.append(with_links(info))
        return {"on": vi.on(), "vehicles": out}

    @app.delete("/api/vehicle-info/cache")
    def clear_cache():
        vi.forget()
        return vi.public()
