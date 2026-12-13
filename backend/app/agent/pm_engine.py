"""AI PM: living PRD, typed decision ledger, mechanical conflict detection, approvals and tickets."""
from __future__ import annotations

from typing import Optional

from ..auth.rbac import AuthorizationError, require, roles_for
from ..runtime import Runtime
from . import classifier

AUTHORITY_RANK = {"preference": 0, "policy": 1, "regulatory": 2}


class PolicyViolation(ValueError):
    pass


# ---------------------------------------------------------------- drafting
def draft(rt: Runtime, case_id: str) -> None:
    view = rt.view(case_id)
    rt.transition(case_id, "draft_prd")
    facts = {k: v["value"] for k, v in view.facts.items() if not k.startswith("_")}
    query = " ".join([classifier.request_text(view), *facts.values(), "calling follow-up agents"])
    tools = rt.tools(case_id)
    kb_result = tools.kb_search(rt.kb, query, limit=6)
    import json
    kb_docs = json.loads(kb_result.output) if kb_result.ok else []
    out = rt.llm.run("draft_prd", {"request": classifier.request_text(view), "facts": facts, "kb": kb_docs,
                                   "requester_role": view.requester_role,
                                   "conversation": [m["text"] for m in view.messages]}, case_id)
    content = out.model_dump()
    gaps = []
    if len(content["alternatives"]) < 2:
        gaps.append("Fewer than two alternatives were explored.")
    if not content["acceptance_criteria"]:
        gaps.append("No measurable acceptance criteria.")
    if "current_cost" not in facts:
        gaps.append("Baseline cost is not measured yet: instrument the current workflow before committing to numeric targets.")
    content["open_questions"] = content["open_questions"] + gaps
    decisions = [{**d, "decision_id": f"D-{i}"} for i, d in enumerate(content.pop("decisions"), start=1)]
    tickets = content.pop("tickets")
    rt.emit(case_id, "prd_version", {"version": 1, "content": content, "decisions": decisions, "planned_tickets": tickets,
                                     "status": "draft", "author": "opspilot", "change": "Initial draft"})
    rt.transition(case_id, "prd_ready")
    approval_id = f"APR-{case_id[-3:]}-{len(rt.view(case_id).approvals) + 1}"
    rt.emit(case_id, "approval_requested", {"approval_id": approval_id, "action": "approve_prd", "required_role": "pm",
                                            "summary": f"PRD v1: {content['title']}", "version": 1})
    alt_names = " vs ".join(a["name"] for a in content["alternatives"][:2])
    rt.say(case_id, f"I drafted PRD v1 '{content['title']}'. I compared {alt_names} and recommend: {content['recommendation']} "
                    f"It includes {len(decisions)} binding decision(s), measurable acceptance criteria and {len(tickets)} planned tickets. "
                    f"Tickets are created only after a PM approves.", kind="result")
    rt.notify(case_id, "pm", f"{case_id}: PRD v1 is ready for review.", "approval_needed", ref=approval_id)


def approve(rt: Runtime, case_id: str, approval: dict, actor_id: str, actor_role: str) -> None:
    view = rt.view(case_id)
    prd = view.prd
    rt.emit(case_id, "prd_status", {"status": "approved", "version": prd["version"]}, actor_id, actor_role)
    existing = {d["decision_id"] for d in view.decisions}
    for decision in prd["decisions"]:
        if decision["decision_id"] in existing:
            continue
        author = "compliance_policy" if decision["authority"] == "regulatory" else actor_id
        rt.emit(case_id, "decision_locked", {**decision, "author": author, "approved_by": actor_id, "prd_version": prd["version"]}, actor_id, actor_role)
    if not view.tickets:
        _create_tickets(rt, case_id, prd["planned_tickets"])
    rt.transition(case_id, "prd_approved", actor_id, actor_role)
    rt.kb.add("prd", prd["content"]["title"], prd["content"]["problem"] + " " + prd["content"]["recommendation"], key=f"prd:{case_id}",
              metadata={"case_id": case_id, "version": prd["version"]})
    rt.say(case_id, f"PRD v{prd['version']} approved by {actor_id}. Decisions are locked and {len(rt.view(case_id).tickets)} engineering tickets are open. "
                    f"I'll track them and report progress here.", kind="result")
    rt.notify(case_id, "requester", f"{case_id}: your request is approved and in delivery.", "progress", recipient_id=view.requester_id)


def _create_tickets(rt: Runtime, case_id: str, planned: list[dict]) -> None:
    base = 101 + len(rt.store.events(types=["ticket_created"]))
    keys = {}
    for offset, ticket in enumerate(planned):
        keys[ticket["title"]] = f"ENG-{base + offset}"
    for offset, ticket in enumerate(planned):
        rt.emit(case_id, "ticket_created", {
            "key": keys[ticket["title"]], "title": ticket["title"], "description": ticket["description"],
            "acceptance_criteria": ticket["acceptance_criteria"], "depends_on": [keys.get(d, d) for d in ticket["depends_on"]],
            "status": "open", "assignee": None, "blocker_reason": None,
        })


