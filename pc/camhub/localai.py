"""Local AI model: one place to run an AI model on this PC with Ollama (no cloud, no API key).

Qwen3-VL is the suggested model: it reads pictures as well as text, so the same model can
describe recordings and answer questions. The 8B "instruct" version with a graphics card, the 4B one
without (it then runs on the processor). Settings live in config.json under ai.local:
    {"model": "qwen3-vl:8b-instruct", "base_url": "", "assistant": False}

Turning it on adds (or updates) an AI source with id "local-ai" of kind "ollama" and makes it the
default source, so agents, recording descriptions and the digest use it too. "assistant" lets Ask AI use
the model as a security agent (agent.py) that looks things up across the app to answer.
"""
import json
import logging
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

from . import ai

log = logging.getLogger("camhub.localai")

SOURCE_ID = "local-ai"
DEFAULT_MODEL = "qwen3-vl:8b-instruct"
SMALL_MODEL = "qwen3-vl:4b-instruct"
DEFAULTS = {"model": DEFAULT_MODEL, "base_url": "", "assistant": False}

# The choices offered on the AI tab. size_gb is the download, vram_gb the graphics memory it runs
# well in (it still works on a slower CPU-only PC, just more slowly). The "instruct" models answer
# straight away; the plain qwen3-vl tags are "thinking" models that write pages of reasoning
# first, which takes minutes on a PC without a graphics card.
MODELS = [
    {"id": "qwen3-vl:8b-instruct", "name": "Qwen3-VL 8B", "size_gb": 6.1, "vram_gb": 8, "pictures": True,
     "note": "Sees pictures and answers questions well. Best with a graphics card.",
     "link": "https://ollama.com/library/qwen3-vl:8b-instruct"},
    {"id": "qwen3-vl:4b-instruct", "name": "Qwen3-VL 4B", "size_gb": 3.3, "vram_gb": 4, "pictures": True,
     "note": "Smaller and about twice as fast. Best for PCs without a graphics card.",
     "link": "https://ollama.com/library/qwen3-vl:4b-instruct"},
    {"id": "qwen3-vl:2b-instruct", "name": "Qwen3-VL 2B", "size_gb": 1.9, "vram_gb": 2, "pictures": True,
     "note": "The quickest, for slow PCs. Simpler answers.",
     "link": "https://ollama.com/library/qwen3-vl:2b-instruct"},
    {"id": "qwen3-vl:8b", "name": "Qwen3-VL 8B Thinking", "size_gb": 6.1, "vram_gb": 8, "pictures": True,
     "thinking": True, "note": "Thinks before it answers: careful, but very slow without a graphics card.",
     "link": "https://ollama.com/library/qwen3-vl:8b"},
    {"id": "gemma3:12b", "name": "Gemma 3 12B", "size_gb": 8.1, "vram_gb": 12, "pictures": True,
     "note": "Google's model. Good answers, needs a bigger graphics card.",
     "link": "https://ollama.com/library/gemma3:12b"},
    {"id": "gemma3:4b", "name": "Gemma 3 4B", "size_gb": 3.3, "vram_gb": 4, "pictures": True,
     "note": "Small Google model.", "link": "https://ollama.com/library/gemma3:4b"},
]
OLLAMA_DOWNLOAD = "https://ollama.com/download"

ASSIST_SYSTEM = (
    "You are the assistant inside a home security camera app, answering the owner. You are given their "
    "question and the facts the app found in its own records. Answer in one to three short, friendly "
    "sentences using only those facts. Never invent people, times, vehicles or events. If the facts don't "
    "answer the question, say so plainly. Use 24-hour times as given. No lists, no markdown."
)

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]*(:[A-Za-z0-9._\-]+)?$")


def clean_settings(b, current=None):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (current or {}).items() if k in DEFAULTS})
    if "model" in b:
        m = str(b.get("model") or "").strip()[:120]
        out["model"] = m if _MODEL_RE.match(m) else DEFAULT_MODEL
    if "base_url" in b:
        u = str(b.get("base_url") or "").strip().rstrip("/")[:300]
        out["base_url"] = u if (not u or re.match(r"^https?://", u)) else ""
    if "assistant" in b:
        out["assistant"] = bool(b.get("assistant"))
    return out


strip_thinking = ai.strip_thinking


