"""CaseView = fold(events). No other code mutates case state."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from .events import Event


@dataclass
class CaseView:
    id: str
    title: str = ""
    requester_id: str = ""
    requester_role: str = ""
    status: str = "gathering_context"
    label: str = "unclassified"
    confidence: float = 0.0
    classification_history: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    missing_slots: list = field(default_factory=list)
    epistemic_confidence: float = 0.0
    hypotheses: list = field(default_factory=list)
    questions: list = field(default_factory=list)
    messages: list = field(default_factory=list)
    tool_calls: dict = field(default_factory=dict)
    rca: Optional[dict] = None
    attempts: list = field(default_factory=list)
    baseline_failures: Optional[list] = None
    escalation: Optional[dict] = None
    approvals: dict = field(default_factory=dict)
    pr: Optional[dict] = None
    prd_versions: list = field(default_factory=list)
    decisions: list = field(default_factory=list)
    conflicts: dict = field(default_factory=dict)
    tickets: dict = field(default_factory=dict)
    duplicate_of: Optional[str] = None
    subscribers: list = field(default_factory=list)
    resolution: Optional[str] = None
    outcome_checks: list = field(default_factory=list)
    corrections: list = field(default_factory=list)
    rejected_claims: list = field(default_factory=list)
    tokens: int = 0
    cost_usd: float = 0.0
    llm_calls: int = 0
    last_activity_at: str = ""
    status_changed_at: str = ""
    service: Optional[str] = None
    reopen_count: int = 0
    owner: Optional[dict] = None

    @property
    def prd(self) -> Optional[dict]:
        return self.prd_versions[-1] if self.prd_versions else None

    def pending_approvals(self) -> list:
        return [a for a in self.approvals.values() if a["status"] == "pending"]

    def open_conflicts(self) -> list:
        return [c for c in self.conflicts.values() if c["status"] == "open"]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["prd"] = self.prd
        return data


def fold(case_id: str, events: list[Event]) -> CaseView:
    view = CaseView(id=case_id)
    for event in events:
        apply(view, event)
    return view


def apply(view: CaseView, event: Event) -> None:  # noqa: C901 - a flat dispatch is the clearest form here
    p: dict[str, Any] = event.payload
    t = event.type
    view.last_activity_at = event.created_at
    if t == "case_created":
        view.title = p["title"]
        view.requester_id = event.actor_id
        view.requester_role = event.actor_role
        view.status_changed_at = event.created_at
    elif t in ("message_received", "agent_message"):
        view.messages.append({"seq": event.seq, "from": "agent" if t == "agent_message" else event.actor_id,
                              "role": event.actor_role, "text": p["text"], "chips": p.get("chips", []),
                              "kind": p.get("kind", "message"), "at": event.created_at})
    elif t == "facts_updated":
        view.facts = p["facts"]
        view.missing_slots = p["missing_slots"]
        view.epistemic_confidence = p["epistemic_confidence"]
        view.hypotheses = p.get("hypotheses", view.hypotheses)
        view.service = p["facts"].get("service", {}).get("value") if isinstance(p["facts"].get("service"), dict) else view.service
    elif t == "question_asked":
        view.questions.append({"slot": p["slot"], "text": p["text"], "options": p.get("options", [])})
    elif t == "classified":
        view.classification_history.append({**p, "at": event.created_at})
        if p.get("verified", True):
            view.label = p["label"]
            view.confidence = p["confidence"]
    elif t == "claim_rejected":
        view.rejected_claims.append(p)
    elif t == "status_changed":
        view.status = p["to"]
        view.status_changed_at = event.created_at
    elif t == "tool_called":
        view.tool_calls[p["call_id"]] = {**p, "at": event.created_at}
    elif t == "llm_called":
        view.llm_calls += 1
        view.tokens += p.get("tokens_in", 0) + p.get("tokens_out", 0)
        view.cost_usd = round(view.cost_usd + p.get("cost_usd", 0.0), 6)
    elif t == "rca_recorded":
        view.rca = p
    elif t == "baseline_recorded":
        view.baseline_failures = p["failing"]
    elif t == "fix_attempt":
        view.attempts.append(p)
    elif t == "escalated":
        view.escalation = p
    elif t == "approval_requested":
        view.approvals[p["approval_id"]] = {**p, "status": "pending", "requested_at": event.created_at, "nudges": 0}
    elif t == "approval_decided":
        approval = view.approvals[p["approval_id"]]
        approval.update(status=p["decision"], decided_by=event.actor_id, decided_role=event.actor_role,
                        comment=p.get("comment", ""), decided_at=event.created_at)
    elif t == "pr_opened":
        view.pr = {**p, "state": "open"}
    elif t == "pr_merged":
        view.pr = {**(view.pr or {}), "state": "merged", "merge_commit": p.get("merge_commit")}
    elif t == "duplicate_linked":
        view.duplicate_of = p["duplicate_of"]
    elif t == "subscriber_added":
        view.subscribers.append(p["subscriber_id"])
    elif t == "prd_version":
        view.prd_versions.append({**p, "created_at": event.created_at})
    elif t == "prd_status":
        if view.prd_versions:
            view.prd_versions[-1] = {**view.prd_versions[-1], "status": p["status"], **({"approved_by": event.actor_id} if p["status"] == "approved" else {})}
    elif t == "decision_locked":
        view.decisions.append({**p, "locked_at": event.created_at})
    elif t == "conflict_opened":
        view.conflicts[p["conflict_id"]] = {**p, "status": "open", "opened_at": event.created_at}
    elif t == "conflict_resolved":
        view.conflicts[p["conflict_id"]].update(status=p["resolution"], resolved_by=event.actor_id, resolution_note=p.get("note", ""),
                                                resolved_at=event.created_at)
    elif t == "ticket_created":
        view.tickets[p["key"]] = {**p, "created_at": event.created_at, "updated_at": event.created_at, "nudges": 0}
    elif t == "ticket_updated":
        view.tickets[p["key"]].update({**p["fields"], "updated_at": event.created_at})
    elif t == "notification" and p.get("kind") == "nudge":
        ref = p.get("ref")
        if ref and ref in view.approvals:
            view.approvals[ref]["nudges"] += 1
            view.approvals[ref]["last_nudge_at"] = event.created_at
        if ref and ref in view.tickets:
            view.tickets[ref]["nudges"] += 1
            view.tickets[ref]["last_nudge_at"] = event.created_at
    elif t == "outcome_checked":
        view.outcome_checks.append({**p, "at": event.created_at})
    elif t == "case_closed":
        view.resolution = p["resolution"]
    elif t == "case_reopened":
        view.reopen_count += 1
        view.resolution = None
    elif t == "owner_assigned":
        view.owner = {"id": event.actor_id, "role": event.actor_role, "at": event.created_at, "note": p.get("note", "")}
    elif t == "human_correction":
        view.corrections.append(p)
