"""The security assistant: ask "Who came to the door today?", "Any parcels yesterday?" or "Show me
the van from Tuesday" and get an answer with the recordings, plus the evening summary.

Everything is worked out on this PC from what it already keeps, with no AI service:
- Event stories (stories.py), the smart alerts (smart.activity), Ring doorbell presses and the
  recordings themselves (people, cars and parcels in them, glance.py).
- The sightings log (sightings.py) for named people and number plates.
- Search by description (search.py, a CLIP model on this PC) for things like "white van",
  "red coat" or "dog".

The question is read with simple rules: when (today, last night, Tuesday, 28 Nov, after 10pm,
the last 3 days ...), what about (people, strangers, cars, parcels, the doorbell, doors, a
name, a number plate, a camera), and whether it asks how many, when last, or for a summary.

The evening summary (EveningSummary) goes to the phone each evening (21:00 unless you change
it): the day in a few lines, and anything worth a look. Saved in assistant/evening.jsonl next to
config.json. Settings in config.json under assistant.evening: {"enabled": true, "time": "21:00"}.
"""
import collections
import datetime
import json
import logging
import os
import re
import threading

from fastapi import HTTPException, Request

from . import glance
from . import plates as platemod
from . import stories as storymod

log = logging.getLogger("camhub.assistant")

EVENING_DEFAULTS = {"enabled": True, "time": "21:00"}
EVENING_KEEP = 60
MAX_DAYS = 62           # the longest stretch one question looks at
NIGHT = (22, 6)         # strangers between these hours are worth a look

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                          "august", "september", "october", "november", "december"])}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9
NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
           "eight": 8, "nine": 9, "ten": 10, "couple": 2, "few": 3}

TOPIC_WORDS = {
    "people": {"who", "whos", "someone", "somebody", "anyone", "anybody", "person", "people", "visitor", "visitors",
               "visit", "visits", "visited", "came", "come", "coming", "caller", "callers", "called", "knock",
               "knocked", "stranger", "strangers", "man", "men", "woman", "women", "kid", "kids", "child",
               "children", "guy", "lady", "family", "faces", "face", "been"},
    "vehicles": {"car", "cars", "van", "vans", "vehicle", "vehicles", "truck", "lorry", "lorries", "plate",
                 "plates", "reg", "registration", "drove", "driving", "parked", "parking", "motorbike",
                 "motorcycle", "taxi", "drive", "driveway"},
    "parcels": {"parcel", "parcels", "package", "packages", "delivery", "deliveries", "delivered", "courier",
                "couriers", "amazon", "dpd", "evri", "hermes", "ups", "fedex", "dhl", "yodel", "post", "letter",
                "letters", "mail", "postman", "order", "orders"},
    "doorbell": {"doorbell", "bell", "rang", "rung", "ring", "ringing", "buzzed"},
    "doors": {"opened", "open", "window", "windows", "gate", "letterbox"},
    "summary": {"happened", "happening", "anything", "summary", "summarise", "summarize", "recap", "busy",
                "overview", "report", "quiet", "news", "update", "going"},
    "worth": {"suspicious", "worry", "worrying", "unusual", "odd", "strange", "worth", "concerning", "alert",
              "alerts", "important", "check"},
}
STRANGER_WORDS = {"stranger", "strangers", "unknown", "suspicious", "recognise", "recognize", "recognised",
                  "recognized"}
# Words that describe what something looks like: worth a search by description.
VISUAL = {
    "red", "blue", "green", "yellow", "white", "black", "grey", "gray", "silver", "orange", "pink", "purple",
    "brown", "dark", "light", "bright", "coat", "jacket", "hoodie", "hood", "hat", "cap", "helmet", "bag",
    "backpack", "rucksack", "umbrella", "hi-vis", "hivis", "uniform", "shorts", "dress", "jeans", "glasses",
    "beard", "van", "vans", "lorry", "truck", "motorbike", "motorcycle", "bike", "bicycle", "scooter", "taxi",
    "bus", "suv", "estate", "hatchback", "pickup", "tractor", "dog", "dogs", "cat", "cats", "fox", "foxes",
    "bird", "birds", "deer", "squirrel", "badger", "box", "boxes", "bin", "bins", "ladder", "pram", "buggy",
    "pushchair", "trolley", "wheelie", "torch", "flowers", "pizza", "food", "tall", "short",
}
STOP = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "did", "do", "does", "has", "have", "had",
    "any", "anything", "anyone", "anybody", "someone", "somebody", "there", "here", "what", "whats", "which",
    "who", "whos", "when", "where", "why", "how", "many", "much", "often", "show", "me", "find", "get", "see",
    "seen", "give", "tell", "list", "please", "can", "could", "you", "i", "my", "our", "us", "we", "it", "its",
    "of", "to", "from", "on", "at", "for", "by", "about", "into", "onto", "this", "that", "these", "those",
    "today", "yesterday", "tonight", "night", "morning", "afternoon", "evening", "week", "month", "day", "days",
    "last", "past", "recent", "recently", "latest", "time", "times", "and", "or", "all", "came", "come",
    "visit", "visited", "house", "home", "door", "front", "back", "garden", "outside", "again", "ever",
    "happen", "happened", "around", "between", "before", "after", "since", "until", "am", "pm", "with",
    "in", "photo", "photos", "picture", "pictures", "clip", "clips", "recording", "recordings", "video",
    "videos", "footage", "camera", "cameras", "please", "hey", "hi", "just", "only", "some", "were",
}

HELP = ("Ask me about what the cameras saw, in your own words. For example: \"Who came to the door today?\", "
        "\"Any parcels yesterday?\", \"Show me the van from Tuesday\", \"When did Sarah last come?\", "
        "\"Has AB12 CDE been here this week?\", \"How many cars last night?\" or \"What happened today?\". "
        "Everything is worked out on this PC.")
SUGGESTIONS = ["Who came to the door today?", "Any parcels today?", "What happened last night?",
               "Cars yesterday", "Anything worth a look this week?", "Summarise today"]

# With the AI agent on (agent.py), Ask can take on anything in the app.
AGENT_SUGGESTIONS = ["What happened today?", "Who was at the door last?", "Is anyone outside right now?",
                     "How is the PC doing?", "How do motion zones work?", "Anything worth a look this week?"]

# ---- reading the question ------------------------------------------------------------------

def _midnight(d):
    return datetime.datetime.combine(d, datetime.time())


