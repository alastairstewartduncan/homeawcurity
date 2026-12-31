"""Free AI services: Gemini key from AI Studio, Groq, OpenRouter and others. Model chosen
automatically, a backup source when the free allowance runs out, and usage counted as free."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import ai, ai_usage  # noqa: E402


class Fake:
    """Pretends to be Gemini and an OpenAI-style free service. Key "used-up" answers 429."""

    def __init__(self):
        self.requests = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _key(self):
                return self.headers.get("x-goog-api-key") or (self.headers.get("Authorization") or "")[7:]

            def _blocked(self):
                # Like Cloudflare in front of Groq: Python's default name is turned away.
                if (self.headers.get("User-Agent") or "").startswith("Python-urllib"):
                    data = b"error code: 1010"
                    self.send_response(403)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return True
                return False

            def do_GET(self):
                if self._blocked():
                    return
                fake.requests.append(("GET", self.path, self._key(), None))
                if self.path.startswith("/models?"):
                    names = ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.5-flash-lite",
                             "gemini-3.5-flash-image", "gemini-3.6-pro-preview"]
                    return self._json({"models": [{"name": "models/" + n,
                                                   "supportedGenerationMethods": ["generateContent"]} for n in names]})
                if self.path == "/models":
                    return self._json({"data": [{"id": i} for i in
                                                ["whisper-large-v3", "openai/gpt-oss-120b", "qwen/qwen3.6-27b",
                                                 "qwen/qwen3.8-27b", "meta/llama:free", "x/paid-model"]]})
                self._json({"error": "nope"}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self._blocked():
                    return
                fake.requests.append(("POST", self.path, self._key(), body))
                if self._key() == "used-up":
                    return self._json({"error": {"message": "Resource has been exhausted"}}, 429)
                if "gemini-2.0-flash:" in self.path:
                    return self._json({"error": {"message": "This model models/gemini-2.0-flash is no longer "
                                                            "available."}}, 404)
                if ":generateContent" in self.path:
                    return self._json({"candidates": [{"content": {"parts": [
                        {"text": "thinking about it", "thought": True}, {"text": "ready"}]}}],
                        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2}})
                if self.path == "/chat/completions":
                    return self._json({"choices": [{"message": {"content": "<think>hmm</think>ready"}}],
                                       "usage": {"prompt_tokens": 8, "completion_tokens": 3}})
                self._json({"error": "nope"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def fake():
    ai._auto.clear()
    f = Fake()
    yield f
    f.close()
    ai.set_source_list(None)


def test_pick_model_prefers_newest_free_friendly_model():
    assert ai.pick_model("gemini", ["gemini-2.5-pro", "gemini-2.5-flash-lite", "gemini-3.5-flash-lite",
                                    "gemini-3.5-flash"]) == "gemini-3.5-flash-lite"
    assert ai.pick_model("gemini", ["gemini-2.5-pro", "gemini-3.5-flash", "gemini-3.5-flash-image"]) == "gemini-3.5-flash"
    assert ai.pick_model("groq", ["whisper-large-v3", "qwen/qwen3.6-27b", "qwen/qwen3.8-27b"]) == "qwen/qwen3.8-27b"
    assert ai.pick_model("openrouter", ["a/paid", "meta/llama:free", "openrouter/free"]) == "openrouter/free"
    assert ai.pick_model("mistral", ["mistral-embed", "mistral-small-latest", "mistral-large-latest"]) == "mistral-small-latest"
    assert ai.pick_model("groq", ["whisper-large-v3"]) is None


def test_every_free_kind_has_what_the_ai_tab_shows():
    for k in ai.FREE_KINDS:
        v = ai.KINDS[k]
        assert v["key_url"].startswith("https://") and v["privacy"] and v["limits"] and v["blurb"], k
        assert v["prefer"], k


def test_gemini_blank_model_is_chosen_and_key_sent_in_header(fake):
    src = {"id": "g", "name": "Gemini", "kind": "gemini", "base_url": fake.url, "api_key": "AIzaGood"}
    assert ai.resolve_model(src) == "gemini-3.5-flash-lite"
    assert ai.chat(src, "sys", "hi", [b"\xff\xd8jpeg"]) == "ready"     # thought parts left out
    method, path, key, body = fake.requests[-1]
    assert path.startswith("/models/gemini-3.5-flash-lite:generateContent") and "key=" not in path
    assert key == "AIzaGood"
    assert body["generationConfig"]["maxOutputTokens"] > 800            # room for thinking


def test_openai_style_free_service_strips_thinking(fake):
    src = {"id": "q", "name": "Groq", "kind": "groq", "base_url": fake.url, "api_key": "gsk"}
    assert ai.chat(src, "", "hi") == "ready"
    assert fake.requests[-1][3]["model"] == "qwen/qwen3.8-27b"


def test_backup_answers_when_free_allowance_is_used_up(fake):
    first = {"id": "g", "name": "Gemini", "kind": "gemini", "base_url": fake.url, "api_key": "used-up",
             "model": "gemini-2.5-flash", "backup": "q"}
    second = {"id": "q", "name": "Groq", "kind": "groq", "base_url": fake.url, "api_key": "gsk", "backup": "g"}
    ai.set_source_list(lambda: [first, second])
    assert ai.chat(first, "", "hi", model="gemini-2.5-flash") == "ready"
    # The backup used its own model, not Gemini's.
    assert fake.requests[-1][3]["model"] == "qwen/qwen3.8-27b"
    # Both used up: the error says so (and the two backing each other up doesn't loop).
    second["api_key"] = "used-up"
    with pytest.raises(ai.AIError, match="429"):
        ai.chat(first, "", "hi")


def test_no_backup_without_one(fake):
    src = {"id": "g", "kind": "gemini", "base_url": fake.url, "api_key": "used-up", "model": "gemini-2.5-flash"}
    with pytest.raises(ai.AIError) as e:
        ai.chat(src, "", "hi")
    assert e.value.busy


def test_free_plan_usage_counts_as_free(fake, tmp_path):
    ai_usage.init(str(tmp_path))
    with ai_usage._lock:
        ai_usage._days.clear()
    src = {"id": "g", "kind": "gemini", "base_url": fake.url, "api_key": "AIzaGood", "model": "gemini-2.5-flash"}
    ai.chat(src, "", "hi", purpose="Testing")
    paid = dict(src, paid=True, model="gemini-2.5-pro")
    ai.chat(paid, "", "hi", purpose="Testing")
    s = ai_usage.summary({})
    assert s["free_today"] == {"gemini": 1}
    rows = {r["model"]: r for r in s["models"]}
    # One free answer and one paid one: only the paid one costs anything.
    assert rows["gemini-2.5-flash"]["free"] and rows["gemini-2.5-flash"]["cost"] == 0
    assert not rows["gemini-2.5-pro"]["free"] and rows["gemini-2.5-pro"]["cost"] > 0
    assert s["periods"]["today"]["cloud"] == 1
    assert ai.is_free({"kind": "openai_compatible"}, "meta/llama:free")
    assert not ai.is_free({"kind": "openai"}, "gpt-4o-mini")


def test_ai_tab_free_sources_backup_and_ask_ai(tmp_path, fake):
    from fastapi.testclient import TestClient

    from camhub.agent import Agent
    from camhub.server import create_app
    from test_ai import make_hub

    hub, cfg_path = make_hub(tmp_path)
    client = TestClient(create_app(hub))
    assert client.post("/api/login", json={"password": "pw123456"}).status_code == 200
    kinds = client.get("/api/ai").json()["kinds"]
    assert kinds["gemini"]["free"] and kinds["gemini"]["auto"] and "aistudio" in kinds["gemini"]["key_url"]
    assert kinds["cerebras"]["vision"] is False

    g = client.post("/api/ai/sources", json={"name": "Gemini", "kind": "gemini", "base_url": fake.url,
                                             "api_key": "AIzaGood"}).json()
    q = client.post("/api/ai/sources", json={"name": "Groq", "kind": "groq", "base_url": fake.url,
                                             "api_key": "gsk", "backup": g["id"]}).json()
    assert q["backup"] == g["id"]
    t = client.post("/api/ai/sources/test", json={"id": g["id"], "kind": "gemini", "base_url": fake.url}).json()
    assert t["model"] == "gemini-3.5-flash-lite" and t["auto"] and t["reply"] == "ready"

    # Ask AI can use a cloud source instead of the slow model on the PC.
    assert Agent(hub).source() is None
    assert client.post("/api/ai/ask-source", json={"source": g["id"]}).json()["ask_source"] == g["id"]
    assert Agent(hub).source()["id"] == g["id"]
    assert client.post("/api/ai/ask-source", json={"source": "nope"}).status_code == 400

    # Removing a source clears it as a backup and from Ask AI.
    client.delete("/api/ai/sources/" + g["id"])
    saved = json.loads(cfg_path.read_text())["ai"]
    assert saved["ask_source"] == "" and saved["sources"][0]["backup"] == ""


def test_retired_model_switches_to_a_current_one(fake):
    src = {"id": "g", "name": "Gemini", "kind": "gemini", "base_url": fake.url, "api_key": "AIzaGood",
           "model": "gemini-2.0-flash"}
    assert ai.chat(src, "", "hi") == "ready"
    assert fake.requests[-1][1].startswith("/models/gemini-3.5-flash-lite:")
    # Next time it goes straight to the current model.
    assert ai.resolve_model(src) == "gemini-3.5-flash-lite"
    ai._retired.clear()


def test_paid_services_pick_current_models():
    assert ai.pick_model("openai", ["gpt-4o-mini", "gpt-5-mini", "gpt-5.2-mini", "gpt-5.2-mini-tts", "gpt-5"]) == "gpt-5.2-mini"
    assert ai.pick_model("anthropic", ["claude-haiku-4-5", "claude-haiku-5-5", "claude-opus-5-5"]) == "claude-haiku-5-5"


def test_firewall_block_is_not_blamed_on_the_key(fake, monkeypatch):
    src = {"id": "q", "name": "Groq", "kind": "groq", "base_url": fake.url, "api_key": "gsk"}
    assert ai.chat(src, "", "hi") == "ready"             # our own User-Agent gets through
    monkeypatch.setattr(ai, "_agent", lambda: "Python-urllib/3.13")
    ai._auto.clear()
    with pytest.raises(ai.AIError) as e:
        ai.chat(dict(src, model="qwen/qwen3.8-27b"), "", "hi")
    assert "Cloudflare" in str(e.value) and "isn't your key" in str(e.value)


def test_github_models_says_it_was_shut_down_and_the_backup_answers(fake):
    old = {"id": "h", "name": "GitHub Models", "kind": "github", "api_key": "github_pat_x", "backup": "q"}
    groq = {"id": "q", "name": "Groq", "kind": "groq", "base_url": fake.url, "api_key": "gsk"}
    assert "github" not in ai.FREE_KINDS and ai.KINDS["github"]["retired"]
    for call in (ai.list_models, ai.resolve_model, lambda s: ai.chat(s, "", "hi")):
        with pytest.raises(ai.AIError, match="shut down GitHub Models"):
            call(dict(old, backup=""))
    ai.set_source_list(lambda: [old, groq])
    assert ai.chat(old, "", "hi") == "ready"
