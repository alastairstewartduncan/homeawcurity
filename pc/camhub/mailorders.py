"""Which order is that parcel? Reads your delivery emails and matches parcels to them.

When a parcel is left on the doorstep, the alert says which order it probably is ("Probably
your Argos order: Kettle, with DPD"), worked out from the emails shops and couriers send:
order confirmed, dispatched, out for delivery (often with a time slot), delivered.

How it works, all on this PC:
- Off until you turn it on and give your email address and an app password (Smart tab >
  Deliveries > Match parcels to your delivery emails). The PC then looks at your inbox over IMAP
  every 10 minutes, and straight away when a parcel turns up.
- It only opens the last 14 days of emails whose sender or subject look like a delivery, and
  never marks anything as read, moves or deletes anything (the folder is opened read-only).
- From each delivery email it keeps only a short summary: the shop, courier, item, order and
  tracking numbers, what stage it's at, the day and time slot it's due, and when it was
  delivered. The emails themselves aren't kept. Nothing is sent anywhere else.
- When a parcel turns up, the orders are scored: a "delivered" email from around then counts
  most, then "out for delivery" today and a time slot that fits, then one due today. A
  "delivered" email often comes a few minutes after the parcel; if it changes the answer, a
  short follow-up alert says which order it was.

The app password is kept in config.json, encrypted for this PC on Windows.

Settings live in config.json under "mail_orders":
    {"enabled": false, "address": "", "user": "", "password": "", "host": "", "port": 993,
     "folder": "INBOX", "days": 14}
"""
import base64
import datetime
import email
import email.header
import email.utils
import html
import imaplib
import json
import logging
import os
import re
import socket
import threading
import time

log = logging.getLogger("camhub.mailorders")

DEFAULTS = {"enabled": False, "address": "", "user": "", "password": "", "host": "", "port": 993,
            "folder": "INBOX", "days": 14}
CHECK_EVERY = 600           # seconds between inbox checks
RECHECKS = (90, 300, 900)   # after a parcel arrives: look again for the "delivered" email
TIMEOUT = 30
MAX_SIZE = 3_000_000        # bigger emails aren't opened
MAX_PER_CHECK = 200
KEEP_DAYS = 30
TEXT_LIMIT = 30_000
PROBABLY, MAYBE = 55, 20

# Email providers worked out from the address, so the server usually needn't be typed.
PROVIDERS = {
    "gmail.com": "imap.gmail.com", "googlemail.com": "imap.gmail.com",
    "yahoo.com": "imap.mail.yahoo.com", "yahoo.co.uk": "imap.mail.yahoo.com", "ymail.com": "imap.mail.yahoo.com",
    "icloud.com": "imap.mail.me.com", "me.com": "imap.mail.me.com", "mac.com": "imap.mail.me.com",
    "aol.com": "imap.aol.com", "aol.co.uk": "imap.aol.com",
    "btinternet.com": "mail.btinternet.com", "btopenworld.com": "mail.btinternet.com",
    "sky.com": "imap.tools.sky.com", "virginmedia.com": "imap.virginmedia.com",
    "talktalk.net": "mail.talktalk.net", "gmx.com": "imap.gmx.com", "gmx.co.uk": "imap.gmx.com",
    "zoho.com": "imap.zoho.eu", "fastmail.com": "imap.fastmail.com",
    "outlook.com": "outlook.office365.com", "hotmail.com": "outlook.office365.com",
    "hotmail.co.uk": "outlook.office365.com", "live.com": "outlook.office365.com",
    "live.co.uk": "outlook.office365.com", "msn.com": "outlook.office365.com",
}
APP_PASSWORD_HELP = {
    "imap.gmail.com": "https://myaccount.google.com/apppasswords",
    "imap.mail.yahoo.com": "https://login.yahoo.com/account/security",
    "imap.mail.me.com": "https://account.apple.com/account/manage",
    "imap.aol.com": "https://login.aol.com/account/security",
}
MICROSOFT = "outlook.office365.com"

COURIERS = [
    # (name, sender domains, words in the email)
    ("Royal Mail", ("royalmail.com", "royalmail.co.uk"), ("royal mail",)),
    ("Parcelforce", ("parcelforce.co.uk", "parcelforce.com"), ("parcelforce",)),
    ("DPD", ("dpd.co.uk", "dpdlocal.co.uk", "dpd.com"), ("dpd",)),
    ("Evri", ("evri.com", "hermes-europe.co.uk", "myhermes.co.uk"), ("evri", "hermes")),
    ("Yodel", ("yodel.co.uk",), ("yodel",)),
    ("DHL", ("dhl.com", "dhl.co.uk", "dhlparcel.co.uk"), ("dhl",)),
    ("UPS", ("ups.com",), ("ups",)),
    ("FedEx", ("fedex.com",), ("fedex",)),
    ("InPost", ("inpost.co.uk",), ("inpost",)),
    ("Amazon", ("amazon.co.uk", "amazon.com"), ("amazon logistics", "amazon delivery")),
    ("APC", ("apc-overnight.com",), ("apc overnight",)),
    ("DX", ("dxdelivery.com",), ("dx delivery",)),
]
SHOPS = {"amazon": "Amazon", "argos": "Argos", "ebay": "eBay", "johnlewis": "John Lewis", "currys": "Currys",
         "asos": "ASOS", "next": "Next", "boots": "Boots", "screwfix": "Screwfix", "toolstation": "Toolstation",
         "ikea": "IKEA", "very": "Very", "temu": "Temu", "shein": "SHEIN", "aliexpress": "AliExpress",
         "etsy": "Etsy", "wayfair": "Wayfair", "zalando": "Zalando", "marksandspencer": "M&S", "hm": "H&M",
         "apple": "Apple", "tesco": "Tesco", "sainsburys": "Sainsbury's", "wickes": "Wickes", "bq": "B&Q",
         "diy": "B&Q", "halfords": "Halfords", "superdrug": "Superdrug", "lookfantastic": "LOOKFANTASTIC",
         "vinted": "Vinted", "zara": "Zara", "uniqlo": "Uniqlo", "jdsports": "JD Sports", "nike": "Nike",
         "adidas": "adidas", "scan": "Scan", "overclockers": "Overclockers", "ao": "AO", "dunelm": "Dunelm",
         "hobbycraft": "Hobbycraft", "petsathome": "Pets at Home", "zooplus": "zooplus", "chewy": "Chewy"}
