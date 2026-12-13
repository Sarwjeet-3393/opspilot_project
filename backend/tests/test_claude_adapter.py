"""The Claude adapter is exercised against a stub client (no network, no API key needed)."""
import json
from types import SimpleNamespace

import pytest

from backend.app.config import Settings
from backend.app.llm.claude import ClaudeModel, ModelRefusal, build_request
from backend.app.llm.gateway import LLMGateway, cost_usd


class StubMessages:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.response


def response(data, stop_reason="end_turn"):
    return SimpleNamespace(stop_reason=stop_reason, model="claude-haiku-5-5",
                           content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=json.dumps(data))],
                           usage=SimpleNamespace(input_tokens=1200, output_tokens=80, cache_read_input_tokens=1000, cache_creation_input_tokens=0))


def stub_client(resp):
    messages, beta = StubMessages(resp), StubMessages(resp)
    return SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=beta)), messages, beta


def test_fast_tier_request_shape():
    request = build_request("extract_constraints", {"text": "Allow calls until 9 PM for VIP accounts."}, "claude-haiku-5-5")
    assert request["model"] == "claude-haiku-5-5"
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert request["output_config"]["effort"] == "low"
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "<case_data>" in request["messages"][0]["content"]
    assert "fallbacks" not in request


def test_reasoning_tier_uses_server_side_fallbacks():
    request = build_request("propose_fix", {"files": {}}, "claude-opus-5-5")
    assert request["fallbacks"] == "default"
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    assert request["output_config"]["effort"] == "high"


def test_adapter_parses_structured_output_and_usage():
    client, messages, _ = stub_client(response({"intent": "confirm_resolved"}))
    data, usage = ClaudeModel(client).run("interpret_reply", {"text": "yes fixed"}, "claude-haiku-5-5")
    assert data == {"intent": "confirm_resolved"}
    assert usage["tokens_in"] == 2200 and usage["cache_read_tokens"] == 1000
    assert len(messages.requests) == 1


def test_refusals_are_surfaced_not_parsed():
    client, _, _ = stub_client(response({}, stop_reason="refusal"))
    with pytest.raises(ModelRefusal):
        ClaudeModel(client).run("interpret_reply", {"text": "x"}, "claude-haiku-5-5")


def test_gateway_records_cost_and_writes_cassettes(tmp_path):
    client, _, _ = stub_client(response({"intent": "still_broken"}))
    events = []
    gateway = LLMGateway("record", lambda case_id, payload: events.append(payload), lambda case_id: 0.0, 0.5,
                         claude=ClaudeModel(client), cassettes_dir=tmp_path)
    out = gateway.run("interpret_reply", {"text": "still wrong"}, "CASE-001")
    assert out.intent == "still_broken"
    assert events[0]["cost_usd"] == cost_usd("claude-haiku-5-5", 2200, 80, 1000) > 0
    assert len(list(tmp_path.glob("interpret_reply-*.json"))) == 1
    replay = LLMGateway("replay", lambda case_id, payload: events.append(payload), lambda case_id: 0.0, 0.5, cassettes_dir=tmp_path)
    assert replay.run("interpret_reply", {"text": "still wrong"}, "CASE-001").intent == "still_broken"
    assert events[-1]["cost_usd"] == 0.0


def test_budget_cap_stops_live_calls(tmp_path):
    from backend.app.llm.gateway import BudgetExceeded
    client, _, _ = stub_client(response({"intent": "other"}))
    gateway = LLMGateway("live", lambda *_: None, lambda case_id: 0.51, Settings().case_budget_usd, claude=ClaudeModel(client))
    with pytest.raises(BudgetExceeded):
        gateway.run("interpret_reply", {"text": "x"}, "CASE-001")


class ConnectionDown(Exception):
    pass


ConnectionDown.__name__ = "APIConnectionError"


class FailingClaude:
    def __init__(self, exc):
        self.exc, self.calls = exc, 0

    def run(self, task, payload, model):
        self.calls += 1
        raise self.exc


def test_outage_falls_back_to_offline_model_and_opens_circuit():
    events = []
    claude = FailingClaude(ConnectionDown("network unreachable"))
    gateway = LLMGateway("live", lambda case_id, payload: events.append(payload), lambda case_id: 0.0, 0.5, claude=claude)
    assert gateway.run("interpret_reply", {"text": "yes it's fixed"}, "CASE-001").intent == "confirm_resolved"
    assert gateway.run("interpret_reply", {"text": "still wrong"}, "CASE-001").intent == "still_broken"
    assert claude.calls == 1  # circuit open: the second call skipped the dead primary
    assert [e["status"] for e in events] == ["fallback", "fallback"]
    assert events[0]["mode"] == "fallback:scripted" and "network unreachable" in events[0]["fallback_reason"]
    assert gateway.fallback_count == 2


def test_invalid_model_output_falls_back_without_opening_circuit():
    client, _, _ = stub_client(response({"intent": "not-a-valid-intent"}))
    gateway = LLMGateway("live", lambda *_: None, lambda case_id: 0.0, 0.5, claude=ClaudeModel(client))
    assert gateway.run("interpret_reply", {"text": "yes resolved"}, "CASE-001").intent == "confirm_resolved"
    assert gateway._breaker_until == 0.0


def test_missing_cassette_falls_back_in_replay(tmp_path):
    gateway = LLMGateway("replay", lambda *_: None, lambda case_id: 0.0, 0.5, cassettes_dir=tmp_path)
    assert gateway.run("interpret_reply", {"text": "yes resolved"}, "CASE-001").intent == "confirm_resolved"


def test_fallback_can_be_disabled():
    gateway = LLMGateway("live", lambda *_: None, lambda case_id: 0.0, 0.5, claude=FailingClaude(ConnectionDown("down")), fallback=False)
    with pytest.raises(ConnectionDown):
        gateway.run("interpret_reply", {"text": "x"}, "CASE-001")
