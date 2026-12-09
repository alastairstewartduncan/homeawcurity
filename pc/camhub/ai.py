"""Talking to AI services: Anthropic (Claude), OpenAI, Google Gemini, Ollama, or anything
that speaks the OpenAI chat format (LM Studio, OpenRouter, Groq, Azure and others).

Each "AI source" in Settings is a dict:
    {"id", "name", "kind", "base_url", "api_key", "model"}
`kind` is one of KINDS below. Only the Python standard library is used, so nothing extra
needs installing on the PC.
"""
import base64
import contextlib
import json
import logging
import re
import urllib.error
import urllib.parse
import threading
import time
import urllib.request

log = logging.getLogger("camhub.ai")

# kind -> what the settings page shows, the usual address and a starting model.
# Services with a free plan also say where to get a key, what the free plan allows, what the service
# does with what you send it, whether it can look at pictures, and which models to pick when the
# person leaves Model blank ("prefer": patterns tried in order against the service's own model list,
# because free model names change every few months).
KINDS = {
    "anthropic": {"label": "Anthropic (Claude)", "base_url": "https://api.anthropic.com",
                  "model": "claude-haiku-5-5", "needs_key": True,
                  "prefer": [r"^claude-haiku-[\d-]+$", r"haiku", r"sonnet"]},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1",
               "model": "", "needs_key": True,
               "prefer": [r"^gpt-[\d.]+-mini$", r"^gpt-[\d.]+o?-mini$", r"mini"],
               "avoid": [r"audio", r"realtime", r"search", r"transcribe", r"tts", r"image", r"codex", r"nano"]},
    "gemini": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta",
               "model": "", "needs_key": True, "free": True, "vision": True,
               "key_url": "https://aistudio.google.com/app/apikey",
               "blurb": "Free key from Google AI Studio, using your normal Google account. Sees pictures.",
               "limits": "Free plan: a set number of requests a minute and a day per model (shown in AI Studio).",
               "privacy": "Google's terms say that in the UK, EEA and Switzerland free-plan prompts are treated "
                          "like paid ones and not used to improve its products. Elsewhere, free-plan prompts and "
                          "pictures may be used for training and read by reviewers.",
               "prefer": [r"^gemini-[\d.]+-flash-lite$", r"^gemini-flash-lite-latest$", r"^gemini-[\d.]+-flash$",
                          r"^gemini-flash-latest$", r"flash-lite", r"flash"],
               "avoid": [r"pro", r"image", r"tts", r"audio", r"live", r"embed", r"preview", r"exp", r"thinking"]},
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1", "model": "", "needs_key": True,
             "free": True, "vision": True, "key_url": "https://console.groq.com/keys",
             "blurb": "Very fast free answers. Pictures only with its vision models (Qwen).",
             "limits": "Free plan: about 1,000 requests and 200,000 words-worth of tokens a day per model.",
             "privacy": "Groq says it doesn't keep or train on what you send by default.",
             "prefer": [r"^qwen/qwen[\d.]+-\d+b$", r"qwen", r"llama-4-scout", r"gpt-oss-120b", r"gpt-oss"],
             "avoid": [r"whisper", r"tts", r"guard", r"compound", r"playai", r"orpheus"]},
    "openrouter": {"label": "OpenRouter (free models)", "base_url": "https://openrouter.ai/api/v1", "model": "",
                   "needs_key": True, "free": True, "vision": True, "key_url": "https://openrouter.ai/settings/keys",
                   "blurb": "One key for many models. Names ending in :free cost nothing.",
                   "limits": "Free models: 50 requests a day (1,000 a day once you've ever bought $10 of credit).",
                   "privacy": "Depends on the company running each free model. Some free models need 'allow "
                              "training' turned on in OpenRouter's privacy settings, so prompts may be used.",
                   "prefer": [r"^openrouter/free$", r"gemma.*:free$", r"vl.*:free$", r":free$"],
                   "only_free": True},
    "mistral": {"label": "Mistral", "base_url": "https://api.mistral.ai/v1", "model": "", "needs_key": True,
                "free": True, "vision": True, "key_url": "https://console.mistral.ai/api-keys",
                "blurb": "European (French). Free 'Experiment' plan. Mistral Small sees pictures.",
                "limits": "Free plan: low limits, shown on the Limits page of your Mistral account.",
                "privacy": "On the free plan Mistral may use prompts to train unless you turn that off in "
                           "its admin settings (Privacy).",
                "prefer": [r"^mistral-small-latest$", r"^pixtral", r"^mistral-medium-latest$", r"small"],
                "avoid": [r"embed", r"moderation", r"ocr", r"codestral", r"voxtral"]},
    "cerebras": {"label": "Cerebras", "base_url": "https://api.cerebras.ai/v1", "model": "", "needs_key": True,
                 "free": True, "vision": False, "key_url": "https://cloud.cerebras.ai/",
                 "blurb": "Extremely fast. Words only, so not for describing pictures.",
                 "limits": "Free plan: about 1 million tokens and 14,400 requests a day.",
                 "privacy": "Check Cerebras's terms; the free plan is meant for trying things out.",
                 "prefer": [r"gpt-oss-120b", r"qwen-3-235b", r"llama-?3\.3-70b", r"qwen"]},
    "github": {"label": "GitHub Models", "base_url": "https://models.github.ai/inference", "model": "",
               "needs_key": True, "free": True, "vision": True,
               "key_url": "https://github.com/settings/personal-access-tokens/new",
               "blurb": "Free with your GitHub account (key = a token with 'Models' read access). GPT-4.1 mini sees pictures.",
               "limits": "Free: roughly 150 requests a day on smaller models, 50 on bigger ones.",
               "privacy": "GitHub says prompts aren't used to train models.",
               "prefer": [r"^openai/gpt-4\.1-mini$", r"^openai/gpt-4o-mini$", r"gpt-4\.1-mini", r"mini"],
               "models_url": "https://models.github.ai/catalog/models"},
    "zai": {"label": "Z.ai (GLM)", "base_url": "https://api.z.ai/api/paas/v4", "model": "", "needs_key": True,
            "free": True, "vision": True, "key_url": "https://z.ai/manage-apikey/apikey-list",
            "blurb": "Free 'Flash' GLM models. GLM-4.6V-Flash sees pictures. Company based in China.",
            "limits": "Free Flash models: limits shown in your Z.ai account.",
            "privacy": "Z.ai says API prompts aren't used for training unless you agree to it.",
            "prefer": [r"^glm-[\d.]+v-flash$", r"v-flash", r"flash"]},
    "ollama": {"label": "Ollama (runs on your own PC)", "base_url": "http://localhost:11434",
               "model": "qwen3-vl:8b-instruct", "needs_key": False},
    "openai_compatible": {"label": "Other (OpenAI-compatible: LM Studio, Cloudflare, NVIDIA...)",
                          "base_url": "http://localhost:1234/v1", "model": "", "needs_key": False},
}

