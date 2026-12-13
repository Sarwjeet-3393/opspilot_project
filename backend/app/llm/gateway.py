"""Single entry point for model calls: tier routing, cassettes, validation, cost and audit."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Callable, Optional

from pydantic import ValidationError

from ..config import CASSETTES_DIR, MODEL_PRICES, MODEL_TIERS
from .schemas import TASKS


class CassetteMissing(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


def cassette_key(task: str, model: str, payload: dict) -> str:
    blob = json.dumps({"task": task, "model": model, "payload": payload}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def cost_usd(model: str, tokens_in: int, tokens_out: int, cache_read: int = 0) -> float:
    if model not in MODEL_PRICES:
        return 0.0
    price_in, price_out = MODEL_PRICES[model]
    billed_in = tokens_in - cache_read + cache_read * 0.1
    return round((billed_in * price_in + tokens_out * price_out) / 1_000_000, 6)


class LLMGateway:
    """mode: scripted | live | record | replay."""

    BREAKER_SECONDS = 300  # after a connection/auth failure, skip the primary model for this long

    def __init__(self, mode: str, record_event: Callable[[str, dict], None], spent: Callable[[str], float],
                 budget_usd: float, claude=None, scripted=None, cassettes_dir: Path = CASSETTES_DIR, fallback: bool = True):
        self.mode = mode
        self.fallback = fallback
        self.fallback_count = 0
        self.last_fallback_reason: Optional[str] = None
        self._breaker_until = 0.0
        self._record = record_event
        self._spent = spent
        self.budget_usd = budget_usd
        self.cassettes_dir = cassettes_dir
        self._claude = claude
        if scripted is None:
            from .scripted import ScriptedModel
            scripted = ScriptedModel()
        self.scripted = scripted

    @property
    def claude(self):
        if self._claude is None:
            from .claude import ClaudeModel
            self._claude = ClaudeModel()
        return self._claude

    def run(self, task: str, payload: dict, case_id: Optional[str]):
        schema_cls, tier = TASKS[task]
        model = "scripted" if self.mode == "scripted" else MODEL_TIERS[tier]
        if case_id and self.mode != "scripted" and self._spent(case_id) >= self.budget_usd:
            raise BudgetExceeded(f"case budget ${self.budget_usd:.2f} reached before {task}")
        started = time.monotonic()
        usage = {"tokens_in": 0, "tokens_out": 0, "cache_read_tokens": 0, "model": model}
        source = self.mode
        fallback_reason = None
        if self.mode == "scripted":
            data = self.scripted.run(task, payload)
        elif time.monotonic() < self._breaker_until and self.fallback:
            fallback_reason = f"primary model unavailable ({self.last_fallback_reason}); circuit open"
            data, usage, source = self._fallback(task, payload)
        else:
            try:
                data, usage = self._primary(task, payload, model)
                result = schema_cls.model_validate(data)
            except BudgetExceeded:
                raise
            except Exception as exc:  # noqa: BLE001 - any primary failure degrades to the offline model
                if not self.fallback:
                    if isinstance(exc, ValidationError) and case_id:
                        self._record(case_id, {"task": task, "tier": tier, "model": usage["model"], "status": "invalid_output", "error": str(exc)[:500]})
                    raise
                fallback_reason = f"{type(exc).__name__}: {str(exc)[:160]}"
                if _is_outage(exc):
                    self._breaker_until = time.monotonic() + self.BREAKER_SECONDS
                data, usage, source = self._fallback(task, payload)
        if fallback_reason:
            self.fallback_count += 1
            self.last_fallback_reason = fallback_reason
        result = schema_cls.model_validate(data)
        spent = 0.0 if source in ("replay", "scripted", "fallback:scripted") else cost_usd(
            usage["model"], usage["tokens_in"], usage["tokens_out"], usage.get("cache_read_tokens", 0))
        if case_id:
            self._record(case_id, {
                "task": task, "tier": tier, "model": usage["model"], "mode": source, "status": "fallback" if fallback_reason else "ok",
                "latency_ms": int((time.monotonic() - started) * 1000), "tokens_in": usage["tokens_in"],
                "tokens_out": usage["tokens_out"], "cost_usd": spent, **({"fallback_reason": fallback_reason} if fallback_reason else {}),
            })
        return result

    def _primary(self, task: str, payload: dict, model: str) -> tuple[dict, dict]:
        key = cassette_key(task, model, payload)
        path = self.cassettes_dir / f"{task}-{key}.json"
        if self.mode == "replay":
            if not path.exists():
                raise CassetteMissing(f"no cassette for {task} ({key}); record it with OPSPILOT_LLM_MODE=record")
            saved = json.loads(path.read_text(encoding="utf-8"))
            return saved["output"], saved["usage"]
        data, usage = self.claude.run(task, payload, model)
        if self.mode == "record":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"task": task, "model": model, "output": data, "usage": usage}, indent=1), encoding="utf-8")
        return data, usage

    def _fallback(self, task: str, payload: dict) -> tuple[dict, dict, str]:
        usage = {"tokens_in": 0, "tokens_out": 0, "cache_read_tokens": 0, "model": "scripted"}
        return self.scripted.run(task, payload), usage, "fallback:scripted"


def _is_outage(exc: Exception) -> bool:
    """Connection, auth or credential problems will repeat on every call; open the circuit for them."""
    names = {cls.__name__ for cls in type(exc).__mro__}
    if names & {"APIConnectionError", "APITimeoutError", "AuthenticationError", "PermissionDeniedError", "RateLimitError",
                "InternalServerError"}:
        return True
    return isinstance(exc, TypeError) and "authentication" in str(exc).lower()