def _hour(h, mins, ampm, default_pm=False):
    h = int(h)
    mins = int(mins or 0)
    if ampm == "pm" and h < 12:
        h += 12
    elif ampm == "am" and h == 12:
        h = 0
    elif not ampm and default_pm and 1 <= h <= 7:
        h += 12
    return max(0, min(23, h)), max(0, min(59, mins))


def parse_when(text, now):
    """(start, end, label) for the times a question is about, or None if it names none."""
    t = " " + text.lower() + " "
    today = now.date()
    day, label = None, None
    start = end = None
    m = re.search(r"\b(?:in the |over the )?(?:last|past)\s+(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|"
                  r"ten|couple of|few)?\s*(minute|min|hour|hr|day|week|month)s?\b", t)
    if m:
        n = (m.group(1) or "1").replace(" of", "")
        n = int(n) if n.isdigit() else NUMBERS.get(n, 1)
        unit = m.group(2)
        delta = {"minute": datetime.timedelta(minutes=n), "min": datetime.timedelta(minutes=n),
                 "hour": datetime.timedelta(hours=n), "hr": datetime.timedelta(hours=n),
                 "day": datetime.timedelta(days=n), "week": datetime.timedelta(weeks=n),
                 "month": datetime.timedelta(days=30 * n)}[unit]
        word = {"min": "minute", "hr": "hour"}.get(unit, unit)
        return now - delta, now, f"in the last {n} {word}{'s' if n != 1 else ''}" if n != 1 else f"in the last {word}"
    if re.search(r"\b(last night|overnight)\b", t):
        night_end = today if now.hour >= 7 else today
        return (_midnight(night_end - datetime.timedelta(days=1)) + datetime.timedelta(hours=18),
                _midnight(night_end) + datetime.timedelta(hours=7), "last night")
    if re.search(r"\btonight\b", t):
        return _midnight(today) + datetime.timedelta(hours=18), _midnight(today) + datetime.timedelta(days=1), "tonight"
    if re.search(r"\bthis week\b", t):
        return _midnight(today - datetime.timedelta(days=today.weekday())), now, "this week"
    if re.search(r"\blast week\b", t):
        mon = today - datetime.timedelta(days=today.weekday())
        return _midnight(mon - datetime.timedelta(days=7)), _midnight(mon), "last week"
    if re.search(r"\bthis month\b", t):
        return _midnight(today.replace(day=1)), now, "this month"
    if re.search(r"\blast month\b", t):
        first = today.replace(day=1)
        prev = (first - datetime.timedelta(days=1)).replace(day=1)
        return _midnight(prev), _midnight(first), "last month"
    if re.search(r"\bday before yesterday\b", t):
        day, label = today - datetime.timedelta(days=2), "the day before yesterday"
    elif re.search(r"\byesterday\b", t):
        day, label = today - datetime.timedelta(days=1), "yesterday"
    elif re.search(r"\b(today|this morning|this afternoon|this evening|so far)\b", t):
        day, label = today, "today"
    if day is None:
        for i, wd in enumerate(WEEKDAYS):
            m = re.search(r"\b(last |on |this )?" + wd[:3] + r"(?:" + wd[3:] + r")?\b", t)
            if m and not (wd == "sunday" and False):
                back = (today.weekday() - i) % 7
                if back == 0 and (m.group(1) or "").strip() == "last":
                    back = 7
                day = today - datetime.timedelta(days=back)
                label = "today" if back == 0 else f"on {day.strftime('%A')} {day.day} {day.strftime('%b')}"
                break
    if day is None:
        m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
        d = None
        try:
            if m:
                d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            else:
                m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?(?: of)? (" + "|".join(sorted(MONTHS, key=len, reverse=True))
                              + r")\b", t)
                if m:
                    d = datetime.date(today.year, MONTHS[m.group(2)], int(m.group(1)))
                else:
                    m = re.search(r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True))
                                  + r") (\d{1,2})(?:st|nd|rd|th)?\b", t)
                    if m:
                        d = datetime.date(today.year, MONTHS[m.group(1)], int(m.group(2)))
                    else:
                        m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
                        if m:
                            y = int(m.group(3)) if m.group(3) else today.year
                            y = y + 2000 if y < 100 else y
                            d = datetime.date(y, int(m.group(2)), int(m.group(1)))
        except ValueError:
            d = None
        if d is not None:
            if d > today and not (m and m.re.pattern.startswith(r"\b(\d{4})")):
                d = d.replace(year=d.year - 1)
            day, label = d, f"on {d.strftime('%a')} {d.day} {d.strftime('%b')}"
    if day is not None:
        start, end = _midnight(day), _midnight(day) + datetime.timedelta(days=1)
    parts = {"morning": (6, 12), "afternoon": (12, 18), "evening": (18, 24), "night": (0, 6)}
    for word, (a, b) in parts.items():
        if re.search(r"\b(this |in the |during the )?" + word + r"\b", t) and "last night" not in t:
            if start is None:
                start, end, label = _midnight(today), _midnight(today) + datetime.timedelta(days=1), "today"
            start, end = _midnight(start.date()) + datetime.timedelta(hours=a), \
                _midnight(start.date()) + datetime.timedelta(hours=b)
            label = (label + " " if label and label != "today" else "this ") + word if label != "today" else f"this {word}"
            if day is not None and day != today:
                label = f"{'yesterday' if day == today - datetime.timedelta(days=1) else day.strftime('%A')} {word}"
            break
    hour = r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?"
    m = re.search(r"\bbetween " + hour + r" and " + hour, t)
    a = b = None
    if m:
        a = _hour(m.group(1), m.group(2), m.group(3) or m.group(6), default_pm=True)
        b = _hour(m.group(4), m.group(5), m.group(6), default_pm=True)
    else:
        m1 = re.search(r"\b(?:after|since|from) " + hour, t)
        m2 = re.search(r"\b(?:before|until|till) " + hour, t)
        m3 = re.search(r"\b(?:at|around|about) " + hour + r"\b", t)
        if m1 and (m1.group(3) or ":" in m1.group(0) or start is not None):
            a = _hour(m1.group(1), m1.group(2), m1.group(3), default_pm=True)
        if m2 and (m2.group(3) or ":" in m2.group(0) or start is not None):
            b = _hour(m2.group(1), m2.group(2), m2.group(3))
        if m3 and m3.group(3) and a is None and b is None:
            h, mi = _hour(m3.group(1), m3.group(2), m3.group(3))
            a, b = (max(0, h - 1), mi), (min(23, h + 1), mi)
    if a and b:
        if start is None:
            start, end, label = _midnight(today), _midnight(today) + datetime.timedelta(days=1), label or "today"
        base = _midnight(start.date())
        start = base + datetime.timedelta(hours=a[0], minutes=a[1])
        end = base + datetime.timedelta(hours=b[0], minutes=b[1])
        if end <= start:
            end += datetime.timedelta(days=1)
        return start, end, f"{label}, {a[0]:02d}:{a[1]:02d} to {b[0]:02d}:{b[1]:02d}"
    if a or b:
        if start is None:
            start, end, label = _midnight(today), _midnight(today) + datetime.timedelta(days=1), label or "today"
        base = _midnight(start.date())
        if a:
            start = max(start, base + datetime.timedelta(hours=a[0], minutes=a[1]))
            label = f"{label}, after {a[0]:02d}:{a[1]:02d}"
        if b:
            new_end = base + datetime.timedelta(hours=b[0], minutes=b[1])
            if new_end <= start:
                new_end += datetime.timedelta(days=1)
            end = min(end, new_end) if end and end > start else new_end
            label = f"{label}, before {b[0]:02d}:{b[1]:02d}"
    if start is None:
        return None
    return start, end, label