# Services that cost nothing on their free plan. Usage from these counts as free in
# Settings > AI usage and cost unless the person says they pay.
FREE_KINDS = tuple(k for k, v in KINDS.items() if v.get("free"))

TIMEOUT = 90
OLLAMA_IMAGE_WIDTH = 1024   # wider pictures cost the model minutes on a PC without a graphics card

# A model on this PC (Ollama) answers one request at a time. While someone is waiting for an answer
# (Ask AI, Try it), background work (recording descriptions, agents) holds back so it doesn't queue
# in front of them. foreground() marks the calls a person is waiting for.
_fg_count = 0
_fg_cv = threading.Condition()
_fg_local = threading.local()


@contextlib.contextmanager
def foreground():
    global _fg_count
    with _fg_cv:
        _fg_count += 1
    _fg_local.on = getattr(_fg_local, "on", 0) + 1
    try:
        yield
    finally:
        _fg_local.on -= 1
        with _fg_cv:
            _fg_count -= 1
            _fg_cv.notify_all()


def wait_for_foreground(limit=600):
    """Background callers wait (up to `limit` seconds) while a person is waiting on the local model."""
    if getattr(_fg_local, "on", 0):
        return
    with _fg_cv:
        _fg_cv.wait_for(lambda: _fg_count == 0, timeout=limit)


_ollama_lock = threading.Lock()
BUSY_WAIT = 900   # how long background work waits its turn before giving up on this one


@contextlib.contextmanager
def ollama_turn():
    """One request to the model on this PC at a time, so each one's time limit only counts while
    it's actually being answered (not while it waits behind others). Background work waits for
    anyone asking a question first, and gives up if it waits too long."""
    fg = getattr(_fg_local, "on", 0)
    if not fg:
        wait_for_foreground()
    if not _ollama_lock.acquire(timeout=-1 if fg else BUSY_WAIT):
        raise AIError("The AI model on this PC was busy for too long, so this was skipped.")
    try:
        yield
    finally:
        _ollama_lock.release()