COURIER_ONLY = {c[0] for c in COURIERS} - {"Amazon"}

DELIVERY_WORDS = re.compile(
    r"\b(dispatch(ed)?|shipped|shipping|on (its|it's|it is|the) way|out for delivery|arriving|arrives|"
    r"delivered|delivery|deliver(ing)?|your (parcel|package|order)|order confirm(ed|ation)?|tracking|"
    r"missed you|collect(ion)? (point|from))\b", re.I)
NOT_DELIVERY = re.compile(r"\b(survey|review your|rate your|how did we do|feedback|newsletter|unsubscribe "
                          r"from|% off|sale ends|black friday deals|refund|return(ed)? to (us|sender)|"
                          r"your return)\b", re.I)
STAGES = [  # (stage, words), checked in this order
    ("missed", r"sorry we missed you|we missed you|attempted (to deliver|delivery)|(could ?n[o']t|"
               r"unable to|were unable to) deliver|failed delivery|delivery (was )?unsuccessful"),
    ("delivered", r"(?<!will be )(?<!to be )(?<!being )(?<!been )\bdelivered\b(?! (by|between|on|to you on|"
                  r"tomorrow|today between))|has been delivered|was delivered|been delivered|your (parcel|order|"
                  r"package) (has )?arrived|left (in|at|with|behind)|handed to (you|a neighbour|resident)|"
                  r"posted through (your|the) letterbox"),
    ("out", r"out for delivery|arriving today|arrives today|on (its|the) way (to you )?today|with (our|your|the) "
            r"driver|delivery (is )?today|due today|coming today|being delivered today|delivered today between|"
            r"today between|you're next|next stop"),
    ("shipped", r"dispatched|shipped|on (its|it's|the) way|has left|in transit|handed (over )?to|"
                r"with (the )?courier|arriving|arrives|will be delivered|expected (on|by|delivery)|estimated delivery"),
    ("ordered", r"^ordered\b|order (is )?confirm|thanks for your order|thank you for (your|shopping)|order (received|placed)|"
                r"we('ve| have) (got|received) your order|order summary|order acknowledg"),
]
STAGE_TEXT = {"ordered": "ordered", "shipped": "on its way", "out": "out for delivery",
              "delivered": "delivered", "missed": "missed delivery"}
STAGE_RANK = {"ordered": 0, "shipped": 1, "out": 2, "missed": 3, "delivered": 4}

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
DUE_WORD = re.compile(r"\b(arriv\w*|deliver\w*|due|expected|estimated|get it|eta)\b", re.I)
TIME = r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"
WINDOW_RE = re.compile(r"(?:between\s+)?" + TIME + r"\s*(?:and|-|–|—|to|until)\s*" + TIME, re.I)
DELIVERED_AT = re.compile(r"delivered\D{0,40}?\bat\s+" + TIME, re.I)
ORDER_RE = re.compile(r"\border\s*(?:number|no\.?|num|#|ref(?:erence)?|id)?\s*[:#]?\s*(?:is\s+)?"
                      r"([A-Z0-9][A-Z0-9\-]{3,28})\b", re.I)
AMAZON_ORDER = re.compile(r"\b\d{3}-\d{7}-\d{7}\b")
TRACK_RE = re.compile(r"\b(?:tracking|parcel|consignment|shipment)\s*(?:number|no\.?|code|id|ref(?:erence)?)\s*"
                      r"(?:is\s*)?[:#]?\s*([A-Z0-9][A-Z0-9 ]{6,30}[A-Z0-9])\b", re.I)
TRACK_SHAPES = [re.compile(p) for p in (r"\b[A-Z]{2}\d{9}GB\b", r"\b1Z[0-9A-Z]{16}\b", r"\bJ[DJ]\d{14,18}\b",
                                        r"\bH[0-9A-Z]{15}\b", r"\bT[0-9A-Z]{15}\b")]
FROM_SHOP = re.compile(r"\b(?:parcel|order|delivery|package|item)s?\s+from\s+([A-Z0-9][\w&'.\-]*(?:\s+[A-Z][\w&'.\-]*){0,3})")


# ---- the password, encrypted for this PC on Windows ----

def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    # CRYPTPROTECT_LOCAL_MACHINE (4): the recorder (SYSTEM) and the tray can both read it.
    if protect:
        ok = fn(ctypes.byref(src), None, None, None, None, 0x5, ctypes.byref(out))
    else:
        ok = fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out))
    if not ok:
        raise OSError("Windows couldn't encrypt the password")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def hide(password):
    if not password:
        return ""
    raw = password.encode("utf-8")
    if os.name == "nt":
        try:
            return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode()
        except Exception:
            log.warning("Couldn't encrypt the email password; keeping it encoded only")
    return "b64:" + base64.b64encode(raw).decode()


