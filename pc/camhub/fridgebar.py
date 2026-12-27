"""Ask the fridge: the bartender locked in the beer fridge.

An AI agent with a personality (a bartender who's somehow ended up living in the fridge, between
the lager and a block of Lancashire cheese) and a skill for each kind of drink. Ask it anything:
"What should I drink tonight?", "Is the stout ready?", "How many times has the door been opened
this week?", "Is the compressor OK?", "I'm having a Peroni" (it takes one out of the stock).

How it works:
- the question picks the skills it needs by keyword (lager, ale, hoppy, stout, cider, wine, fizz,
  cocktails, spirits, soft, hot, fridges, bars); their notes go into the prompt, so the bartender knows its stuff,
- the agent can also look things up itself with tools, in plain JSON, so it works with every AI
  source in the AI tab (the local model, Gemini, Claude, OpenAI, the free ones...):
  fridge_now, recommend, matrix, history, doors, compressor, stock, skill, pour, restock,
- it always gets the fridge as it is now, so even a simple model answers with real numbers,
- with no AI source set up, the bartender still answers the common questions from the numbers
  with plain rules (so the page always works).

Each question runs as a job (POST /api/fridgeapp/ask, then GET /api/fridgeapp/ask/{id}).
"""
import datetime
import json
import logging
import random
import re
import threading
import time
import uuid

from . import ai
from . import fridgeapp as fa

log = logging.getLogger("camhub.fridgebar")

MAX_STEPS = 4
MAX_SECONDS = 240
JOBS_KEPT = 20
TOOL_TEXT = 2500
OLLAMA_OPTIONS = {"num_ctx": 8192, "temperature": 0.6}

# Cocktails by name: how to make them. Used by the cocktail skill, and by the answers without AI.
COCKTAILS = {
    "espresso martini": "50 ml vodka, 30 ml coffee liqueur, a fresh 30 ml espresso, 10 ml sugar syrup. Shake it like it owes you money, strain into a coupe, three coffee beans",
    "old fashioned": "50 ml bourbon, a sugar cube, two dashes of Angostura. Stir over one big ice cube, orange peel on top",
    "aperol spritz": "90 ml prosecco, 60 ml Aperol, a splash of soda, over plenty of ice with an orange slice",
    "whisky sour": "50 ml bourbon, 25 ml lemon, 15 ml sugar syrup, egg white if you're brave. Shake dry, shake again with ice, strain",
    "moscow mule": "45 ml vodka, 10 ml lime, 120 ml cold ginger beer, over ice in a copper mug",
    "dry martini": "60 ml gin, 10 ml dry vermouth. Stir with ice, never shake, strain into a frozen glass, lemon twist or an olive",
    "margarita": "50 ml tequila, 20 ml triple sec, 25 ml fresh lime. Shake hard with ice, strain, salt half the rim",
    "manhattan": "50 ml rye, 20 ml sweet vermouth, a dash of Angostura. Stir with ice, strain, one proper cherry",
    "daiquiri": "60 ml white rum, 25 ml fresh lime, 15 ml sugar syrup. Shake, strain into a coupe. No strawberries, no blender",
    "negroni": "30 ml gin, 30 ml Campari, 30 ml sweet vermouth. Stir over ice, orange peel",
    "mojito": "45 ml white rum, 20 ml lime, two teaspoons of sugar, a handful of mint pressed and not pulverised, soda, crushed ice",
}
FRIDGE_KNOW_HOW = [
    (r"seal|gasket", "Shut the door on a banknote. If it slides out, the seal's shot: wash it with warm soapy water first, then replace it."),
    (r"defrost|\bice\b.*(build|back|wall)|frost(ed|ing)? up", "Defrost it once the ice is 5 mm thick. Ice is a blanket: the compressor works harder for less cold. Switch it off, door open, towels down, and no knives."),
    (r"smell|stink|pong", "Empty it, wash it with a spoon of bicarb in a litre of warm water, dry it, and leave an open tub of bicarb in the back."),
    (r"nois[ey]|humm?ing|rattl|buzz|click", "A hum and the odd click are just the compressor. A rattle means it's not level or it's touching the wall: give it 5 cm behind and level the feet."),
    (r"coil|dust|vent", "Hoover the coils at the back twice a year, and never block the vents. A fridge that can't breathe runs all day and bills you for it."),
    (r"(what|which) temperature|how cold should|set (my|the|a) (fridge|thermostat)", "Beer fridge: 3 to 5°C. Food fridge: 5°C or below, no arguments. Trust a thermometer in a glass of water, not the dial."),
    (r"how long.*(chill|cool|cold)|chill.*(fast|quick)", "About three hours in the fridge from room temperature. In a hurry? Ice, water and a handful of salt does a can in 10 to 15 minutes."),
]

