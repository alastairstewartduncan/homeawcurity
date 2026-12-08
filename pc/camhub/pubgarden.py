"""The beer garden forecast, for the fun part of the weather website.

From the garden's temperature, rain, sunshine, wind, daylight and (if there is one) the beer
fridge's temperature, it works out:
- a beer garden score out of 10 and the reasons for it,
- what the fridge is good for at its temperature (beer styles by serving temperature),
- what to drink outside in this weather, where to drink it, what to wear and what to eat,
- the best hours for the garden today, from the forecast.
Everything here is plain rules on numbers, so it's quick and needs nothing from outside.
"""
import datetime
import re

# Serving temperatures (°C): the usual brewers' guidance, coldest first.
BEER_STYLES = [
    (-99, 2, "Too cold to taste", "Below 2°C most beer tastes of very little. Fine for a cheap lager on a scorching day."),
    (2, 5, "Lager and pilsner", "Crisp lagers, pilsners, light beers and ciders are at their best."),
    (5, 8, "Wheat beer, cider and pale lager", "Wheat beers, Kölsch, fruit beers and cider. Lager is still lovely."),
    (8, 11, "Pale ale, IPA and golden ale", "Pale ales, IPAs and golden ales open up here: more hop flavour comes through."),
    (11, 14, "Bitter, stout and porter", "Cellar temperature: proper British cask bitter, best bitter, stout and porter."),
    (14, 17, "Strong ale and barley wine", "Only for big beers: barley wine, old ale, imperial stout. Lager would be warm."),
    (17, 99, "Too warm", "Warmer than a cellar. Check the fridge door, or put a few cans in the freezer for 20 minutes."),
]


def beer_for(fridge):
    if fridge is None:
        return None
    for lo, hi, name, text in BEER_STYLES:
        if lo <= fridge < hi:
            return {"temp": round(fridge, 1), "style": name, "text": text,
                    "scale": [[max(lo, -2), min(hi, 20), n] for lo, hi, n, _ in BEER_STYLES]}
    return None


def drinks_for(t, wet, sunny, dark):
    if t is None:
        return []
    if t >= 24:
        out = ["Pimm's with plenty of ice", "Ice-cold lager", "Cider over ice", "Rosé or a spritz"]
    elif t >= 18:
        out = ["Pale ale or IPA", "Cold lager", "Aperol spritz", "Gin and tonic"]
    elif t >= 12:
        out = ["Best bitter or pale ale", "IPA", "Dry cider", "Light red wine"]
    elif t >= 5:
        out = ["Stout or porter", "Amber ale", "Red wine", "Whisky to keep warm"]
    else:
        out = ["Mulled wine or mulled cider", "Hot toddy", "Hot chocolate with a splash of rum", "Imperial stout, by the fire"]
    if wet and t < 12:
        out = ["Something warming indoors: a hot toddy or a dark ale"] + out[:3]
    if sunny and t >= 15:
        out.append("Plenty of water: it's sunny")
    if dark and t >= 10 and not wet:
        out.append("A nightcap under the stars")
    return out


def food_for(t, wet, dark):
    if t is None:
        return []
    if wet:
        base = ["Fish and chips", "A curry", "Pie and mash"]
    elif t >= 22:
        base = ["Barbecue: burgers, sausages and halloumi", "Salads", "Ice cream", "Strawberries"]
    elif t >= 16:
        base = ["Barbecue", "Pizza", "Nachos to share", "Ploughman's"]
    elif t >= 9:
        base = ["Sausage sandwiches", "Pizza", "Scotch eggs and pork pies", "Crisps and nuts"]
    elif t >= 3:
        base = ["Chilli or stew", "Hot dogs", "Soup in a mug", "Toasted marshmallows on the fire pit"]
    else:
        base = ["Steak pie", "Stew and dumplings", "Hot soup", "Toasted marshmallows by the fire"]
    if dark and not wet and t >= 3:
        base.append("Something cooked on the fire pit")
    return base


def wear_for(t, wet, sunny, windy, frost):
    if t is None:
        return []
    if t >= 24:
        out = ["T-shirt and shorts", "Sandals"]
    elif t >= 18:
        out = ["T-shirt", "A light layer for later"]
    elif t >= 13:
        out = ["Long sleeves", "A light jacket or hoodie"]
    elif t >= 7:
        out = ["A jumper", "A proper jacket"]
    elif t >= 2:
        out = ["A warm coat", "A scarf"]
    else:
        out = ["A big warm coat", "Hat, scarf and gloves", "Thermal layers"]
    if wet:
        out.append("A waterproof (and wellies)")
    if sunny and t >= 15:
        out += ["Sunglasses", "Sun cream"]
    if windy:
        out.append("Something windproof")
    if frost and "Hat, scarf and gloves" not in out:
        out.append("Gloves: it's frosty")
    return out


