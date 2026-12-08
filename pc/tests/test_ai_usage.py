"""Checks for Settings > AI usage and cost: token counting, prices and the totals."""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import ai, ai_usage  # noqa: E402


def fresh(tmp_path):
    ai_usage._days.clear()
    ai_usage._path = None
    ai_usage.init(str(tmp_path))


def test_tokens_from_each_service():
    assert ai_usage.tokens_from_reply("anthropic", {"usage": {"input_tokens": 10, "cache_read_input_tokens": 5,
                                                              "output_tokens": 7}}) == (15, 7)
    assert ai_usage.tokens_from_reply("gemini", {"usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 4,
                                                                   "thoughtsTokenCount": 2}}) == (3, 6)
    assert ai_usage.tokens_from_reply("ollama", {"prompt_eval_count": 100, "eval_count": 20}) == (100, 20)
    assert ai_usage.tokens_from_reply("openai", {"usage": {"prompt_tokens": 8, "completion_tokens": 2}}) == (8, 2)
    assert ai_usage.tokens_from_reply("openai", {}) == (None, None)


def test_prices():
    assert ai_usage.price_for("claude-haiku-5-5", False) == (0.10, 0.50)
    assert ai_usage.price_for("claude-opus-5-5", False) == (4.00, 20.00)
    assert ai_usage.price_for("gpt-4o-mini-2024-07-18", False) == (0.15, 0.60)   # longest prefix wins
    assert ai_usage.price_for("anthropic/claude-sonnet-5-5", False) == (2.00, 10.00)
    assert ai_usage.price_for("qwen3-vl:4b-instruct", True) == (0.0, 0.0)
    assert ai_usage.price_for("mystery-model", False) is None
    assert ai_usage.price_for("mystery-model", False, {"mystery-model": [1, 2]}) == (1.0, 2.0)
    assert ai_usage.is_local({"kind": "openai_compatible", "base_url": "http://localhost:1234/v1"})
    assert not ai_usage.is_local({"kind": "openai_compatible", "base_url": "https://openrouter.ai/api/v1"})


def test_chat_records_reported_and_estimated_tokens(tmp_path, monkeypatch):
    fresh(tmp_path)

    def fake_post(url, body, headers, timeout=90):
        if "/v1/messages" in url:
            return {"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 1000, "output_tokens": 200}}
        return {"choices": [{"message": {"content": "x" * 400}}]}     # no usage given: estimated

    monkeypatch.setattr(ai, "_post", fake_post)
    ai.chat({"kind": "anthropic", "api_key": "k", "model": "claude-haiku-5-5"}, "sys", "q", purpose="Agents")
    ai.chat({"kind": "openai", "api_key": "k", "model": "gpt-4o-mini"}, "", "y" * 40, purpose="Ask AI")
    s = ai_usage.summary()
    today = s["periods"]["today"]
    assert today["calls"] == 2
    assert today["in"] == 1000 + 10 and today["out"] == 200 + 100
    assert today["est"] == 1
    expect = (1000 * 0.10 + 200 * 0.50 + 10 * 0.15 + 100 * 0.60) / 1e6
    assert abs(today["cost"] - expect) < 1e-12
    assert {f["feature"] for f in s["features"]} == {"Agents", "Ask AI"}
    assert s["models"][0]["model"] == "claude-haiku-5-5"      # dearest first
    assert s["daily"][-1]["calls"] == 2 and len(s["daily"]) == 30


def test_saved_and_read_back(tmp_path):
    fresh(tmp_path)
    ai_usage.record({"kind": "ollama"}, "qwen3-vl:4b-instruct", "Ask AI", 500, 50)
    ai_usage.flush()
    data = json.load(open(tmp_path / "ai_usage.json"))
    assert list(data["days"].values())[0]
    ai_usage._days.clear()
    ai_usage._path = None
    ai_usage.init(str(tmp_path))
    s = ai_usage.summary()
    assert s["periods"]["all"]["in"] == 500
    assert s["periods"]["all"]["cost"] == 0
    assert s["known_models"][0]["local"] is True


def test_periods_and_settings(tmp_path):
    fresh(tmp_path)
    today = datetime.date.today()
    old = (today.replace(day=1) - datetime.timedelta(days=3)).isoformat()
    ai_usage._days[old] = {"anthropic|0|claude-opus-5-5|Agents": {"calls": 1, "in": 1_000_000, "out": 0, "est": 0}}
    s = ai_usage.summary()
    assert s["periods"]["last_month"]["cost"] == 4.0
    assert s["periods"]["month"]["cost"] == 0
    assert s["periods"]["all"]["cost"] == 4.0
    st = ai_usage.clean_settings({"prices": {"claude-opus-5-5": [1, 2], "bad": ["x", 1]}, "gbp_rate": 0.8,
                                  "monthly_budget": 5, "currency": "USD"})
    assert st == {"prices": {"claude-opus-5-5": [1.0, 2.0]}, "gbp_rate": 0.8, "monthly_budget": 5.0, "currency": "USD"}
    assert ai_usage.summary(st)["periods"]["all"]["cost"] == 1.0