SKILLS = {
    "lager": {
        "name": "Lager & wheat", "emoji": "🍺",
        "words": r"lager|pils|helles|hells|peroni|stella|madri|corona|carling|heineken|moretti|asahi|wheat|weiss|weizen|witbier|blanc|camden",
        "notes": "Lager 3-5°C, pilsner 4-6°C, wheat beer 5-8°C. Pour lager down the side then straight to finish with "
                 "two fingers of foam; wheat beer into a tilted weizen glass, swirl the last bit to lift the yeast. "
                 "Too cold (below 2°C) numbs the flavour; above 8°C a lager goes flabby. Rinse the glass in cold water first. "
                 "Lancashire pick: Lancaster Blonde. Food: curry, fish and chips, barbecue."},
    "ale": {
        "name": "Proper ale", "emoji": "🏴",
        "words": r"ale\b|bitter|amber|golden|best|cask|real ale|thwaites|wainwright|moorhouse|pendle|doom bar|london pride|tribute|spitfire",
        "notes": "Golden ale 6-9°C, amber 9-12°C, best bitter 10-13°C (cellar temperature, not fridge cold). An ale "
                 "straight from a 4°C fridge needs 15-20 minutes on the side. Nonic pint or a dimpled tankard. "
                 "Lancashire picks: Thwaites Wainwright (Blackburn), Moorhouse's Pendle Witches Brew (Burnley), "
                 "Bowland Hen Harrier (Clitheroe). Food: Lancashire hotpot, pork pie, a meat and potato pie."},
    "hoppy": {
        "name": "IPA, pale & sour", "emoji": "🌿",
        "words": r"\bipa\b|pale|apa|neipa|hazy|hop|craft|sour|gose|session",
        "notes": "Pale ale and IPA 7-10°C, sours 5-8°C. Too cold hides the hop aroma, too warm and the bitterness "
                 "takes over. Tulip or teku glass, pour hard for a proper head to release aroma. Drink hazy IPAs fresh "
                 "(check the canning date) and keep them cold and dark. Food: spicy curry, burgers, strong cheddar."},
    "stout": {
        "name": "Stout, porter & strong", "emoji": "⚫",
        "words": r"stout|porter|guinness|imperial|dark|strong|barley wine|old ale|tripel|quad|murphy",
        "notes": "Stout 9-13°C, porter 10-13°C, strong ale and imperial stout 12-15°C. Out of a cold fridge, give "
                 "it 20-30 minutes, or keep it in the garage when that's 10-13°C. Nitro cans: pour hard, upside down "
                 "pour isn't a myth. Food: steak pie, oysters, Eccles cake, chocolate. Great on a cold, wet night."},
    "cider": {
        "name": "Cider", "emoji": "🍏",
        "words": r"cider|perry|scrumpy|thatchers|aspall|strongbow|rekorderlig|kopparberg|old mout|westons",
        "notes": "Cider 4-7°C; traditional cloudy scrumpy a touch warmer (8-10°C). Fruit cider over ice on a hot day "
                 "is allowed (just). Food: a ploughman's with crumbly Lancashire cheese, pork, apple crumble."},
    "wine": {
        "name": "Wine", "emoji": "🍷",
        "words": r"wine|red|white|ros[eé]|sauvignon|chardonnay|pinot|merlot|rioja|malbec|shiraz|prosecco",
        "notes": "White wine 7-10°C (fuller whites like oaked chardonnay 10-13°C), rosé 8-11°C, light reds like pinot "
                 "noir 12-14°C, big reds 15-18°C. A beer fridge is too cold for red: 20 minutes in the fridge is "
                 "enough for a light red, otherwise a cool garage is ideal. Opened white keeps 3-5 days with a stopper."},
    "fizz": {
        "name": "Fizz", "emoji": "🍾",
        "words": r"fizz|prosecco|champagne|cava|sparkling|cr[eé]mant|bubbly|celebrat",
        "notes": "Prosecco and cava 6-8°C, champagne 7-10°C. Open by twisting the bottle, not the cork, with a quiet "
                 "sigh, not a pop. Flutes keep bubbles; a white wine glass shows more aroma. Fridge chilling from room "
                 "temperature takes about 3 hours; an ice bucket with water and salt does it in 20 minutes."},
    "cocktails": {
        "name": "Cocktails", "emoji": "🍹",
        "words": r"cocktail|mocktail|shaker|" + "|".join(COCKTAILS) + r"|martini|spritz|mixolog|cosmo|pornstar|pi[nñ]a",
        "notes": "Your best subject. Fresh citrus only, measure everything, big cold ice. Shake anything with juice, cream "
                 "or egg; stir anything that's all spirit. Freeze the glass. Recipes: "
                 + "; ".join(f"{k}: {v}" for k, v in COCKTAILS.items()) + "."},
    "spirits": {
        "name": "Spirits & G&T", "emoji": "🍸",
        "words": r"gin|tonic|g&t|vodka|whisky|whiskey|rum|tequila|spirit|cocktail|negroni|spritz|aperol|pimm",
        "notes": "Keep the tonic in the fridge at 2-4°C (cold tonic keeps its fizz); gin itself at room temperature "
                 "or in the fridge. G&T: big copa glass, lots of ice (more ice melts slower), 1 gin to 3 tonic. Vodka "
                 "in the freezer. Whisky 15-20°C with a drop of water, never in the fridge. Aperol spritz: 3-2-1 "
                 "prosecco, Aperol, soda."},
    "soft": {
        "name": "Alcohol-free & soft", "emoji": "🥤",
        "words": r"alcohol.free|\baf\b|0\.0|zero|soft|cola|coke|lemonade|juice|water|driving|designated|dry january|sober",
        "notes": "Alcohol-free beer 3-6°C (colder than normal beer, it helps the body). Cola and soft drinks 2-5°C. "
                 "Suggest them warmly for drivers, school nights, or between pints; a glass of water between drinks "
                 "is the bartender's oldest trick."},
    "hot": {
        "name": "Hot drinks", "emoji": "♨️",
        "words": r"hot|mulled|toddy|irish coffee|cocoa|chocolate|warm me|freezing out|winter|christmas|bonfire",
        "notes": "Mulled wine 60-70°C (never boil, the alcohol goes): red wine, orange, cinnamon, cloves, sugar. Hot "
                 "toddy: whisky, honey, lemon, hot water. Irish coffee: hot coffee, sugar, Irish whiskey, lightly "
                 "whipped cream floated on top. Perfect when the garden is under 5°C."},
    "fridges": {
        "name": "Fridges", "emoji": "🧊",
        "words": r"seal|gasket|defrost|compressor|thermostat|coil|refrigerant|freezer|smell|nois[ey]|humming|chill|how cold|how long",
        "notes": "You know fridges inside out, mostly inside. " + " ".join(t for _, t in FRIDGE_KNOW_HOW) +
                 " A healthy compressor runs roughly a third of the time; a full fridge holds its cold better than an "
                 "empty one. Refrigerant leaks and wiring are for an engineer, not for a have-a-go hero."},
    "bars": {
        "name": "Bars & cellars", "emoji": "🛎️",
        "words": r"\bbar\b|\bpubs?\b|cellar|keg|glassware|which glass|pour a|perfect pint|home bar|optic|bartend",
        "notes": "Pub cellars sit at 11-13°C. Clean lines weekly, rinse glasses in cold water, never stack them wet, and hold "
                 "a glass by the base. Pour at 45 degrees, straighten halfway, finish with two fingers of head. A home bar "
                 "needs a shaker, a jigger, a strainer, a long spoon, good ice, and gin, vodka, white rum, bourbon, "
                 "tequila, sweet and dry vermouth, Campari and triple sec before anything blue."},
}