def _words(text):
    return re.findall(r"[a-z0-9][a-z0-9'-]*", text.lower().replace("’", "'"))


def _plates_in(text):
    out = []
    for m in re.finditer(r"\b([A-Za-z]{2}\d{2}\s?[A-Za-z]{3}|[A-Za-z]\d{1,3}\s?[A-Za-z]{3}|[A-Za-z]{3}\s?\d{1,3}[A-Za-z])\b",
                         text):
        p = platemod.clean(m.group(1))
        if p and any(c.isdigit() for c in p) and p not in out:
            out.append(p)
    m = re.search(r"\b(?:plate|reg|registration)\s+([A-Za-z0-9 ]{2,9})\b", text, re.I)
    if m:
        p = platemod.clean(m.group(1))
        if len(p) >= 2 and p not in out and any(c.isdigit() for c in p):
            out.append(p)
    return out


def known_names(hub):
    """Names the assistant can look for: family, your cars, watched plates and named visitors."""
    names = {}
    smart = getattr(hub, "smart", None)
    if smart is None:
        return names
    try:
        for p in smart.store.known["people"]:
            if p.get("name"):
                names[p["name"].lower()] = ("person", p["name"])
        for c in smart.store.known["cars"]:
            if c.get("name"):
                names[c["name"].lower()] = ("car", c["name"])
        for w in smart.settings["vehicles"]["watch"]:
            if w.get("name"):
                names[w["name"].lower()] = ("watch", w["name"])
    except (AttributeError, KeyError, TypeError):
        pass
    try:
        for g in smart.log.who():
            if g.get("named") and g.get("name"):
                names.setdefault(g["name"].lower(), ("logged", g["name"]))
    except Exception:
        pass
    return names


def understand(question, hub, now):
    q = " ".join(str(question or "").split())[:300]
    low = q.lower().replace("’", "'")
    words = _words(low)
    ws = set(words)
    topics = {k for k, v in TOPIC_WORDS.items() if ws & v}
    # "Who came to the door" is about people, not the door opening.
    if "doors" in topics and not (ws & {"opened", "open", "window", "windows", "gate", "letterbox"}):
        topics.discard("doors")
    if "doors" in topics and ws & {"open", "opened"} and not ws & {"door", "doors", "window", "windows", "gate",
                                                                    "letterbox"}:
        topics.discard("doors")
    if "doorbell" in topics and "ring" in ws and "doorbell" not in ws and "bell" not in ws and not ws & {"rang",
                                                                                                          "rung"}:
        topics.discard("doorbell")
    if "people" in topics and ws <= (TOPIC_WORDS["people"] | STOP | TOPIC_WORDS["summary"]) and \
            ws & {"anything", "happened", "happening"} and not ws & {"who", "someone", "anyone", "people", "person"}:
        topics.discard("people")
    if "been" in ws and not ws & (TOPIC_WORDS["people"] - {"been"}):
        topics.discard("people")
    stranger = bool(ws & STRANGER_WORDS) or "don't know" in low or "didn't recognise" in low
    if stranger:
        topics.add("people")
    names = []
    for key, (kind, name) in known_names(hub).items():
        if re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", low):
            names.append((kind, name))
            topics.add("vehicles" if kind in ("car", "watch") else "people")
    plates = _plates_in(q)
    if plates:
        topics.add("vehicles")
    cams = []
    for c in getattr(hub.config, "cameras", []) or []:
        n = str(c.get("name") or "").strip()
        if n and re.search(r"(?<![a-z0-9])" + re.escape(n.lower()) + r"(?![a-z0-9])", low) and \
                n.lower() not in ("front", "back", "door", "garden"):
            cams.append(c["id"])
    when = parse_when(low, now)
    # What it looks like, for the search by description.
    text = low
    for pat in (r"\b(?:in the |over the )?(?:last|past) \S+ (?:of )?\S+", r"\blast night\b", r"\bthis \w+\b",
                r"\blast \w+\b", r"\b(?:after|before|since|until|at|around|between) \d[\d:.]*\s*(?:am|pm)?\b",
                r"\b\d{1,2}(?:st|nd|rd|th)?(?: of)? [a-z]+\b", r"\bon \w+day\b", r"\b\w+day\b"):
        text = re.sub(pat, " ", text)
    for _, name in names:
        text = text.replace(name.lower(), " ")
    desc = [w for w in _words(text) if w not in STOP and w not in TOPIC_WORDS["summary"]
            and w not in TOPIC_WORDS["worth"] and w not in {"who", "whos"}]
    describe = " ".join(desc) if ws & VISUAL else ""
    return {
        "q": q, "words": words, "topics": topics, "stranger": stranger, "names": names, "plates": plates,
        "cameras": cams, "when": when, "describe": describe, "leftover": " ".join(desc),
        "count": bool(re.search(r"\bhow (many|often)\b|\bnumber of\b", low)),
        "last": bool(re.search(r"\b(when did|when was|when were|last time|last seen|most recent|latest|last came|"
                               r"last here|last visit)\b", low)),
        "help": bool(re.search(r"^(help|\?|what can you do|how do (i|you) use)", low)),
    }


# ---- what happened: stories, alerts, the doorbell and recordings in one list ---------------