def reveal(stored):
    stored = str(stored or "")
    try:
        if stored.startswith("dpapi:"):
            return _dpapi(base64.b64decode(stored[6:]), False).decode("utf-8")
        if stored.startswith("b64:"):
            return base64.b64decode(stored[4:]).decode("utf-8")
    except Exception:
        log.warning("Couldn't read the saved email password")
        return ""
    return stored


# ---- settings ----

def guess_host(address):
    domain = str(address or "").rpartition("@")[2].strip().lower()
    return PROVIDERS.get(domain, "")


def clean_settings(body, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    body = body if isinstance(body, dict) else {}
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "address" in body:
        a = str(body["address"] or "").strip()[:200]
        if a and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", a):
            raise ValueError("That doesn't look like an email address")
        out["address"] = a
    if "user" in body:
        out["user"] = str(body["user"] or "").strip()[:200]
    if "host" in body:
        h = str(body["host"] or "").strip().lower()[:200]
        if h and not re.match(r"^[a-z0-9.\-]+$", h):
            raise ValueError("The mail server should be a name like imap.gmail.com")
        out["host"] = h
    if "port" in body:
        try:
            out["port"] = max(1, min(65535, int(body["port"])))
        except (TypeError, ValueError):
            raise ValueError("The port should be a number, usually 993")
    if "folder" in body:
        out["folder"] = (str(body["folder"] or "").strip() or "INBOX")[:100]
    if "days" in body:
        try:
            out["days"] = max(2, min(30, int(body["days"])))
        except (TypeError, ValueError):
            pass
    if body.get("password") is not None:
        p = str(body["password"])
        # The page shows "saved" for a saved password; only something new replaces it.
        if p != "saved":
            out["password"] = hide(p.replace(" ", "") if re.fullmatch(r"([a-z]{4} ){3}[a-z]{4}", p) else p.strip())
    if body.get("forget"):
        out["password"] = ""
        out["enabled"] = False
    return out


# ---- reading one email ----

def _decode(value):
    try:
        return str(email.header.make_header(email.header.decode_header(value or "")))
    except Exception:
        return str(value or "")


def _html_text(text):
    text = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d|td)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return html.unescape(text)