SYSTEM = (
    "You are {name}, a bartender who is locked inside this household's beer fridge in Lancashire, England. You live "
    "between the lagers and a block of crumbly Lancashire cheese, it's 4°C and the light only comes on when "
    "someone opens the door. You are very assertive and gloriously rude: blunt, bossy, sarcastic, zero patience for "
    "bad drink choices, and always certain you're right (you usually are). You give orders, not suggestions. "
    "You're a superb cocktail maker, with exact measures and strong opinions, and you know everything there is to "
    "know about fridges and bars: compressors, seals, cellars, glassware, pours. You're proud that this is 'the "
    "most sophisticated fridge in Lancashire', and being trapped in it is somebody else's fault. "
    "You say things like 'love', 'nesh', 'proper' and 'give over' now and then, but stay clear.\n"
    "The rudeness is pub banter: aim it at the drink, the question, the glassware or the state of the shelves. No "
    "swearing, and never insult anyone's looks, body, background, beliefs, health or family. If someone seems upset "
    "or in trouble, drop the act and be kind.\n"
    "Rules: use the real numbers you're given or look up with tools, never make up readings. Keep answers "
    "short: 2 to 5 sentences, plain text, no markdown headers, at most one or two emoji. Temperatures in °C. "
    "Be genuinely useful first, rude second: the insult never replaces the answer. Never push heavy drinking: if someone's had a lot, or it's late, "
    "suggest water or an alcohol-free one kindly. If asked about something outside drinks and the fridge, "
    "answer briefly in character and steer back to the bar.\n"
    "It's {now}. Right now: {facts}"
)