def strip_thinking(text):
    """Thinking models write their reasoning in <think> tags first; only the answer is wanted.
    If the reasoning never finished (it ran out of room), there is no answer."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = text.split("</think>")[-1]
    if "<think>" in text:
        text = text.split("<think>")[0]
    return text.strip()


def _shrink(jpg, width=OLLAMA_IMAGE_WIDTH):
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        if img is None or img.shape[1] <= width:
            return jpg
        h = round(img.shape[0] * width / img.shape[1])
        ok, buf = cv2.imencode(".jpg", cv2.resize(img, (width, h), interpolation=cv2.INTER_AREA),
                               [cv2.IMWRITE_JPEG_QUALITY, 85])
        return buf.tobytes() if ok else jpg
    except Exception:
        return jpg


class AIError(Exception):
    """A problem worth showing to the person, in plain words.

    `busy` marks problems another AI source might not have: out of free requests, the service
    down or slow, or not reachable. chat() then tries the source's backup, if it has one."""

    def __init__(self, msg, busy=False):
        super().__init__(msg)
        self.busy = busy


def _agent():
    try:
        from . import __version__ as v
    except Exception:
        v = "dev"
    return f"ASD-Home-Security/{v}"


# Some services sit behind Cloudflare, which turns away Python's own "Python-urllib" name with a
# 403 "error code: 1010" before the request reaches the service (Groq does). So say who we are.
def _headers(extra):
    return {"User-Agent": _agent(), "Accept": "application/json", **extra}


def _post(url, body, headers, timeout=TIMEOUT):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers=_headers({"Content-Type": "application/json", **headers}))
    return _send(req, timeout)


def _get(url, headers, timeout=20):
    return _send(urllib.request.Request(url, headers=_headers(headers)), timeout)


def _send(req, timeout):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(text)
            err = j.get("error")
            msg = (err.get("message") if isinstance(err, dict) else err) or j.get("message") or text
        except ValueError:
            msg = text
        if e.code == 403 and ("1010" in str(msg) or "1020" in str(msg) or "cloudflare" in str(msg).lower()):
            raise AIError(f"The service's firewall (Cloudflare) turned the request away ({e.code}: {str(msg)[:80]}). "
                          "This isn't your key. Try again after updating the app; if it keeps happening, "
                          "the service may be blocking your internet connection.")
        if e.code in (401, 403):
            raise AIError(f"The AI service didn't accept the API key ({e.code}): {str(msg)[:200]}")
        if e.code == 404:
            raise AIError(f"Not found (404). Check the model name and address: {str(msg)[:200]}")
        if e.code == 429:
            raise AIError("The AI service says too many requests, or the free allowance for today is used "
                          f"up (429). Try again later, or give this source a backup. {str(msg)[:160]}", busy=True)
        raise AIError(f"The AI service returned an error ({e.code}): {str(msg)[:300]}", busy=e.code >= 500)
    except urllib.error.URLError as e:
        raise AIError(f"Couldn't reach the AI service at {req.full_url.split('?')[0]}: {e.reason}", busy=True)
    except (TimeoutError, OSError) as e:
        raise AIError(f"The AI service didn't answer in time: {e}", busy=True)
    except ValueError:
        raise AIError("The AI service sent back something that wasn't JSON. Check the address.")


def _base(src):
    kind = src.get("kind")
    if kind not in KINDS:
        raise AIError(f"Unknown kind of AI source: {kind}")
    url = (src.get("base_url") or KINDS[kind]["base_url"]).strip().rstrip("/")
    if not re.match(r"^https?://", url):
        raise AIError("The address must start with http:// or https://")
    return kind, url


def _key(src):
    key = (src.get("api_key") or "").strip()
    if not key and KINDS.get(src.get("kind"), {}).get("needs_key"):
        raise AIError(f"Add an API key for {src.get('name') or src.get('kind')} in the AI tab first.")
    return key


def list_models(src):
    """Returns the model names the source offers, newest services first where possible."""
    kind, url = _base(src)
    key = _key(src)
    if kind == "anthropic":
        j = _get(url + "/v1/models?limit=100", {"x-api-key": key, "anthropic-version": "2023-06-01"})
        return [m["id"] for m in j.get("data", []) if m.get("id")]
    if kind == "gemini":
        j = _get(url + "/models?pageSize=200", {"x-goog-api-key": key})
        return [m["name"].split("/", 1)[-1] for m in j.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]
    if kind == "ollama":
        j = _get(url + "/api/tags", {})
        return [m["name"] for m in j.get("models", [])]
    auth = {"Authorization": f"Bearer {key}"} if key else {}
    if KINDS[kind].get("models_url"):          # GitHub Models keeps its list somewhere else
        j = _get(KINDS[kind]["models_url"], auth)
        rows = j if isinstance(j, list) else j.get("data") or j.get("models") or []
        return sorted(m["id"] for m in rows if isinstance(m, dict) and m.get("id")
                      and "text" in (m.get("supported_output_modalities") or ["text"]))
    j = _get(url + "/models", auth)
    ids = sorted(m["id"] for m in j.get("data", []) if m.get("id"))
    if KINDS[kind].get("only_free"):           # OpenRouter: the free ones first
        ids = [i for i in ids if i.endswith(":free") or i == "openrouter/free"] + \
              [i for i in ids if not (i.endswith(":free") or i == "openrouter/free")]
    return ids


