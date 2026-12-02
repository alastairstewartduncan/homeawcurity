"""Whether a van's business is on the public register of waste carriers.

Anyone who carries other people's waste as a business (rubbish clearance, skips, man with a van,
gardeners taking cuttings away, builders taking rubble) must be registered as a waste carrier.
Waste handed to an unregistered carrier is often fly-tipped, and the householder can be fined
for it, so it's worth knowing before you hand anything over.

The Environment Agency's public register for England is free open data with no key:

  GET https://environment.data.gov.uk/public-register/waste-carriers-brokers/registration/CBDU123456.json
  GET https://environment.data.gov.uk/public-register/waste-carriers-brokers/registration.json?name-search=NAME

A registration number painted on the van (CBDU... upper tier, CBDL... lower tier) is looked up
directly; otherwise the business name read off the van is searched for. Only that number or name
is sent, never a picture. Upper tier registrations last three years ("expiryDate"); lower tier
ones don't expire.

Scotland (SEPA, WCR/R/...) and Northern Ireland (NIEA, ROC UT/LT ...) numbers are recognised and
shown with a link to that register, but aren't looked up: neither has an open data service.

A van that isn't a waste business (a plumber, say) that isn't on the register is shown as
nothing at all, since it doesn't need to be. For a van whose writing says rubbish clearance,
skips, waste, man and van and so on, "not on the register" is worth a look.
"""
import datetime
import hashlib
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("camhub.wastecarriers")

API = "https://environment.data.gov.uk/public-register/waste-carriers-brokers"
PUBLIC_SEARCH = "https://environment.data.gov.uk/public-register/waste-carriers-brokers/registration"
SEPA_LINK = "https://www.sepa.org.uk/regulations/waste/waste-carriers-and-brokers/"
NIEA_LINK = "https://www.daera-ni.gov.uk/services/search-registered-waste-carriers-and-brokers"
NRW_LINK = "https://naturalresources.wales/permits-and-permissions/waste-permitting/register-as-a-waste-carrier-broker-or-dealer/"
TIMEOUT = 15

# Writing on a van that says it carries other people's waste.
WASTE_WORDS = {"WASTE", "RUBBISH", "CLEARANCE", "CLEARANCES", "CLEARING", "SKIP", "SKIPS", "JUNK",
               "RECYCLING", "RECYCLE", "TIP", "TIPS", "SCRAP", "REMOVAL", "REMOVALS", "DISPOSAL",
               "DISPOSALS", "COLLECTION", "COLLECTIONS", "GRAB", "HAULAGE", "DEMOLITION", "MUCK",
               "MAN", "VAN"}
# Single words above that only count with another one ("MAN AND VAN", "GARDEN WASTE").
WEAK = {"MAN", "VAN", "COLLECTION", "COLLECTIONS", "REMOVAL", "REMOVALS", "HAULAGE", "TIP", "TIPS"}

# CBDU123456 (upper tier) and CBDL123456 (lower tier). The reader mixes up B/8, D/0, 0/O and 1/I.
NUMBER = re.compile(r"\bC\s?[B8]\s?[D0O]\s?([UL])\s?([0-9OISZ]{3,7})\b")
SEPA_NUMBER = re.compile(r"\bWCR\s?/?\s?[RB]\s?/?\s?([0-9OISZ]{5,8})\b")
NI_NUMBER = re.compile(r"\bR[O0]C\s?([UL])T\s?([0-9OISZ]{2,6})\b")
DIGITS = str.maketrans("OISZ", "0152")


def numbers_in(text):
    """Waste carrier numbers in van writing: [("england", "CBDU123456"), ("scotland", "WCR/R/1234567")]."""
    t = str(text or "").upper()
    out = []
    for region, rx, fmt in (("england", NUMBER, lambda m: "CBD" + m.group(1) + m.group(2).translate(DIGITS)),
                            ("scotland", SEPA_NUMBER, lambda m: "WCR/R/" + m.group(1).translate(DIGITS)),
                            ("northern_ireland", NI_NUMBER, lambda m: f"ROC {m.group(1)}T {m.group(2).translate(DIGITS)}")):
        for m in rx.finditer(t):
            if (region, fmt(m)) not in out:
                out.append((region, fmt(m)))
    return out[:3]


def is_waste_trade(texts):
    """Does the writing on a van say it carries away waste?"""
    ws = set()
    for t in texts or []:
        ws.update(re.findall(r"[A-Z]+", str(t).upper()))
    strong = ws & (WASTE_WORDS - WEAK)
    if strong:
        return True
    return ({"MAN", "VAN"} <= ws) or len(ws & WEAK) >= 2


def _label(v):
    if isinstance(v, dict):
        return str(v.get("label") or v.get("prefLabel") or "")
    if isinstance(v, list) and v:
        return _label(v[0])
    return str(v or "")


def _first(v):
    return v[0] if isinstance(v, list) and v else v if isinstance(v, dict) else {}


def from_item(it, today=None):
    """A register entry -> what's shown."""
    today = today or datetime.date.today()
    holder = _first(it.get("holder"))
    site = _first(it.get("site"))
    addr = _first(site.get("siteAddress")) if isinstance(site, dict) else {}
    expiry = str(it.get("expiryDate") or "")[:10] or None
    expired = False
    if expiry:
        try:
            expired = datetime.date.fromisoformat(expiry) < today
        except ValueError:
            pass
    names = [str(holder.get("name") or ""), str(addr.get("organization_name") or "")]
    return {"number": str(it.get("registrationNumber") or "")[:20],
            "name": (names[0] or names[1])[:160],
            "names": [n for n in names if n],
            "tier": _label(it.get("tier")) or None,
            "kind": _label(it.get("registrationType")) or None,
            "applicant": _label(it.get("applicantType")) or None,
            "registered": str(it.get("registrationDate") or "")[:10] or None,
            "expires": expiry, "expired": expired,
            "address": str(addr.get("address") or "")[:200],
            "area": str(addr.get("locality") or "").title() or None,
            "company_number": str(holder.get("companyNumber") or "")[:12] or None}


