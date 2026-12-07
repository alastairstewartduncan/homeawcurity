"""Checks for the local AI model option (Ollama on this PC), against a pretend Ollama."""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import localai  # noqa: E402
from test_ai import make_hub  # noqa: E402


class FakeOllama:
    def __init__(self):
        self.models = []
        self.reply = "<think>hmm</think>Hello there"
        self.chats = []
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

            def do_GET(self):
                if self.path == "/api/version":
                    return self._json({"version": "0.13.0"})
                if self.path == "/api/tags":
                    return self._json({"models": [{"name": m} for m in fake.models]})
                self._json({"error": "nope"}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/pull":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    for line in ({"status": "pulling manifest"},
                                 {"status": "pulling abc", "digest": "abc", "total": 100, "completed": 50},
                                 {"status": "pulling abc", "digest": "abc", "total": 100, "completed": 100},
                                 {"status": "success"}):
                        self.wfile.write((json.dumps(line) + "\n").encode())
                    fake.models.append(body["model"])
                    return
                if self.path == "/api/chat":
                    fake.chats.append(body)
                    return self._json({"message": {"content": fake.reply}})
                self._json({"error": "nope"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ollama():
    f = FakeOllama()
    yield f
    f.close()


def test_helpers():
    assert localai.strip_thinking("<think>a\nb</think>\nHi") == "Hi"
    assert localai.suggest({"vram_gb": 6}) == localai.suggest(None) == "qwen3-vl:4b-instruct"
    assert localai.suggest({"vram_gb": 12}) == "qwen3-vl:8b-instruct"
    assert localai.clean_settings({"model": "bad model!"})["model"] == "qwen3-vl:8b-instruct"
    assert localai.thinks("qwen3-vl:8b") and localai.thinks("qwen3-vl:4b-thinking")
    assert not localai.thinks("qwen3-vl:8b-instruct") and not localai.thinks("gemma3:4b")
    assert localai.strip_thinking("<think>still going") == ""
    assert localai.strip_thinking("<think>a</think> Hi") == "Hi"
    assert localai.clean_settings({"base_url": "ftp://x"})["base_url"] == ""


def test_local_ai_end_to_end(tmp_path, ollama):
    from fastapi.testclient import TestClient

    from camhub.server import create_app

    hub, cfg_path = make_hub(tmp_path)
    hub.localai = localai.LocalAI(hub)
    client = TestClient(create_app(hub))
    assert client.post("/api/login", json={"password": "pw123456"}).status_code == 200

    # Ollama not running at the address: plain advice, nothing crashes.
    client.put("/api/ai/local", json={"base_url": "http://127.0.0.1:9"})
    st = client.get("/api/ai/local").json()
    assert not st["running"] and "ollama.com/download" in st["error"]
    assert st["settings"]["model"] == "qwen3-vl:8b-instruct" and not st["enabled"]

    client.put("/api/ai/local", json={"base_url": ollama.url})
    st = client.get("/api/ai/local").json()
    assert st["running"] and st["version"] == "0.13.0" and not st["model_ready"]

    # Download with progress, then it's ready.
    assert client.post("/api/ai/local/pull", json={}).status_code == 200
    for _ in range(50):
        if not hub.localai.pull["running"]:
            break
        time.sleep(0.05)
    assert hub.localai.pull["finished"] and hub.localai.pull["total"] == 100
    assert client.get("/api/ai/local").json()["model_ready"]

    # Turn it on: becomes the default AI source, with no key.
    st = client.put("/api/ai/local", json={"enabled": True, "assistant": True}).json()
    assert st["enabled"]
    cfg = json.loads(cfg_path.read_text())["ai"]
    assert cfg["default_source"] == "local-ai"
    src = cfg["sources"][0]
    assert src["kind"] == "ollama" and src["model"] == "qwen3-vl:8b-instruct" and src["base_url"] == ollama.url

    r = client.post("/api/ai/local/test").json()
    assert r["reply"] == "Hello there" and r["model"] == "qwen3-vl:8b-instruct"

    # Ask assistant answers are reworded by the model, from the app's own facts.
    ollama.reply = "Nobody came by today."
    r = client.post("/api/assistant/ask", json={"q": "who came today"}).json()
    assert r["answer"] == "Nobody came by today." and r["ai_model"] == "qwen3-vl:8b-instruct" and r["plain_answer"]
    assert "who came today" in ollama.chats[-1]["messages"][-1]["content"]

    # Model unreachable: the app's own answer is kept.
    ollama.close()
    r = client.post("/api/assistant/ask", json={"q": "who came today"}).json()
    assert r["answer"] and "ai_model" not in r and r["ai_error"]

    # Turn it off: source removed, assistant wording off.
    client.put("/api/ai/local", json={"enabled": False})
    cfg = json.loads(cfg_path.read_text())["ai"]
    assert not any(s["id"] == "local-ai" for s in cfg["sources"]) and cfg["default_source"] == ""
    assert cfg["local"]["assistant"] is False


def test_switches_to_an_installed_model_when_the_chosen_one_is_removed(tmp_path, ollama):
    url = ollama.url
    hub, _ = make_hub(tmp_path)
    la = localai.LocalAI(hub)
    la._gpu_checked = True
    la.save({"enabled": True, "base_url": url, "model": "qwen3-vl:8b"})
    ollama.models = ["qwen3-vl:4b-instruct"]
    st = la.status()
    assert st["switched"] == "qwen3-vl:4b-instruct" and st["model_ready"]
    assert la.source()["model"] == "qwen3-vl:4b-instruct"
    assert not st["advice"]  # the right model for a PC without a graphics card