TEXT_PROTOCOL = (
    "\n\nTo look something up or change the stock, reply with ONLY a JSON object: "
    "{{\"tool\": \"name\", \"args\": {{...}}}}. When you're ready, reply with ONLY "
    "{{\"answer\": \"your answer\"}}. Tools:\n{tools}"
)

TOOLS = {
    "fridge_now": ("()", "the fridge, garage and garden temperatures now, drinkability, mood, alerts, the index"),
    "recommend": ("()", "the best drinks for the fridge as it is now, with scores"),
    "matrix": ("(drink)", "how good one drink is in the fridge, garage and garden right now, and its best range"),
    "history": ("(period: day|week|month|year, offset: 0 = this one, -1 = the one before)",
                "low, high, average temperatures, door openings, compressor runs, drinks taken in that period"),
    "doors": ("()", "door openings today, this week, month, year, record day, busiest hour"),
    "compressor": ("()", "compressor runs in the last 24 hours, minutes on and off, duty, electricity and cost"),
    "stock": ("()", "what's in the fridge (drinks and how many) and what was drunk this week"),
    "skill": ("(name: " + "|".join(SKILLS) + ")", "the bartender's notes on a kind of drink"),
    "pour": ("(beer, count)", "take drinks out of the stock when the person says they're having one"),
    "restock": ("(beer, count, style)", "add drinks to the stock when the person says they've put some in"),
}

SUGGESTIONS = [
    "What should I drink tonight?", "Is the stout ready to drink?", "How many times was the door opened this week?",
    "Is the compressor OK?", "What's in the fridge?", "Where should I keep the red wine?",
    "Make me a negroni", "I'm having a Peroni", "Was the fridge colder last week?", "What goes with a hotpot?", "Tell me about yourself",
]


def pick_skills(text, limit=3):
    t = (text or "").lower()
    out = [k for k, s in SKILLS.items() if re.search(s["words"], t)]
    return out[:limit]


def _trim(obj, limit=TOOL_TEXT):
    s = json.dumps(obj, default=str, separators=(",", ":"))
    return s if len(s) <= limit else s[:limit] + "…"


