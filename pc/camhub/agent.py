"""The Ask AI security agent: ask anything about the app and what it has seen, and an AI model on
this PC works out the answer by looking things up itself.

"Who was the man at the door at 2pm and what was he carrying?", "Why didn't I get an alert last
night?", "Is the garden switch on?", "How full is the disk?", "What does motion zones do?" -
the model picks from a few tools, reads what they give back, and answers in plain words with the
recordings it used:

- what_happened      the app's own records of visits, parcels, cars and alerts (assistant.py)
- list_recordings    one day's recordings, with captions and who or what was in them
- watch_recording    looks at pictures from a recording and answers a question about them
- look_now           takes a picture from a camera now and answers a question about it
- find_by_look       search recordings by description ("red coat", "white van")
- app_help           how a feature works and where its settings are (from the app's own notes)
- app_settings       the current settings (passwords, keys and tokens are never shown)
- read_app           any read-only page of the app's data (stats, weather, PC health, doors...)

It uses the local AI model (localai.py, Ollama on this PC), so nothing leaves the house. If the
model isn't set up, or it fails, Ask falls back to the rule-based answers in assistant.py.

Each question runs as a job (POST /api/assistant/agent, then GET /api/assistant/agent/{id}), so
the page can show what the agent is doing while a slower PC works through it.
"""
import asyncio
import datetime
import glob
import json
import logging
import os
import re
import threading
import time
import uuid

from . import ai
from . import assistant as asst
from . import glance
from . import localai
from .localai import strip_thinking

log = logging.getLogger("camhub.agent")

MAX_STEPS = 6           # tool rounds before it must answer
MAX_SECONDS = 300       # the whole question, on a slow PC
TOOL_TEXT = 3500        # how much of a tool's reply the model reads
JOBS_KEPT = 20
HISTORY_TURNS = 6
NUM_CTX = 8192          # Ollama's context window for the agent (its default 4096 is too small)

SECRET = re.compile(r"(pass(word)?|secret|token|api_?key|^key$|_key$|device_?key|hash|cookie|pin$|auth|"
                    r"credential|refresh|session|imap_pass|smtp_pass)", re.I)
# Pages read_app won't open: never-ending streams, pictures and video, downloads.
NOT_READABLE = re.compile(r"(/events$|\.mjpg|\.jpg|\.jpeg|\.png|\.mp4|\.pdf|\.zip|/stream|/download|/thumb|"
                          r"/video|/photo|/pics/|/picture|/live|/audio|/listen|/export|/backup/file)", re.I)

SYSTEM = (
    "You are the A.S.D Home Security agent, built into the owner's home security app on their own PC. "
    "You answer questions about anything in the app: what the cameras saw, recordings and what's in them, "
    "people, vehicles and parcels, alerts, the doorbell, door sensors, the garden switch and temperatures, "
    "weather, stats, PC and camera health, settings and how features work.\n"
    "Rules:\n"
    "- Look things up with the tools before answering. Never guess or invent people, times, plates or events.\n"
    "- To say what happens in a recording, use watch_recording. To see what a camera sees now, use look_now.\n"
    "- Times are 24-hour, UK dates. It is now {now} ({weekday}).\n"
    "- When you mention a recording, put its id in square brackets like [clip:frontdoor_20261207_140210] "
    "so the app can show it.\n"
    "- If the tools don't give the answer, say so plainly and suggest where in the app to look.\n"
    "- Answer in short plain sentences, friendly, British English. No markdown headings or tables.\n"
    "- You can't change settings or move cameras; say where in the app the owner can do it.\n"
    "Cameras: {cameras}."
)

# Text-only protocol for models without tool calling (and the fallback if a model ignores tools).
TEXT_PROTOCOL = (
    "\n\nTo use a tool, reply with only a JSON object: {\"tool\": \"name\", \"args\": {...}}. "
    "When you have the answer, reply with only {\"answer\": \"your answer\"}. Tools:\n{tools}"
)