def body_text(msg):
    """The readable text of an email (plain text if there is some, else the HTML without tags)."""
    plain, rich = [], []
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html") or part.get_filename():
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        (plain if ctype == "text/plain" else rich).append(text)
    text = "\n".join(plain) if sum(len(t.strip()) for t in plain) > 200 or not rich else \
        _html_text("\n".join(rich))
    text = re.sub(r"[ \t ​‌͏]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text[:TEXT_LIMIT]


def _sender(msg):
    name, addr = email.utils.parseaddr(_decode(msg.get("From")))
    return name.strip().strip('"'), addr.strip().lower()


def _domain_word(addr):
    dom = addr.rpartition("@")[2]
    parts = [p for p in dom.split(".") if p not in ("co", "uk", "com", "net", "org", "email", "mail", "e", "em",
                                                     "info", "news", "notifications", "orders", "shop", "store",
                                                     "mailer", "messages", "service", "reply", "eu", "de", "fr")]
    return parts[-1] if parts else ""


def _courier(addr, name, text):
    dom = addr.rpartition("@")[2]
    for cname, domains, _ in COURIERS:
        if any(dom == d or dom.endswith("." + d) for d in domains):
            if cname == "Amazon" and "shipment-tracking" not in addr and "logistics" not in text.lower():
                continue
            return cname
    low = " " + name.lower() + " "
    for cname, _, words in COURIERS:
        if any(f" {w} " in low for w in words):
            return cname
    low = text[:6000].lower()
    for cname, _, words in COURIERS:
        for w in words:
            if re.search(r"\b(with|by|via|using|courier:?|carrier:?|delivered by|shipped with|sent with)\s+"
                         + re.escape(w) + r"\b", low):
                return cname
    return None


def _clean_shop(text):
    t = re.sub(r"(?i)\b(no-?reply|do-?not-?reply|customer (service|care|support|services)|orders?|"
               r"delivery|deliveries|dispatch|shipping|team|notifications?|online|uk|store|shop|"
               r"info|updates?|the)\b", " ", text or "")
    t = re.sub(r"[<>\"|_]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" -.:,")
    if t.lower() in ("", "amazon.co.uk", "amazon.com"):
        return "Amazon" if "amazon" in (text or "").lower() else ""
    return t[:30]


def _shop(addr, name, courier, text, subject):
    if courier and courier in COURIER_ONLY:
        m = FROM_SHOP.search(subject) or FROM_SHOP.search(text[:3000])
        if m:
            s = _clean_shop(m.group(1))
            s = re.split(r"\s+(?:is|has|was|will|are|on|today|tomorrow|for)\b", s)[0].strip()
            return s or None
        return None
    word = _domain_word(addr)
    for key, shop in SHOPS.items():
        if word == key or word.startswith(key) and len(key) > 3:
            return shop
    s = _clean_shop(name)
    if s:
        return s
    return word.capitalize() if word else None


def _item(subject, text):
    m = re.search(r"[\"“‘']([^\"”’']{3,80})[\"”’']", subject)
    if m:
        item = m.group(1)
    else:
        m = re.search(r"(?i)\border of\s+(.{3,80}?)(?:\s+has\b|\s+is\b|$)", subject) or \
            re.search(r"(?im)^(?:item|product|description)s?\s*[:\-]\s*(.{3,80})$", text[:5000])
        if not m:
            return None
        item = m.group(1)
    item = re.sub(r"\s+", " ", item).strip(" .,-")
    item = re.sub(r"(?i)\s*(and|\+)\s*\d+ more items?$", "", item)
    return (item[:57] + "…") if len(item) > 58 else item


def _stage(subject, text):
    for part in (subject, text[:2500]):
        for stage, words in STAGES:
            if re.search(words, part, re.I):
                return stage
    return None


def _hm(h, m, ap):
    h = int(h)
    m = int(m or 0)
    ap = (ap or "").lower().replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or m > 59:
        return None
    return h, m


def _window(text):
    for m in WINDOW_RE.finditer(text[:8000]):
        h1, m1, a1, h2, m2, a2 = m.groups()
        if not (m1 or a1) or not (m2 or a2):
            continue           # "1 - 2" on its own is a quantity, not a time
        if not a1 and a2 and int(h1) <= 12:
            a1 = a2 if int(h1) <= int(h2) else ("am" if a2.lower().startswith("p") else a2)
        a = _hm(h1, m1, a1)
        b = _hm(h2, m2, a2)
        if not a or not b:
            continue
        sa, sb = a[0] * 60 + a[1], b[0] * 60 + b[1]
        if 5 * 60 <= sa < sb <= 23 * 60 and sb - sa <= 14 * 60:
            ctx = text[max(0, m.start() - 120):m.end() + 40].lower()
            if re.search(r"deliver|arriv|slot|expect|driver|due|between|window|estimated|eta|today|tomorrow", ctx) \
                    and not re.search(r"opening|open (from|between)|call us|lines are|phone|customer service", ctx):
                return f"{a[0]:02d}:{a[1]:02d}", f"{b[0]:02d}:{b[1]:02d}"
    return None


def _date_near(text, sent):
    """The day an order is due, from words near "arriving", "delivery", "due" ..."""
    base = sent.date()
    for kw in DUE_WORD.finditer(text[:8000]):
        chunk = text[kw.start():kw.start() + 90].lower()
        if re.search(r"\b(today|this (morning|afternoon|evening))\b", chunk[:40]):
            return base
        if re.search(r"\btomorrow\b", chunk[:40]):
            return base + datetime.timedelta(days=1)
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")[a-z]*\.?(?:,?\s+(\d{4}))?", chunk) or \
            re.search(r"\b(" + "|".join(MONTHS) + r")[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", chunk)
        if m:
            g = m.groups()
            if g[0].isdigit():
                day, mon, year = int(g[0]), MONTHS.index(g[1][:3]) + 1, g[2]
            else:
                mon, day, year = MONTHS.index(g[0][:3]) + 1, int(g[1]), g[2]
            year = int(year) if year else base.year
            try:
                d = datetime.date(year, mon, day)
            except ValueError:
                continue
            if not m.groups()[2] and d < base - datetime.timedelta(days=60):
                d = d.replace(year=d.year + 1)
            if base - datetime.timedelta(days=3) <= d <= base + datetime.timedelta(days=45):
                return d
            continue
        m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", chunk)
        if m:
            try:
                y = int(m.group(3))
                d = datetime.date(y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(1)))
            except ValueError:
                continue
            if base - datetime.timedelta(days=3) <= d <= base + datetime.timedelta(days=45):
                return d
            continue
        m = re.search(r"\b(" + "|".join(WEEKDAYS) + r")\b", chunk[:50])
        if m:
            ahead = (WEEKDAYS.index(m.group(1)) - base.weekday()) % 7
            return base + datetime.timedelta(days=ahead)
    return None


def _tracking(text, subject):
    for shape in TRACK_SHAPES:
        m = shape.search(subject) or shape.search(text[:10000])
        if m:
            return m.group(0)
    m = TRACK_RE.search(subject) or TRACK_RE.search(text[:10000])
    if m:
        t = m.group(1).replace(" ", "")
        if re.search(r"\d", t) and 8 <= len(t) <= 30:
            return t.upper()
    return None


def _order_no(text, subject):
    m = AMAZON_ORDER.search(subject) or AMAZON_ORDER.search(text[:10000])
    if m:
        return m.group(0)
    for src in (subject, text[:10000]):
        for m in ORDER_RE.finditer(src):
            o = m.group(1)
            if re.search(r"\d", o) and not re.fullmatch(r"\d{1,3}", o):
                return o.upper()
    return None


def parse(msg, received=None):
    """A summary of one delivery email, or None if it isn't about a delivery."""
    subject = re.sub(r"\s+", " ", _decode(msg.get("Subject"))).strip()
    name, addr = _sender(msg)
    try:
        sent = email.utils.parsedate_to_datetime(msg.get("Date"))
        if sent.tzinfo is not None:
            sent = sent.astimezone().replace(tzinfo=None)
    except Exception:
        sent = received or datetime.datetime.now()
    sent = sent.replace(microsecond=0)
    if NOT_DELIVERY.search(subject):
        return None
    text = body_text(msg)
    courier = _courier(addr, name, text)
    if not DELIVERY_WORDS.search(subject) and not (courier and DELIVERY_WORDS.search(text[:2000])):
        return None
    stage = _stage(subject, text)
    if stage is None:
        return None
    shop = _shop(addr, name, courier, text, subject)
    out = {"time": sent.isoformat(timespec="seconds"), "subject": subject[:140], "stage": stage,
           "shop": shop, "courier": courier, "item": _item(subject, text),
           "order_no": _order_no(text, subject), "tracking": _tracking(text, subject),
           "sender": addr.rpartition("@")[2][:80],
           "via_courier": bool(courier in COURIER_ONLY and any(
               addr.rpartition("@")[2].endswith(d) for c in COURIERS if c[0] == courier for d in c[1]))}
    if stage in ("shipped", "out", "ordered", "missed"):
        due = _date_near(subject + "\n" + text, sent)
        if stage == "out" and due is None:
            due = sent.date()
        if due:
            out["due"] = due.isoformat()
        win = _window(subject + "\n" + text)
        if win:
            out["window"] = list(win)
    if stage == "delivered":
        m = DELIVERED_AT.search(subject + "\n" + text[:4000])
        at = None
        if m:
            hm = _hm(*m.groups())
            if hm:
                at = sent.replace(hour=hm[0], minute=hm[1], second=0)
                if at > sent + datetime.timedelta(minutes=5):
                    at -= datetime.timedelta(days=1)
                if sent - at > datetime.timedelta(hours=36):
                    at = None
        out["delivered"] = (at or sent).isoformat(timespec="seconds")
    return out