def items_of(d):
    if not isinstance(d, dict):
        return []
    v = d.get("items")
    if v is None:
        v = d.get("item")
    if v is None and isinstance(d.get("result"), dict):
        v = d["result"].get("items") or d["result"].get("primaryTopic")
    if isinstance(v, dict):
        v = [v]
    return [x for x in (v or []) if isinstance(x, dict)]


def nice_date(s):
    try:
        d = datetime.date.fromisoformat(str(s)[:10])
        return f"{d.day} {d.strftime('%b %Y')}"
    except ValueError:
        return None


def link_for(number=None, name=None, region="england"):
    if region == "scotland":
        return SEPA_LINK
    if region == "northern_ireland":
        return NIEA_LINK
    if number:
        return f"{PUBLIC_SEARCH}/{urllib.parse.quote(number)}"
    return PUBLIC_SEARCH + "?" + urllib.parse.urlencode({"name-search": name or ""})


def verdict(best, waste_trade, number=None, region="england"):
    """(one line, flag). flag: "ok", "expired", "missing" (a waste business not on the register),
    "bad_number" (the number on the van isn't on the register), "other_region", or None."""
    if region != "england" and number:
        where = "Scotland's (SEPA)" if region == "scotland" else "Northern Ireland's (NIEA)"
        return f"The van shows waste carrier number {number}, on {where} register. Check it there.", "other_region"
    if best:
        tier = f"{best['tier'].lower()} tier " if best.get("tier") else ""
        if best.get("expired"):
            return (f"{best['name']} was a registered waste carrier ({best['number']}) but it ran out on "
                    f"{nice_date(best['expires'])}. Don't hand waste over until they show a current one.", "expired")
        until = f", until {nice_date(best['expires'])}" if best.get("expires") else ""
        return f"{best['name']} is a registered {tier}waste carrier ({best['number']}{until}).", "ok"
    if number:
        return (f"The number on the van, {number}, isn't on the Environment Agency's waste carrier register. "
                "Ask to see their certificate before handing any waste over.", "bad_number")
    if waste_trade:
        return ("Not found on the waste carrier register by that name. They may trade under another name, "
                "or be registered in Wales or Scotland. Ask for their registration number before handing "
                "any waste over.", "missing")
    return None, None


def pretend(name=None, number=None, waste_trade=True, today=None):
    k = (number or name or "").upper()
    n = int(hashlib.sha1(k.encode()).hexdigest(), 16)
    today = today or datetime.date.today()
    best = None
    if n % 4:
        upper = n % 3 != 0
        exp = today + datetime.timedelta(days=(n % 900) - 120) if upper else None
        best = {"number": number or f"CBD{'U' if upper else 'L'}{100000 + n % 400000}",
                "name": (name or "Pretend Clearances").upper(), "names": [(name or "").upper()],
                "tier": "Upper" if upper else "Lower", "kind": "Carrier, Broker, Dealer",
                "applicant": "Sole trader", "registered": "2021-04-12",
                "expires": exp.isoformat() if exp else None, "expired": bool(exp and exp < today),
                "address": "12 High Street, Leeds, LS1 1AA", "area": "Leeds", "company_number": None}
    text, flag = verdict(best, waste_trade, number)
    return {"name": name, "number": number, "found": best is not None, "best": best, "others": [],
            "waste_trade": waste_trade, "verdict": text, "flag": flag, "pretend": True,
            "link": link_for(number, name)}


class LookupFailed(Exception):
    pass


class WasteRegister:
    """Looks up the Environment Agency's register. Answers are kept with the Companies House
    ones (companies.Companies keeps the cache)."""

    def __init__(self, opener=None, today=None):
        self.opener = opener or self._open
        self.today = today or datetime.date.today

    @staticmethod
    def _open(req):
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read()

    def _get(self, path):
        req = urllib.request.Request(API + path, headers={"Accept": "application/json",
                                                          "User-Agent": "home-camera/1.0"})
        try:
            status, body = self.opener(req)
        except urllib.error.HTTPError as e:
            status, body = e.code, b""
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise LookupFailed(f"Couldn't reach the waste carrier register ({getattr(e, 'reason', e)})")
        if status == 404:
            return None
        if status >= 300:
            raise LookupFailed(f"The waste carrier register answered {status}")
        try:
            return json.loads(body or b"{}")
        except ValueError:
            raise LookupFailed("The waste carrier register's answer wasn't readable")

    def by_number(self, number):
        d = self._get("/registration/" + urllib.parse.quote(number) + ".json")
        items = [from_item(it, self.today()) for it in items_of(d)]
        items = [it for it in items if it["number"].upper() == number.upper()] or items
        return items[0] if items else None

    def by_name(self, name, alike):
        """The closest registration to a business name, and others close to it."""
        from .companies import name_key
        q = name_key(name)
        d = self._get("/registration.json?" + urllib.parse.urlencode({"name-search": q, "_limit": 100}))
        items = [from_item(it, self.today()) for it in items_of(d)[:2000]]
        for it in items:
            cands = list(it["names"])
            for n in it["names"]:
                m = re.split(r"\b(?:T/A|TRADING AS)\b", n.upper())
                if len(m) > 1:
                    cands.append(m[-1])
            it["alike"] = round(max((alike(name, c) for c in cands), default=0.0), 3)
        items.sort(key=lambda it: (-it["alike"], it["expired"]))
        close = [it for it in items if it["alike"] >= 0.8]
        return (close[0] if close else None), close[1:4]
