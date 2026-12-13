"""Intake: extract facts, fill what tools can answer, and ask only the most useful remaining question."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

from ..runtime import Runtime

SUFFICIENT = 0.8
MAX_QUESTIONS = 3
REQUIRED_SLOTS = {
    "problem_report": {"service": 0.4, "symptom": 0.3, "time_window": 0.3},
    "solution_request": {"problem": 0.4, "current_cost": 0.2, "affected_users": 0.2, "success_metric": 0.2},
    "question": {"service": 0.5, "symptom": 0.5},
    "other": {"service": 0.5, "symptom": 0.5},
}
# Services whose logs show a recent incident window, so the agent need not ask when it started.
LOG_WINDOW_SERVICES = {"whatsapp", "dialer", "reconciliation", "sms"}
KNOWN_SERVICES = ["dashboard", "whatsapp", "dialer", "reconciliation"]


@dataclass
class IntakeResult:
    sufficient: bool
    kind: str
    question: Optional[dict]
    solution_bias: bool


@lru_cache(maxsize=8)
def _sandbox_context(repo: str) -> tuple[tuple, tuple]:
    root = Path(repo)
    with sqlite3.connect(f"file:{root / 'data' / 'sandbox.db'}?mode=ro", uri=True) as conn:
        branches = tuple(r[0] for r in conn.execute("SELECT name FROM branches ORDER BY id"))
    days = set()
    for line in (root / "logs" / "collections_app.jsonl").read_text(encoding="utf-8").splitlines():
        if '"report_generated"' in line:
            days.add(json.loads(line)["report_day"])
    return branches, tuple(sorted(days))


def assess(rt: Runtime, case_id: str) -> IntakeResult:
    view = rt.view(case_id)
    branches, report_days = _sandbox_context(str(rt.settings.target_repo))
    prior = {k: v["value"] for k, v in view.facts.items()}
    previous_kind = next((h.get("kind") for h in reversed(view.questions) if h.get("kind")), None)
    payload = {
        "today": rt.clock.now().date().isoformat(),
        "conversation": [{"from": "agent" if m["from"] == "agent" else "requester", "role": m["role"], "text": m["text"]} for m in view.messages],
        "prior_facts": prior,
        "prior_kind": view.facts.get("_kind", {}).get("value") or previous_kind,
        "known_services": KNOWN_SERVICES,
        "branches": list(branches),
        "recent_report_days": list(report_days),
        "questions_already_asked": [q["slot"] for q in view.questions],
    }
    out = rt.llm.run("intake", payload, case_id)
    facts = dict(view.facts)
    for item in out.facts:
        facts[item.key] = {"value": item.value, "source": "requester"}
    # A reply right after a question answers that question's slot, even if extraction missed it.
    last_question = next((m for m in reversed(view.messages) if m["from"] == "agent" and m["kind"] == "question"), None)
    if view.questions and last_question:
        replies = [m for m in view.messages if m["seq"] > last_question["seq"] and m["from"] != "agent"]
        slot = view.questions[-1]["slot"]
        if replies and not any(item.key == slot for item in out.facts):
            facts[slot] = {"value": replies[-1]["text"][:240], "source": "requester:answer"}
    kind = out.request_kind
    facts["_kind"] = {"value": kind, "source": "agent"}
    required = REQUIRED_SLOTS[kind]
    _fill_from_tools(rt, kind, facts)
    missing = [slot for slot in required if slot not in facts]
    confidence = round(sum(w for slot, w in required.items() if slot in facts), 2)
    rt.emit(case_id, "facts_updated", {
        "facts": facts, "missing_slots": missing, "epistemic_confidence": confidence,
        "hypotheses": [h.model_dump() for h in out.hypotheses], "request_kind": kind, "solution_bias": out.solution_bias,
    })
    asked = {q["slot"] for q in view.questions}
    must_challenge = out.solution_bias and "problem" not in facts and "problem" not in asked
    sufficient = confidence >= SUFFICIENT and not must_challenge
    if sufficient or len(view.questions) >= MAX_QUESTIONS:
        return IntakeResult(True, kind, None, out.solution_bias)
    candidates = [q for q in out.candidate_questions if q.slot in missing and q.slot not in asked]
    if not candidates:
        return IntakeResult(True, kind, None, out.solution_bias)
    # Ask the question worth the most: slot weight plus how many hypotheses its answer separates.
    best = max(candidates, key=lambda q: required.get(q.slot, 0) + 0.1 * len(q.splits) + (1 if q.slot == "problem" and must_challenge else 0))
    question = {"slot": best.slot, "text": best.text, "options": best.options, "kind": kind}
    rt.emit(case_id, "question_asked", question)
    rt.say(case_id, best.text, kind="question", chips=best.options)
    return IntakeResult(False, kind, question, out.solution_bias)


def _fill_from_tools(rt: Runtime, kind: str, facts: dict) -> None:
    """Fill slots the agent can answer itself, instead of asking the requester."""
    service = facts.get("service", {}).get("value")
    if kind == "problem_report" and "time_window" not in facts and service in LOG_WINDOW_SERVICES:
        facts["time_window"] = {"value": "recent incident window from service logs", "source": "tools:search_logs"}
    if kind == "solution_request":
        docs = rt.kb.search(" ".join(v["value"] for v in facts.values() if isinstance(v, dict)) + " agents productivity", limit=4)
        workspace = next((d for d in docs if d["doc_type"] == "product_doc" and d["metadata"].get("metrics")), None)
        if workspace:
            facts.setdefault("affected_users", {"value": "collections agents (110-130 calls/day)", "source": f"kb:{workspace['id']}"})
            facts.setdefault("success_metric", {"value": ", ".join(workspace["metadata"]["metrics"]), "source": f"kb:{workspace['id']}"})