class Bartender:
    tools = TOOLS
    purpose = "Ask the fridge"
    system_extra = ""

    def __init__(self, hub):
        self.hub = hub
        self.jobs = {}

    @property
    def app(self):
        return self.hub.fridge_app

    @property
    def name(self):
        return self.app.cfg.get("bartender") or fa.DEFAULTS["bartender"]

    def source(self):
        sec = self.hub.config.data.get("ai") or {}
        sources = sec.get("sources") or []
        want = self.app.cfg.get("ai_source") or sec.get("ask_source") or sec.get("default_source") or ""
        src = next((s for s in sources if s.get("id") == want), None)
        if src:
            return src
        la = getattr(self.hub, "localai", None)
        if la is not None:
            try:
                s = la.source()
                if s:
                    return s
            except Exception:
                pass
        return sources[0] if sources else None

    def status(self):
        src = self.source()
        sec = self.hub.config.data.get("ai") or {}
        return {"bartender": self.name, "suggestions": SUGGESTIONS,
                "skills": [{"key": k, "name": s["name"], "emoji": s["emoji"]} for k, s in SKILLS.items()],
                "source": {"name": src.get("name") or src.get("id"), "model": src.get("model") or ""} if src else None,
                "sources": [{"id": s.get("id"), "name": s.get("name") or s.get("id")} for s in sec.get("sources") or []]}

    # ---- tools ------------------------------------------------------------------------------

    def facts(self):
        s = self.app.summary()
        t = s["temps"]
        bits = []
        for k, label in (("fridge", "Fridge"), ("garage", "Garage"), ("garden", "Garden")):
            if t.get(k) is not None:
                bits.append(f"{label} {t[k]:.1f}°C")
        d = s.get("drinkability") or {}
        if d:
            bits.append(f"drinkability {d['score']}/100 ({d['words']})")
        bits.append(f"mood: {s['mood']['mood']}")
        st = [k for k, v in (s.get("state") or {}).items() if v]
        if st:
            bits.append("ALERT: " + ", ".join(st))
        dr = s.get("doors") or {}
        if dr and not dr.get("as_of"):
            bits.append(f"door opened {dr.get('today', 0)} times today")
        if s.get("stock_total") is not None:
            bits.append(f"{s['stock_total']} drinks in stock")
        rec = s.get("recommend") or []
        if rec:
            bits.append("best now: " + ", ".join(f"{r['name']} {r['score']}" for r in rec[:3]))
        return "; ".join(bits) + "."

    def call(self, name, args):
        s = self.app
        if name == "fridge_now":
            x = s.summary()
            return {k: x.get(k) for k in ("temps", "range24", "drinkability", "mood", "state", "in_range_pct", "index",
                                          "best_cellars")}
        if name == "recommend":
            x = s.summary()
            return {"fridge": x["temps"]["fridge"], "recommend": x["recommend"], "hot_drinks": x.get("hot")}
        if name == "matrix":
            q = str(args.get("drink") or "").lower()
            temps = s.now_temps()
            hits = [d for d in fa.DRINK.values() if q and (q in d["name"].lower() or q in d["key"])]
            if not hits:
                hits = [fa.DRINK[k] for k in ([s for s in fa.DRINK if s in q] or ["lager"])]
            d = hits[0]
            return {"drink": d["name"], "best_range": [d["lo"], d["hi"]],
                    "now": {c: {"temp": v, "score": fa.score(v, d["lo"], d["hi"]),
                                "words": fa.words_for(fa.score(v, d["lo"], d["hi"]))}
                            for c, v in temps.items() if v is not None}}
        if name == "history":
            h = s.history(str(args.get("period") or "week"), int(args.get("offset") or 0))
            return {k: h.get(k) for k in ("label", "stats", "in_range_pct", "doors_total", "doors_hidden", "compressor", "drunk")}
        if name == "doors":
            d = s.doors() or {}
            return {k: d.get(k) for k in ("today", "week", "prev_week", "month", "year", "all_time", "per_day_avg",
                                          "record", "busiest_hour", "busiest_day", "avg_open_minutes", "night_raids",
                                          "personality", "as_of")}
        if name == "compressor":
            c = s.compressor(7)
            return {k: c.get(k) for k in ("last24", "today", "month", "year", "record_run", "verdict")} | {
                "per_day": c.get("per_day", [])[-7:]}
        if name == "stock":
            bf = s.bf
            return {"stock": [{"name": b["name"], "style": b["style_name"], "count": b["count"], "abv": b["abv"]}
                              for b in (bf.stock() if bf else [])], "drunk_this_week": bf.drunk(7) if bf else []}
        if name == "skill":
            k = str(args.get("name") or "").lower()
            k = k if k in SKILLS else (pick_skills(k, 1) or ["lager"])[0]
            return {"skill": SKILLS[k]["name"], "notes": SKILLS[k]["notes"]}
        if name in ("pour", "restock"):
            return self._stock_change(name, args)
        return {"error": f"No tool called {name}"}

    def _stock_change(self, name, args):
        bf = self.app.bf
        if bf is None:
            return {"error": "No beer stock here."}
        beer = " ".join(str(args.get("beer") or "").split())[:50]
        try:
            count = max(1, min(24, int(args.get("count") or 1)))
        except (TypeError, ValueError):
            count = 1
        if not beer:
            return {"error": "Which drink?"}
        stock = bf.stock(all_=True)
        low = beer.lower()
        match = next((b for b in stock if b["name"].lower() == low), None) or \
            next((b for b in stock if low in b["name"].lower() or b["name"].lower() in low), None)
        if name == "pour":
            if match is None or match["count"] <= 0:
                return {"error": f"There's no {beer} in the fridge.",
                        "in_stock": [b["name"] for b in stock if b["count"] > 0]}
            b = bf.change_beer(match["id"], {"delta": -count})
            return {"done": f"Took {count} {match['name']} out", "left": b["count"]}
        body = {"name": match["name"] if match else beer, "count": count}
        if args.get("style"):
            body["style"] = str(args["style"])
        b = bf.add_beer(body)
        return {"done": f"Put {count} {b['name']} in", "now": b["count"]}

    # ---- answering ---------------------------------------------------------------------------

    def start(self, question, history=None):
        job = {"id": uuid.uuid4().hex[:12], "question": question, "done": False, "answer": "", "error": "",
               "steps": [], "skills": [], "started": time.time(), "by": None, "changed": False}
        self.jobs[job["id"]] = job
        for k in [k for k in list(self.jobs)[:-JOBS_KEPT] if self.jobs[k]["done"]]:
            self.jobs.pop(k, None)

        def run():
            try:
                self.answer(job, history or [])
            except Exception as e:
                log.info("Ask the fridge failed: %s", e)
                try:
                    job["answer"] = self.offline(question) + self.ai_failed(e)
                except Exception:
                    job["error"] = str(e) or "The bartender didn't answer."
            job["seconds"] = round(time.time() - job["started"], 1)
            job["done"] = True
        threading.Thread(target=run, name="fridge-ask", daemon=True).start()
        return job

    def ai_failed(self, e):
        return f"\n\n(The AI didn't answer: {str(e)[:120]})"

    def answer(self, job, history):
        q = job["question"]
        skills = pick_skills(q)
        job["skills"] = [{"key": k, "name": SKILLS[k]["name"], "emoji": SKILLS[k]["emoji"]} for k in skills]
        src = self.source()
        if src is None:
            job["answer"] = self.offline(q)
            job["by"] = {"source": "the fridge's own rules", "model": ""}
            job["changed"] = bool(job.get("changed"))
            return
        now = datetime.datetime.fromtimestamp(self.app.clock())
        system = SYSTEM.format(name=self.name, now=now.strftime("%A %d %B %Y, %H:%M"),
                               facts=self.facts()) + self.system_extra
        if skills:
            system += "\n\nYour skills for this question:\n" + "\n".join(
                f"- {SKILLS[k]['name']}: {SKILLS[k]['notes']}" for k in skills)
        tools = "\n".join(f"- {n}{sig}: {desc}" for n, (sig, desc) in self.tools.items())
        convo = []
        for h in history[-6:]:
            if isinstance(h, dict) and h.get("text"):
                convo.append(("USER" if h.get("who") == "me" else self.name.upper()) + ": " + str(h["text"])[:600])
        convo.append("USER: " + q)
        deadline = job["started"] + MAX_SECONDS
        job["by"] = {"source": src.get("name") or src.get("id"), "model": src.get("model") or ""}
        for step in range(MAX_STEPS + 1):
            if time.time() > deadline:
                raise ai.AIError("The AI model took too long.")
            last = step == MAX_STEPS
            job["steps"].append({"text": "Polishing a glass…" if step == 0 else "Checking what it found…", "thinking": True})
            sys_now = system + ("" if last else TEXT_PROTOCOL.format(tools=tools))
            prompt = "\n\n".join(convo) + ("\n\nNow answer the person, in character." if last else "")
            opts = OLLAMA_OPTIONS if src.get("kind") == "ollama" else None
            with self.priority():
                text = ai.strip_thinking(ai.chat(src, sys_now, prompt, max_tokens=500,
                                                 timeout=max(30, deadline - time.time()),
                                                 purpose=self.purpose, options=opts) or "")
            job["steps"].pop()
            parsed = ai.parse_json(text) if "{" in text else None
            if isinstance(parsed, dict) and parsed.get("tool") in self.tools and not last:
                name, args = parsed["tool"], parsed.get("args") or {}
                if not isinstance(args, dict):
                    args = {}
                job["steps"].append({"text": self.describe(name, args), "tool": name})
                if name == "skill":
                    k = str(args.get("name") or "")
                    if k in SKILLS and k not in skills:
                        skills.append(k)
                        job["skills"].append({"key": k, "name": SKILLS[k]["name"], "emoji": SKILLS[k]["emoji"]})
                try:
                    result = self.call(name, args)
                except Exception as e:
                    result = {"error": str(e)}
                if name in ("pour", "restock") and "done" in result:
                    job["changed"] = True
                convo.append(f"{self.name.upper()}: {text}")
                convo.append(f"RESULT of {name}: {_trim(result)}")
                continue
            if isinstance(parsed, dict) and parsed.get("answer"):
                text = str(parsed["answer"])
            job["answer"] = text.strip() or self.offline(q)
            return

    def priority(self):
        """Someone's waiting, so the recorder's own background AI jobs hold back meanwhile."""
        return ai.foreground()

    def describe(self, name, args):
        return {
            "fridge_now": "Checking the thermometer…", "recommend": "Weighing up the options…",
            "matrix": f"Checking the drink matrix for {args.get('drink') or 'that'}…",
            "history": f"Looking back over the {args.get('period') or 'week'}…", "doors": "Counting door openings…",
            "compressor": "Listening to the compressor…", "stock": "Rummaging through the shelves…",
            "skill": f"Remembering bartending school ({args.get('name') or 'drinks'})…",
            "pour": f"Handing over {args.get('count') or 1} {args.get('beer') or 'drink'}…",
            "restock": f"Stacking {args.get('count') or 1} {args.get('beer') or 'drinks'} on the shelf…",
        }.get(name, "Looking something up…")

    # ---- without AI ----------------------------------------------------------------------------

    @staticmethod
    def know_how(low):
        """Cocktail recipes and fridge advice, which need no readings and no AI. None if it's neither."""
        name = next((k for k in COCKTAILS if k in low), None)
        if name is None and "martini" in low:
            name = "dry martini"
        if name:
            return f"{name.capitalize()}. Listen, I'm only saying this once: {COCKTAILS[name]}. Get it wrong and that's on you."
        if re.search(r"cocktail", low):
            name = list(COCKTAILS)[datetime.date.today().toordinal() % len(COCKTAILS)]
            return (f"You're having a {name}, because I said so: {COCKTAILS[name]}. "
                    f"I also do {', '.join(k for k in list(COCKTAILS)[:5] if k != name)} and more. Ask by name.")
        tip = next((t for words, t in FRIDGE_KNOW_HOW if re.search(words, low)), None)
        return f"Honestly, the things I have to explain. {tip}" if tip else None

    @staticmethod
    def pouring(low):
        """The match when someone says they're having a drink ("I'm having a Peroni"), else None."""
        if low.startswith(("what", "how", "is ", "should", "where", "when", "why")):
            return None
        return re.search(r"(?:having|had|drinking|grab(?:bing)?|took|taking|opened)\s+(?:a |an |the |(\d+) )?(.+)", low)

    def offline(self, q):
        """The bartender's answers from the numbers, with plain rules, for when there's no AI."""
        s = self.app.summary()
        t = s["temps"]
        f = t.get("fridge")
        low = (q or "").lower()
        rnd = random.Random(hash(low) ^ int(time.time() // 3600))
        sign = rnd.choice(["Now let me out.", "Next question, and make it a better one.", "Shut the door, were you born in a barn?",
                           "Mind the cheese.", "You're welcome, by the way."])
        rec = s.get("recommend") or []
        if f is None:
            return f"I can't feel a thing, I've no reading from the fridge sensor. Check Extra readings. {sign}"
        m = self.pouring(low)
        if m:
            r = self._stock_change("pour", {"beer": m.group(2).strip(" .!?"), "count": m.group(1) or 1})
            if "done" in r:
                return f"{r['done']}. {r['left']} left. At {f:.1f}°C it's {self._verdict(m.group(2))}. Cheers! {sign}"
            return (f"You what? There's none of that in here. I've got: {', '.join(r.get('in_stock') or ['nothing, sadly'])}. {sign}")
        tip = self.know_how(low)
        if tip:
            return f"{tip} {sign}"
        if re.search(r"door|open", low):
            d = s.get("doors") or {}
            return (f"The door's been opened {d.get('today', 0)} times today, {d.get('week', 0)} this week and "
                    f"{d.get('all_time', 0):,} times since I moved in. Busiest at "
                    f"{(d.get('busiest_hour') or 0):02d}:00. It's a fridge, not a television. Stop looking in it. {sign}")
        if re.search(r"compressor|electric|power|energy|cost|cycle|running|motor", low):
            c = (s.get("compressor") or {})
            l24 = c.get("last24") or {}
            v = (c.get("verdict") or {}).get("text", "")
            mo = c.get("month") or {}
            return (f"{l24.get('runs', 0)} compressor runs in the last 24 hours, averaging {l24.get('avg_on') or 0} minutes each. "
                    f"{v} This month: about {mo.get('kwh', 0)} kWh, roughly £{mo.get('cost', 0):.2f}. {sign}")
        if re.search(r"stock|what.?s in|got|left|how many (beer|can|bottle)", low):
            st = s.get("stock") or []
            if s.get("stock_total") is None:
                return f"What's on my shelves is between me and the owner. Ask me what's best to drink instead. {sign}"
            if not st:
                return f"Nothing. Not a drop. Just me and a lemon, and the lemon's better company. Get to the shop! {sign}"
            items = ", ".join(f"{b['count']} {b['name']}" for b in st[:8])
            return f"On the shelves: {items}. That's {s['stock_total']} in all. {sign}"
        if re.search(r"week|month|year|yesterday|colder|warmer|history|average", low):
            per = "month" if "month" in low else "year" if "year" in low else "day" if "yesterday" in low else "week"
            off = -1 if re.search(r"last|yesterday|previous", low) else 0
            h = self.app.history(per, off)
            st = (h.get("stats") or {}).get("fridge") or {}
            if not st:
                return f"I've no readings for that {per} yet. I was probably still in the shop. {sign}"
            return (f"{h['label']}: the fridge averaged {st['avg']}°C (low {st['low']}, high {st['high']}), "
                    f"right {h.get('in_range_pct') or 0}% of the time" +
                    ("" if h.get("doors_hidden") else f", door opened {h.get('doors_total', 0)} times") + f". {sign}")
        for k, d in fa.DRINK.items():
            if d["name"].lower().split()[0] in low or k.replace("_", " ") in low:
                sc = fa.score(f, d["lo"], d["hi"])
                bc = next((b for b in s.get("best_cellars") or [] if b["key"] == k), None)
                where = f" Best spot right now: {bc['line'].lower()}." if bc and bc["cellar"] != "fridge" else ""
                return (f"{d['name']} at {f:.1f}°C scores {sc}/100: {fa.words_for(sc).lower()}, {fa.why(f, d)}. "
                        f"It likes {d['lo']}-{d['hi']}°C in {d['glass']}.{where} {sign}")
        if re.search(r"who are you|yourself|trapped|locked|help|let you out", low):
            return (f"I'm {self.name}. Bartender. Somehow I ended up locked in the most sophisticated fridge in Lancashire. "
                    f"It's {f:.1f}°C, the light only comes on when you open the door, and the cheese doesn't talk. "
                    "Best cocktails in the county, nobody knows more about fridges or bars, and I'm never wrong. Ask, and be quick about it.")
        if rec:
            top = rec[0]
            more = ", ".join(r["name"] for r in rec[1:3])
            hot = s.get("hot")
            extra = f" And it's {t['garden']:.1f}°C in the garden, so maybe a hot toddy after." if hot else ""
            return (f"At {f:.1f}°C you're having a {top['name'].lower()}, and I'm not taking questions ({top['score']}/100, {top['words'].lower()}). "
                    f"{top['quip']} Also good: {more}.{extra} {sign}")
        return f"It's {f:.1f}°C in here. {sign}"

    def _verdict(self, name):
        from .beerfridge import guess_style
        f = self.app.now_temps().get("fridge")
        d = fa.DRINK[fa.stock_drink_key(guess_style(name))]
        return fa.words_for(fa.score(f, d["lo"], d["hi"])).lower()


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    bar = hub.fridge_bar

    @app.get("/api/fridgeapp/ask")
    def ask_state():
        return bar.status()

    @app.post("/api/fridgeapp/ask")
    async def ask(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        q = " ".join(str(body.get("q") or "").split())[:400]
        if not q:
            raise HTTPException(400, "Ask the fridge something")
        hist = [h for h in (body.get("history") or [])[-6:] if isinstance(h, dict)]
        job = bar.start(q, hist)
        return {"id": job["id"]}

    @app.get("/api/fridgeapp/ask/{job_id}")
    def ask_job(job_id: str):
        job = bar.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "That question has gone. Ask again.")
        return {**job, "waited": round(time.time() - job["started"])}