def graphics_card():
    """{"name", "vram_gb"} for an NVIDIA card if nvidia-smi is there, else None."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, mem = [x.strip() for x in out.strip().splitlines()[0].split(",")[:2]]
        return {"name": name, "vram_gb": round(int(float(mem)) / 1024, 1)}
    except Exception:
        return None


def suggest(gpu):
    """The model id that best fits the graphics card."""
    vram = (gpu or {}).get("vram_gb") or 0
    if vram < 7:   # no NVIDIA card (the model runs on the processor) or a small one
        return SMALL_MODEL
    return DEFAULT_MODEL


def thinks(model):
    """True for models that reason at length before answering (slow without a graphics card)."""
    m = str(model or "").lower()
    if "instruct" in m:
        return False
    return "thinking" in m or bool(re.fullmatch(r"qwen3-vl(:(2b|4b|8b|30b|32b|latest))?", m)) or \
        m.startswith(("deepseek-r1", "qwq"))


def _same_model(a, b):
    a, b = a.strip().lower(), b.strip().lower()
    return a == b or (":" not in b and a == b + ":latest") or (":" not in a and b == a + ":latest")


class LocalAI:
    def __init__(self, hub):
        self.hub = hub
        self._lock = threading.Lock()
        self.pull = {"model": "", "running": False, "status": "", "done": 0, "total": 0, "error": "",
                     "finished": False}
        self._gpu = None
        self._gpu_checked = False

    # ---- settings ---------------------------------------------------------------

    @property
    def section(self):
        sec = self.hub.config.data.setdefault("ai", {})
        sec["local"] = clean_settings(sec.get("local") or {}, sec.get("local") or {})
        return sec

    @property
    def settings(self):
        return self.section["local"]

    def url(self):
        return self.settings.get("base_url") or ai.KINDS["ollama"]["base_url"]

    def source(self):
        return next((s for s in self.section.get("sources", []) if s.get("id") == SOURCE_ID), None)

    def enabled(self):
        return self.source() is not None

    def save(self, body):
        """Saves settings; "enabled" adds or removes the local AI source."""
        sec = self.section
        sec["local"] = clean_settings(body, sec["local"])
        sources = sec.setdefault("sources", [])
        src = self.source()
        if body.get("enabled") is True or (src and body.get("enabled") is not False):
            new = {"id": SOURCE_ID, "name": "Local AI on this PC", "kind": "ollama",
                   "base_url": sec["local"]["base_url"], "model": sec["local"]["model"], "api_key": ""}
            if src:
                src.update(new)
            else:
                sources.insert(0, new)
            if body.get("enabled") is True:
                sec["default_source"] = SOURCE_ID
                rec = sec.get("recordings")
                if isinstance(rec, dict) and rec.get("source") not in {s["id"] for s in sources}:
                    rec["source"] = ""
        elif body.get("enabled") is False and src:
            sec["sources"] = [s for s in sources if s.get("id") != SOURCE_ID]
            if sec.get("default_source") == SOURCE_ID:
                sec["default_source"] = sec["sources"][0]["id"] if sec["sources"] else ""
            for a in sec.get("agents", []):
                if a.get("source") == SOURCE_ID:
                    a["source"] = ""
            if isinstance(sec.get("recordings"), dict) and sec["recordings"].get("source") == SOURCE_ID:
                sec["recordings"]["source"] = ""
            sec["local"]["assistant"] = False
        self.hub.config.save()
        return self.status(quick=True)

    # ---- status -------------------------------------------------------------------

    def gpu(self):
        if not self._gpu_checked:
            self._gpu = graphics_card()
            self._gpu_checked = True
        return self._gpu

    def status(self, quick=False):
        s = self.settings
        out = {"settings": s, "enabled": self.enabled(), "models": MODELS, "download_url": OLLAMA_DOWNLOAD,
               "running": False, "version": "", "installed": [], "model_ready": False, "error": "",
               "pull": dict(self.pull)}
        if not quick:
            gpu = self.gpu()
            out["gpu"] = gpu
            out["suggested"] = suggest(gpu)
        try:
            out["version"] = (ai._get(self.url() + "/api/version", {}, timeout=3) or {}).get("version", "")
            tags = ai._get(self.url() + "/api/tags", {}, timeout=5)
            out["installed"] = [m.get("name", "") for m in tags.get("models", []) if m.get("name")]
            out["running"] = True
            out["model_ready"] = any(_same_model(n, s["model"]) for n in out["installed"])
            if not out["model_ready"] and not self.pull["running"]:
                # The chosen model was removed (say, the slow thinking one swapped for a faster one):
                # use the best one of ours that is there.
                have = [m["id"] for m in MODELS if not m.get("thinking")
                        and any(_same_model(n, m["id"]) for n in out["installed"])]
                if have:
                    best = out.get("suggested") if out.get("suggested") in have else have[0]
                    log.info("The model %s isn't on this PC any more; using %s", s["model"], best)
                    self.save({"model": best})
                    s = self.settings
                    out["settings"], out["model_ready"] = s, True
                    out["switched"] = best
        except ai.AIError as e:
            out["error"] = ("Ollama isn't running on this PC. Install it from ollama.com/download, "
                            "then open it once." if "Couldn't reach" in str(e) else str(e))
        if not quick:
            out["advice"] = self.advice(out.get("gpu"))
        return out

    def advice(self, gpu):
        """A plain warning when the chosen model will be very slow on this PC, else ""."""
        model = self.settings["model"]
        if gpu is None and thinks(model):
            return (f"{model} thinks at length before every answer, and with no graphics card that can take "
                    f"minutes. Choose Qwen3-VL 4B ({SMALL_MODEL}) for answers in seconds.")
        if gpu is None and model == DEFAULT_MODEL:
            return (f"This PC has no graphics card the model can use, so it runs on the processor. "
                    f"Qwen3-VL 4B ({SMALL_MODEL}) answers about twice as fast.")
        return ""

    # ---- downloading a model --------------------------------------------------------

    def start_pull(self, model=None):
        model = (model or self.settings["model"]).strip()
        if not _MODEL_RE.match(model):
            raise ai.AIError("That doesn't look like a model name.")
        with self._lock:
            if self.pull["running"]:
                return dict(self.pull)
            self.pull = {"model": model, "running": True, "status": "Starting download…", "done": 0,
                         "total": 0, "error": "", "finished": False}
        threading.Thread(target=self._pull, args=(model,), name="localai-pull", daemon=True).start()
        return dict(self.pull)

    def _pull(self, model):
        req = urllib.request.Request(self.url() + "/api/pull",
                                     data=json.dumps({"model": model, "stream": True}).encode(),
                                     headers={"Content-Type": "application/json"})
        layers = {}
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        j = json.loads(line)
                    except ValueError:
                        continue
                    if j.get("error"):
                        raise ai.AIError(str(j["error"])[:300])
                    if j.get("digest") and j.get("total"):
                        layers[j["digest"]] = (int(j.get("completed") or 0), int(j["total"]))
                    self.pull.update(status=str(j.get("status") or "")[:120],
                                     done=sum(c for c, _ in layers.values()),
                                     total=sum(t for _, t in layers.values()))
                    if j.get("status") == "success":
                        self.pull.update(finished=True, status="Ready")
        except ai.AIError as e:
            self.pull["error"] = str(e)
        except urllib.error.URLError as e:
            self.pull["error"] = f"Couldn't reach Ollama at {self.url()}: {e.reason}"
        except Exception as e:  # network drops part way, etc.
            log.exception("Model download failed")
            self.pull["error"] = f"The download stopped: {e}"
        finally:
            if not self.pull["finished"] and not self.pull["error"]:
                self.pull["error"] = "The download stopped before it finished. Try again."
            self.pull["running"] = False
            if self.pull["finished"] and self.source() and self.source().get("model") != model:
                self.save({"model": model})

    # ---- using it ---------------------------------------------------------------------

    def test(self):
        src = self.source() or {"kind": "ollama", "base_url": self.settings["base_url"],
                                "model": self.settings["model"]}
        t = time.time()
        with ai.foreground():
            reply = strip_thinking(ai.chat(src, "Reply in five words or fewer.", "Say hello to the camera owner.",
                                           max_tokens=300 if thinks(src.get("model")) else 40, timeout=600,
                                           purpose="Try it"))
        if not reply:
            raise ai.AIError("The model only thought and gave no answer. Choose one of the faster models "
                             f"({SMALL_MODEL}) above.")
        return {"reply": reply, "seconds": round(time.time() - t, 1), "model": src.get("model")}

    def reword(self, question, result):
        """Rewords an Ask answer with the local model, from the facts the app already found.
        Returns the result unchanged if the model is off, missing or slow."""
        src = self.source()
        if not src or not self.settings.get("assistant") or not result.get("answer"):
            return result
        facts = [f"App's answer: {result['answer']}"]
        for it in (result.get("items") or [])[:12]:
            bits = [str(it.get(k) or "") for k in ("when", "camera_name", "title", "caption", "why")]
            line = " - ".join(b for b in bits if b)
            if line:
                facts.append("• " + line[:200])
        try:
            text = strip_thinking(ai.chat(src, ASSIST_SYSTEM, f"Question: {question}\n\nFacts:\n" +
                                          "\n".join(facts), max_tokens=220, timeout=90, purpose="Ask AI"))
        except ai.AIError as e:
            log.info("Local AI couldn't reword the answer: %s", e)
            return dict(result, ai_error=str(e))
        if not text:
            return result
        return dict(result, answer=text, plain_answer=result["answer"], ai_model=src.get("model"))


def add_routes(app, hub):
    import asyncio

    from fastapi import HTTPException, Request

    def local():
        la = getattr(hub, "localai", None)
        if la is None:
            la = hub.localai = LocalAI(hub)
        return la

    async def body_of(request):
        try:
            b = await request.json()
        except ValueError:
            b = None
        if not isinstance(b, dict):
            raise HTTPException(400, "Expected a JSON object")
        return b

    @app.get("/api/ai/local")
    async def local_status():
        return await asyncio.to_thread(local().status)

    @app.put("/api/ai/local")
    async def local_save(request: Request):
        b = await body_of(request)
        return await asyncio.to_thread(local().save, b)

    @app.post("/api/ai/local/pull")
    async def local_pull(request: Request):
        b = await body_of(request)
        try:
            return local().start_pull(str(b.get("model") or "") or None)
        except ai.AIError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/ai/local/test")
    async def local_test():
        try:
            return await asyncio.to_thread(local().test)
        except ai.AIError as e:
            raise HTTPException(400, str(e))
