"""Pint of the day: one beer from what's in the fridge, picked for today's weather.

Hot days want something crisp and cold (lager, pilsner, wheat beer, cider), warm ones a pale ale
or IPA, mild ones a bitter or amber, and cold or wet days something dark (stout, porter, strong
ale). Each beer in stock gets a score for how well its style suits today, how close the fridge
is to its best serving temperature, plus a little luck that changes each day (so it doesn't pick
the same can every day of a heatwave, but stays the same all day). With nothing in, it suggests
what to buy. Plain rules, quick, nothing from outside.
"""
import datetime
import hashlib

from .beerfridge import STYLE

# Which styles suit which kind of day, best first.
SUITS = {
    "hot": ["lager", "pilsner", "wheat", "cider", "sour", "alcohol_free", "golden"],
    "warm": ["pale", "golden", "ipa", "wheat", "pilsner", "lager", "sour", "cider"],
    "mild": ["bitter", "pale", "amber", "ipa", "golden", "porter"],
    "cold": ["stout", "porter", "strong", "amber", "bitter"],
}
WHY = {
    "hot": "It's hot out, so something crisp and properly cold.",
    "warm": "A warm day, made for something light and hoppy.",
    "mild": "A mild day: a good one for a proper ale.",
    "cold": "A cold day calls for something dark and warming.",
}
FOOD = {
    "lager": "barbecue or a curry", "pilsner": "fish and chips", "wheat": "a salad or seafood", "cider": "a ploughman's",
    "golden": "fish and chips", "pale": "burgers or pizza", "ipa": "a spicy curry", "sour": "cheese and crisps",
    "amber": "sausages and mash", "bitter": "a pork pie", "stout": "a steak pie or oysters", "porter": "a stew",
    "strong": "strong cheese", "alcohol_free": "anything", "other": "crisps",
}


def kind_of_day(t, wet=False):
    if t is None:
        return "mild"
    k = "hot" if t >= 22 else "warm" if t >= 16 else "mild" if t >= 9 else "cold"
    if wet and k in ("warm", "mild"):
        k = "mild" if k == "warm" else "cold"
    return k


def _luck(day, key):
    return int(hashlib.sha1(f"{day}:{key}".encode()).hexdigest()[:6], 16) / 0xFFFFFF


def serve_words(style, fridge):
    s = STYLE.get(style) or STYLE["other"]
    best = f"Best at {s['lo']}–{s['hi']}°C."
    if fridge is None:
        return best, None
    if fridge < s["lo"] - 1.5:
        mins = int(min(30, max(5, (s["lo"] - fridge) * 4)) // 5 * 5)
        return f"{best} The fridge is {fridge:.1f}°C, so let it sit out for {mins} minutes first.", "cold"
    if fridge > s["hi"] + 1.5:
        return f"{best} The fridge is {fridge:.1f}°C, a bit warm for it: 20 minutes in the freezer.", "warm"
    return f"{best} The fridge is {fridge:.1f}°C: just right.", "right"


def choose(stock, ctx, day=None):
    """stock: [{"id", "name", "style", "abv", "count"}]; ctx: {"temp", "high", "wet", "sunny", "fridge"}.
    Returns the pick with a reason, how to serve it, the glass and what to eat with it."""
    day = (day or datetime.date.today()).isoformat()
    t = ctx.get("high") if ctx.get("high") is not None else ctx.get("temp")
    wet = bool(ctx.get("wet"))
    kind = kind_of_day(t, wet)
    suits = SUITS[kind]
    fridge = ctx.get("fridge")
    weekday = datetime.date.fromisoformat(day).weekday()
    have = [b for b in stock or [] if (b.get("count") or 0) > 0]
    why = WHY[kind]
    if wet:
        why = "It's wet out. " + why
    if ctx.get("sunny") and kind in ("warm", "hot"):
        why = why.rstrip(".") + ", in the sunshine."
    out = {"day": day, "kind": kind, "temp": t, "fridge": fridge}
    if not have:
        style = STYLE[suits[0]]
        out.update({"name": None, "empty": True, "style": style["key"], "style_name": style["name"],
                    "why": why, "text": f"Nothing in the fridge: time for a shop. A {style['name'].lower()} would suit today.",
                    "glass": style["glass"], "food": FOOD.get(style["key"])})
        return out

    def score(b):
        st = b.get("style") or "other"
        fit = (len(suits) - suits.index(st)) / len(suits) * 3 if st in suits else 0
        s = STYLE.get(st) or STYLE["other"]
        if fridge is not None:
            off = max(0, s["lo"] - fridge, fridge - s["hi"])
            fit -= min(1.5, off / 4)
        abv = b.get("abv")
        if abv is not None:
            if weekday >= 4 and abv >= 5.5:        # Friday to Sunday: something a bit special
                fit += 0.4
            if weekday < 4 and abv >= 7:
                fit -= 0.6
        if (b.get("count") or 0) >= 4:
            fit += 0.3                              # plenty of it: no need to save it
        return fit + _luck(day, b.get("name", "")) * 1.2

    ranked = sorted(have, key=score, reverse=True)
    b = ranked[0]
    st = b.get("style") or "other"
    s = STYLE.get(st) or STYLE["other"]
    serve, serve_state = serve_words(st, fridge)
    if st not in suits:
        why = f"Not quite the weather for a {s['name'].lower()}, but it's the pick of what's in."
    left = b.get("count") or 0
    out.update({"name": b["name"], "empty": False, "style": st, "style_name": s["name"], "abv": b.get("abv"),
                "why": why, "serve": serve, "serve_state": serve_state, "glass": s["glass"],
                "food": FOOD.get(st), "left": left,
                "others": [x["name"] for x in ranked[1:4]],
                "text": f"{b['name']}" + (f" ({b['abv']:g}%)" if b.get("abv") else "") + f". {why}"})
    return out


def context_from_hub(hub):
    """Today's weather from the app's own logs: the garden temperature, today's forecast high,
    and whether the camera sees rain or sunshine."""
    ctx = {}
    w = getattr(hub, "weather", None)
    try:
        b = w.now_brief() if w is not None else {}
    except Exception:
        b = {}
    ctx["temp"] = b.get("temperature")
    sky = (b.get("sky") or "").lower()
    ctx["wet"] = "rain" in sky or "snow" in sky
    ctx["sunny"] = "sun" in sky
    area = getattr(hub, "area", None)
    try:
        fc = (area.data.get("forecast") or []) if area is not None else []
        ctx["high"] = _today_high(fc, ctx.get("temp"))
    except Exception:
        pass
    return ctx


def context_from_site(data):
    T = (data.get("temperature") or {}).get("now") or {}
    D = (data.get("daylight") or {}).get("now") or {}
    words = D.get("words") or ""
    t = T.get("temperature")
    return {"temp": t, "wet": words in ("Raining", "Snowing"), "sunny": words == "Sunny",
            "high": _today_high(data.get("forecast") or [], t)}


def _today_high(forecast, now_t):
    today = datetime.date.today()
    temps = []
    for h in forecast:
        try:
            tt = datetime.datetime.fromisoformat(str(h.get("time"))).astimezone()
        except (ValueError, TypeError):
            continue
        if tt.date() == today and 11 <= tt.hour <= 21 and h.get("temp") is not None:
            temps.append(float(h["temp"]))
    if now_t is not None:
        temps.append(float(now_t))
    return round(max(temps), 1) if temps else None
