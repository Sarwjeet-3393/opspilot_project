"""Evidence verifier: a model claim only counts if its quote is really in a recorded tool output."""
from __future__ import annotations

import re

from ..state import CaseView


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def is_policy_source(call: dict) -> bool:
    if call["tool"] == "read_file":
        return call["args"].get("path", "").startswith("config/compliance")
    if call["tool"] == "kb_search":
        return '"business_rule"' in call.get("output", "")
    return False


def verify(view: CaseView, citations: list[dict]) -> tuple[list[dict], list[dict]]:
    verified, rejected = [], []
    for citation in citations:
        call = view.tool_calls.get(citation.get("tool_call_id", ""))
        quote = citation.get("quote", "")
        if not call:
            rejected.append({**citation, "reason": "cites a tool call that does not exist"})
        elif not call.get("ok"):
            rejected.append({**citation, "reason": "cites a failed tool call"})
        elif len(_norm(quote)) < 4 or _norm(quote) not in _norm(call.get("output", "")):
            rejected.append({**citation, "reason": "quote not found in the tool output"})
        else:
            verified.append({**citation, "tool": call["tool"], "ref": reference(call, quote), "policy_source": is_policy_source(call)})
    return verified, rejected


def reference(call: dict, quote: str) -> str:
    """Human-readable pointer, e.g. app/dashboard_service.py:11 or logs (search_logs)."""
    if call["tool"] == "read_file":
        for number, line in enumerate(call.get("output", "").splitlines(), start=1):
            if _norm(quote) in _norm(line) or _norm(line) and _norm(line) in _norm(quote):
                return f"{call['args']['path']}:{number}"
        return call["args"]["path"]
    if call["tool"] == "run_query":
        return f"query:{call['args'].get('name')}"
    return call["tool"]