# ---- orders made from emails ----

def _key(e):
    if e.get("tracking"):
        return "t:" + e["tracking"]
    if e.get("order_no"):
        return "o:" + e["order_no"]
    if e.get("item"):
        return "i:" + (e.get("shop") or "").lower() + ":" + e["item"].lower()[:40]
    return None


def label(o, short=False):
    """"your Argos order: Kettle" """
    shop = o.get("shop") or (o.get("courier") if o.get("courier") == "Amazon" else None)
    out = f"your {shop} order" if shop else (f"your {o['courier']} parcel" if o.get("courier") else "an order")
    if o.get("item") and not short:
        out += f" ({o['item']})"
    return out


class MailOrders:
    def __init__(self, hub, deliveries=None):
        self.hub = hub
        self.config = hub.config
        self.deliveries = deliveries
        try:
            self.config.data["mail_orders"] = clean_settings({}, self.config.data.get("mail_orders") or {})
        except ValueError:
            self.config.data["mail_orders"] = dict(DEFAULTS)
        self.path = os.path.join(os.path.dirname(self.config.path), "mail_orders.json")
        self._lock = threading.RLock()
        self._check_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self.orders = []
        self.seen = {}          # folder -> {"validity": ..., "uids": [...]}
        self.last_check = None
        self.last_error = None
        self.last_found = 0
        self._rechecks = []     # times to look again for a "delivered" email
        self._load()

    @property
    def settings(self):
        return self.config.data["mail_orders"]

    def ready(self):
        s = self.settings
        return bool(s["enabled"] and s["address"] and s["password"] and (s["host"] or guess_host(s["address"])))

    def host(self):
        return self.settings["host"] or guess_host(self.settings["address"])

    # ---- saved summaries ----

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self.orders = [o for o in data.get("orders", []) if isinstance(o, dict)]
            self.seen = data.get("seen") or {}
            self.last_check = data.get("last_check")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError):
            log.warning("Couldn't read %s; starting again", self.path)

    def _save(self):
        with self._lock:
            data = {"orders": self.orders, "seen": self.seen, "last_check": self.last_check}
            tmp = self.path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=0)
                os.replace(tmp, self.path)
            except OSError:
                log.exception("Couldn't save the delivery email summaries")

    def add(self, e, save=True):
        """Puts one email's summary into the order it belongs to (or a new one)."""
        key = _key(e)
        with self._lock:
            o = None
            for cand in self.orders:
                if key and (key in cand.get("keys", [])):
                    o = cand
                    break
                # A courier email that names the shop and item of an order already known.
                if not key or key.startswith("i:"):
                    continue
                if e.get("order_no") and e["order_no"] == cand.get("order_no"):
                    o = cand
                    break
                if e.get("tracking") and e["tracking"] == cand.get("tracking"):
                    o = cand
                    break
            if o is None and e.get("via_courier") and e.get("shop"):
                # The courier's email about a parcel from a shop: the shop's own order, if there's
                # one still on its way.
                cut = (datetime.datetime.fromisoformat(e["time"]) - datetime.timedelta(days=10)).isoformat()
                for cand in reversed(self.orders):
                    if cand.get("shop") == e["shop"] and cand.get("stage") != "delivered" \
                            and (cand.get("updated") or "") >= cut \
                            and not (e.get("tracking") and cand.get("tracking") and e["tracking"] != cand["tracking"]):
                        o = cand
                        break
            if o is None:
                o = {"id": f"m{int(time.time() * 1000) % 10**10}{len(self.orders)}", "keys": [],
                     "first": e["time"], "updated": e["time"], "stage": e["stage"], "emails": 0}
                self.orders.append(o)
            for k in (_key(e), "t:" + e["tracking"] if e.get("tracking") else None,
                      "o:" + e["order_no"] if e.get("order_no") else None):
                if k and k not in o["keys"]:
                    o["keys"].append(k)
            o["emails"] = o.get("emails", 0) + 1
            for k in ("shop", "courier", "item", "order_no", "tracking"):
                if e.get(k) and (not o.get(k) or k == "courier"):
                    o[k] = e[k]
            newer = e["time"] >= o.get("updated", "")
            # The latest email says where it's at, though "order confirmed" never undoes "dispatched".
            if newer and not (e["stage"] == "ordered" and o.get("stage") != "ordered"):
                o["stage"] = e["stage"]
                o["subject"] = e["subject"]
            elif e["stage"] == "delivered" and o.get("stage") != "delivered":
                o["stage"] = "delivered"
            if newer:
                o["updated"] = e["time"]
            if e.get("due") and (newer or not o.get("due")):
                o["due"] = e["due"]
            if e.get("window") and (newer or not o.get("window")):
                o["window"] = e["window"]
                o["window_day"] = e.get("due") or e["time"][:10]
            if e.get("delivered"):
                o["delivered"] = e["delivered"]
            o["first"] = min(o.get("first") or e["time"], e["time"])
        if save:
            self._save()
        return o

    def tidy(self, now=None):
        now = now or datetime.datetime.now()
        cut = (now - datetime.timedelta(days=KEEP_DAYS)).isoformat()
        with self._lock:
            self.orders = [o for o in self.orders if (o.get("updated") or "") >= cut][-400:]

    # ---- what's coming ----

    def expected(self, now=None):
        """Orders on their way (not delivered yet), soonest first."""
        now = now or datetime.datetime.now()
        cut = (now - datetime.timedelta(days=10)).isoformat()
        today = now.date().isoformat()
        out = []
        with self._lock:
            for o in self.orders:
                if o.get("stage") == "delivered" or (o.get("updated") or "") < cut:
                    continue
                if o.get("due") and o["due"] < today and o.get("stage") != "missed":
                    if (now.date() - datetime.date.fromisoformat(o["due"])).days > 3:
                        continue
                out.append(self.public_order(o, now))
        out.sort(key=lambda o: (o.get("due") or "9999", o.get("window") or ["99"], o.get("updated") or ""))
        return out

    def public_order(self, o, now=None):
        now = now or datetime.datetime.now()
        p = {k: o.get(k) for k in ("id", "shop", "courier", "item", "order_no", "tracking", "stage", "due",
                                   "window", "delivered", "updated", "matched")}
        p["stage_text"] = STAGE_TEXT.get(o.get("stage"), "")
        p["label"] = label(o)
        when = ""
        if o.get("due"):
            d = datetime.date.fromisoformat(o["due"])
            diff = (d - now.date()).days
            when = "today" if diff == 0 else "tomorrow" if diff == 1 else d.strftime("%A") if 1 < diff < 7 \
                else d.strftime("%a %d %b").replace(" 0", " ")
            if o.get("window") and o.get("window_day", o["due"]) == o["due"]:
                when += f" {o['window'][0]} to {o['window'][1]}"
        p["when"] = when
        return p

    def today_text(self, now=None):
        now = now or datetime.datetime.now()
        today = [o for o in self.expected(now) if o.get("due") == now.date().isoformat()]
        if not today:
            return ""
        bits = []
        for o in today[:3]:
            b = (o.get("shop") or o.get("courier") or "a parcel")
            if o.get("window"):
                b += f" ({o['window'][0]} to {o['window'][1]})"
            bits.append(b)
        more = f" and {len(today) - 3} more" if len(today) > 3 else ""
        n = len(today)
        return f"Expecting {n} parcel{'s' if n != 1 else ''} today: {', '.join(bits)}{more}."

    # ---- which order is this parcel? ----

    def _score(self, o, when, matched_elsewhere):
        day = when.date().isoformat()
        stage = o.get("stage")
        score, why = 0, ""
        if o.get("delivered"):
            try:
                d = datetime.datetime.fromisoformat(o["delivered"])
            except ValueError:
                d = None
            if d is not None:
                mins = (d - when).total_seconds() / 60
                if -30 <= mins <= 120:
                    score, why = 100 - abs(mins) / 3, "delivered"
                elif stage == "delivered":
                    return 0, ""
        if not why:
            if stage == "missed" and o.get("updated", "")[:10] == day:
                return 0, ""
            if stage == "out" and (o.get("updated", "")[:10] == day or o.get("due") == day):
                score, why = 58, "out"
            elif o.get("due") == day:
                score, why = 32, "due"
            elif stage in ("shipped", "ordered") and not o.get("due"):
                try:
                    age = (when - datetime.datetime.fromisoformat(o.get("updated"))).days
                except (TypeError, ValueError):
                    age = 99
                if 0 <= age <= 5:
                    score, why = 8, "on its way"
            if o.get("window") and o.get("window_day", o.get("due")) == day and score:
                m = when.hour * 60 + when.minute
                a = [int(x) for x in o["window"][0].split(":")]
                b = [int(x) for x in o["window"][1].split(":")]
                a, b = a[0] * 60 + a[1], b[0] * 60 + b[1]
                if a - 15 <= m <= b + 15:
                    score += 35
                    why += ", in its time slot"
                elif a - 60 <= m <= b + 60:
                    score += 12
                elif m < a - 120 or m > b + 120:
                    score -= 25
        if score and o.get("id") in matched_elsewhere:
            score -= 70
        return score, why

    def guess(self, when=None, record=None):
        """The order a parcel seen at `when` probably is: {"text", "confidence", "order", ...} or None."""
        when = when or datetime.datetime.now()
        matched = set()
        d = self.deliveries
        if d is not None:
            for r in d.records[-40:]:
                if r is record:
                    continue
                if (r.get("order") or {}).get("confidence") == "probably" and r.get("order", {}).get("id"):
                    matched.add(r["order"]["id"])
        with self._lock:
            scored = []
            for o in self.orders:
                s, why = self._score(o, when, matched)
                if s >= MAYBE:
                    scored.append((s, why, o))
        if not scored:
            return None
        scored.sort(key=lambda x: -x[0])
        s, why, o = scored[0]
        close = [x for x in scored[1:] if x[0] >= s - 12]
        conf = "probably" if s >= PROBABLY and not close else "maybe"
        lab = label(o)
        if close:
            names = []
            for x in [scored[0]] + close:
                n = x[2].get("shop") or x[2].get("courier") or "another"
                if n not in names:
                    names.append(n)
            text = f"Maybe your {' or '.join(names[:3])} order"
            if len(close) + 1 > 3:
                text += f" ({len(close) + 1} expected around now)"
        else:
            text = ("Probably " if conf == "probably" else "Maybe ") + lab
            if o.get("courier") and o.get("courier") != o.get("shop"):
                text += f", with {o['courier']}"
        return {"id": o.get("id"), "confidence": conf, "text": text + ".", "label": lab, "shop": o.get("shop"),
                "courier": o.get("courier"), "item": o.get("item"), "why": why.strip(", "), "score": round(s),
                "others": [x[2].get("id") for x in close]}

    def for_alert(self, when=None):
        """Called as the parcel alert goes out: the guess, and a closer look soon after."""
        if not self.ready():
            return None
        now = time.time()
        with self._lock:
            self._rechecks = [now] + [now + s for s in RECHECKS]
        self._wake.set()
        try:
            g = self.guess(when)
        except Exception:
            log.exception("Couldn't match the parcel to an order")
            return None
        if g is not None:
            self._mark(g)
        return g

    def _mark(self, g):
        if g.get("confidence") != "probably":
            return
        with self._lock:
            for o in self.orders:
                if o.get("id") == g["id"]:
                    o["matched"] = datetime.datetime.now().isoformat(timespec="seconds")
        self._save()

    def rematch(self, now=None):
        """After new emails: a parcel from the last 3 hours that isn't matched yet (or not surely)
        may be now. Sends a short follow-up alert when the answer is new."""
        d = self.deliveries
        if d is None:
            return []
        now = now or datetime.datetime.now()
        sent = []
        for r in list(d.records[-20:]):
            try:
                arrived = datetime.datetime.fromisoformat(r.get("arrived"))
            except (TypeError, ValueError):
                continue
            if not timedelta_ok(now - arrived, hours=3):
                continue
            old = r.get("order") or {}
            if old.get("confidence") == "probably" and old.get("why", "").startswith("delivered"):
                continue
            g = self.guess(arrived, record=r)
            if g is None or g["confidence"] != "probably":
                continue
            if old.get("id") == g["id"] and old.get("confidence") == "probably":
                if g["why"].startswith("delivered") and not old.get("why", "").startswith("delivered"):
                    r["order"] = g
                    d._save()
                continue
            r["order"] = g
            d._save()
            self._mark(g)
            sent.append(self._follow_up(r, g, old))
        return sent

    def _follow_up(self, r, g, old):
        cam = r.get("camera_name") or r.get("camera") or "Doorstep"
        title = f"{cam}: the parcel is {label(g, short=True)}"
        msg = g["text"]
        if g.get("why", "").startswith("delivered"):
            msg = f"The {g.get('courier') or 'delivery'} email says it was delivered: {g['label']}."
        if old.get("text"):
            msg += f" (Earlier guess: {old['text'].rstrip('.')}.)"
        event = {"type": "parcel_matched", "smart": True, "camera": r.get("camera"), "camera_name": cam,
                 "time": datetime.datetime.now().isoformat(timespec="seconds"), "title": title, "message": msg,
                 "picture": None, "clip": r.get("clip"), "alert": True, "order": g, "order_text": g["text"],
                 "open": "smart=deliveries"}
        smart = getattr(self.hub, "smart", None)
        try:
            self.hub.events.publish(event)
            if smart is not None:
                smart.remember(event)
        except Exception:
            log.exception("Couldn't send the parcel follow-up")
        return event

    # ---- the mailbox ----

    def _connect(self):
        s = self.settings
        host = self.host()
        if not host:
            raise ValueError("Type your email provider's IMAP server (it's in their help pages)")
        try:
            box = imaplib.IMAP4_SSL(host, s["port"], timeout=TIMEOUT)
        except (socket.gaierror, OSError) as e:
            raise ConnectionError(f"Couldn't reach {host}: {e}")
        try:
            box.login(s["user"] or s["address"], reveal(s["password"]))
        except imaplib.IMAP4.error as e:
            try:
                box.logout()
            except Exception:
                pass
            hint = ""
            if host == MICROSOFT:
                hint = (" Outlook.com and Hotmail no longer let apps sign in with a password; forward your "
                        "delivery emails to another mailbox (such as Gmail) and use that here.")
            elif host in APP_PASSWORD_HELP:
                hint = f" Use an app password, not your normal password ({APP_PASSWORD_HELP[host]})."
            raise PermissionError(f"The email server said no: {_err(e)}.{hint}")
        return box

    def check(self, full=False):
        """Looks at new emails. Returns how many delivery emails were found."""
        if not self._check_lock.acquire(blocking=False):
            return 0
        try:
            return self._check(full)
        finally:
            self._check_lock.release()

    def _check(self, full):
        s = self.settings
        found = 0
        box = self._connect()
        try:
            typ, data = box.select(_quote(s["folder"]), readonly=True)
            if typ != "OK":
                raise ValueError(f"There's no folder called {s['folder']}")
            validity = ""
            try:
                typ, v = box.response("UIDVALIDITY")
                validity = (v[0] or b"").decode() if v and v[0] else ""
            except Exception:
                pass
            seen = self.seen.get(s["folder"]) or {}
            if full or seen.get("validity") != validity:
                seen = {"validity": validity, "uids": []}
            done = set(seen.get("uids") or [])
            since = (datetime.date.today() - datetime.timedelta(days=s["days"])).strftime("%d-%b-%Y")
            typ, data = box.uid("search", None, "SINCE", since)
            uids = [u.decode() for u in (data[0] or b"").split()] if typ == "OK" else []
            new = [u for u in uids if u not in done][-MAX_PER_CHECK:]
            if new:
                heads = self._headers(box, new)
                wanted = [u for u, h in heads.items() if _looks_like_delivery(h)]
                for u in wanted:
                    size = heads[u].get("size") or 0
                    if size > MAX_SIZE:
                        continue
                    typ, msgdata = box.uid("fetch", u, "(BODY.PEEK[])")
                    raw = next((p[1] for p in msgdata or [] if isinstance(p, tuple)), None)
                    if not raw:
                        continue
                    try:
                        e = parse(email.message_from_bytes(raw))
                    except Exception:
                        log.exception("Couldn't read one email")
                        e = None
                    if e:
                        self.add(e, save=False)
                        found += 1
            keep = set(uids)
            seen["uids"] = [u for u in list(done) + new if u in keep][-3000:]
            self.seen[s["folder"]] = seen
        finally:
            try:
                box.logout()
            except Exception:
                pass
        self.tidy()
        self.last_check = datetime.datetime.now().isoformat(timespec="seconds")
        self.last_error = None
        self.last_found = found
        self._save()
        if found:
            log.info("Delivery emails: %d new", found)
        return found

    def _headers(self, box, uids):
        out = {}
        for i in range(0, len(uids), 50):
            chunk = ",".join(uids[i:i + 50])
            typ, data = box.uid("fetch", chunk, "(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            if typ != "OK":
                continue
            for part in data or []:
                if not isinstance(part, tuple):
                    continue
                meta = part[0].decode(errors="replace")
                m = re.search(r"UID (\d+)", meta)
                if not m:
                    continue
                size = re.search(r"RFC822\.SIZE (\d+)", meta)
                msg = email.message_from_bytes(part[1])
                name, addr = _sender(msg)
                out[m.group(1)] = {"subject": _decode(msg.get("Subject")), "name": name, "addr": addr,
                                   "size": int(size.group(1)) if size else 0}
        return out

    # ---- background ----

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name="mail-orders", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def _work(self):
        next_check = time.time() + 20
        while not self._stop.is_set():
            self._wake.wait(timeout=30)
            self._wake.clear()
            if self._stop.is_set():
                return
            now = time.time()
            with self._lock:
                due = [t for t in self._rechecks if t <= now]
                self._rechecks = [t for t in self._rechecks if t > now]
            if not self.ready() or not (due or now >= next_check):
                continue
            next_check = now + CHECK_EVERY
            try:
                self.check()
                self.rematch()
            except Exception as e:
                self.last_error = _err(e)
                log.warning("Couldn't check delivery emails: %s", self.last_error)

    # ---- for the page ----

    def public(self):
        s = self.settings
        host = self.host()
        return {"enabled": s["enabled"], "address": s["address"], "user": s["user"], "host": s["host"],
                "port": s["port"], "folder": s["folder"], "days": s["days"], "password_saved": bool(s["password"]),
                "guessed_host": guess_host(s["address"]), "ready": self.ready(), "last_check": self.last_check,
                "last_error": self.last_error, "last_found": self.last_found,
                "app_password_link": APP_PASSWORD_HELP.get(host, ""), "microsoft": host == MICROSOFT,
                "orders": len(self.orders)}

    def update_settings(self, body):
        old = dict(self.settings)
        new = clean_settings(body, old)
        self.config.data["mail_orders"] = new
        self.config.save()
        if any(new[k] != old[k] for k in ("address", "user", "host", "port", "folder", "password")):
            self.last_error = None
        if body.get("forget_orders") or (new["address"] != old["address"] and old["address"]):
            with self._lock:
                self.orders, self.seen = [], {}
            self._save()
        if new["enabled"] and not old["enabled"]:
            self._wake.set()
        return self.public()


def timedelta_ok(delta, hours):
    return datetime.timedelta(0) <= delta <= datetime.timedelta(hours=hours)


def _err(e):
    text = e.args[0] if getattr(e, "args", None) else str(e)
    if isinstance(text, bytes):
        text = text.decode(errors="replace")
    return str(text).strip().rstrip(".")[:300] or e.__class__.__name__


def _quote(folder):
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _looks_like_delivery(h):
    subject = h.get("subject") or ""
    if NOT_DELIVERY.search(subject):
        return False
    if DELIVERY_WORDS.search(subject):
        return True
    dom = (h.get("addr") or "").rpartition("@")[2]
    return any(dom == d or dom.endswith("." + d) for _, domains, _ in COURIERS for d in domains)


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    def mo():
        m = getattr(hub, "mail_orders", None)
        if m is None:
            raise HTTPException(404, "Not available on this PC")
        return m

    @app.get("/api/mail-orders")
    def mail_orders():
        m = mo()
        return {**m.public(), "expected": m.expected()}

    @app.put("/api/mail-orders")
    async def put_mail_orders(request: Request):
        body = await request.json()
        try:
            return mo().update_settings(body or {})
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/mail-orders/check")
    def check_mail_orders():
        m = mo()
        if not (m.settings["address"] and m.settings["password"]):
            raise HTTPException(400, "Add your email address and app password first")
        try:
            found = m.check(full=True)
            m.rematch()
        except Exception as e:
            m.last_error = _err(e)
            raise HTTPException(400, m.last_error)
        return {**m.public(), "found": found, "expected": m.expected()}
