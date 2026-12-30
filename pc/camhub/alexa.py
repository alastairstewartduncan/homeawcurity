"""Ask Alexa: questions such as "Alexa, who came today?" or "Alexa, how cold is the garden?"
answered out loud from what this PC already knows.

How it works: a Voice Monkey Flow (voicemonkey.io, the helper already used for announcements)
starts when you say the routine's phrase. Its Web Request node opens a link to this app with
the question in it, and its Speech node reads out the answer:

  Alexa routine "Alexa, who came today"
    -> Custom action "ask voice monkey to start flow 1234"
    -> Flow: Web Request  GET  https://<your address>/alexa/<key>/ask?q=who+came+today
             (Wait for response on)
    -> Flow: Speech  {WEB_RESPONSE.2.json.speech}

The link carries a long random key instead of the password, like the TV links. Anyone with the
key can ask the same questions, so it can be changed at any time (the old one stops working).
Voice Monkey runs in the cloud, so the link has to reach this PC from the internet: through the
weather website's port when that's on (it already faces the internet), or your own address.

Answers are worked out with simple rules, with no AI service:
- the garden temperature and frost (climate.py), the weather the camera sees (weather.py, Your
  area), extra readings like the beer fridge (extras.py),
- home or away (presence.py), doors and windows (doors.py), the cameras,
- a short briefing (the home screen's status, home.py),
- and anything else the Ask assistant understands (assistant.py): who came, parcels, cars,
  last night, a name or a number plate.
The local AI model can reword the answer if you like (off by default: it can be slow on a PC
without a graphics card, and Voice Monkey waits at most 60 seconds).

Settings in config.json under "alexa": {"enabled", "key", "website", "ai"}.
"""
import collections
import datetime
import logging
import re
import secrets
import threading
import time
import urllib.parse

log = logging.getLogger("camhub.alexa")

DEFAULTS = {"enabled": False, "key": "", "website": True, "ai": False}
MAX_CHARS = 450          # Alexa reads about this much in 25 seconds
ANSWER_SECONDS = 40      # Voice Monkey gives up after 60
AI_SECONDS = 15
KEEP_RECENT = 30

# Ready-made questions, with the phrase to give the Alexa routine.
QUESTIONS = [
    ("", "Alexa, home security update", "A short briefing: anything to check, the garden and the doors"),
    ("who came today", "Alexa, who came today", "Visits today, and who they were"),
    ("how cold is the garden", "Alexa, how cold is the garden", "Garden temperature, today's low and high, frost"),
    ("how warm is the house", "Alexa, how warm is the house", "Each room's temperature. Or ask about one room by name"),
    ("any parcels today", "Alexa, any parcels today", "Parcels delivered, and any still on the doorstep"),
    ("are the doors shut", "Alexa, are the doors shut", "Doors and windows open now"),
    ("what happened last night", "Alexa, what happened last night", "Last night in a few words"),
    ("anything worth a look today", "Alexa, anything to check", "Strangers at night, loitering, parcels taken"),
    ("is the house on away", "Alexa, is the house on away", "Home or away, and which alerts are on"),
    ("what's the weather doing", "Alexa, what's the garden weather", "What the camera sees, sun, rain and wind"),
    ("how cold is the beer fridge", "Alexa, how cold is the beer", "The beer fridge's temperature"),
    ("what beer have i got", "Alexa, what beer have I got", "What's in the beer fridge, and what's running low"),
    ("what's the pint of the day", "Alexa, what's the pint of the day", "A beer from the fridge to suit today's weather"),
    ("are the cameras working", "Alexa, are the cameras working", "Cameras online or offline"),
    # Security questions
    ("who came to the door today", "Alexa, who came to the door", "Visits today: who, how many, and the latest"),
    ("who was at the door last", "Alexa, who was here last", "The last visitor, and when"),
    ("is anyone outside", "Alexa, is anyone outside", "Someone in view on a camera right now, and who"),
    ("is the parcel still there", "Alexa, is the parcel still there", "Whether a parcel is still waiting on the doorstep"),
    ("is the house secure", "Alexa, is the house secure", "Home or away, doors, cameras, anyone outside, anything to check"),
    ("anything while i was out", "Alexa, anything while I was out", "What happened since you left: visitors, parcels, cars"),
    ("anything suspicious today", "Alexa, anything suspicious", "Strangers at night, loitering, parcels taken"),
    ("any cars today", "Alexa, any cars today", "Vehicles that stopped, and number plates read"),
    ("which bin is it this week", "Alexa, which bin is it", "The next bin day, and which bins to put out"),
    ("did anyone ring the doorbell", "Alexa, did anyone ring the bell", "Doorbell presses today"),
]

_BRIEF = re.compile(r"^\s*$|\b(brief(ing)?|update( me)?|status|report|how('s| is) (everything|the house|it going)|"
                    r"all ok|everything ok|all good)\b")
_AWAY = re.compile(r"\b(away|home mode|alarm|armed|who('s| is) (at )?home|anyone (at )?home|anybody (at )?home)\b")
_FRIDGE = re.compile(r"\b(fridge|beer|beers|garage|shed)\b")
_PINT = re.compile(r"\b(pint|beer|brew) of the day\b|\b(what|which) (beer|pint|drink) (should|shall) i\b|"
                   r"\bwhat should i (drink|have)\b|\brecommend a (beer|pint)\b")