def _tool(name, description, props=None, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props or {}, "required": list(required)}}}


def _s(desc):
    return {"type": "string", "description": desc}


TOOLS = [
    _tool("what_happened", "What the app recorded happening: visitors (named family or strangers), "
          "vehicles and number plates, parcels, doorbell presses, door sensors and alerts. Ask it a plain "
          "question that includes the time, e.g. 'who came to the door yesterday afternoon', 'any parcels "
          "this week', 'when did Sarah last come', 'was AB12CDE here today'.",
          {"question": _s("The question, with the time it is about")}, ["question"]),
    _tool("list_recordings", "The recordings from one day (newest first): id, time, camera, length, "
          "caption and whether a person, vehicle, parcel or animal was in it.",
          {"date": _s("YYYY-MM-DD, or 'today' / 'yesterday'"),
           "camera": _s("Camera id or name (optional)"),
           "only": {"type": "string", "enum": ["all", "people", "vehicles", "parcels", "animals"],
                    "description": "Only recordings with this in them (optional)"}}, ["date"]),
    _tool("watch_recording", "Looks at pictures taken through a recording and answers a question about "
          "what happens in it (who, what they wear or carry, what they do, vehicles, weather).",
          {"clip": _s("The recording id"), "question": _s("What to find out")}, ["clip", "question"]),
    _tool("look_now", "Takes a picture from a camera right now and answers a question about it.",
          {"camera": _s("Camera id or name (optional, the first camera if left out)"),
           "question": _s("What to find out")}, ["question"]),
    _tool("find_by_look", "Finds recordings by what's in them, e.g. 'white van', 'red coat', 'dog', 'bins'.",
          {"description": _s("What it looks like"), "days": {"type": "integer", "description": "How many days back (1-62)"}},
          ["description"]),
    _tool("app_help", "How a feature of the app works and where its settings are (search the app's notes).",
          {"topic": _s("Words to look for, e.g. 'motion zones', 'away access', 'evening summary'")}, ["topic"]),
    _tool("app_settings", "The app's current settings for one section (secrets hidden). Leave section out "
          "to list the sections.", {"section": _s("Section name, e.g. cameras, smart, storage, ai")}),
    _tool("read_app", "Reads one of the app's read-only data pages as JSON, e.g. /api/health, /api/stats, "
          "/api/today, /api/climate, /api/rooms, /api/doors, /api/storage. Use with no path to list every page.",
          {"path": _s("The page, starting /api/ (may include ?query)")}),
]
TOOL_NAMES = {t["function"]["name"] for t in TOOLS}