# ------------------------------------------------------- conflict detection
def _window(value: str) -> tuple[int, int]:
    start, end = value.split("-")
    to_min = lambda hhmm: int(hhmm[:2]) * 60 + int(hhmm[3:5])
    return to_min(start), to_min(end)


def scopes_overlap(a: str, b: str) -> bool:
    return a == "all" or b == "all" or a == b


def contradicts(existing: dict, incoming: dict) -> bool:
    if (existing["subject"], existing["attribute"]) != (incoming["subject"], incoming["attribute"]):
        return False
    if not scopes_overlap(existing["scope_accounts"], incoming["scope_accounts"]):
        return False
    if existing["op"] == "within" and incoming["op"] == "within":
        es, ee = _window(existing["value"])
        is_, ie = _window(incoming["value"])
        return is_ < es or ie > ee  # incoming widens the allowed window
    return str(existing["value"]).lower() != str(incoming["value"]).lower()


def active_decisions(view) -> list[dict]:
    """Locked decisions win; while a PRD is still a draft, its proposed decisions are binding too."""
    by_key: dict = {}
    for decision in (view.prd or {}).get("decisions", []):
        by_key[decision["decision_id"]] = {**decision, "author": decision.get("author", "PRD draft"), "locked": False}
    for decision in view.decisions:
        if not decision.get("superseded"):
            by_key[decision["decision_id"]] = {**decision, "locked": True}
    for decision in view.decisions:
        if decision.get("supersedes"):
            by_key.pop(decision["supersedes"], None)
    return list(by_key.values())


def on_stakeholder_message(rt: Runtime, case_id: str, text: str, actor_id: str, actor_role: str) -> bool:
    """Returns True when the message proposed a requirement change (conflicting or not)."""
    view = rt.view(case_id)
    decisions = active_decisions(view)
    out = rt.llm.run("extract_constraints", {"text": text, "decisions": decisions}, case_id)
    if not out.is_requirement_change or not out.constraints:
        return False
    opened = []
    additions = []
    for constraint in out.constraints:
        incoming = constraint.model_dump()
        clash = next((d for d in decisions if contradicts(d, incoming)), None)
        if clash is None:
            additions.append(incoming)
            continue
        tier = clash["authority"]
        conflict_id = f"CF-{case_id[-3:]}-{len(view.conflicts) + len(opened) + 1}"
        allowed = ["keep_existing"] if tier == "regulatory" else ["keep_existing", "adopt_new"]
        rt.emit(case_id, "conflict_opened", {
            "conflict_id": conflict_id, "field_path": f"{incoming['subject']}.{incoming['attribute']}", "tier": tier,
            "existing": {"decision_id": clash["decision_id"], "text": clash["text"], "value": clash["value"], "scope": clash["scope_accounts"],
                         "author": clash.get("author"), "source": clash.get("source"), "prd_version": clash.get("prd_version", view.prd["version"]),
                         "locked": clash.get("locked", False)},
            "incoming": {**incoming, "author": actor_id, "author_role": actor_role},
            "resolvable_by": roles_for(f"resolve_conflict:{tier}"), "allowed_resolutions": allowed,
        })
        opened.append((conflict_id, tier, clash, incoming))
    if opened:
        if rt.view(case_id).status != "conflict_blocked":
            rt.transition(case_id, "conflict")
        for key, ticket in rt.view(case_id).tickets.items():
            if ticket["status"] not in ("done", "blocked"):
                rt.emit(case_id, "ticket_updated", {"key": key, "fields": {"status": "blocked", "blocker_reason": f"PRD conflict {opened[0][0]}",
                                                                           "previous_status": ticket["status"]}})
        for conflict_id, tier, clash, incoming in opened:
            if tier == "regulatory":
                message = (f"This conflicts with locked decision {clash['decision_id']}: \"{clash['text']}\" (source: {clash.get('source')}). "
                           f"That is a regulatory control, so no one can override it in OpsPilot; PRD v{view.prd['version']} stays unchanged. "
                           f"Compliance can close this conflict. A compliant option: give VIP accounts a priority 08:00 IST callback slot or a 19:00 WhatsApp reminder.")
            else:
                message = (f"This contradicts {clash['decision_id']}: \"{clash['text']}\" (agreed by {clash.get('author')}). I have not changed the PRD. "
                           f"A {', '.join(roles_for('resolve_conflict:' + tier))} needs to keep the existing decision or adopt the new one.")
            rt.say(case_id, message, kind="conflict", conflict_id=conflict_id)
            for role in roles_for(f"resolve_conflict:{tier}"):
                if role != "admin":
                    rt.notify(case_id, role, f"{case_id}: {tier} conflict {conflict_id} on {incoming['subject']}.{incoming['attribute']} needs a decision.",
                              "conflict", ref=conflict_id)
    if additions:
        _new_version(rt, case_id, additions, actor_id, f"Added by {actor_id}: " + "; ".join(a["text"] for a in additions))
    return True