_STOCK = re.compile(r"\b(what|which|how many|any|anything|got|left|have i|in stock|stock|run(ning)? (out|low))\b")
_BEERS = re.compile(r"\b(beers?|cans?|bottles?|ciders?|lagers?|ales?|stouts?|ipas?|pints?|booze|drinks?)\b")
_TEMP = re.compile(r"\b(cold|colder|warm|warmer|hot|chilly|temperature|temp|degrees|frost|frosty|freezing|humid|humidity)\b")
_WEATHER = re.compile(r"\b(weather|rain|raining|rainy|sunny|sunshine|snow|snowing|wind|windy|gusts?|sunrise|sunset|"
                      r"forecast|warnings?|storm)\b")
_GARDEN = re.compile(r"\b(mow|mowing|lawn|grass|watering|water the (garden|plants|pots)|garden jobs?|jobs in the garden|"
                     r"cover the plants|plant (out|things out)|washing (out|line)|hang (the )?washing|grit)\b")
_HOUSE = re.compile(r"\b(house|home|inside|indoors|rooms?|upstairs|downstairs)\b")
_DOORS = re.compile(r"\b(doors?|windows?|gates?|letterbox)\b")
_DOOR_NOW = re.compile(r"\b(shut|closed|open|locked|unlocked|left open)\b")
_PAST = re.compile(r"\b(today|yesterday|tonight|last|ago|this (morning|afternoon|evening|week)|on (mon|tues|wednes|thurs|fri|satur|sun)day|"
                   r"when|how many|times)\b")
# Security
_SOMEONE = re.compile(r"\b(anyone|anybody|someone|somebody|who's|who is|whos|people|person|intruders?|prowlers?|"
                      r"burglars?|visitors?)\b")
_NOW = re.compile(r"\b(right now|now|at the moment|currently|still (there|here|out there))\b")
_PLACE = re.compile(r"\b(garden|outside|out there|out the (front|back)|door|doorstep|drive|driveway|front|back|"
                    r"yard|path|gate|porch|street|road|lawn)\b")
_BINS = re.compile(r"\b(bins?|bin day|rubbish|recycling|refuse) ?(day|collection|collected|night)?\b")
# "Who was by the bins last night?" is about people, not the collection.
_PAST_BINS = re.compile(r"\b(who|anyone|anybody|someone|somebody|was|were|near|by the)\b")
_PARCEL = re.compile(r"\b(parcels?|packages?|deliver(y|ies|ed)|couriers?|doorstep)\b")
_STILL = re.compile(r"\b(still|waiting|left (out|on)|sitting|there now|outside now)\b")
_SECURE = re.compile(r"\b(secure|safe|locked( up)?|all locked|protected|is (the house|everything|it) (ok|okay|alright|all right)"
                     r"|everything (ok|okay|alright|all right)|all clear)\b")
_WHILE_OUT = re.compile(r"\b(while i was (out|away|gone)|while we were (out|away|gone)|since i (left|went out)|"
                        r"since we (left|went out)|when i was out|since i've been (out|away|gone)|"
                        r"since (i|we) (got|was|were) (out|away))\b")
_CAMERAS = re.compile(r"\bcameras?\b.*\b(ok|okay|working|online|offline|up|down|alright|fine)\b|"
                      r"\b(working|online|offline)\b.*\bcameras?\b")


# ---- turning text into something that sounds right --------------------------------------

def _num(v, places=1):
    if v is None:
        return ""
    v = round(float(v), places)
    s = f"{abs(v):.{places}f}"
    if places and s.endswith("." + "0" * places):
        s = s[:-(places + 1)]
    return ("minus " if v < 0 and s.strip("0.") else "") + s