def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _part_from_activity(rec):
    """Turns a saved smart alert (which keeps only a few fields) back into a story part."""
    p = dict(rec)
    t = rec.get("type")
    title = str(rec.get("title") or "")
    tail = title.split(": ", 1)[-1]
    if t == "known_person":
        p["person_name"] = tail
    elif t == "vehicle":
        if "unknown vehicle" in title.lower():
            p["known"] = False
        else:
            p["known"], p["vehicle"] = True, re.sub(r" is here$", "", tail)
    elif t == "plate_watch":
        p["watch_name"] = re.sub(r" is here$", "", tail)
        m = re.search(r"\(([A-Z0-9 ]{2,9})\)", str(rec.get("message") or ""))
        if m:
            p["plate"] = m.group(1)
    elif t == "vehicle_parked":
        m = re.search(r"\(([A-Z0-9 ]{2,9})\)", str(rec.get("message") or ""))
        if m:
            p["plate"] = m.group(1)
    elif t == "parcel_taken":
        m = re.match(r"(.+) took the parcel in$", tail)
        if m:
            p["taken_by"] = m.group(1)
    elif t in ("loitering", "line_crossed"):
        p["rule"] = re.sub(r"^loitering by ", "", tail)
        p["person"] = not str(rec.get("message") or "").startswith("A vehicle")
    elif t == "stranger" and "person seen" in title.lower():
        p["unconfirmed"] = True
    elif t == "doorbell_motion":
        p["person"] = "person" in (title + " " + str(rec.get("message") or "")).lower()
    return p


def _story_item(rec):
    return {"time": rec.get("start"), "end": rec.get("end"), "title": rec.get("title"), "text": rec.get("text"),
            "camera_name": ", ".join(rec.get("facts", {}).get("cameras") or []), "clip": rec.get("clip"),
            "picture": rec.get("picture"), "facts": rec.get("facts") or {}, "alert": rec.get("alerted"),
            "source": "story", "types": [p.get("type") for p in rec.get("parts") or []],
            "clips": rec.get("facts", {}).get("clips") or []}


def _single_item(part, source):
    title, text = storymod.narrate([part])
    f = storymod.facts([part])
    return {"time": part.get("time"), "end": part.get("time"), "title": title, "text": text,
            "camera_name": part.get("camera_name") or part.get("camera") or "", "clip": part.get("clip"),
            "picture": part.get("picture"), "facts": f, "alert": part.get("alert") is not False,
            "source": source, "types": [part.get("type")], "clips": [part["clip"]] if part.get("clip") else []}


def happenings(hub, start, end, recordings=True):
    """Everything that happened between two datetimes, newest first."""
    a, b = _iso(start), _iso(end)
    items = []
    seen = set()
    teller = getattr(hub, "stories", None)
    if teller is not None:
        for rec in teller.stories(a, b):
            items.append(_story_item(rec))
            for p in rec.get("parts") or []:
                seen.add((p.get("type"), str(p.get("time"))[:19]))
    smart = getattr(hub, "smart", None)
    acts = []
    try:
        acts = [r for r in list(smart.activity) if isinstance(r, dict)]
    except (AttributeError, TypeError):
        pass
    ring = getattr(hub, "ring", None)
    try:
        acts += [r for r in list(ring.recent) if isinstance(r, dict)]
    except (AttributeError, TypeError):
        pass
    for r in acts:
        t = str(r.get("time") or "")[:19]
        if not (a <= t < b) or r.get("type") not in storymod.STORY_TYPES or (r.get("type"), t) in seen:
            continue
        part = _part_from_activity(r)
        if not storymod.meaningful([part]):
            continue
        seen.add((r.get("type"), t))
        items.append(_single_item(part, "alert"))
    if recordings:
        covered = {c for it in items for c in it["clips"]}
        day = start.date()
        names = {c["id"]: c.get("name") or c["id"] for c in getattr(hub.config, "cameras", []) or []}
        while _midnight(day) < end and (day - start.date()).days <= MAX_DAYS:
            ds = day.isoformat()
            try:
                clips = hub.storage.clips(ds)
                glance.annotate(hub, ds, clips)
            except Exception:
                clips = []
            for c in clips:
                st = str(c.get("start") or "")[:19]
                if not (a <= st < b) or c["id"] in covered or c.get("trigger") == "continued":
                    continue
                if not (c.get("person") or c.get("vehicle") or c.get("parcel")):
                    continue
                part = {"type": "clip_started", "time": st, "camera": c["camera"],
                        "camera_name": names.get(c["camera"], c["camera"]), "clip": c["id"],
                        "person": bool(c.get("person"))}
                parts = [part] if c.get("person") else []
                if c.get("vehicle"):
                    parts.append({"type": "vehicle", "time": st, "known": False, "camera_name": part["camera_name"]})
                if c.get("parcel"):
                    parts.append({"type": "parcel_arrived", "time": st, "camera_name": part["camera_name"]})
                title, text = storymod.narrate(parts)
                if c.get("summary") or c.get("caption"):
                    title = c.get("summary") or c.get("caption")
                f = storymod.facts(parts)
                f["clips"] = [c["id"]]
                items.append({"time": st, "end": st, "title": title, "text": text, "camera_name": part["camera_name"],
                              "clip": c["id"], "picture": None, "facts": f, "alert": False, "source": "recording",
                              "types": [p["type"] for p in parts], "clips": [c["id"]]})
            day += datetime.timedelta(days=1)
    items.sort(key=lambda i: str(i.get("time") or ""), reverse=True)
    return items


def _matches(item, ask):
    f = item["facts"]
    topics = ask["topics"] - {"summary", "worth"}
    ok = True
    if topics:
        ok = False
        if "people" in topics and (f.get("person") or f.get("names") or f.get("stranger")):
            ok = True
        if "vehicles" in topics and (f.get("vehicles") or f.get("unknown_vehicle") or f.get("watch") or f.get("plates")):
            ok = True
        if "parcels" in topics and (f.get("parcel") or f.get("parcel_taken") or f.get("post")):
            ok = True
        if "doorbell" in topics and f.get("doorbell"):
            ok = True
        if "doors" in topics and f.get("doors"):
            ok = True
    if ok and ask["stranger"] and not f.get("stranger"):
        ok = False
    if ok and ask["names"]:
        have = {n.lower() for n in (f.get("names") or []) + (f.get("vehicles") or []) + (f.get("watch") or [])}
        ok = any(name.lower() in have for _, name in ask["names"])
    if ok and ask["plates"]:
        ok = any(platemod.similar(p, x) >= 0.7 for p in ask["plates"] for x in f.get("plates") or [])
    if ok and ask["cameras"]:
        ok = False
        for cid in ask["cameras"]:
            cam = next((c for c in hub_cameras(ask) if c.get("id") == cid), {})
            if cam.get("name") and cam["name"] in (f.get("cameras") or []) or cid in (f.get("cameras") or []):
                ok = True
    return ok