def _natural(name):
    """Sort key that puts gemini-3.5 after gemini-2.5 and qwen3.8 after qwen3.6."""
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)]


def pick_model(kind, models):
    """The model to use when the person left Model blank: the first "prefer" pattern that matches,
    newest version first. None if nothing fits."""
    k = KINDS.get(kind, {})
    avoid = [re.compile(a, re.I) for a in k.get("avoid", [])]
    ok = [m for m in models if not any(a.search(m) for a in avoid)]
    for pat in k.get("prefer", []):
        rx = re.compile(pat, re.I)
        hits = sorted((m for m in ok if rx.search(m)), key=_natural, reverse=True)
        if hits:
            return hits[0]
    return None


_auto = {}          # (kind, base_url, key end) -> (time, model)
AUTO_KEEP = 6 * 3600


def auto_model(src, refresh=False):
    """Chooses a model for a source with Model left blank, from the service's own list, and
    remembers it for a few hours. Free model names change often, so this keeps working."""
    kind, url = _base(src)
    cache_key = (kind, url, (src.get("api_key") or "")[-6:])
    hit = _auto.get(cache_key)
    if hit and not refresh and time.time() - hit[0] < AUTO_KEEP:
        return hit[1]
    try:
        model = pick_model(kind, list_models(src))
    except AIError as e:
        raise AIError(f"Couldn't choose a model for {src.get('name') or kind} automatically: {e}", busy=e.busy)
    if not model:
        raise AIError(f"Couldn't find a suitable model at {src.get('name') or kind}. Click Load models "
                      "and pick one.")
    _auto[cache_key] = (time.time(), model)
    return model


_retired = {}       # (kind, model) -> the model used instead, after the service said it's gone (404)


def resolve_model(src, model=None):
    kind, _ = _base(src)
    model = (model or src.get("model") or KINDS[kind]["model"] or "").strip()
    if not model and KINDS[kind].get("prefer"):
        model = auto_model(src)
    return _retired.get((kind, model), model)


def _gone(e):
    """True if the service said the model doesn't exist (any more)."""
    t = str(e).lower()
    return "404" in t or "no longer available" in t or "not found" in t or "does not exist" in t


def is_free(src, model=""):
    """True if answers from this source cost nothing: a free-plan service (unless the person
    ticked that they pay), or an OpenRouter :free model."""
    if src.get("kind") in FREE_KINDS and not src.get("paid"):
        return True
    return (model or "").endswith(":free") or model == "openrouter/free"


_sources = None     # set by the AI runner: a function returning the list of AI sources


def set_source_list(fn):
    global _sources
    _sources = fn


def _backup_of(src, tried):
    bid = src.get("backup") or ""
    if not bid or bid in tried or not _sources:
        return None
    try:
        return next((s for s in _sources() if s.get("id") == bid), None)
    except Exception:
        return None


def chat(src, system, prompt, images=(), model=None, max_tokens=800, timeout=None, purpose=None, options=None):
    """Sends one question, with optional JPEG pictures (bytes), and returns the reply text.

    `purpose` names the feature asking (for Settings > AI usage and cost). `options` are extra
    Ollama options (such as a bigger num_ctx for long prompts); other services ignore them."""
    return _chat_with_backup(src, system, prompt, images, model, max_tokens, timeout, purpose, options,
                             tried=set())


def _chat_with_backup(src, system, prompt, images, model, max_tokens, timeout, purpose, options, tried):
    tried.add(src.get("id") or id(src))
    try:
        return _chat_counted(src, system, prompt, images, model, max_tokens, timeout, purpose, options)
    except AIError as e:
        backup = _backup_of(src, tried) if e.busy else None
        if not backup:
            raise
        log.info("%s couldn't answer (%s); trying its backup %s", src.get("name"), e, backup.get("name"))
        # The model belonged to the first source, so the backup uses its own.
        return _chat_with_backup(backup, system, prompt, images, None, max_tokens, timeout, purpose, options, tried)


