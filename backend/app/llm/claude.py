"""Claude adapter: one structured-output request per task."""
from __future__ import annotations

import json
from typing import Any

from ..config import MODEL_TIERS, PROMPTS_DIR
from .schemas import TASKS, strict_json_schema

REASONING_MODEL = MODEL_TIERS["reasoning"]
EFFORT = {"fast": "low", "reasoning": "medium"}
TASK_EFFORT = {"propose_fix": "high", "root_cause": "high"}


class ModelRefusal(RuntimeError):
    pass


class ModelOutputError(RuntimeError):
    pass


def build_system_prompt(task: str) -> str:
    return (PROMPTS_DIR / "system.md").read_text(encoding="utf-8") + "\n\n" + (PROMPTS_DIR / f"{task}.md").read_text(encoding="utf-8")


def build_request(task: str, payload: dict, model: str) -> dict[str, Any]:
    schema_cls, tier = TASKS[task]
    request: dict[str, Any] = {
        "model": model,
        "max_tokens": 16000,
        # Stable prefix first so the system prompt is cached across cases.
        "system": [{"type": "text", "text": build_system_prompt(task), "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": "<case_data>\n" + json.dumps(payload, indent=1, sort_keys=True, default=str) + "\n</case_data>"}],
        "output_config": {"format": {"type": "json_schema", "schema": strict_json_schema(schema_cls)},
                          "effort": TASK_EFFORT.get(task, EFFORT[tier])},
    }
    if model == REASONING_MODEL:
        request["betas"] = ["server-side-fallback-2026-07-01"]
        request["fallbacks"] = "default"
    return request


class ClaudeModel:
    name = "claude"

    def __init__(self, client=None):
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        self.client = client

    def run(self, task: str, payload: dict, model: str) -> tuple[dict, dict]:
        request = build_request(task, payload, model)
        if "betas" in request:
            response = self.client.beta.messages.create(**request)
        else:
            response = self.client.messages.create(**request)
        if response.stop_reason == "refusal":
            raise ModelRefusal(f"{task}: model declined ({getattr(response, 'stop_details', None)})")
        if response.stop_reason == "max_tokens":
            raise ModelOutputError(f"{task}: output truncated at max_tokens")
        text = next((block.text for block in response.content if block.type == "text"), None)
        if text is None:
            raise ModelOutputError(f"{task}: no text block in response")
        data = json.loads(text)
        usage = response.usage
        return data, {
            "tokens_in": (usage.input_tokens or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0)
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0),
            "tokens_out": usage.output_tokens or 0,
            "cache_read_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            "model": getattr(response, "model", model),
        }