def speechify(text, limit=MAX_CHARS):
    """Plain words for Alexa: no symbols she'd read oddly, and not too long."""
    s = str(text or "")
    s = re.sub(r"[*_#`>\[\]]", "", s)
    s = re.sub(r"\s*°\s*C\b", " degrees", s)
    s = s.replace("°", " degrees")
    s = re.sub(r"(\d)\s*–\s*(\d)", r"\1 to \2", s)
    s = re.sub(r"\bmph\b", "miles an hour", s)
    s = re.sub(r"(\d)\s*%", r"\1 percent", s)
    s = s.replace("&", " and ").replace("·", ",").replace("•", ",").replace("→", "to")
    s = re.sub(r"(?<![\w.])-(\d)", r"minus \1", s)
    s = re.sub(r"\s*\n+\s*", ". ", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    s = re.sub(r"\.\s*\.", ".", s)
    if len(s) > limit:
        cut = s[:limit]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        s = cut[:end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0] + "."
    return s


# ---- the answers ---------------------------------------------------------------------------

def _garden(hub):
    cl = getattr(hub, "climate", None)
    try:
        cur = cl.current() if cl is not None else []
    except Exception as err:
        log.debug("No garden temperature: %s", err)
        cur = []
    if not cur:
        return ""
    bits = []
    for c in cur[:2]:
        name = c.get("name") or "the garden"
        where = "in the garden" if len(cur) == 1 or name.lower() in ("garden", "sonoff") else f"at the {name}"
        t = c.get("temperature")
        if t is None:
            continue
        s = f"It's {_num(t)} degrees {where}"
        if c.get("humidity") is not None:
            s += f", with {_num(c['humidity'], 0)} percent humidity"
        s += "."
        if c.get("low") is not None and c.get("high") is not None:
            s += f" Today's low was {_num(c['low'])} and the high {_num(c['high'])}."
        if c.get("frosty"):
            s += " There's frost out there."
        if c.get("age") and c["age"] > 1800:
            s += f" That was {int(c['age'] // 60)} minutes ago."
        bits.append(s)
    return " ".join(bits)


def _brief(hub):
    w = getattr(hub, "weather", None)
    try:
        return w.now_brief() if w is not None else {}
    except Exception as err:
        log.debug("No weather brief: %s", err)
        return {}


def answer_temperature(hub):
    text = _garden(hub)
    if not text:
        return "There's no garden temperature yet. Add a Sonoff with a temperature sensor in the camera app."
    b = _brief(hub)
    ft = b.get("frost_tonight")
    if ft and ft.get("low") is not None:
        text += f" Frost is likely tonight, down to {_num(ft['low'], 0)} degrees" + \
                (f" around {ft['at']}." if ft.get("at") else ".")
    return text


def answer_weather(hub):
    b = _brief(hub)
    if not b:
        return answer_temperature(hub)
    out = []
    if b.get("sky"):
        out.append(f"The camera sees: {str(b['sky']).lower()}.")
    g = _garden(hub)
    if g:
        out.append(g.split(" Today's")[0] if len(g) > 160 else g)
    sun, rain, snow = b.get("sun_min") or 0, b.get("rain_min") or 0, b.get("snow_min") or 0
    if sun or rain or snow:
        def hm(m):
            h, m = divmod(int(m), 60)
            return (f"{h} hour{'s' if h != 1 else ''}" + (f" {m} minutes" if m else "")) if h else f"{m} minutes"
        parts = [f"{hm(sun)} of sunshine"] if sun else []
        parts += [f"{hm(rain)} of rain"] if rain else []
        parts += [f"{hm(snow)} of snow"] if snow else []
        out.append("So far today: " + (", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]) + ".")
    if b.get("gust") is not None:
        out.append(f"Gusts up to {b['gust']} miles an hour.")
    if b.get("warning"):
        out.append(f"There's a Met Office {b['warning'][0].lower() + b['warning'][1:]}.")
    if b.get("sunset"):
        out.append(f"Sunset is at {b['sunset']}.")
    ft = b.get("frost_tonight")
    if ft and ft.get("low") is not None:
        out.append(f"Frost likely tonight, down to {_num(ft['low'], 0)} degrees.")
    return " ".join(out) or "I don't have any weather readings yet."


def answer_fridge(hub, question):
    ex = getattr(hub, "extras", None)
    try:
        items = ex.summary() if ex is not None else []
    except Exception as err:
        log.debug("No extra readings: %s", err)
        items = []
    want_garage = re.search(r"\b(garage|shed)\b", question) and not re.search(r"\b(fridge|beer)\b", question)
    pat = re.compile(r"garage|shed" if want_garage else r"fridge|beer", re.I)
    for it in items:
        if pat.search(it.get("name") or "") and it.get("now") is not None:
            unit = (it.get("unit") or "").strip()
            if unit in ("°C", "C", "°", "degrees", ""):
                text = f"The {it['name'].lower()} is {_num(it['now'])} degrees."
            else:
                text = f"The {it['name'].lower()} reads {_num(it['now'])} {unit}."
            if not want_garage and float(it["now"]) <= 6:
                text += " Nicely chilled."
            elif not want_garage and float(it["now"]) >= 10:
                text += " Not cold enough for a pint yet."
            bf = _beer_fridge(hub)
            if not want_garage and bf is not None:
                try:
                    total = sum(b["count"] for b in bf.stock())
                    if bf.fridge_watch.flags.get("door"):
                        text += " The door might be open."
                    text += f" There {'is' if total == 1 else 'are'} {_count(total) if total else 'no beers'} in it."
                except Exception as err:
                    log.debug("No beer stock: %s", err)
            return text
    what = "garage" if want_garage else "beer fridge"
    return f"I don't have a {what} reading. Add it under Extra readings on the Weather tab."


def _beer_fridge(hub):
    return getattr(hub, "beer_fridge", None)


def _count(n, what="beer"):
    return f"{n} {what}{'' if n == 1 else 's'}"


def answer_stock(hub):
    bf = _beer_fridge(hub)
    if bf is None:
        return "I'm not keeping track of the beer yet."
    try:
        stock = bf.stock()
        low = int(bf.cfg.get("low_stock", 2))
    except Exception as err:
        log.debug("No beer stock: %s", err)
        return "I couldn't read the beer list."
    if not stock:
        return ("There's no beer on the list. Time for a shop! Add what you buy on the Weather tab, "
                "under Beer fridge.")
    total = sum(b["count"] for b in stock)
    names = [f"{b['count']} {b['name']}" for b in sorted(stock, key=lambda b: -b["count"])]
    if len(names) > 5:
        listed = ", ".join(names[:5]) + f", and {len(names) - 5} other kinds"
    elif len(names) > 1:
        listed = ", ".join(names[:-1]) + f" and {names[-1]}"
    else:
        listed = names[0]
    text = f"You've got {_count(total)}: {listed}."
    lows = [b["name"] for b in stock if b["count"] <= low] if len(stock) > 1 or total <= low else []
    if total <= low:
        text += " That's running low."
    elif lows:
        text += " Running low on " + (", ".join(lows[:-1]) + " and " + lows[-1] if len(lows) > 1 else lows[0]) + "."
    try:
        p = bf.pint()
        if p.get("name"):
            text += f" Today's pint is the {p['name']}."
    except Exception as err:
        log.debug("No pint of the day: %s", err)
    return text


def answer_pint(hub):
    bf = _beer_fridge(hub)
    if bf is None:
        return "I'm not keeping track of the beer yet."
    p = bf.pint()
    if not p.get("name"):
        return p.get("text") or "There's nothing in the fridge."
    text = f"Today's pint is the {p['name']}, a {p['style_name'].lower()}"
    if p.get("abv"):
        text += f" at {_num(p['abv'])} percent"
    text += f". {p.get('why', '')}"
    if p.get("serve_state") in ("cold", "warm"):
        text += " " + p["serve"].split(". ", 1)[-1]
    return text


def answer_away(hub):
    p = getattr(hub, "presence", None)
    if p is None:
        return "Home and away isn't set up."
    st = p.state()
    where = "Away" if st["where"] == "away" else "Home"
    alerts = {"all": "All alerts are on", "people": "Only alerts about people are on",
              "none": "Alerts are off"}.get(st["alerts"], "")
    reason = st.get("reason") or ""
    text = f"The house is set to {where}"
    if reason:
        text += f": {reason[0].lower() + reason[1:]}"
    return text + "." + (f" {alerts}." if alerts else "")


def _has_doors(summary):
    """Room sensors come through the same stick, and say nothing about doors."""
    return any(x.get("role") not in ("room", "repeater") and x.get("kind") != "other" for x in summary.get("sensors") or [])


def _rooms(hub):
    rooms = getattr(hub, "rooms", None)
    try:
        found = rooms.summary()["rooms"] if rooms is not None else []
    except Exception as err:
        log.debug("No room temperatures: %s", err)
        found = []
    return [r for r in found if r.get("temperature") is not None]


def _the(name):
    name = str(name).lower()
    return name if re.match(r"(the|my|our)\b|\w+'s?\b", name) else "the " + name


def answer_rooms(hub, question):
    """How warm a room is ("how warm is the kitchen") or all of them ("how warm is the house").
    None when the question isn't about a room with a sensor."""
    rooms = _rooms(hub)
    q = question.lower()
    if not rooms or not _TEMP.search(q):
        return None
    named = [r for r in rooms if re.search(r"\b" + re.escape(r["name"].lower()) + r"\b", q)]
    if named:
        # "Bedroom 2" rather than "Bedroom" when both fit.
        r = max(named, key=lambda x: len(x["name"]))
        text = f"It's {_num(r['temperature'])} degrees in {_the(r['name'])}"
        if r.get("humidity") is not None:
            text += f", with {_num(r['humidity'], 0)} percent humidity"
        text += "."
        return text + (" That reading is a few hours old." if r.get("stale") else "")
    if not _HOUSE.search(q):
        return None
    fresh = [r for r in rooms if not r.get("stale")]
    if not fresh:
        return "I haven't heard from the room sensors for a few hours."
    said = [f"{_the(r['name'])} is {_num(r['temperature'])}" for r in fresh[:8]]
    text = ", ".join(said[:-1]) + " and " + said[-1] if len(said) > 1 else said[0]
    return text[0].upper() + text[1:] + " degrees."


def answer_doors(hub):
    d = getattr(hub, "doors", None)
    try:
        s = d.summary() if d is not None else None
    except Exception as err:
        log.debug("No door sensors: %s", err)
        s = None
    if not s or not _has_doors(s):
        return "There are no door or window sensors set up yet."
    opened = s.get("open") or []
    if not opened:
        return "All the doors and windows are shut."
    names = [str(n) for n in opened]
    if len(names) == 1:
        return f"The {names[0].lower()} is open."
    return "These are open: " + ", ".join(n.lower() for n in names[:-1]) + f" and {names[-1].lower()}."


def answer_cameras(hub):
    cams = getattr(hub, "cameras", None) or {}
    if not cams:
        return "There are no cameras set up."
    down = []
    for cid, cam in cams.items():
        try:
            st = cam.status()
            if not st.get("online"):
                down.append(st.get("name") or cid)
        except Exception:
            down.append(getattr(cam, "cfg", {}).get("name") or cid)
    if not down:
        return "All cameras are working." if len(cams) > 1 else "The camera is working."
    if len(cams) == 1:
        return "The camera is offline at the moment."
    return f"{len(down)} of {len(cams)} cameras are offline: " + ", ".join(down) + "."


def answer_briefing(hub):
    out = []
    home = getattr(hub, "home", None)
    if home is not None:
        try:
            st = home.state()
            if st["state"] == "quiet":
                out.append(f"All quiet. {st['detail'].replace('Nothing needs you. ', '')}")
            else:
                checks = [c.get("title") for c in st.get("checks", []) if c.get("title")]
                out.append(f"{st['headline']}: " + "; ".join(checks[:3]) + ".")
        except Exception as err:
            log.debug("No home status: %s", err)
    if not out:
        try:
            from . import assistant
            out.append(assistant.answer(hub, "what happened today")["answer"])
        except Exception as err:
            log.debug("No assistant answer: %s", err)
    g = _garden(hub)
    if g:
        out.append(g.split(" Today's")[0].split(" That was")[0])
    d = getattr(hub, "doors", None)
    try:
        s = d.summary() if d is not None else None
        if s and s.get("open"):
            out.append(answer_doors(hub))
    except Exception:
        pass
    p = getattr(hub, "presence", None)
    if p is not None:
        try:
            out.append(f"The house is set to {'Away' if p.state()['where'] == 'away' else 'Home'}.")
        except Exception:
            pass
    return " ".join(out) or "Nothing to report."


def answer_garden(hub):
    """Garden jobs out loud (wxinsights.py): the ones to do or good to go first."""
    wm = getattr(hub, "wx_more", None)
    try:
        jobs = wm.jobs() if wm is not None else []
    except Exception:
        jobs = []
    if not jobs:
        return "I don't have enough garden readings yet to suggest any jobs."
    keep = [j for j in jobs if j["state"] in ("do", "go")][:3] or jobs[:2]
    return " ".join(f"{j['title']}. {j['text']}" for j in keep)


# ---- security ------------------------------------------------------------------------------

def _watchers(hub):
    smart = getattr(hub, "smart", None)
    try:
        return list(smart.watchers.values())
    except (AttributeError, TypeError):
        return []


def _names(names):
    names = [str(n) for n in names if n]
    if not names:
        return ""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _on(name):
    """ "at the Garden camera", reads well whatever the camera is called."""
    n = str(name or "").strip()
    if not n:
        return "on a camera"
    return f"at the {n}" if re.search(r"\b(cam|camera|door|doorbell)\b", n, re.I) else f"on the {n} camera"


def _wanted_cameras(hub, question):
    """Cameras the question names ("anyone in the garden?"), or every one."""
    low = str(question or "").lower()
    named = []
    for w in _watchers(hub):
        n = str(getattr(w, "name", "") or "").lower()
        if n and re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", low):
            named.append(n)
    return set(named)


def people_now(hub, question="", mono=None):
    """[(camera name, {"seconds", "names"})] for cameras with someone in view now."""
    wanted = _wanted_cameras(hub, question)
    out = []
    for w in _watchers(hub):
        try:
            seen = w.people_now(mono)
        except Exception as err:
            log.debug("people_now failed: %s", err)
            seen = None
        name = getattr(w, "name", "") or ""
        if seen and (not wanted or name.lower() in wanted):
            out.append((name, seen))
    return out


def _last_person(hub, now):
    """The latest visit today (stories, alerts, the doorbell, recordings), or None."""
    from . import assistant
    start = datetime.datetime.combine(now.date(), datetime.time())
    try:
        items = assistant.happenings(hub, start, now + datetime.timedelta(minutes=1))
    except Exception as err:
        log.debug("No happenings: %s", err)
        return None
    for it in items:
        f = it.get("facts") or {}
        if f.get("person") or f.get("names") or f.get("doorbell"):
            return it
    return None


def _who(it):
    f = it.get("facts") or {}
    if f.get("names"):
        return _names(f["names"])
    if f.get("stranger"):
        return "someone you don't know"
    return "someone"


def answer_outside(hub, question="", now=None, mono=None):
    """ "Is anyone in the garden?" from what the cameras see right now."""
    now = now or datetime.datetime.now()
    here = people_now(hub, question, mono)
    if here:
        bits = []
        for cam, seen in here[:3]:
            who = _names(seen.get("names") or [])
            if who:
                bits.append(f"{who} is {_on(cam)}")
            else:
                bits.append(f"someone I don't recognise yet is {_on(cam)}")
        text = "Yes. " + _names(bits)[:1].upper() + _names(bits)[1:] + " right now."
        away = getattr(hub, "presence", None)
        try:
            if away is not None and away.state()["where"] == "away":
                text += " The house is set to Away, so you'll get an alert."
        except Exception:
            pass
        return text
    if not _watchers(hub):
        return "I can't tell who's outside: the smart camera checks aren't on."
    wanted = _wanted_cameras(hub, question)
    where = ("on the " + _names(sorted(n.title() for n in wanted)) + " camera") if wanted else "outside"
    text = f"There's nobody {where} at the moment."
    last = _last_person(hub, now)
    if last is not None:
        try:
            t = datetime.datetime.fromisoformat(str(last["time"])[:19])
            mins = int((now - t).total_seconds() // 60)
        except (ValueError, KeyError, TypeError):
            mins = None
        if mins is not None and mins < 60:
            ago = "just now" if mins < 2 else f"{mins} minutes ago"
        else:
            ago = "at " + str(last.get("time") or "")[11:16]
        cam = last.get("camera_name")
        text += f" The last visitor was {_who(last)}" + (f", {_on(cam)}" if cam else "") + f", {ago}."
    else:
        text += " Nobody has been by today."
    return text


def _waiting_parcels(hub):
    """[(camera name, since)] for parcels still on a doorstep."""
    out = []
    for w in _watchers(hub):
        try:
            st = w.parcel_status()
        except Exception:
            continue
        if st and st.get("state") == "parcel":
            since = st.get("since")
            try:
                at = datetime.datetime.fromtimestamp(float(since)).strftime("%H:%M") if since else ""
            except (TypeError, ValueError, OSError):
                at = str(since or "")[11:16]
            out.append((getattr(w, "name", "") or "", at))
    return out


def answer_parcels(hub, question):
    """Parcels delivered, any still on the doorstep, and what's due (assistant.py + smart.py)."""
    from . import assistant
    low = question.lower()
    waiting = _waiting_parcels(hub)
    if _STILL.search(low) and not re.search(r"\b(today|yesterday|week|how many|usually|expect)\b", low):
        if not waiting:
            return "No, there's no parcel waiting on the doorstep now."
        return " ".join(f"Yes, a parcel is still on the doorstep {_on(cam)}" + (f", since {at}." if at else ".")
                        for cam, at in waiting)
    res = assistant.answer(hub, question)
    text = res.get("answer") or ""
    if res.get("answer") == assistant.HELP or not text:
        text = assistant.answer(hub, "any parcels today").get("answer") or ""
    if waiting and "doorstep" not in text:
        cam, at = waiting[0]
        text += f" One is still on the doorstep {_on(cam)}" + (f", since {at}." if at else ".")
    return text


def answer_bins(hub):
    b = getattr(hub, "bins", None)
    return b.answer() if b is not None else "Bin days aren't set up."


def answer_secure(hub, mono=None):
    """ "Is the house secure?": home or away, doors, cameras, anyone outside, anything to check."""
    out = []
    p = getattr(hub, "presence", None)
    if p is not None:
        try:
            st = p.state()
            out.append("The house is set to Away and all alerts are on." if st["where"] == "away" else
                       "The house is set to Home." + (" Alerts are off." if st.get("alerts") == "none" else ""))
        except Exception as err:
            log.debug("No home/away: %s", err)
    d = getattr(hub, "doors", None)
    try:
        s = d.summary() if d is not None else None
        if s and _has_doors(s):
            out.append(answer_doors(hub))
    except Exception:
        pass
    cams = answer_cameras(hub)
    if "offline" in cams:
        out.append(cams)
    here = people_now(hub, "", mono)
    if here:
        out.append(f"Someone is {_on(here[0][0])} right now.")
    for cam, at in _waiting_parcels(hub)[:1]:
        out.append(f"A parcel is waiting on the doorstep {_on(cam)}.")
    home = getattr(hub, "home", None)
    try:
        st = home.state() if home is not None else None
        if st and st.get("state") != "quiet":
            checks = [c.get("title") for c in st.get("checks", []) if c.get("title")]
            checks = [c for c in checks if "parcel" not in c.lower() or not _waiting_parcels(hub)]
            if checks:
                out.append("Worth a look: " + "; ".join(checks[:3]) + ".")
        elif st:
            out.append("Nothing else needs you.")
    except Exception as err:
        log.debug("No home status: %s", err)
    return " ".join(out) or "I can't check the house: nothing is set up yet."


def _left_at(hub):
    """When the house went to Away (the last phone to leave), as a datetime, or None. Once
    someone is home again the leaving time is gone, so it's None then too."""
    p = getattr(hub, "presence", None)
    try:
        st = p.state() if p is not None else None
        if not st or st["where"] != "away":
            return None
        gone = [float(x["changed"]) for x in st.get("phones") or [] if x.get("changed") and not x.get("home")]
    except Exception:
        return None
    return datetime.datetime.fromtimestamp(max(gone)) if gone else None


def answer_while_out(hub, now=None):
    """ "Anything while I was out?": everything since the house went to Away (or the last
    8 hours when that isn't known)."""
    from . import assistant
    now = now or datetime.datetime.now()
    left = _left_at(hub)
    if left is None or left > now or (now - left).days >= 3:
        start, label = now - datetime.timedelta(hours=8), "in the last 8 hours"
    else:
        start, label = left, f"since you left at {left:%H:%M}"
    s = assistant.summarise(hub, start, now + datetime.timedelta(minutes=1), now, label)
    if not s["lines"]:
        text = f"All quiet {label}. Nobody came by and nothing was left."
    else:
        text = f"{label[:1].upper() + label[1:]}: " + " ".join(s["lines"])
    if s["look"]:
        text += " Worth a look: " + "; ".join(f"{x['when']} {(x.get('title') or '').lower()}".strip()
                                             for x in s["look"][:3]) + "."
    return text


def topic_of(question):
    q = " ".join(str(question or "").lower().replace("’", "'").split())
    q = re.sub(r"^(alexa,?\s+)?(ask \w+ (to |about )?)?", "", q)
    if _BINS.search(q) and not _PAST_BINS.search(q):
        return "bins"
    if _WHILE_OUT.search(q):
        return "while_out"
    if _SECURE.search(q) and not (_TEMP.search(q) or _FRIDGE.search(q) or _CAMERAS.search(q)):
        return "secure"
    if _BRIEF.search(q) and not (_TEMP.search(q) or _DOORS.search(q) or _FRIDGE.search(q)):
        return "briefing"
    if _CAMERAS.search(q):
        return "cameras"
    if _PINT.search(q):
        return "pint"
    if _BEERS.search(q) and _STOCK.search(q) and not _TEMP.search(q):
        return "stock"
    if _FRIDGE.search(q):
        return "fridge"
    if _PARCEL.search(q) and not _FRIDGE.search(q):
        return "parcels"
    if (_SOMEONE.search(q) or re.search(r"\b(clear|empty)\b", q) and _PLACE.search(q)) and (_NOW.search(q) or (_PLACE.search(q) and not _PAST.search(q))) and \
            not re.search(r"\b(came|come|been|was|were|rang|called|visited|last)\b", q) and \
            not re.search(r"\b(anyone|anybody|someone|somebody) (at )?home\b", q):
        return "outside"
    if _AWAY.search(q):
        return "away"
    if _DOORS.search(q) and _DOOR_NOW.search(q) and not _PAST.search(q) and "opened" not in q:
        return "doors"
    if _GARDEN.search(q):
        return "garden"
    if _TEMP.search(q):
        return "temperature"
    if _WEATHER.search(q):
        return "weather"
    return "assistant"


def answer(hub, question):
    """{"speech", "topic"}: the spoken answer to a question."""
    q = " ".join(str(question or "").split())[:300]
    topic = topic_of(q)
    in_room = answer_rooms(hub, q)
    if in_room:
        topic, text = "rooms", in_room
    elif topic == "briefing":
        text = answer_briefing(hub)
    elif topic == "cameras":
        text = answer_cameras(hub)
    elif topic == "fridge":
        text = answer_fridge(hub, q.lower())
    elif topic == "stock":
        text = answer_stock(hub)
    elif topic == "pint":
        text = answer_pint(hub)
    elif topic == "away":
        text = answer_away(hub)
    elif topic == "doors":
        text = answer_doors(hub)
    elif topic == "temperature":
        text = answer_temperature(hub)
    elif topic == "weather":
        text = answer_weather(hub)
    elif topic == "garden":
        text = answer_garden(hub)
    elif topic == "outside":
        text = answer_outside(hub, q)
    elif topic == "bins":
        text = answer_bins(hub)
    elif topic == "parcels":
        text = answer_parcels(hub, q)
    elif topic == "secure":
        text = answer_secure(hub)
    elif topic == "while_out":
        text = answer_while_out(hub)
    else:
        from . import assistant
        res = assistant.answer(hub, q)
        if res.get("answer") == assistant.HELP:
            text = ("Sorry, I didn't catch that. Try asking who came today, how cold the garden is, "
                    "or whether the doors are shut.")
        else:
            text = res.get("answer") or "I couldn't find anything about that."
    # "Today: Nothing much today: ..." reads oddly out loud; drop the label.
    text = re.sub(r"^[^:.]{1,30}: (?=Nothing much)", "", str(text))
    return {"speech": speechify(text), "topic": topic}


# ---- settings, the key and the log ---------------------------------------------------------

def announce_link(url, text):
    """A Voice Monkey announce link with its words swapped for ours."""
    from .homelinks import clean_link
    u = urllib.parse.urlsplit(clean_link(url))
    if "announce" not in u.path.lower():
        raise ValueError("Pick an Alexa device that is a Voice Monkey announce link.")
    q = [(k, v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True) if k != "text"]
    q.append(("text", text))
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, urllib.parse.urlencode(q), ""))


class AskAlexa:
    def __init__(self, hub, clock=time.time):
        self.hub = hub
        self.clock = clock
        cfg = hub.config.data.setdefault("alexa", {})
        for k, v in DEFAULTS.items():
            cfg.setdefault(k, v)
        if cfg["enabled"] and not cfg.get("key"):
            cfg["key"] = secrets.token_urlsafe(18)
            hub.config.save()
        self.recent = collections.deque(maxlen=KEEP_RECENT)
        self._bad = collections.defaultdict(collections.deque)   # ip -> times of wrong keys
        self._lock = threading.Lock()

    @property
    def cfg(self):
        return self.hub.config.data["alexa"]

    def update(self, body):
        for k in ("enabled", "website", "ai"):
            if k in body:
                self.cfg[k] = bool(body[k])
        if self.cfg["enabled"] and not self.cfg.get("key"):
            self.cfg["key"] = secrets.token_urlsafe(18)
        self.hub.config.save()
        return self.public()

    def new_key(self):
        self.cfg["key"] = secrets.token_urlsafe(18)
        self.hub.config.save()
        log.info("Ask Alexa: made a new key; the old links no longer work")
        return self.public()

    def bases(self):
        """Where the links can point: the weather website (which faces the internet) and this PC
        on the home network."""
        out = []
        site = getattr(self.hub, "public_weather", None)
        if site is not None and self.cfg.get("website"):
            try:
                a = site.addresses()
                on = bool(site.cfg.get("enabled"))
                if a.get("public_url"):
                    out.append({"id": "website", "name": "Weather website (from the internet)",
                                "url": a["public_url"].rstrip("/"), "on": on})
            except Exception as err:
                log.debug("No weather website address: %s", err)
        try:
            from . import upnp
            lan = upnp.local_ip_towards("192.0.2.1")
        except Exception:
            lan = ""
        port = int(self.hub.config.server.get("port", 8080))
        if lan:
            out.append({"id": "home", "name": "This PC (home network only)", "url": f"http://{lan}:{port}", "on": True})
        return out

    def public(self):
        key = self.cfg.get("key") or ""
        return {"enabled": bool(self.cfg["enabled"]), "website": bool(self.cfg["website"]), "ai": bool(self.cfg["ai"]),
                "has_key": bool(key), "path": f"/alexa/{key}/ask" if key else "",
                "bases": self.bases() if key else [],
                "website_on": bool(getattr(getattr(self.hub, "public_weather", None), "cfg", {}).get("enabled")),
                "ai_available": bool(self._ai_source()),
                "questions": [{"q": q, "phrase": p, "what": w} for q, p, w in QUESTIONS],
                "recent": list(self.recent)[::-1]}

    def _ai_source(self):
        la = getattr(self.hub, "localai", None)
        try:
            return la.source() if la is not None else None
        except Exception:
            return None

    # ---- answering ----

    def key_ok(self, key, ip="?"):
        """The key in the link, checked in constant time; too many wrong guesses from one address
        and it's told to wait."""
        now = self.clock()
        with self._lock:
            bad = self._bad[ip]
            while bad and now - bad[0] > 600:
                bad.popleft()
            if len(bad) >= 20:
                return False
            want = self.cfg.get("key") or ""
            ok = bool(want) and secrets.compare_digest(str(key or ""), want)
            if not ok:
                bad.append(now)
                if len(self._bad) > 2000:
                    for k in [k for k, v in self._bad.items() if not v]:
                        del self._bad[k]
            return ok

    def ask(self, question, via="link", timeout=ANSWER_SECONDS):
        """Answers within the time Voice Monkey waits, whatever happens."""
        box = {}

        def work():
            try:
                box["r"] = answer(self.hub, question)
            except Exception:
                log.exception("Ask Alexa couldn't answer %r", question)
                box["r"] = {"speech": "Sorry, something went wrong finding that out.", "topic": "error"}
        t = threading.Thread(target=work, name="alexa-answer", daemon=True)
        t.start()
        t.join(timeout)
        r = box.get("r") or {"speech": "Sorry, that's taking too long. Try again in a minute.", "topic": "slow"}
        if self.cfg.get("ai") and r["topic"] not in ("error", "slow"):
            r = self._reword(question, r)
        self.recent.append({"t": datetime.datetime.fromtimestamp(self.clock()).isoformat(timespec="seconds"),
                            "q": " ".join(str(question or "").split())[:200] or "(briefing)",
                            "speech": r["speech"], "via": via})
        log.info("Ask Alexa (%s): %r -> %r", via, question, r["speech"][:120])
        return r

    def _reword(self, question, r):
        la = getattr(self.hub, "localai", None)
        if la is None or not self._ai_source():
            return r
        box = {}

        def work():
            try:
                res = la.reword(question or "Give me a short update", {"answer": r["speech"], "items": []})
                box["t"] = res.get("answer") if res.get("ai_model") else None
            except Exception as err:
                log.info("Local AI couldn't reword the Alexa answer: %s", err)
        t = threading.Thread(target=work, name="alexa-reword", daemon=True)
        t.start()
        t.join(AI_SECONDS)
        if box.get("t"):
            return dict(r, speech=speechify(box["t"]), ai=True)
        return r

    def say(self, device_id, text):
        """Speaks text on an Echo through a saved Voice Monkey announce link (to hear an answer
        from the settings screen)."""
        links = getattr(self.hub, "home_links", None)
        dev = links.device(device_id) if links is not None else None
        if not dev or dev.get("kind") != "alexa":
            raise ValueError("Pick an Alexa device from Smart home.")
        from .homelinks import alexa_call
        return alexa_call({"url": announce_link(dev.get("url") or "", text)})

    def speakers(self):
        """Saved Alexa devices that are announce links."""
        links = getattr(self.hub, "home_links", None)
        if links is None:
            return []
        from .homelinks import clean_link
        return [{"id": d["id"], "name": d.get("name") or "Echo"} for d in links.data.get("devices", [])
                if d.get("kind") == "alexa" and "announce" in urllib.parse.urlsplit(clean_link(d.get("url") or "")).path.lower()]


def respond(hub, key, q, ip, via, fmt=""):
    """(status, body) for a question arriving through a link."""
    al = getattr(hub, "alexa", None)
    if al is None or not al.cfg.get("enabled"):
        return 403, {"speech": "Ask Alexa is switched off in the camera app."}
    if via == "website" and not al.cfg.get("website"):
        return 404, {"speech": "Not found."}
    if not al.key_ok(key, ip):
        return 403, {"speech": "That link isn't right any more. Copy a new one from the camera app."}
    r = al.ask(q, via)
    return 200, {"speech": r["speech"], "question": q}


def _reply(status, body, fmt):
    from fastapi.responses import JSONResponse, PlainTextResponse
    headers = {"Cache-Control": "no-store"}
    if fmt == "text":
        return PlainTextResponse(body["speech"], status_code=status, headers=headers)
    return JSONResponse(body, status_code=status, headers=headers)


def add_public_route(app, hub, via):
    """GET (or POST) /alexa/<key>/ask?q=...  ->  {"speech": "..."}; ?format=text for plain words."""
    import asyncio

    from fastapi import Request

    @app.api_route("/alexa/{key}/ask", methods=["GET", "POST"])
    async def alexa_ask(key: str, request: Request, q: str = "", format: str = ""):
        if request.method == "POST" and not q:
            try:
                body = await request.json()
                q = str((body or {}).get("q") or (body or {}).get("question") or "") if isinstance(body, dict) else ""
            except ValueError:
                q = ""
        ip = request.client.host if request.client else "?"
        status, body = await asyncio.to_thread(respond, hub, key, q[:300], ip, via, format)
        return _reply(status, body, format)


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request

    al = AskAlexa(hub)
    hub.alexa = al
    add_public_route(app, hub, "home")

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Send the settings")
        return body

    @app.get("/api/alexa")
    def get_alexa():
        return dict(al.public(), speakers=al.speakers())

    @app.put("/api/alexa")
    async def put_alexa(request: Request):
        return dict(al.update(await body_of(request)), speakers=al.speakers())

    @app.post("/api/alexa/new-key")
    def new_key():
        return dict(al.new_key(), speakers=al.speakers())

    @app.post("/api/alexa/try")
    async def try_it(request: Request):
        """{"q": "...", "speaker": "<Alexa device id>"}: the answer, and say it on that Echo."""
        body = await body_of(request)
        q = str(body.get("q") or "")[:300]
        r = await asyncio.to_thread(al.ask, q, "try")
        out = {"speech": r["speech"], "topic": r["topic"]}
        if body.get("speaker"):
            try:
                out["said"] = await asyncio.to_thread(al.say, str(body["speaker"]), r["speech"])
            except Exception as err:
                out["say_error"] = str(err)
        return out
