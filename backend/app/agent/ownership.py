"""Ownership watchdog: chase stale approvals, blockers and conflicts; validate shipped outcomes."""
from __future__ import annotations

from datetime import timedelta

from ..clock import parse_iso
from ..events import GLOBAL
from ..runtime import Runtime


def _age_hours(rt: Runtime, since: str) -> float:
    return (rt.clock.now() - parse_iso(since)) / timedelta(hours=1)


def _due(rt: Runtime, since: str, last_nudge: str | None) -> bool:
    sla = rt.settings.sla_hours
    return _age_hours(rt, since) >= sla and (last_nudge is None or _age_hours(rt, last_nudge) >= sla)


def _nudge(rt: Runtime, case_id: str, audience: str, what: str, needed: str, ref: str, since: str, recipient_id: str | None = None) -> dict:
    hours = int(_age_hours(rt, since))
    text = rt.llm.run("compose", {"kind": "nudge", "audience": audience,
                                  "context": {"case_id": case_id, "what": what, "hours_waiting": hours, "audience": audience, "needed": needed}},
                      case_id).text
    rt.notify(case_id, audience, text, "nudge", ref=ref, recipient_id=recipient_id)
    return {"case_id": case_id, "to": audience, "ref": ref, "text": text}


def verify_outcome(rt: Runtime, case_id: str) -> dict:
    """Re-run the independent acceptance checks against the merged main branch."""
    view = rt.view(case_id)
    service = view.facts.get("service", {}).get("value")
    run = rt.workspace.run_oracles(rt.settings.target_repo, service) if service else None
    result = {"service": service, "ok": bool(run and run.ok), "checks": run.summary() if run else "no automated check for this service"}
    rt.emit(case_id, "outcome_checked", result)
    return result


def run_watchdog(rt: Runtime, actor_id: str = "watchdog", actor_role: str = "system") -> dict:
    actions = []
    for view in rt.views():
        cid = view.id
        with rt.lock(cid):
            for approval in view.pending_approvals():
                if _due(rt, approval["requested_at"], approval.get("last_nudge_at")):
                    what = "The verified fix" if approval["action"] == "open_pr" else f"PRD v{approval.get('version', '')}"
                    needed = "review it and approve or reject the PR" if approval["action"] == "open_pr" else "review and approve the PRD"
                    actions.append(_nudge(rt, cid, approval["required_role"], what, needed, approval["approval_id"], approval["requested_at"]))
            for key, ticket in view.tickets.items():
                if ticket["status"] == "blocked" and _due(rt, ticket["updated_at"], ticket.get("last_nudge_at")):
                    actions.append(_nudge(rt, cid, "pm", f"Ticket {key} '{ticket['title']}' is blocked",
                                          f"unblock: {ticket.get('blocker_reason')}", key, ticket["updated_at"]))
            for conflict in view.open_conflicts():
                last = max((e.created_at for e in rt.store.events(cid, types=["notification"]) if e.payload.get("ref") == conflict["conflict_id"]
                            and e.payload.get("kind") == "nudge"), default=None)
                if _due(rt, conflict["opened_at"], last):
                    for role in conflict["resolvable_by"]:
                        if role != "admin":
                            actions.append(_nudge(rt, cid, role, f"Conflict {conflict['conflict_id']} on {conflict['field_path']}",
                                                  "keep the existing decision or adopt the new one", conflict["conflict_id"], conflict["opened_at"]))
            if view.status == "escalated" and not view.owner:
                last = max((e.created_at for e in rt.store.events(cid, types=["notification"]) if e.payload.get("kind") == "nudge"
                            and e.payload.get("ref") == f"ESC-{cid}"), default=None)
                if _due(rt, view.status_changed_at, last):
                    actions.append(_nudge(rt, cid, "eng_lead", "The escalated case", "take ownership and read the escalation packet",
                                          f"ESC-{cid}", view.status_changed_at))
            if view.status == "awaiting_validation":
                if not view.outcome_checks:
                    verify_outcome(rt, cid)
                last_ask = max((m["at"] for m in view.messages if m["kind"] == "validation"), default=view.status_changed_at)
                if _age_hours(rt, last_ask) >= rt.settings.sla_hours:
                    rt.say(cid, "Checking back: the fix has been live for a day. Is the problem resolved for you?", kind="validation",
                           chips=["Yes, it's resolved", "No, still wrong"])
                    actions.append({"case_id": cid, "to": "requester", "ref": "validation", "text": "validation re-ask"})
            if view.status == "in_delivery" and view.tickets:
                last = max((m["at"] for m in view.messages if m["kind"] == "progress_update"), default=view.status_changed_at)
                if _age_hours(rt, last) >= rt.settings.sla_hours:
                    counts: dict = {}
                    for ticket in view.tickets.values():
                        counts[ticket["status"]] = counts.get(ticket["status"], 0) + 1
                    summary = ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
                    text = rt.llm.run("compose", {"kind": "progress_update", "audience": "requester", "context": {
                        "case_id": cid, "summary": f"tickets: {summary}", "next_step": "engineering continues; I'll flag any blocker"}}, cid).text
                    rt.say(cid, text, kind="progress_update")
                    actions.append({"case_id": cid, "to": "requester", "ref": "progress", "text": text})
    rt.store.append(GLOBAL, "watchdog_run", {"actions": len(actions), "now": rt.clock.iso()}, actor_id, actor_role)
    return {"now": rt.clock.iso(), "actions": actions}
