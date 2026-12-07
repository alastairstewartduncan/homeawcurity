"""Checks for the Ask AI security agent (agent.py), against a pretend Ollama that calls tools."""
import json
import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import agent as agentmod  # noqa: E402
from camhub import ai  # noqa: E402
from test_ai import make_hub  # noqa: E402
from test_localai import FakeOllama  # noqa: E402


def _client(tmp_path, ollama, assistant=True):
    from fastapi.testclient import TestClient

    from camhub.localai import LocalAI
    from camhub.server import create_app

    hub, _ = make_hub(tmp_path)
    hub.localai = LocalAI(hub)
    hub.localai._gpu_checked = True   # pretend: no graphics card
    hub.localai.save({"enabled": True, "base_url": ollama.url, "assistant": assistant})
    app = create_app(hub)
    client = TestClient(app)
    assert client.post("/api/login", json={"password": "pw123456"}).status_code == 200
    return hub, client


def _make_clip(hub, clip_id="front_20261207_140210"):
    base = hub.storage.clip_base(clip_id)
    os.makedirs(os.path.dirname(base), exist_ok=True)
    out = cv2.VideoWriter(base + ".mp4", cv2.VideoWriter_fourcc(*"mp4v"), 5, (320, 180))
    for i in range(10):
        out.write(np.full((180, 320, 3), i * 20, np.uint8))
    out.release()
    with open(base + ".json", "w") as f:
        json.dump({"start": "2026-12-07T14:02:10", "person": True, "caption": "A man at the door"}, f)
    return clip_id


def _wait(client, job):
    for _ in range(100):
        if job["done"]:
            return job
        time.sleep(0.05)
        job = client.get(f"/api/assistant/agent/{job['id']}").json()
    raise AssertionError("agent never finished")


def test_agent_uses_tools_and_cites_recordings(tmp_path, monkeypatch):
    ollama = FakeOllama()
    replies = [
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "list_recordings", "arguments": {"date": "2026-12-07", "only": "people"}}}]},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "watch_recording",
                          "arguments": {"clip": "front_20261207_140210", "question": "What is he carrying?"}}}]},
        {"role": "assistant", "content": "<think>ok</think>A man came at 14:02 carrying a box "
                                        "[clip:front_20261207_140210]."},
    ]
    vision = []

    real_post = ai._post

    def fake_post(url, body, headers, timeout=90):
        if url.endswith("/api/chat") and "tools" in body or (url.endswith("/api/chat") and body.get("options", {}).get("num_ctx")):
            assert body["options"]["num_ctx"] == agentmod.NUM_CTX
            return {"message": replies.pop(0)}
        if url.endswith("/api/chat"):
            vision.append(body)
            return {"message": {"content": "A man in a dark coat holding a brown box."}}
        return real_post(url, body, headers, timeout)

    monkeypatch.setattr(ai, "_post", fake_post)
    hub, client = _client(tmp_path, ollama)
    _make_clip(hub)
    state = client.get("/api/assistant").json()
    assert state["agent"]["on"] and state["agent"]["model"]
    job = client.post("/api/assistant/agent", json={"q": "What was the man at the door carrying?",
                                                    "history": [{"who": "me", "text": "hi"}]}).json()
    job = _wait(client, job)
    assert job["answer"] == "A man came at 14:02 carrying a box."
    assert [i["clip"] for i in job["items"]] == ["front_20261207_140210"]
    assert job["items"][0]["title"] == "A man at the door"
    tools = [s["tool"] for s in job["steps"] if s.get("tool")]
    assert tools == ["list_recordings", "watch_recording"]
    # The pictures went to the model, made small for a PC without a graphics card.
    assert vision and vision[0]["messages"][-1]["images"]


def test_agent_off_falls_back_to_rules(tmp_path):
    ollama = FakeOllama()
    hub, client = _client(tmp_path, ollama, assistant=False)
    assert client.get("/api/assistant").json()["agent"]["on"] is False
    job = _wait(client, client.post("/api/assistant/agent", json={"q": "Who came today?"}).json())
    assert job["answer"] and not job["error"]


def test_agent_error_falls_back(tmp_path, monkeypatch):
    ollama = FakeOllama()
    hub, client = _client(tmp_path, ollama)

    def boom(*a, **k):
        raise ai.AIError("Couldn't reach the AI service")

    monkeypatch.setattr(ai, "_post", boom)
    job = _wait(client, client.post("/api/assistant/agent", json={"q": "Who came today?"}).json())
    assert "app's own answer" in job["answer"]


def test_read_app_settings_help_are_safe(tmp_path):
    ollama = FakeOllama()
    hub, client = _client(tmp_path, ollama)
    ag = hub.agent
    pages = ag.read_app("")["pages"]
    assert "/api/assistant" in pages and not any(p.endswith((".jpg", ".mjpg")) or p == "/api/events" for p in pages)
    got = ag.read_app("/api/assistant")
    assert "suggestions" in got
    assert "error" in ag.read_app("/api/cameras/front/snapshot.jpg")
    assert "error" in ag.read_app("/etc/passwd")
    server = ag.call("app_settings", {"section": "server"})
    assert server["password_hash"] == "(hidden)" and server.get("secret") in (None, "(hidden)")
    assert "sections" in ag.call("app_settings", {})
    notes = ag.call("app_help", {"topic": "evening summary"})["notes"]
    assert notes[0]["feature"] == "assistant"
    assert agentmod.redact({"api_key": "x", "nested": [{"token": "y", "name": "z"}], "enabled": True}) == \
        {"api_key": "(hidden)", "nested": [{"token": "(hidden)", "name": "z"}], "enabled": True}


def test_text_protocol_for_other_models(tmp_path, monkeypatch):
    hub, _ = make_hub(tmp_path)
    ag = agentmod.Agent(hub)
    replies = ['{"tool": "app_settings", "args": {}}', '{"answer": "You have these sections."}']
    monkeypatch.setattr(ai, "chat", lambda *a, **k: replies.pop(0))
    monkeypatch.setattr(ag, "source", lambda: {"kind": "anthropic", "model": "m", "api_key": "k"})
    job = {"question": "What settings are there?", "steps": [], "started": time.time()}
    ag.run(job, [])
    assert job["answer"] == "You have these sections."
    assert [s["tool"] for s in job["steps"] if s.get("tool")] == ["app_settings"]


def test_foreground_holds_back_background_calls():
    import threading

    order = []
    with ai.foreground():
        t = threading.Thread(target=lambda: (ai.wait_for_foreground(5), order.append("background")))
        t.start()
        time.sleep(0.2)
        order.append("question")
    t.join(5)
    assert order == ["question", "background"]