def where_for(t, wet, windy, dark, garage=None):
    """(place, why)."""
    if t is None:
        return "Wherever you like", "The garden thermometer hasn't said yet."
    if wet:
        if garage is not None and garage >= 8:
            return "The garage", f"It's raining, but the garage is a dry {garage:.0f}°C."
        if t >= 14:
            return "Under the gazebo or umbrella", "It's raining but mild."
        return "Indoors", "It's wet and cold out."
    if windy and t < 14:
        return "Somewhere sheltered", "It's windy, so find a corner out of the wind."
    if t >= 20:
        return "The garden, in the shade", "It's warm: find a shady spot." if not dark else "A warm evening for the garden."
    if t >= 13:
        return "The garden", "Dry and pleasant." + (" Put the lights on." if dark else "")
    if t >= 6:
        return "The garden, by the fire pit or patio heater", "Dry but chilly."
    if garage is not None and garage > t + 3:
        return "The garage", f"Too cold for the garden; the garage is {garage:.0f}°C."
    return "Indoors", "Too cold to sit out for long."


def score(t, wet, sunny, windy, dark, hum, gust=None):
    """A beer garden score out of 10, with the reasons, best first."""
    if t is None:
        return None, []
    pts, why = 5.0, []
    if t >= 25:
        pts += 3; why.append(("+", f"Hot: {t:.0f}°C"))
    elif t >= 19:
        pts += 4; why.append(("+", f"Lovely and warm: {t:.0f}°C"))
    elif t >= 14:
        pts += 2; why.append(("+", f"Mild: {t:.0f}°C"))
    elif t >= 9:
        why.append(("·", f"Cool: {t:.0f}°C"))
    elif t >= 3:
        pts -= 2; why.append(("−", f"Cold: {t:.0f}°C"))
    else:
        pts -= 4; why.append(("−", f"Freezing: {t:.0f}°C"))
    if wet:
        pts -= 4; why.append(("−", "Raining"))
    if sunny:
        pts += 1.5; why.append(("+", "Sunshine"))
    if windy:
        pts -= 1.5; why.append(("−", f"Windy{f' (gusts {gust:.0f} mph)' if gust else ''}"))
    if dark:
        pts -= 0.5; why.append(("·", "Dark: lights on"))
    if hum is not None and hum >= 90 and not wet:
        pts -= 0.5; why.append(("·", "Damp air"))
    s = max(0, min(10, round(pts)))
    word = ("Get the drinks out!" if s >= 9 else "Great beer garden weather" if s >= 7 else
            "Fine with a jacket" if s >= 5 else "Hardy souls only" if s >= 3 else "Stay in")
    return {"value": s, "word": word}, [{"sign": a, "text": b} for a, b in why]


def best_hours(forecast, now=None):
    """The best hours for the garden in the rest of today and tomorrow, from the hourly forecast."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    out = []
    for h in forecast or []:
        try:
            t = datetime.datetime.fromisoformat(h["time"])
        except (KeyError, ValueError, TypeError):
            continue
        if t < now - datetime.timedelta(hours=1) or h.get("temp") is None:
            continue
        local = t.astimezone()
        if not 10 <= local.hour <= 22:
            continue
        s, _ = score(h["temp"], False, False, (h.get("gust") or 0) >= 30, local.hour >= 19, None, h.get("gust"))
        out.append({"time": h["time"], "hour": local.strftime("%H:%M"), "day": local.strftime("%a"),
                    "temp": h["temp"], "score": s["value"] if s else None})
    return out[:24]


def find(extras, pattern):
    for x in extras or []:
        if re.search(pattern, x.get("name", ""), re.I) and x.get("now") is not None:
            return x
    return None


def advise(data, now=None):
    """The whole beer garden forecast from the website's summary."""
    T = data.get("temperature") or {}
    t = (T.get("now") or {}).get("temperature")
    hum = (T.get("now") or {}).get("humidity")
    D = data.get("daylight") or {}
    words = (D.get("now") or {}).get("words") or ""
    light = (D.get("now") or {}).get("light")
    wet = words in ("Raining", "Snowing")
    sunny = words == "Sunny"
    dark = light is False or words == "Dark"
    frost = t is not None and t < 1
    gust = None
    fc = data.get("forecast") or []
    if fc:
        gust = fc[0].get("gust")
    windy = gust is not None and gust >= 30
    fridge = find(data.get("extras"), r"fridge|beer|keg|cellar")
    garage = find(data.get("extras"), r"garage|shed|workshop") or next(
        (s for s in data.get("sensors") or [] if re.search(r"garage|shed", s.get("name", ""), re.I)), None)
    g = garage.get("now", garage.get("temperature")) if garage else None
    sc, why = score(t, wet, sunny, windy, dark, hum, gust)
    place, place_why = where_for(t, wet, windy, dark, g)
    beer = beer_for(fridge["now"]) if fridge else None
    if beer is not None:
        beer["name"] = fridge["name"]
    tip = None
    if beer and t is not None and t >= 18 and fridge["now"] >= 8:
        tip = "It's warm out: lager wants the fridge colder (about 3–5°C)."
    elif beer and t is not None and t < 8 and fridge["now"] < 5:
        tip = "On a cold day, a stout or bitter at 11–13°C is more warming than an ice-cold lager."
    return {"score": sc, "why": why, "where": {"place": place, "why": place_why},
            "drinks": drinks_for(t, wet, sunny, dark), "food": food_for(t, wet, dark),
            "wear": wear_for(t, wet, sunny, windy, frost), "beer": beer, "tip": tip,
            "hours": best_hours(fc, now), "garden": t, "garage": g}
