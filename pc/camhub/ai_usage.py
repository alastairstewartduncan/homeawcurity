"""Counts the tokens every AI question uses, and what they cost.

ai.chat() (and the Ask AI agent) call record() after each answer. Totals are kept per day, per
AI service + model + feature, in ai_usage.json next to config.json, so the Settings page can show
today, this month and so on without reading a long log. Cloud services report their own token
counts; when one doesn't, the count is estimated from the text (about 4 characters a token).

Prices are US dollars per million tokens, because that's how the AI services bill. The list below
is a starting point: the person can change any price, or add one for a model we don't know, in
Settings > AI usage and cost. Models that run on this PC (Ollama, LM Studio on localhost) are free, and so are services used on
their free plan (Gemini, Groq, OpenRouter :free models and others in ai.FREE_KINDS).
"""
import calendar
import datetime
import json
import logging
import os
import re
import threading
import time

log = logging.getLogger("camhub.ai_usage")

# Model name prefix -> (input $, output $) per million tokens. Longest matching prefix wins.
PRICES = {
    # Anthropic
    "claude-fable-5-2": (8.00, 40.00), "claude-fable-5-1": (10.00, 50.00), "claude-fable-5": (10.00, 50.00),
    "claude-opus-5-5": (4.00, 20.00), "claude-opus-5": (5.00, 25.00), "claude-opus-4": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00), "claude-sonnet-4": (3.00, 15.00),
    "claude-haiku-5-5": (0.10, 0.50), "claude-haiku-4": (1.00, 5.00), "claude-3-5-haiku": (0.80, 4.00),
    # OpenAI
    "gpt-4o-mini": (0.15, 0.60), "gpt-4o": (2.50, 10.00),
    "gpt-4.1-nano": (0.10, 0.40), "gpt-4.1-mini": (0.40, 1.60), "gpt-4.1": (2.00, 8.00),
    "gpt-5-nano": (0.05, 0.40), "gpt-5-mini": (0.25, 2.00), "gpt-5": (1.25, 10.00),
    "o4-mini": (1.10, 4.40), "o3": (2.00, 8.00),
    # Google Gemini
    "gemini-2.0-flash-lite": (0.075, 0.30), "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-flash-lite": (0.10, 0.40), "gemini-2.5-flash": (0.30, 2.50), "gemini-2.5-pro": (1.25, 10.00),
}

KEEP_DAYS = 400
CHARS_PER_TOKEN = 4
IMAGE_TOKENS = 1000      # rough cost of one picture when a service doesn't say

_lock = threading.Lock()
_path = None
_days = {}               # "YYYY-MM-DD" -> {"kind|model|feature": {"calls", "in", "out", "est"}}
_dirty_since = 0.0
_saver_on = False


def init(folder):
    """Where to keep ai_usage.json. Called once the app knows its config folder."""
    global _path, _days
    path = os.path.join(folder, "ai_usage.json")
    with _lock:
        if _path == path:
            return
        _path = path
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            loaded = data.get("days") if isinstance(data, dict) else None
            if isinstance(loaded, dict):
                for day, rows in loaded.items():
                    mine = _days.setdefault(day, {})
                    for k, v in (rows or {}).items():
                        _add(mine, k, v.get("calls", 0), v.get("in", 0), v.get("out", 0), v.get("est", 0))
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("Couldn't read %s: %s", path, e)
    global _saver_on
    if not _saver_on:
        _saver_on = True
        threading.Thread(target=_saver, name="ai-usage-saver", daemon=True).start()


def _saver():
    while True:
        time.sleep(30)
        flush()


def _add(rows, key, calls, tin, tout, est):
    r = rows.setdefault(key, {"calls": 0, "in": 0, "out": 0, "est": 0})
    r["calls"] += int(calls or 0)
    r["in"] += int(tin or 0)
    r["out"] += int(tout or 0)
    r["est"] += int(est or 0)


def _save_locked():
    global _dirty_since
    if not _path:
        return
    cutoff = (datetime.date.today() - datetime.timedelta(days=KEEP_DAYS)).isoformat()
    for day in [d for d in _days if d < cutoff]:
        del _days[day]
    tmp = _path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"days": _days}, f, separators=(",", ":"))
        os.replace(tmp, _path)
        _dirty_since = 0.0
    except OSError as e:
        log.warning("Couldn't save AI usage: %s", e)


def estimate(*texts, images=0):
    return sum(len(t or "") for t in texts) // CHARS_PER_TOKEN + IMAGE_TOKENS * int(images or 0)


def tokens_from_reply(kind, j):
    """(input, output) tokens a service reported in its reply, or (None, None)."""
    try:
        if kind == "anthropic":
            u = j.get("usage") or {}
            if "input_tokens" not in u:
                return None, None
            tin = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
            return tin, u.get("output_tokens", 0)
        if kind == "gemini":
            u = j.get("usageMetadata") or {}
            if "promptTokenCount" not in u:
                return None, None
            return u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)
        if kind == "ollama":
            if "prompt_eval_count" not in j and "eval_count" not in j:
                return None, None
            return j.get("prompt_eval_count", 0), j.get("eval_count", 0)
        u = j.get("usage") or {}
        if "prompt_tokens" not in u:
            return None, None
        return u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
    except AttributeError:
        return None, None