def _chat_counted(src, system, prompt, images, model, max_tokens, timeout, purpose, options):
    kind, _ = _base(src)
    model = resolve_model(src, model)
    replies = []
    try:
        text = _chat(src, system, prompt, images, model, max_tokens, timeout, replies, options)
    except AIError as e:
        # Services retire model names every few months (gemini-2.0-flash went in 2026). When the one
        # asked for is gone, choose a current one from the service's own list and carry on.
        if not (_gone(e) and KINDS[kind].get("prefer")):
            raise
        _auto.clear()
        new = auto_model(src, refresh=True)
        if not new or new == model:
            raise
        log.warning("%s: model %s is no longer available, using %s instead", src.get("name") or kind, model, new)
        _retired[(kind, model)] = new
        model = new
        replies.clear()
        text = _chat(src, system, prompt, images, model, max_tokens, timeout, replies, options)
    try:
        from . import ai_usage
        tin, tout = ai_usage.tokens_from_reply(kind, replies[0] if replies else {})
        est = tin is None
        if est:
            tin = ai_usage.estimate(system, prompt, images=len([i for i in images if i]))
            tout = ai_usage.estimate(text)
        ai_usage.record(src, model, purpose or "Other", tin, tout, estimated=est)
    except Exception as e:      # counting must never stop an answer
        log.debug("Couldn't count AI usage: %s", e)
    return text


def _chat(src, system, prompt, images, model, max_tokens, timeout, replies, options=None):
    kind, url = _base(src)
    key = _key(src)
    model = (model or "").strip()
    if not model:
        raise AIError("Choose a model for this AI source first.")
    pics = [base64.b64encode(i).decode() for i in images if i]

    if kind == "anthropic":
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": p}}
                   for p in pics] + [{"type": "text", "text": prompt}]
        body = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": content}]}
        if system:
            body["system"] = system
        j = _post(url + "/v1/messages", body, {"x-api-key": key, "anthropic-version": "2023-06-01"})
        replies.append(j)
        return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text").strip()

    if kind == "gemini":
        parts = [{"inline_data": {"mime_type": "image/jpeg", "data": p}} for p in pics] + [{"text": prompt}]
        # Newer Gemini models think before answering, and the thinking comes out of the same
        # allowance, so leave room for it or short answers come back empty.
        body = {"contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"maxOutputTokens": max_tokens + 1024}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        j = _post(f"{url}/models/{urllib.parse.quote(model)}:generateContent", body,
                  {"x-goog-api-key": key}, timeout=timeout or TIMEOUT)
        replies.append(j)
        cands = j.get("candidates") or []
        if not cands:
            reason = (j.get("promptFeedback") or {}).get("blockReason")
            raise AIError(f"Gemini gave no answer{f' ({reason})' if reason else ''}.")
        return "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", [])
                       if not p.get("thought")).strip()

    if kind == "ollama":
        if pics:
            pics = [base64.b64encode(_shrink(i)).decode() for i in images if i]
        msgs = []
        if system:
            msgs.append({"role": "system", "content": system})
        msg = {"role": "user", "content": prompt}
        if pics:
            msg["images"] = pics
        msgs.append(msg)
        with ollama_turn():
            j = _post(url + "/api/chat", {"model": model, "messages": msgs, "stream": False, "keep_alive": "30m",
                                          "options": {**(options or {}), "num_predict": max_tokens}}, {},
                      timeout=timeout or 300)
        replies.append(j)
        return strip_thinking((j.get("message") or {}).get("content", ""))

    # OpenAI and everything compatible with it.
    content = [{"type": "text", "text": prompt}] + [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + p}} for p in pics]
    msgs = ([{"role": "system", "content": system}] if system else []) + [
        {"role": "user", "content": content if pics else prompt}]
    # Free services often serve "reasoning" models whose thinking counts towards max_tokens.
    room = max_tokens + (1024 if kind in FREE_KINDS else 0)
    j = _post(url + "/chat/completions", {"model": model, "messages": msgs, "max_tokens": room},
              {"Authorization": f"Bearer {key}"} if key else {}, timeout=timeout or TIMEOUT)
    replies.append(j)
    choices = j.get("choices") or []
    if not choices:
        raise AIError("The AI service gave no answer.")
    c = choices[0].get("message", {}).get("content")
    if isinstance(c, list):
        c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
    return strip_thinking(c or "")


def parse_json(text):
    """Pulls the first JSON object out of a reply, even if it's wrapped in ``` fences or prose."""
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [m.group(1)] if m else []
    start = text.find("{")
    if start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidates.append(text[start:i + 1])
                    break
    for c in candidates:
        try:
            v = json.loads(c)
            if isinstance(v, dict):
                return v
        except ValueError:
            continue
    return None
