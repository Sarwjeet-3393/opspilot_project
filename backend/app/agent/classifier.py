"""Classification with evidence rules and an append-only history of every (re)classification."""
from __future__ import annotations

from typing import Optional

from ..events import _fts_terms
from ..runtime import Runtime
from . import evidence

OPEN_FOR_DUPLICATES = {"gathering_context", "investigating", "awaiting_pr_approval", "pr_open", "escalated", "awaiting_validation"}


def terms(text: str) -> set:
    return {t.strip('"') for t in _fts_terms(text)}


def jaccard(a: str, b: str) -> float:
    x, y = terms(a), terms(b)
    return round(len(x & y) / len(x | y), 3) if x and y else 0.0


def request_text(view) -> str:
    return " ".join(m["text"] for m in view.messages if m["from"] != "agent")


def similar_open_cases(rt: Runtime, case_id: str) -> list[dict]:
    view = rt.view(case_id)
    text = request_text(view)
    service = view.facts.get("service", {}).get("value")
    results = []
    for other_id, _ in rt.store.search_cases(text, limit=10):
        if other_id == case_id:
            continue
        other = rt.view(other_id)
        if other.status not in OPEN_FOR_DUPLICATES or other.duplicate_of:
            continue
        other_service = other.facts.get("service", {}).get("value")
        if not service or service != other_service:
            continue
        score = jaccard(text, request_text(other)) + 0.3
        same_branch = view.facts.get("branch", {}).get("value") == other.facts.get("branch", {}).get("value")
        score += 0.1 if same_branch else 0.0
        results.append({"case_id": other_id, "title": other.title, "service": other_service, "status": other.status, "similarity": round(min(score, 1.0), 3)})
    return sorted(results, key=lambda r: -r["similarity"])[:3]


def relevant_corrections(rt: Runtime, text: str) -> list[dict]:
    out = []
    for doc in rt.kb.corrections_for(text):
        similarity = jaccard(text, doc["metadata"].get("original_text", ""))
        out.append({"content": doc["content"], "metadata": doc["metadata"], "similarity": similarity, "doc_id": doc["id"]})
    return sorted(out, key=lambda c: -c["similarity"])


def classify(rt: Runtime, case_id: str, stage: str, rca_fix_kind: Optional[str] = None) -> str:
    view = rt.view(case_id)
    text = request_text(view)
    payload = {
        "stage": stage,
        "request": text,
        "facts": {k: v["value"] for k, v in view.facts.items() if not k.startswith("_")},
        "request_kind": view.facts.get("_kind", {}).get("value"),
        "evidence": [{"tool_call_id": cid, "tool": c["tool"], "args": c["args"], "output": c["output"]} for cid, c in view.tool_calls.items() if c["ok"]],
        "rca_fix_kind": rca_fix_kind,
        "similar_open_cases": similar_open_cases(rt, case_id) if stage == "intake" else [],
        "human_corrections": relevant_corrections(rt, text),
    }
    out = rt.llm.run("classify", payload, case_id)
    verified, rejected = evidence.verify(view, [c.model_dump() for c in out.citations])
    label, confidence, rationale = out.label, out.confidence, out.rationale
    for r in rejected:
        rt.emit(case_id, "claim_rejected", {"claim": f"classification={label}", **r})
    if label == "compliance_restriction" and not any(c["policy_source"] for c in verified):
        rt.emit(case_id, "claim_rejected", {"claim": "classification=compliance_restriction",
                                            "reason": "no verified citation from a policy source (compliance config or business rule)"})
        label = out.alternative_label if out.alternative_label != "compliance_restriction" else "bug"
        confidence = min(confidence, 0.6)
        rationale = "Downgraded: the model labelled this a compliance restriction without verifiable policy evidence. " + rationale
    if label == "duplicate":
        dupes = payload["similar_open_cases"]
        if not dupes:
            label, rationale = out.alternative_label, "Downgraded: no open case to link as the original. " + rationale
    previous = view.label
    rt.emit(case_id, "classified", {
        "label": label, "confidence": round(confidence, 2), "rationale": rationale, "citations": verified,
        "previous_label": previous, "reclassified": previous not in ("unclassified", label), "stage": stage, "verified": True,
        "human_correction_applied": bool(payload["human_corrections"] and payload["human_corrections"][0]["similarity"] >= 0.5),
    })
    return label