def _new_version(rt: Runtime, case_id: str, new_decisions: list[dict], actor_id: str, change: str, supersede: Optional[dict] = None,
                 status: str = "draft") -> int:
    view = rt.view(case_id)
    prd = view.prd
    decisions = [d for d in prd["decisions"] if not (supersede and d["decision_id"] == supersede["decision_id"])]
    next_id = 1 + max([int(d["decision_id"].split("-")[1]) for d in prd["decisions"]] + [0])
    for offset, d in enumerate(new_decisions):
        decisions.append({**d, "decision_id": f"D-{next_id + offset}", "authority": d.get("authority", "preference"),
                          "source": d.get("source", f"stakeholder:{actor_id}"), **({"supersedes": supersede["decision_id"]} if supersede else {})})
    version = prd["version"] + 1
    rt.emit(case_id, "prd_version", {"version": version, "content": prd["content"], "decisions": decisions,
                                     "planned_tickets": prd["planned_tickets"], "status": status, "author": actor_id, "change": change})
    if status == "draft":
        if rt.view(case_id).status in ("in_delivery", "awaiting_prd_approval"):
            rt.transition(case_id, "prd_revised")
        approval_id = f"APR-{case_id[-3:]}-{len(rt.view(case_id).approvals) + 1}"
        rt.emit(case_id, "approval_requested", {"approval_id": approval_id, "action": "approve_prd", "required_role": "pm",
                                                "summary": f"PRD v{version}: {change}", "version": version})
        rt.say(case_id, f"No conflict with existing decisions. I drafted PRD v{version} ({change}); it needs PM approval.", kind="result")
    return version


def resolve_conflict(rt: Runtime, case_id: str, conflict_id: str, resolution: str, actor_id: str, actor_role: str, note: str = "") -> None:
    view = rt.view(case_id)
    conflict = view.conflicts.get(conflict_id)
    if not conflict or conflict["status"] != "open":
        raise ValueError(f"{conflict_id} is not an open conflict")
    try:
        require(actor_role, f"resolve_conflict:{conflict['tier']}")
    except AuthorizationError:
        rt.emit(case_id, "rbac_denied", {"action": f"resolve_conflict:{conflict['tier']}", "ref": conflict_id}, actor_id, actor_role)
        raise
    if resolution not in conflict["allowed_resolutions"]:
        rt.emit(case_id, "policy_blocked", {"action": f"{resolution} on {conflict_id}",
                                            "reason": "Regulatory decisions cannot be overridden in OpsPilot."}, actor_id, actor_role)
        raise PolicyViolation("Regulatory decisions cannot be overridden in OpsPilot; only 'keep_existing' is allowed.")
    rt.emit(case_id, "conflict_resolved", {"conflict_id": conflict_id, "resolution": resolution, "note": note}, actor_id, actor_role)
    if resolution == "adopt_new":
        existing = next(d for d in view.decisions + view.prd["decisions"] if d["decision_id"] == conflict["existing"]["decision_id"])
        incoming = {k: conflict["incoming"][k] for k in ("subject", "attribute", "op", "value", "scope_accounts", "text")}
        version = _new_version(rt, case_id, [{**incoming, "authority": existing["authority"]}], actor_id,
                               f"{conflict_id} resolved: adopted {conflict['incoming']['author']}'s proposal", supersede=existing, status="approved")
        new_decision = rt.view(case_id).prd["decisions"][-1]
        rt.emit(case_id, "decision_locked", {**existing, "superseded": True, "superseded_by": new_decision["decision_id"]}, actor_id, actor_role)
        rt.emit(case_id, "decision_locked", {**new_decision, "author": conflict["incoming"]["author"], "approved_by": actor_id, "prd_version": version},
                actor_id, actor_role)
    remaining = [c for c in rt.view(case_id).open_conflicts()]
    if not remaining:
        for key, ticket in rt.view(case_id).tickets.items():
            if ticket["status"] == "blocked" and str(ticket.get("blocker_reason", "")).startswith("PRD conflict"):
                rt.emit(case_id, "ticket_updated", {"key": key, "fields": {"status": ticket.get("previous_status") or "open", "blocker_reason": None}})
        approved = rt.view(case_id).prd["status"] == "approved"
        rt.transition(case_id, "conflict_resolved" if approved else "conflict_resolved_unapproved", actor_id, actor_role)
    kept = "kept the existing decision" if resolution == "keep_existing" else "adopted the new proposal"
    rt.say(case_id, f"{actor_id} resolved {conflict_id} and {kept}. {('PRD v' + str(rt.view(case_id).prd['version']) + ' is current. ')}"
                    f"{'Tickets are unblocked.' if not remaining else ''}", kind="result")
    rt.notify(case_id, conflict["incoming"]["author_role"], f"{case_id}: {conflict_id} resolved ({kept}).", "conflict_resolved",
              ref=conflict_id, recipient_id=conflict["incoming"]["author"])