def hub_cameras(ask):
    return ask.get("_cameras") or []


def worth_a_look(item):
    """Why something deserves a look, or None."""
    f = item["facts"]
    try:
        hour = int(str(item.get("time"))[11:13])
    except ValueError:
        hour = 12
    night = hour >= NIGHT[0] or hour < NIGHT[1]
    if f.get("returning"):
        return "a returning stranger"
    if f.get("parcel_taken") and not f.get("taken_by"):
        return "a parcel was taken"
    if f.get("loiter"):
        return "someone hung around"
    if f.get("watch"):
        return "a car you're watching for"
    if f.get("lines") and night:
        return "a line crossed at night"
    if f.get("stranger") and night:
        return "a stranger at night"
    if f.get("parked") and night:
        return "a vehicle parked at night"
    if f.get("person") and night and not f.get("names") and item.get("source") != "recording":
        return "someone at night"
    if f.get("parked"):
        return "a vehicle you don't know parked"
    return None


# ---- answering ----------------------------------------------------------------------------

def _fmt_time(iso, now, with_day=None):
    try:
        t = datetime.datetime.fromisoformat(str(iso)[:19])
    except ValueError:
        return ""
    if with_day is None:
        with_day = t.date() != now.date()
    if not with_day:
        return t.strftime("%H:%M")
    if t.date() == now.date() - datetime.timedelta(days=1):
        return "yesterday " + t.strftime("%H:%M")
    return f"{t.strftime('%a')} {t.day} {t.strftime('%b %H:%M')}"


