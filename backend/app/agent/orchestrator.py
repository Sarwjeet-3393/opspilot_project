"""Routes every user action through intake, classification and the owning engine."""
from __future__ import annotations

import json
from typing import Optional

from ..auth.rbac import AuthorizationError, require
from ..llm.gateway import BudgetExceeded
from ..runtime import Runtime
from . import bug_engine, classifier, intake, ownership, pm_engine

PRD_STATES = {"drafting_prd", "awaiting_prd_approval", "in_delivery", "conflict_blocked"}
FEATURE_LABELS = {"new_feature", "enhancement"}
FIX_LABELS = {"bug", "config_or_ops"}


class NotFound(LookupError):
    pass


class Orchestrator:
    def __init__(self, rt: Runtime):
        self.rt = rt

    # ---- authorization helper ---------------------------------------------
    def _require(self, case_id: Optional[str], actor_id: str, role: str, action: str) -> None:
        try:
            require(role, action)
        except AuthorizationError:
            if case_id:
                self.rt.emit(case_id, "rbac_denied", {"action": action}, actor_id, role)
            raise

    def _case(self, case_id: str):
        if not self.rt.store.case_exists(case_id):
            raise NotFound(case_id)
        return self.rt.view(case_id)

    # ---- intake ---------------------------------------------------------------
    def create_case(self, actor_id: str, role: str, text: str) -> str:
        self._require(None, actor_id, role, "submit_case")
        title = text.strip().split("\n")[0][:90]
        case_id = self.rt.store.create_case(title)
        with self.rt.lock(case_id):
            self.rt.emit(case_id, "case_created", {"title": title}, actor_id, role)
            self.rt.emit(case_id, "message_received", {"text": text}, actor_id, role)
            self.rt.store.index_case_text(case_id, text)
            self._advance(case_id)
        return case_id

    def post_message(self, case_id: str, actor_id: str, role: str, text: str) -> None:
        view = self._case(case_id)
        self._require(case_id, actor_id, role, "comment")
        with self.rt.lock(case_id):
            self.rt.emit(case_id, "message_received", {"text": text}, actor_id, role)
            status = view.status
            if status in ("gathering_context",):
                self.rt.store.index_case_text(case_id, text)
                return self._advance(case_id)
            if status in PRD_STATES and status != "drafting_prd":
                if not pm_engine.on_stakeholder_message(self.rt, case_id, text, actor_id, role):
                    self.rt.say(case_id, "Noted on the PRD thread. It doesn't change any requirement, so the current version stands.", kind="ack")
                return
            if status == "awaiting_validation":
                return self._validation_reply(case_id, actor_id, role, text)
            if status == "closed":
                self.rt.emit(case_id, "case_reopened", {"reason": f"New message from {actor_id}: {text[:120]}"}, actor_id, role)
                self.rt.transition(case_id, "reopen", actor_id, role)
                return self._advance(case_id)
            self.rt.say(case_id, f"Noted. The case is currently '{status.replace('_', ' ')}'; I've added your message to the record.", kind="ack")

    def _advance(self, case_id: str) -> None:
        rt = self.rt
        try:
            result = intake.assess(rt, case_id)
            if not result.sufficient:
                return
            label = classifier.classify(rt, case_id, stage="intake")
            if label == "duplicate":
                return self._link_duplicate(case_id)
            if label in FEATURE_LABELS:
                return pm_engine.draft(rt, case_id)
            if label in FIX_LABELS or label == "compliance_restriction":
                return bug_engine.investigate(rt, case_id)
            rt.emit(case_id, "question_asked", {"slot": "service", "text": "Which screen or process is affected?", "options": [], "kind": "other"})
            rt.say(case_id, "I can't tell yet whether this is a defect or a new need. Which screen or process is affected, and what did you expect?",
                   kind="question", chips=["Collections dashboard", "WhatsApp reminders", "Dialer", "EMI reconciliation"])
        except BudgetExceeded as exc:
            rt.say(case_id, f"I stopped: {exc}. An engineer needs to take over.", kind="escalation")

    def _link_duplicate(self, case_id: str) -> None:
        rt = self.rt
        view = rt.view(case_id)
        original = classifier.similar_open_cases(rt, case_id)[0]
        rt.emit(case_id, "duplicate_linked", {"duplicate_of": original["case_id"], "similarity": original["similarity"]})
        rt.emit(original["case_id"], "subscriber_added", {"subscriber_id": view.requester_id, "from_case": case_id})
        rt.emit(original["case_id"], "message_received", {"text": f"[merged from {case_id}] {classifier.request_text(view)}"},
                view.requester_id, view.requester_role)
        rt.say(case_id, f"This looks like the same issue as {original['case_id']} ('{original['title']}'), which is currently "
                        f"{original['status'].replace('_', ' ')}. I've added your report to it and subscribed you to its updates.", kind="duplicate",
               chips=[f"Open {original['case_id']}"])
        rt.emit(case_id, "case_closed", {"resolution": "duplicate", "duplicate_of": original["case_id"]})
        rt.transition(case_id, "close")

    def _validation_reply(self, case_id: str, actor_id: str, role: str, text: str) -> None:
        rt = self.rt
        intent = rt.llm.run("interpret_reply", {"text": text}, case_id).intent
        if intent == "confirm_resolved":
            view = rt.view(case_id)
            rt.emit(case_id, "case_closed", {"resolution": "fixed_and_validated", "validated_by": actor_id})
            rt.transition(case_id, "validated", actor_id, role)
            rca = view.rca or {}
            rt.kb.add("resolved_bug", view.title, f"{rca.get('summary', '')} Fix: {view.pr.get('branch') if view.pr else ''}.",
                      key=f"resolved:{case_id}", metadata={"case_id": case_id, "service": view.service})
            rt.say(case_id, "Thanks for confirming. Closing the case; the root cause and fix are saved to the knowledge base.", kind="result")
        elif intent == "still_broken":
            rt.emit(case_id, "case_reopened", {"reason": f"Requester reports the problem persists after the fix: {text[:160]}"}, actor_id, role)
            rt.transition(case_id, "reopen", actor_id, role)
            rt.say(case_id, "Reopened. I'll investigate again with the fix in place and keep the previous attempt on record.", kind="progress")
            bug_engine.investigate(rt, case_id, note=f"Requester says it is still wrong after the merged fix: {text}")
        else:
            rt.say(case_id, "Thanks. Is the original problem resolved now?", kind="validation", chips=["Yes, it's resolved", "No, still wrong"])

    # ---- approvals ----------------------------------------------------------------
    def decide_approval(self, case_id: str, approval_id: str, actor_id: str, role: str, decision: str, comment: str = "") -> None:
        view = self._case(case_id)
        approval = view.approvals.get(approval_id)
        if not approval or approval["status"] != "pending":
            raise NotFound(f"{approval_id} is not pending")
        action = {"open_pr": "approve_pr", "approve_prd": "approve_prd"}[approval["action"]]
        if decision == "revise":
            action = "request_revision" if approval["action"] == "open_pr" else action
        self._require(case_id, actor_id, role, action)
        rt = self.rt
        with rt.lock(case_id):
            rt.emit(case_id, "approval_decided", {"approval_id": approval_id, "decision": {"approve": "approved", "reject": "rejected",
                                                                                         "revise": "revision_requested"}[decision], "comment": comment},
                    actor_id, role)
            if approval["action"] == "open_pr":
                attempt = next(a for a in reversed(view.attempts) if a.get("outcome") == "verified")
                from pathlib import Path
                worktree = Path(attempt["worktree"])
                if decision == "approve":
                    sha = rt.workspace.commit(worktree, f"{case_id}: {view.rca['summary'][:60]}\n\nVerified by OpsPilot; approved by {actor_id}.")
                    rt.settings.prs_dir.mkdir(parents=True, exist_ok=True)
                    pr_doc = rt.settings.prs_dir / f"{case_id}.md"
                    pr_doc.write_text(f"# {case_id}: {view.title}\n\nBranch: {attempt['branch']} ({sha[:10]})\nApproved by: {actor_id}\n\n"
                                      f"## Root cause\n{view.rca['summary']}\n\n## Verification\n- repro failed before patch: "
                                      f"{attempt['repro_before_patch']['summary']}\n- suite after patch: {attempt['suite']['summary']}\n"
                                      f"- hidden acceptance: {(attempt.get('oracle') or {}).get('summary')}\n\n## Diff\n```diff\n{attempt['diff']}```\n",
                                      encoding="utf-8")
                    rt.emit(case_id, "pr_opened", {"branch": attempt["branch"], "commit": sha, "pr_doc": str(pr_doc), "approved_by": actor_id}, actor_id, role)
                    rt.transition(case_id, "pr_approved", actor_id, role)
                    rt.say(case_id, f"{actor_id} approved the fix. PR opened from {attempt['branch']} (commit {sha[:10]}). It merges only when an engineering lead merges it.",
                           kind="result")
                elif decision == "revise":
                    rt.workspace.remove(worktree, attempt["branch"])
                    rt.transition(case_id, "revision_requested", actor_id, role)
                    bug_engine.investigate(rt, case_id, note=comment or "Reviewer requested a revision")
                else:
                    rt.workspace.remove(worktree, attempt["branch"])
                    rt.transition(case_id, "pr_rejected", actor_id, role)
                    rt.say(case_id, f"{actor_id} rejected the fix ({comment or 'no reason given'}). Escalated to engineering with the evidence.", kind="escalation")
            else:
                if decision == "approve":
                    pm_engine.approve(rt, case_id, approval, actor_id, role)
                else:
                    rt.say(case_id, f"{actor_id} did not approve the PRD: {comment or 'no comment'}. Tell me what to change and I'll revise it.", kind="ack")

    def merge(self, case_id: str, actor_id: str, role: str) -> dict:
        view = self._case(case_id)
        self._require(case_id, actor_id, role, "merge_pr")
        if not view.pr or view.pr["state"] != "open":
            raise NotFound("no open PR on this case")
        rt = self.rt
        with rt.lock(case_id):
            sha = rt.workspace.merge(view.pr["branch"], f"Merge {view.pr['branch']} ({case_id})")
            from pathlib import Path
            attempt = next(a for a in reversed(view.attempts) if a.get("outcome") == "verified")
            rt.workspace.remove(Path(attempt["worktree"]), None)
            rt.emit(case_id, "pr_merged", {"merge_commit": sha}, actor_id, role)
            rt.transition(case_id, "merged", actor_id, role)
            outcome = ownership.verify_outcome(rt, case_id)
            rt.say(case_id, f"Merged to main ({sha[:10]}). Post-merge check on main: {outcome['checks']}. Is the problem resolved for you?",
                   kind="validation", chips=["Yes, it's resolved", "No, still wrong"])
            rt.notify(case_id, "requester", f"{case_id}: fix is live, please confirm it solved the problem.", "validation", recipient_id=view.requester_id)
            return outcome

    # ---- PRD conflicts, tickets, corrections ------------------------------------------
    def resolve_conflict(self, case_id: str, conflict_id: str, actor_id: str, role: str, resolution: str, note: str = "") -> None:
        self._case(case_id)
        with self.rt.lock(case_id):
            pm_engine.resolve_conflict(self.rt, case_id, conflict_id, resolution, actor_id, role, note)

    def update_ticket(self, case_id: str, key: str, actor_id: str, role: str, fields: dict) -> None:
        view = self._case(case_id)
        self._require(case_id, actor_id, role, "update_ticket")
        if key not in view.tickets:
            raise NotFound(key)
        allowed = {k: v for k, v in fields.items() if k in ("status", "assignee", "blocker_reason")}
        self.rt.emit(case_id, "ticket_updated", {"key": key, "fields": allowed}, actor_id, role)
        if allowed.get("status") == "done" and all(t["status"] == "done" for t in self.rt.view(case_id).tickets.values()):
            self.rt.emit(case_id, "case_closed", {"resolution": "delivered"})
            self.rt.transition(case_id, "close", actor_id, role)
            self.rt.say(case_id, "All tickets are done. Closing the request; tell me if the outcome isn't what you needed and I'll reopen it.", kind="result")

    def correct(self, case_id: str, actor_id: str, role: str, label: str, note: str) -> None:
        view = self._case(case_id)
        self._require(case_id, actor_id, role, "correct_agent")
        text = classifier.request_text(view)
        rt = self.rt
        rt.emit(case_id, "human_correction", {"field": "classification", "from": view.label, "to": label, "note": note}, actor_id, role)
        rt.kb.add("human_correction", f"Correction: {text[:60]}", f"Requests like '{text[:160]}' are {label}. {note}",
                  key=f"correction:{case_id}", metadata={"label": label, "original_text": text, "by": actor_id})
        rt.emit(case_id, "classified", {"label": label, "confidence": 1.0, "rationale": f"Corrected by {actor_id}: {note}", "citations": [],
                                        "previous_label": view.label, "reclassified": view.label != label, "stage": "human", "verified": True},
                actor_id, role)
        learned = rt.settings.learned_cases_path
        cases = json.loads(learned.read_text(encoding="utf-8")) if learned.exists() else []
        cases.append({"id": f"learned-{case_id.lower()}", "category": "learning",
                      "steps": [{"do": "create", "role": "ops_rep", "text": text}],
                      "expect": {"classification_in": [label]}, "source": f"human correction by {actor_id}: {note}"})
        learned.write_text(json.dumps(cases, indent=1), encoding="utf-8")
        rt.say(case_id, f"Thanks, {actor_id}. I've recorded '{label}' and will apply it to similar requests. It is also saved as a regression eval case.",
               kind="ack")

    def take_ownership(self, case_id: str, actor_id: str, role: str, note: str = "") -> None:
        view = self._case(case_id)
        self._require(case_id, actor_id, role, "take_ownership")
        if view.owner and view.owner["id"] == actor_id:
            return
        self.rt.emit(case_id, "owner_assigned", {"note": note}, actor_id, role)
        self.rt.say(case_id, f"{actor_id} owns this case now. OpsPilot stops chasing for an owner and will post updates here.", kind="ack")
        self.rt.notify(case_id, "requester", f"{case_id}: {actor_id} is now working on your request.", "progress", recipient_id=view.requester_id)

    def run_watchdog(self, actor_id: str, role: str) -> dict:
        self._require(None, actor_id, role, "run_watchdog")
        return ownership.run_watchdog(self.rt, actor_id, role)