def record(src, model, feature, tin, tout, estimated=False):
    """Adds one AI answer to today's totals."""
    global _dirty_since
    kind = src.get("kind") or "?"
    # 1 = on this PC, 2 = a service's free plan, 0 = paid cloud. All but 0 cost nothing.
    local = 1 if is_local(src) else (2 if _free(src, model) else 0)
    key = f"{kind}|{local}|{model or '?'}|{feature or 'Other'}"
    day = datetime.date.today().isoformat()
    with _lock:
        _add(_days.setdefault(day, {}), key, 1, tin, tout, 1 if estimated else 0)
        # Written by the saver thread within 30 seconds, so a busy agent doesn't write for every answer.
        if not _dirty_since:
            _dirty_since = time.time()


def flush():
    with _lock:
        if _dirty_since:
            _save_locked()


def _free(src, model):
    try:
        from . import ai
        return ai.is_free(src, model)
    except Exception:
        return False


def is_local(src):
    kind = src.get("kind")
    if kind == "ollama":
        return True
    if kind == "openai_compatible":
        url = (src.get("base_url") or "").lower()
        return bool(re.match(r"^https?://(localhost|127\.|192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1)", url))
    return False


def price_for(model, local, overrides=None):
    """(input $, output $) per million tokens, or None if we don't know this model's price."""
    overrides = overrides or {}
    if model in overrides:
        p = overrides[model]
        try:
            return float(p[0]), float(p[1])
        except (TypeError, ValueError, IndexError):
            pass
    if local:
        return 0.0, 0.0
    name = (model or "").lower().split("/")[-1]      # OpenRouter names look like anthropic/claude-...
    best = None
    for prefix, p in PRICES.items():
        if name.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
            best = (prefix, p)
    return best[1] if best else None


def clean_settings(b, old=None):
    out = dict(old or {})
    if "prices" in b and isinstance(b["prices"], dict):
        prices = {}
        for model, p in b["prices"].items():
            if p in (None, "", []):
                continue
            try:
                pin, pout = float(p[0]), float(p[1])
            except (TypeError, ValueError, IndexError):
                continue
            if 0 <= pin < 10000 and 0 <= pout < 10000:
                prices[str(model)[:120]] = [pin, pout]
        out["prices"] = prices
    for k, lo, hi in (("gbp_rate", 0.01, 10), ("monthly_budget", 0, 100000)):
        if k in b:
            try:
                v = float(b[k])
                if lo <= v <= hi:
                    out[k] = v
            except (TypeError, ValueError):
                pass
    if b.get("currency") in ("USD", "GBP"):
        out["currency"] = b["currency"]
    return out


def summary(settings=None):
    """Everything the Settings card shows. Costs are in dollars; the page converts to pounds."""
    settings = settings or {}
    overrides = settings.get("prices") or {}
    today = datetime.date.today()
    month = today.strftime("%Y-%m")
    last_month = (today.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")
    week_start = (today - datetime.timedelta(days=6)).isoformat()
    with _lock:
        days = {d: {k: dict(v) for k, v in rows.items()} for d, rows in _days.items()}

    def blank():
        return {"calls": 0, "in": 0, "out": 0, "cost": 0.0, "unpriced": 0, "est": 0, "cloud": 0}

    periods = {p: blank() for p in ("today", "week", "month", "last_month", "all")}
    daily = {(today - datetime.timedelta(days=i)).isoformat(): blank() for i in range(29, -1, -1)}
    models, features = {}, {}
    seen_models = {}
    free_today = {}         # service kind -> requests on its free plan today, to compare with its daily limit
    for day, rows in days.items():
        for key, r in rows.items():
            parts = key.split("|")
            if len(parts) != 4:
                continue
            kind, local, model, feature = parts[0], parts[1] == "1", parts[2], parts[3]
            free = parts[1] == "2"
            price = price_for(model, local or free, overrides)
            cost = (r["in"] * price[0] + r["out"] * price[1]) / 1e6 if price else 0.0
            seen_models[model] = {"model": model, "kind": kind, "local": local, "free": free,
                                  "price": list(price) if price else None,
                                  "custom": model in overrides}
            hits = ["all"]
            if day == today.isoformat():
                hits.append("today")
                if free:
                    free_today[kind] = free_today.get(kind, 0) + r["calls"]
            if day >= week_start:
                hits.append("week")
            if day.startswith(month):
                hits.append("month")
            if day.startswith(last_month):
                hits.append("last_month")
            targets = [periods[h] for h in hits]
            if day in daily:
                targets.append(daily[day])
            if day.startswith(month):
                targets.append(models.setdefault(model, dict(blank(), model=model, kind=kind, local=local,
                                                             free=free)))
                targets.append(features.setdefault(feature, dict(blank(), feature=feature)))
            for t in targets:
                t["calls"] += r["calls"]
                t["in"] += r["in"]
                t["out"] += r["out"]
                t["cost"] += cost
                t["est"] += r.get("est", 0)
                if not local and not free:
                    t["cloud"] += r["calls"]
                if not price:
                    t["unpriced"] += r["calls"]
    # A rough guess at the whole month from the days so far.
    days_in = today.day
    month_len = calendar.monthrange(today.year, today.month)[1]
    forecast = periods["month"]["cost"] / days_in * month_len if days_in else 0.0
    return {
        "periods": periods,
        "daily": [dict(v, day=k) for k, v in daily.items()],
        "models": sorted(models.values(), key=lambda m: (-m["cost"], -(m["in"] + m["out"]))),
        "features": sorted(features.values(), key=lambda m: (-m["cost"], -(m["in"] + m["out"]))),
        "known_models": sorted(seen_models.values(), key=lambda m: (m["local"], m["model"])),
        "forecast": forecast,
        "free_today": free_today,
        "settings": {"prices": overrides, "gbp_rate": settings.get("gbp_rate", 0.79),
                     "monthly_budget": settings.get("monthly_budget", 0),
                     "currency": settings.get("currency", "GBP")},
    }