def _plural(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _public_item(it, now, why=None):
    out = {"time": it.get("time"), "when": _fmt_time(it.get("time"), now), "title": it.get("title"),
           "camera_name": it.get("camera_name") or "", "clip": it.get("clip"), "picture": it.get("picture"),
           "source": it.get("source"), "kind": it.get("kind") or "event"}
    if why:
        out["why"] = why
    return out


def _people_words(items):
    """ "Sarah twice, Tom and 2 people you don't know" """
    named = collections.Counter()
    strangers = others = 0
    for it in items:
        f = it["facts"]
        if f.get("names"):
            for n in f["names"]:
                named[n] += 1
        elif f.get("stranger"):
            strangers += 1
        elif f.get("person"):
            others += 1
    words = []
    for n, k in named.most_common():
        words.append(n if k == 1 else f"{n} {'twice' if k == 2 else f'{k} times'}")
    if strangers:
        words.append(f"{strangers} {'person' if strangers == 1 else 'people'} you don't know")
    if others:
        words.append(f"{others} {'person' if others == 1 else 'people'} not recognised" if (named or strangers)
                     else _plural(others, "visit"))
    return storymod._join(words)


def summarise(hub, start, end, now=None, label="today"):
    """The day (or any stretch) in a few lines, and what's worth a look."""
    now = now or datetime.datetime.now()
    items = happenings(hub, start, end)
    people = [i for i in items if i["facts"].get("person") or i["facts"].get("names")]
    vehicles = [i for i in items if i["facts"].get("vehicles") or i["facts"].get("unknown_vehicle")
                or i["facts"].get("watch")]
    parcels = [i for i in items if i["facts"].get("parcel")]
    taken = [i for i in items if i["facts"].get("parcel_taken")]
    bells = [i for i in items if i["facts"].get("doorbell")]
    doors = sum(len(i["facts"].get("doors") or []) for i in items)
    post = [i for i in items if i["facts"].get("post")]
    lines = []
    if people:
        lines.append(f"People: {_plural(len(people), 'visit')} ({_people_words(people)}).")
    if parcels or taken:
        bits = []
        if parcels:
            bits.append(f"{_plural(len(parcels), 'parcel')} delivered")
        if taken:
            bits.append(f"{_plural(len(taken), 'parcel')} taken in")
        lines.append("Parcels: " + storymod._join(bits) + ".")
    waiting = []
    smart = getattr(hub, "smart", None)
    try:
        for w in list(smart.watchers.values()):
            st = w.parcel_status()
            if st.get("state") == "parcel":
                waiting.append(w.name)
    except (AttributeError, TypeError):
        pass
    if waiting:
        lines.append(f"A parcel is still on the doorstep ({storymod._join(waiting)}).")
    if vehicles:
        known = collections.Counter(v for i in vehicles for v in i["facts"].get("vehicles") or [])
        unknown = sum(1 for i in vehicles if i["facts"].get("unknown_vehicle"))
        bits = [n if k == 1 else f"{n} {'twice' if k == 2 else f'{k} times'}" for n, k in known.most_common()]
        if unknown:
            bits.append(f"{unknown} you don't know")
        plates = sorted({p for i in vehicles for p in i["facts"].get("plates") or []})
        lines.append(f"Vehicles: {_plural(len(vehicles), 'stop')} ({storymod._join(bits)})."
                     + (f" Plates read: {', '.join(plates[:5])}." if plates else ""))
    if bells:
        lines.append(f"Doorbell: rang {_plural(len(bells), 'time')}.")
    if doors:
        lines.append(f"Doors and windows opened {_plural(doors, 'time')}.")
    if post:
        lines.append("Post arrived.")
    look = []
    for i in items:
        why = worth_a_look(i)
        if why:
            look.append(_public_item(i, now, why))
    health = getattr(hub, "health", None)
    try:
        for p in list(health.problems.values()):
            look.append({"time": p.get("since"), "when": _fmt_time(p.get("since"), now), "title": p.get("title"),
                         "camera_name": "", "clip": None, "picture": None, "source": "health", "kind": "problem",
                         "why": "still a problem"})
    except (AttributeError, TypeError):
        pass
    counts = {"visits": len(people), "parcels": len(parcels), "vehicles": len(vehicles), "doorbell": len(bells),
              "look": len(look)}
    if not items:
        title = f"A quiet day: nothing came by" if label == "today" else f"Nothing happened {label}"
    else:
        bits = []
        if people:
            bits.append(_plural(len(people), "visitor"))
        if parcels:
            bits.append(_plural(len(parcels), "parcel"))
        if vehicles:
            bits.append(_plural(len(vehicles), "car"))
        title = ("Your day: " if label == "today" else f"{label[:1].upper() + label[1:]}: ") + \
            (", ".join(bits) if bits else _plural(len(items), "thing") + " to see")
    if look:
        title += f" · {len(look)} worth a look"
    text = " ".join(lines) if lines else "Nobody came by and nothing was left."
    pick = next((i for i in items if worth_a_look(i) and i.get("picture")), None) or \
        next((i for i in items if i.get("picture")), None)
    return {"title": title, "text": text, "lines": lines, "look": look[:10], "counts": counts,
            "items": [_public_item(i, now) for i in items[:30]], "picture": pick.get("picture") if pick else None,
            "clip": (pick or (items[0] if items else {})).get("clip") if items else None}


def _range_for(ask, now):
    if ask["when"]:
        return ask["when"]
    today = _midnight(now.date())
    if ask["last"] or ask["names"] or ask["plates"]:
        return now - datetime.timedelta(days=30), now, "in the last 30 days"
    if "worth" in ask["topics"]:
        return now - datetime.timedelta(days=7), now, "in the last 7 days"
    if ask["describe"] and not (ask["topics"] - {"vehicles", "people"}):
        return now - datetime.timedelta(days=7), now, "in the last 7 days"
    return today, now, "today"


def _describe_search(hub, words, start, end, now):
    search = getattr(hub, "search", None)
    if (search is None and getattr(hub, "captions", None) is None) or not words:
        return []
    try:
        from . import captions as capmod
        days = max(1, (now.date() - start.date()).days + 1)
        found, _ = capmod.find_all(hub, words, days=days, limit=40, today=now.date())
    except Exception:
        log.exception("Search by description failed")
        return []
    a, b = _iso(start), _iso(end)
    names = {}
    for cam in getattr(hub.config, "cameras", []) or []:
        names[cam["id"]] = cam.get("name") or cam["id"]
    out = []
    for r in found:
        st = str(r.get("start") or "")[:19]
        if st and not (a <= st < b):
            continue
        title = r.get("caption") if r.get("kind") == "caption" and r.get("caption") else \
            f"Looks like {words} ({r.get('match', 'match')})"
        out.append({"time": st, "when": _fmt_time(st, now), "title": title,
                    "camera_name": names.get(r.get("camera"), r.get("camera") or ""), "clip": r["id"],
                    "picture": f"/api/search/items/{r['item']}.jpg" if r.get("item") else None,
                    "source": "search", "kind": "search"})
    return out


def _sighting_items(hub, ask, start, end, now):
    smart = getattr(hub, "smart", None)
    slog = getattr(smart, "log", None)
    if slog is None:
        return []
    queries = [p for p in ask["plates"]] + [n for k, n in ask["names"] if k in ("person", "logged")]
    out = []
    for q in queries:
        try:
            rows = slog.search(q=q, day_from=start.date().isoformat(), day_to=end.date().isoformat(), limit=40)
        except Exception:
            continue
        for r in rows:
            t = str(r.get("time") or "")[:19]
            if not (_iso(start) <= t < _iso(end)):
                continue
            what = f"{r.get('name')}" + (f" ({r['plate']})" if r.get("plate") else "")
            out.append({"time": t, "when": _fmt_time(t, now), "title": f"{what} seen",
                        "camera_name": r.get("camera_name") or "", "clip": r.get("clip"),
                        "picture": f"/api/smart/pics/{r['pic']}" if r.get("pic") else None,
                        "source": "sightings", "kind": "sighting"})
    return out


def answer(hub, question, now=None):
    """{"answer": text, "items": [...], "range": label, "suggestions": [...]}"""
    now = now or datetime.datetime.now()
    ask = understand(question, hub, now)
    ask["_cameras"] = list(getattr(hub.config, "cameras", []) or [])
    if ask["help"] or not ask["words"]:
        return {"answer": HELP, "items": [], "suggestions": SUGGESTIONS}
    bins = _bin_day(hub, question)
    if bins is not None:
        return bins
    usual = _delivery_patterns(hub, ask, now)
    if usual is not None:
        return usual
    start, end, label = _range_for(ask, now)
    end = max(end, now + datetime.timedelta(minutes=1)) if end >= now else end
    if (end - start).days > MAX_DAYS:
        start = end - datetime.timedelta(days=MAX_DAYS)
    topics = ask["topics"]
    only_summary = (topics <= {"summary", "worth"} and not ask["names"] and not ask["plates"]
                    and not ask["describe"] and not ask["stranger"])
    if only_summary and "worth" not in topics:
        s = summarise(hub, start, end, now, label)
        text = s["text"] if s["lines"] else f"Nothing much {label}: nobody came by and nothing was left."
        if s["look"]:
            text += " Worth a look: " + "; ".join(f"{x['when']} {x['title'].lower() if x['title'] else ''}"
                                                  .strip() for x in s["look"][:4]) + "."
        items = s["look"] + [x for x in s["items"] if x not in s["look"]]
        return {"answer": f"{label[:1].upper() + label[1:]}: {text}", "items": items[:20], "range": label,
                "suggestions": _follow_ups(ask, label)}
    items = happenings(hub, start, end)
    if "worth" in topics and topics <= {"summary", "worth", "people"} and not ask["names"]:
        found = [(_public_item(i, now, worth_a_look(i))) for i in items if worth_a_look(i)]
        if not found:
            return {"answer": f"Nothing stands out {label}. No strangers at night, no one hanging around and no "
                              "parcels taken.", "items": [], "range": label, "suggestions": _follow_ups(ask, label)}
        text = f"{_plural(len(found), 'thing')} worth a look {label}: " + "; ".join(
            f"{x['when']} {x['title']} ({x['why']})" for x in found[:5]) + "."
        return {"answer": text, "items": found[:20], "range": label, "suggestions": _follow_ups(ask, label)}
    matched = [i for i in items if _matches(i, ask)] if (topics - {"summary", "worth"} or ask["names"] or ask["plates"]
                                                         or ask["stranger"] or ask["cameras"]) else []
    extra = _sighting_items(hub, ask, start, end, now)
    looks = _describe_search(hub, ask["describe"], start, end, now) if ask["describe"] else []
    if not matched and not extra and not looks and not (topics - {"summary", "worth"}) and ask["leftover"]:
        looks = _describe_search(hub, ask["leftover"], start, end, now)
    public = [_public_item(i, now) for i in matched]
    clips = {p["clip"] for p in public if p.get("clip")}
    for x in extra:
        if not x.get("clip") or x["clip"] not in clips:
            public.append(x)
            if x.get("clip"):
                clips.add(x["clip"])
    search_first = [x for x in looks if x["clip"] not in clips]
    for x in looks:
        clips.add(x["clip"])
    results = search_first + sorted(public, key=lambda x: str(x.get("time") or ""), reverse=True)
    text = _sentence(ask, label, matched, public, search_first, now)
    return {"answer": text, "items": results[:24], "range": label, "suggestions": _follow_ups(ask, label)}


def _bin_day(hub, question):
    """ "Which bin is it this week?" "When's bin day?" from bins.py."""
    b = getattr(hub, "bins", None)
    q = question.lower()
    if b is None or not re.search(r"\b(which|what) bins?\b|\bbin (day|night|collection)\b|"
                                  r"\b(bins?|rubbish|recycling) (day|go(es)? out|collect(ed|ion))\b|"
                                  r"\bwhen('s| is| are| do| does)?\b.*\bbins?\b", q):
        return None
    return {"answer": b.answer(), "items": [], "range": "", "suggestions": ["What happened today?", "Any parcels today?"]}


def _delivery_patterns(hub, ask, now):
    """ "When do parcels usually come?" "Am I likely to get a parcel today?" from deliveries.py."""
    d = getattr(hub, "deliveries", None)
    words = set(ask["words"])
    if d is None or "parcels" not in ask["topics"] or ask["topics"] - {"parcels", "summary", "people"} \
            or ask["names"] or ask["plates"] or ask["stranger"]:
        return None
    if not (words & {"usually", "normally", "typically", "usual", "normal", "expect", "expected", "expecting",
                     "likely", "predict", "prediction", "often", "coming", "due", "way", "order", "orders"}):
        return None
    from . import deliveries as delmod
    p = delmod.patterns(d.records, now)
    text = p["text"]
    mail = getattr(d, "mail", None)
    if mail is not None and mail.settings.get("enabled") and not (words & {"usually", "normally", "typically",
                                                                          "usual", "normal", "often"}):
        # "What parcels am I expecting?" from your delivery emails (mailorders.py).
        coming = mail.expected(now)
        if coming:
            bits = []
            for o in coming[:5]:
                b = o["label"][0].upper() + o["label"][1:]
                b += f", {o['stage_text']}" if o.get("stage_text") else ""
                b += f", due {o['when']}" if o.get("when") else ""
                bits.append(b)
            more = f" and {len(coming) - 5} more" if len(coming) > 5 else ""
            text = (f"From your delivery emails, {len(coming)} on the way: " + "; ".join(bits) + more + ". "
                    + ("" if p["learning"] else p["text"]))
        else:
            text = "Nothing on the way in your delivery emails. " + ("" if p["learning"] else p["text"])
    if not p["learning"] and p.get("today", {}).get("text"):
        text += " " + p["today"]["text"]
    for w, st in d.waiting():
        text += f" A parcel is on the doorstep at {w.name} now."
    return {"answer": text, "items": [], "range": "", "suggestions": ["Any parcels today?", "Any parcels this week?"]}


def _what(ask):
    t = ask["topics"] - {"summary", "worth"}
    if ask["names"]:
        return storymod._join([n for _, n in ask["names"]])
    if ask["plates"]:
        return storymod._join([platemod.pretty(p) or p for p in ask["plates"]])
    if ask["stranger"]:
        return "people you don't know"
    if t == {"parcels"}:
        return "parcels"
    if t == {"doorbell"} or t == {"doorbell", "people"}:
        return "doorbell"
    if t == {"doors"}:
        return "doors"
    if "vehicles" in t and "people" not in t:
        return "vehicles"
    return "people"


def _sentence(ask, label, matched, public, looks, now):
    what = _what(ask)
    n = len(matched) if matched else len(public)
    if looks and not public:
        return (f"I found {_plural(len(looks), 'recording')} {label} that look like \"{ask['describe'] or ask['leftover']}\"."
                " The best match is first.")
    if not public and not looks:
        if ask["names"] or ask["plates"]:
            return f"I can't see {what} {label}."
        nothing = {"parcels": "No parcels", "vehicles": "No vehicles", "doorbell": "Nobody rang the doorbell",
                   "doors": "No doors or windows opened", "people you don't know": "Nobody you don't know came by"}
        return f"{nothing.get(what, 'Nobody came by')} {label}."
    latest = public[0] if not matched else _public_item(matched[0], now)
    if ask["last"] and (ask["names"] or ask["plates"]):
        return f"{what} was last seen {_fmt_time(latest['time'], now, True)}" + \
            (f" ({latest['camera_name']})" if latest.get("camera_name") else "") + \
            f". {_plural(n, 'time')} {label} in all."
    if ask["last"]:
        return f"The latest: {latest['title']}, {_fmt_time(latest['time'], now, True)}."
    if what == "parcels":
        head = f"{_plural(n, 'parcel delivery', 'parcel deliveries')} {label}"
    elif what == "doorbell":
        head = f"The doorbell rang {_plural(n, 'time')} {label}" if all(
            i["facts"].get("doorbell") for i in matched) else f"{_plural(n, 'visit')} {label}"
    elif what == "vehicles":
        head = f"{_plural(n, 'vehicle')} {label}"
    elif what == "doors":
        head = f"Doors or windows opened {_plural(n, 'time')} {label}"
    elif what == "people you don't know":
        head = f"{_plural(n, 'visit')} by people you don't know {label}"
    elif ask["names"] or ask["plates"]:
        head = f"{what}: {_plural(n, 'time')} {label}"
    else:
        head = f"{_plural(n, 'visit')} {label}"
        if matched:
            head += f": {_people_words(matched)}"
    if ask["count"]:
        return head + "."
    tail = f" The latest, at {latest['when']}: {latest['title']}." if latest.get("title") else ""
    if looks:
        tail += f" Plus {_plural(len(looks), 'recording')} that look{'s' if len(looks) == 1 else ''} like \"{ask['describe']}\"."
    return head + "." + tail


def _follow_ups(ask, label):
    t = ask["topics"]
    out = []
    if "people" not in t:
        out.append(f"Who came {label}?" if label != "today" else "Who came to the door today?")
    if "parcels" not in t:
        out.append(f"Any parcels {label}?")
    if "vehicles" not in t:
        out.append(f"Cars {label}")
    out.append("Anything worth a look this week?")
    if label != "yesterday":
        out.append("What happened yesterday?")
    return out[:4]


# ---- the evening summary ------------------------------------------------------------------

def clean_evening(body, current=None):
    out = dict(EVENING_DEFAULTS)
    out.update(current or {})
    body = body if isinstance(body, dict) else {}
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "time" in body:
        t = str(body["time"] or "")
        if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            out["time"] = t
    return out


class EveningSummary:
    def __init__(self, hub):
        self.hub = hub
        self.folder = os.path.join(os.path.dirname(hub.config.path), "assistant")
        self.path = os.path.join(self.folder, "evening.jsonl")
        self._stop = threading.Event()
        self._lock = threading.Lock()
        a = hub.config.data.get("assistant")
        if not isinstance(a, dict):
            a = hub.config.data["assistant"] = {}
        a["evening"] = clean_evening({}, a.get("evening") if isinstance(a.get("evening"), dict) else None)

    @property
    def settings(self):
        return self.hub.config.data["assistant"]["evening"]

    def start(self):
        threading.Thread(target=self._clock, name="evening-summary", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _clock(self):
        if self._stop.wait(60):
            return
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Evening summary check failed")
            if self._stop.wait(60):
                return

    def tick(self, now=None):
        """Sends today's summary once its time has come (once a day, even over a restart)."""
        s = self.settings
        now = now or datetime.datetime.now()
        if not s["enabled"] or now.strftime("%H:%M") < s["time"]:
            return None
        today = now.date().isoformat()
        if any(r.get("date") == today for r in self.items()):
            return None
        return self.make(now, send=True)

    def make(self, now=None, send=True):
        now = now or datetime.datetime.now()
        day = _midnight(now.date())
        s = summarise(self.hub, day, now, now, "today")
        rec = {"date": now.date().isoformat(), "made": _iso(now), "title": s["title"], "text": s["text"],
               "lines": s["lines"], "look": s["look"], "counts": s["counts"], "picture": s["picture"],
               "clip": s["clip"]}
        if send:
            with self._lock:
                self._save(rec)
            msg = s["text"]
            if s["look"]:
                msg += " Worth a look: " + "; ".join(f"{x['when']} {x['title']}" for x in s["look"][:3]) + "."
            self.hub.events.publish({
                "type": "evening_summary", "smart": True, "camera": "", "camera_name": "Evening summary",
                "time": _iso(now), "title": s["title"], "message": msg, "picture": s["picture"],
                "clip": s["clip"], "alert": True, "open": "ask=evening", "date": rec["date"]})
            log.info("Evening summary: %s", s["title"])
        return rec

    def _save(self, rec):
        items = [r for r in self.items() if r.get("date") != rec["date"]][-(EVENING_KEEP - 1):]
        items.append(rec)
        try:
            os.makedirs(self.folder, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                for r in items:
                    f.write(json.dumps(r) + "\n")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("Couldn't save the evening summary")

    def items(self):
        out = []
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out

    def latest(self):
        items = self.items()
        return items[-1] if items else None


# ---- web routes ---------------------------------------------------------------------------

def _agent_state(hub):
    """Whether Ask is answered by the AI security agent (agent.py) and with which model."""
    agent = getattr(hub, "agent", None)
    src = agent.source() if agent is not None else None
    return {"on": bool(src), "model": (src or {}).get("model") or ""}


def add_routes(app, hub):
    import asyncio

    def state():
        teller = getattr(hub, "stories", None)
        evening = getattr(hub, "evening", None)
        now = datetime.datetime.now()
        recent = teller.stories(_iso(now - datetime.timedelta(days=2))) if teller is not None else []
        return {"settings": {"stories": hub.config.data.get("assistant", {}).get("stories"),
                             "evening": hub.config.data.get("assistant", {}).get("evening")},
                "evening": evening.latest() if evening is not None else None,
                "stories": [dict(r, when=_fmt_time(r.get("start"), now)) for r in recent[:20]],
                "suggestions": AGENT_SUGGESTIONS if _agent_state(hub)["on"] else SUGGESTIONS,
                "search": bool(getattr(getattr(hub, "search", None), "available", False)),
                "agent": _agent_state(hub)}

    @app.get("/api/assistant")
    def assistant_state():
        return state()

    @app.post("/api/assistant/ask")
    async def assistant_ask(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        q = str((body or {}).get("q") or "").strip() if isinstance(body, dict) else ""
        if not q:
            raise HTTPException(400, "Type a question")
        result = await asyncio.to_thread(answer, hub, q[:300])
        local = getattr(hub, "localai", None)
        if local is not None and result.get("answer") != HELP:
            result = await asyncio.to_thread(local.reword, q[:300], result)
        return result

    @app.put("/api/assistant/settings")
    async def assistant_settings(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Send the settings")
        a = hub.config.data.setdefault("assistant", {})
        if isinstance(body.get("stories"), dict):
            a["stories"] = storymod.clean_settings(body["stories"], a.get("stories"))
        if isinstance(body.get("evening"), dict):
            a["evening"] = clean_evening(body["evening"], a.get("evening"))
        hub.config.save()
        return state()["settings"]

    @app.get("/api/assistant/stories")
    def assistant_stories(date: str = ""):
        teller = getattr(hub, "stories", None)
        if teller is None:
            return {"stories": []}
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or ""):
            date = datetime.date.today().isoformat()
        d = datetime.date.fromisoformat(date)
        now = datetime.datetime.now()
        rows = teller.stories(_iso(_midnight(d)), _iso(_midnight(d + datetime.timedelta(days=1))))
        return {"date": date, "stories": [dict(r, when=_fmt_time(r.get("start"), now)) for r in rows]}

    @app.get("/api/assistant/evening")
    def assistant_evening():
        ev = getattr(hub, "evening", None)
        return {"items": list(reversed(ev.items()))[:30] if ev is not None else []}

    @app.post("/api/assistant/evening/now")
    async def assistant_evening_now(send: int = 0):
        """The summary of today so far: to look at (send=0), or sent to the phones too (send=1)."""
        ev = getattr(hub, "evening", None)
        if ev is None:
            raise HTTPException(404, "The evening summary isn't running")
        return await asyncio.to_thread(ev.make, None, bool(send))