def _trim(obj, limit=TOOL_TEXT):
    text = obj if isinstance(obj, str) else json.dumps(obj, default=str, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + " …(cut short)"


def redact(obj):
    """A copy with passwords, keys and tokens hidden."""
    if isinstance(obj, dict):
        return {k: ("(hidden)" if SECRET.search(str(k)) and v not in (None, "", [], {}) and
                    not isinstance(v, (bool, dict, list)) else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def _day(text, today):
    t = str(text or "").strip().lower()
    if t in ("", "today"):
        return today
    if t == "yesterday":
        return today - datetime.timedelta(days=1)
    try:
        return datetime.date.fromisoformat(t[:10])
    except ValueError:
        when = asst.parse_when(t, datetime.datetime.combine(today, datetime.time(12)))
        return when[0].date() if when else today


class Agent:
    def __init__(self, hub, app=None):
        self.hub = hub
        self.app = app
        self.jobs = {}
        self._lock = threading.Lock()
        self._help = None

    # ---- which model --------------------------------------------------------------

    def source(self):
        """The AI source Ask AI uses: the one chosen in the AI tab ("Ask AI uses"), else the local
        AI source if it's on and Ask may use it, else None."""
        try:
            sec = self.hub.config.data.get("ai") or {}
            sid = sec.get("ask_source") or ""
            if sid and sid != "local-ai":
                chosen = next((s for s in sec.get("sources", []) if s.get("id") == sid), None)
                if chosen:
                    return chosen
        except Exception:
            pass
        la = getattr(self.hub, "localai", None)
        if la is None:
            return None
        try:
            src = la.source()
            return src if src and la.settings.get("assistant") else None
        except Exception:
            return None

    def cameras(self):
        return [c for c in getattr(self.hub.config, "cameras", []) or [] if isinstance(c, dict)]

    def _camera(self, name):
        cams = self.cameras()
        n = str(name or "").strip().lower()
        for c in cams:
            if n and (n == str(c.get("id", "")).lower() or n == str(c.get("name", "")).lower()):
                return c
        for c in cams:
            if n and n in str(c.get("name", "")).lower():
                return c
        return cams[0] if cams and not n else None

    # ---- jobs -----------------------------------------------------------------------

    def start(self, question, history=None):
        job = {"id": uuid.uuid4().hex[:12], "question": question, "steps": [], "done": False,
               "answer": "", "items": [], "error": "", "started": time.time(), "model": ""}
        with self._lock:
            self.jobs[job["id"]] = job
            for old in sorted(self.jobs.values(), key=lambda j: j["started"])[:-JOBS_KEPT]:
                self.jobs.pop(old["id"], None)
        threading.Thread(target=self._run_job, args=(job, history or []), name="ask-agent", daemon=True).start()
        return job

    def job(self, job_id):
        j = self.jobs.get(job_id)
        return None if j is None else {k: v for k, v in j.items() if not k.startswith("_")}

    def _run_job(self, job, history):
        try:
            with ai.foreground():   # recording descriptions and agents wait until this is answered
                self.run(job, history)
        except Exception as e:
            log.exception("The Ask agent failed")
            job["error"] = str(e)
        if not job["answer"]:
            # Fall back to the rule-based answer so the question still gets one.
            try:
                r = asst.answer(self.hub, job["question"])
                note = "" if not job["error"] else " (The AI model couldn't answer, so this is the app's own answer.)"
                job["answer"] = r.get("answer", "") + note
                job["items"] = r.get("items") or []
                job["suggestions"] = r.get("suggestions")
            except Exception as e:
                job["answer"] = job["answer"] or f"Sorry, I couldn't answer that: {e}"
        job["done"] = True
        job["seconds"] = round(time.time() - job["started"], 1)

    # ---- the agent loop ---------------------------------------------------------------

    def run(self, job, history, now=None):
        src = self.source()
        if not src:
            job["error"] = ""
            job["steps"].append({"text": "The local AI model isn't on, so this is the app's own answer."})
            return
        try:
            job["model"] = ai.resolve_model(src)
        except ai.AIError:
            job["model"] = src.get("model") or ""
        now = now or datetime.datetime.now()
        cams = ", ".join(f"{c.get('name') or c.get('id')} (id {c.get('id')})" for c in self.cameras()) or "none"
        system = SYSTEM.format(now=now.strftime("%d %b %Y %H:%M"), weekday=now.strftime("%A"), cameras=cams)
        msgs = [{"role": "system", "content": system}]
        for h in (history or [])[-HISTORY_TURNS:]:
            if isinstance(h, dict) and h.get("text"):
                msgs.append({"role": "user" if h.get("who") == "me" else "assistant", "content": str(h["text"])[:1200]})
        msgs.append({"role": "user", "content": job["question"]})
        native = src.get("kind") == "ollama"
        deadline = job["started"] + MAX_SECONDS
        used_clips = []
        for step in range(MAX_STEPS + 1):
            if time.time() > deadline:
                raise ai.AIError("The AI model took too long.")
            last = step == MAX_STEPS
            job["steps"].append({"text": "Thinking…" if step == 0 else "Thinking about what it found…", "thinking": True})
            if native:
                msg = self._ollama(src, msgs, tools=not last, timeout=max(30, deadline - time.time()))
                calls = msg.get("tool_calls") or []
                text = strip_thinking(msg.get("content") or "")
                if not calls:
                    parsed = ai.parse_json(text) if text.lstrip().startswith("{") else None
                    if parsed and parsed.get("tool") in TOOL_NAMES:
                        calls = [{"function": {"name": parsed["tool"], "arguments": parsed.get("args") or {}}}]
                    elif parsed and parsed.get("answer"):
                        text = str(parsed["answer"])
            else:
                text, calls = self._text_step(src, msgs, last, timeout=max(30, deadline - time.time()))
                msg = {"role": "assistant", "content": text}
            job["steps"].pop()
            if not calls or last:
                job["answer"], job["items"] = self._finish(text, used_clips, now)
                return
            msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls} if native
                        else {"role": "assistant", "content": text})
            for call in calls[:3]:
                fn = call.get("function") or {}
                name = fn.get("name")
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    args = ai.parse_json(args) or {}
                job["steps"].append({"text": self.describe(name, args), "tool": name})
                try:
                    result = self.call(name, args, now)
                except Exception as e:
                    log.info("Agent tool %s failed: %s", name, e)
                    result = {"error": str(e)}
                for cid in re.findall(r"\b[\w-]+_\d{8}_\d{6}\b", json.dumps(result, default=str)):
                    if cid not in used_clips:
                        used_clips.append(cid)
                out = _trim(result)
                if native:
                    msgs.append({"role": "tool", "content": out, "tool_name": name})
                else:
                    msgs.append({"role": "user", "content": f"Result of {name}: {out}"})

    def _ollama(self, src, msgs, tools=True, timeout=120):
        _, url = ai._base(src)
        body = {"model": src.get("model") or localai.DEFAULT_MODEL, "messages": msgs, "stream": False,
                "options": {"num_ctx": NUM_CTX, "num_predict": 700, "temperature": 0.2}, "keep_alive": "30m"}
        if tools:
            body["tools"] = TOOLS
        with ai.ollama_turn():
            j = ai._post(url + "/api/chat", body, {}, timeout=timeout)
        try:
            from . import ai_usage
            tin, tout = ai_usage.tokens_from_reply("ollama", j)
            est = tin is None
            if est:
                tin = ai_usage.estimate(json.dumps(msgs))
                tout = ai_usage.estimate(json.dumps(j.get("message") or {}))
            ai_usage.record(src, body["model"], "Ask AI", tin, tout, estimated=est)
        except Exception as e:
            log.debug("Couldn't count AI usage: %s", e)
        return j.get("message") or {}

    def _text_step(self, src, msgs, last, timeout=120):
        tools = "\n".join(f"- {t['function']['name']}({', '.join(t['function']['parameters']['properties'])}): "
                          f"{t['function']['description']}" for t in TOOLS)
        system = msgs[0]["content"] + ("" if last else TEXT_PROTOCOL.replace("{tools}", tools))
        convo = "\n\n".join(f"{m['role'].upper()}: {m['content']}" for m in msgs[1:])
        if last:
            convo += "\n\nNow answer the question from what you found."
        text = strip_thinking(ai.chat(src, system, convo, max_tokens=700, timeout=timeout, purpose="Ask AI"))
        parsed = ai.parse_json(text) if "{" in text else None
        if parsed and parsed.get("tool") in TOOL_NAMES and not last:
            return text, [{"function": {"name": parsed["tool"], "arguments": parsed.get("args") or {}}}]
        if parsed and parsed.get("answer"):
            return str(parsed["answer"]), []
        return text, []

    def _finish(self, text, used, now):
        """The answer without clip markers, and cards for the recordings it mentions."""
        cited = []
        for cid in re.findall(r"\[?clip:\s*([\w-]+_\d{8}_\d{6})\]?", text or ""):
            if cid not in cited:
                cited.append(cid)
        for cid in re.findall(r"\b([\w-]+_\d{8}_\d{6})\b", text or ""):
            if cid not in cited:
                cited.append(cid)
        clean = re.sub(r"\s*\[clip:\s*[\w-]+\]", "", text or "")
        clean = re.sub(r"\s*\(?(?:recording|clip)?\s*(?:id\s*)?[\w-]+_\d{8}_\d{6}\)?", "", clean)
        clean = re.sub(r"[ \t]+([.,;:])", r"\1", clean).strip()
        items = [it for it in (self.clip_item(c, now) for c in cited[:12]) if it]
        return clean, items

    def clip_item(self, clip_id, now):
        base = self.hub.storage.clip_base(clip_id)
        if not base or not os.path.exists(base + ".mp4"):
            return None
        meta = self.hub.storage.clip_meta(clip_id)
        cam = clip_id.rsplit("_", 2)[0]
        names = {c.get("id"): c.get("name") or c.get("id") for c in self.cameras()}
        d, t = clip_id.rsplit("_", 2)[1:]
        start = meta.get("start") or f"{d[:4]}-{d[4:6]}-{d[6:]}T{t[:2]}:{t[2:4]}:{t[4:]}"
        return {"time": start, "when": asst._fmt_time(start, now), "clip": clip_id,
                "title": meta.get("caption") or meta.get("ai_summary") or "Recording",
                "camera_name": names.get(cam, cam), "source": "agent", "kind": "recording"}

    # ---- the tools ------------------------------------------------------------------------

    def describe(self, name, args):
        a = args if isinstance(args, dict) else {}
        return {
            "what_happened": f"Checking what happened: {a.get('question', '')}",
            "list_recordings": f"Looking through the recordings from {a.get('date') or 'today'}",
            "watch_recording": "Watching a recording",
            "look_now": f"Looking at the {a.get('camera') or 'camera'} now",
            "find_by_look": f"Searching recordings for \"{a.get('description', '')}\"",
            "app_help": f"Reading how {a.get('topic', 'it')} works",
            "app_settings": f"Checking the {a.get('section') or ''} settings".replace("  ", " "),
            "read_app": f"Reading {a.get('path') or 'the list of app pages'}",
        }.get(name, f"Using {name}")

    def call(self, name, args, now=None):
        now = now or datetime.datetime.now()
        a = args if isinstance(args, dict) else {}
        if name == "what_happened":
            r = asst.answer(self.hub, str(a.get("question") or "what happened today")[:300], now=now)
            return {"answer": r.get("answer"), "range": r.get("range"),
                    "items": [{k: it.get(k) for k in ("when", "camera_name", "title", "why", "clip") if it.get(k)}
                              for it in (r.get("items") or [])[:20]]}
        if name == "list_recordings":
            return self.recordings(_day(a.get("date"), now.date()), a.get("camera"), a.get("only") or "all")
        if name == "watch_recording":
            return self.watch(str(a.get("clip") or ""), str(a.get("question") or "What happens?"))
        if name == "look_now":
            return self.look_now(a.get("camera"), str(a.get("question") or "What can you see?"))
        if name == "find_by_look":
            days = max(1, min(asst.MAX_DAYS, int(a.get("days") or 7)))
            words = str(a.get("description") or "").strip()[:120]
            found = asst._describe_search(self.hub, words, now - datetime.timedelta(days=days),
                                          now + datetime.timedelta(minutes=1), now)
            return {"found": [{k: x.get(k) for k in ("when", "camera_name", "title", "clip")} for x in found[:20]]
                    or "Nothing found."}
        if name == "app_help":
            return self.help(str(a.get("topic") or ""))
        if name == "app_settings":
            data = getattr(self.hub.config, "data", {}) or {}
            sec = str(a.get("section") or "").strip()
            if not sec or sec not in data:
                return {"sections": sorted(data.keys())}
            return redact(data[sec])
        if name == "read_app":
            return self.read_app(str(a.get("path") or ""))
        return {"error": f"There's no tool called {name}."}

    def recordings(self, day, camera=None, only="all"):
        cam = self._camera(camera) if camera else None
        ds = day.isoformat()
        clips = self.hub.storage.clips(ds, cam["id"] if cam else None)
        try:
            glance.annotate(self.hub, ds, clips)
        except Exception:
            pass
        key = {"people": "person", "vehicles": "vehicle", "parcels": "parcel", "animals": "animal"}.get(only)
        if key:
            clips = [c for c in clips if c.get(key)]
        names = {c.get("id"): c.get("name") or c.get("id") for c in self.cameras()}
        rows = []
        for c in clips[:40]:
            has = [w for w, k in (("person", "person"), ("vehicle", "vehicle"), ("parcel", "parcel"),
                                  ("animal", "animal")) if c.get(k)]
            rows.append({"id": c["id"], "time": str(c.get("start"))[11:19], "camera": names.get(c["camera"], c["camera"]),
                         "seconds": c.get("duration"), "has": has,
                         "caption": c.get("caption") or c.get("summary") or "", "keep": c.get("keep") or None})
        return {"date": ds, "count": len(clips), "recordings": rows or "No recordings that day."}

    def _vision(self, question, pictures, what):
        src = self.source()
        if not src:
            raise ai.AIError("The local AI model isn't on.")
        import cv2
        jpgs = []
        for img in pictures:
            if isinstance(img, bytes):
                jpgs.append(img)
                continue
            h, w = img.shape[:2]
            if w > 1280:
                img = cv2.resize(img, (1280, round(h * 1280 / w)), interpolation=cv2.INTER_AREA)
            # (ai.chat makes pictures smaller again for a model on this PC.)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ok:
                jpgs.append(buf.tobytes())
        if not jpgs:
            raise ai.AIError("Couldn't get any pictures.")
        system = ("You look at pictures from a home security camera and answer the owner's question about "
                  f"them. They are {what}. Describe only what you can see; say if you can't tell. "
                  "Two to five plain sentences.")
        return strip_thinking(ai.chat(src, system, question, images=jpgs, max_tokens=400, timeout=180, purpose="Ask AI"))

    def watch(self, clip_id, question):
        base = self.hub.storage.clip_base(clip_id)
        if not base or not os.path.exists(base + ".mp4"):
            return {"error": "No recording with that id. Use list_recordings to find one."}
        from .search import clip_pictures
        # Fewer, smaller pictures on a PC without a graphics card: each one costs the model time.
        la = getattr(self.hub, "localai", None)
        slow = la is not None and la.gpu() is None
        frames = clip_pictures(base + ".mp4", count=3 if slow else 4, max_width=768 if slow else 1280)
        pics = [f for _, f in frames]
        if not pics and os.path.exists(base + ".jpg"):
            with open(base + ".jpg", "rb") as f:
                pics = [f.read()]
        meta = self.hub.storage.clip_meta(clip_id)
        what = f"{len(pics)} pictures taken in order through one recording"
        return {"clip": clip_id, "start": meta.get("start"), "caption": meta.get("caption") or "",
                "seen": self._vision(question, pics, what)}

    def look_now(self, camera, question):
        c = self._camera(camera)
        if c is None:
            return {"error": "No camera by that name."}
        cam = (getattr(self.hub, "cameras", {}) or {}).get(c["id"])
        if cam is None:
            return {"error": "That camera isn't running."}
        data = cam.photo_jpeg(quality=90) if hasattr(cam, "photo_jpeg") else None
        if data is None:
            data, _ = cam.latest_jpeg(90)
        if data is None:
            return {"error": "The camera has no picture right now (offline?)."}
        return {"camera": c.get("name") or c["id"], "time": datetime.datetime.now().strftime("%H:%M"),
                "seen": self._vision(question, [data], "one picture taken just now")}

    # ---- knowing the app ---------------------------------------------------------------

    def notes(self):
        """The app's notes on each feature: the description at the top of each part of its code."""
        if self._help is None:
            out = []
            for path in sorted(glob.glob(os.path.join(os.path.dirname(__file__), "*.py"))):
                try:
                    with open(path, encoding="utf-8") as f:
                        src = f.read(6000)
                except OSError:
                    continue
                m = re.match(r'\s*(?:#.*\n)*\s*"""(.*?)"""', src, re.S)
                if m and len(m.group(1)) > 60:
                    out.append((os.path.basename(path)[:-3], " ".join(m.group(1).split())))
            self._help = out
        return self._help

    def help(self, topic):
        words = [w for w in asst._words(topic) if len(w) > 2 and w not in asst.STOP]
        if not words:
            return {"features": [name for name, _ in self.notes()]}
        scored = []
        for name, text in self.notes():
            low = (name + " " + text).lower()
            score = sum(low.count(w) + (3 if w in name else 0) for w in words)
            if score:
                scored.append((score, name, text))
        scored.sort(reverse=True)
        return {"notes": [{"feature": n, "about": t[:1400]} for _, n, t in scored[:3]]} if scored else \
            {"notes": "Nothing about that in the app's notes."}

    def pages(self):
        out = []
        for r in getattr(self.app, "routes", []) or []:
            path = getattr(r, "path", "")
            if path.startswith("/api/") and "GET" in (getattr(r, "methods", None) or ()) and \
                    not NOT_READABLE.search(path) and path not in out:
                out.append(path)
        return sorted(out)

    def read_app(self, path):
        if self.app is None:
            return {"error": "Not available."}
        path = path.strip()
        if not path:
            return {"pages": self.pages()}
        if not path.startswith("/api/") or ".." in path or NOT_READABLE.search(path.split("?")[0]):
            return {"error": "Only the app's /api/ data pages can be read.", "pages": self.pages()}
        status, body = asyncio.run(asyncio.wait_for(_asgi_get(self.app, path), 30))
        if status == 404:
            return {"error": "No such page.", "pages": self.pages()}
        try:
            data = json.loads(body)
        except ValueError:
            return {"error": f"That page isn't data (status {status})."}
        if status >= 400:
            return {"error": data.get("detail") if isinstance(data, dict) else data, "status": status}
        return redact(data)


async def _asgi_get(app, path_q):
    """GETs one of the app's own pages in-process, as the signed-in owner, without the network."""
    path, _, query = path_q.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
             "scheme": "http", "path": path, "raw_path": path.encode(), "root_path": "",
             "query_string": query.encode(), "headers": [(b"host", b"agent"), (b"accept", b"application/json")],
             "client": ("127.0.0.1", 0), "server": ("agent", 80), "camhub.device": True, "camhub.agent": True}
    out = {"status": 500, "body": b""}
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")
            if len(out["body"]) > 400_000:
                raise RuntimeError("Too much to read")

    await app(scope, receive, send)
    return out["status"], out["body"].decode("utf-8", "replace")


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    agent = Agent(hub, app)
    hub.agent = agent

    @app.post("/api/assistant/agent")
    async def agent_ask(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        q = str(body.get("q") or "").strip()[:500]
        if not q:
            raise HTTPException(400, "Type a question")
        hist = body.get("history") if isinstance(body.get("history"), list) else []
        job = agent.start(q, hist[-HISTORY_TURNS:])
        return agent.job(job["id"])

    @app.get("/api/assistant/agent/{job_id}")
    def agent_job(job_id: str):
        j = agent.job(job_id)
        if j is None:
            raise HTTPException(404, "That question has expired. Ask it again.")
        return j

    @app.get("/api/assistant/agent")
    def agent_state():
        src = agent.source()
        return {"on": bool(src), "model": (src or {}).get("model") or ""}
