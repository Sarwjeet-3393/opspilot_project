"""FastAPI surface: REST for actions, Server-Sent Events for the live case timeline."""
from __future__ import annotations

import asyncio
import copy
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent.orchestrator import NotFound, Orchestrator
from .agent.pm_engine import PolicyViolation
from .auth.rbac import PERMISSIONS, AuthorizationError, allowed, require
from .clock import parse_iso
from .config import MODEL_TIERS, ROOT, Settings
from .models import IllegalTransition, Role
from .runtime import Runtime

STATIC = Path(__file__).resolve().parent / "static"
REPORTS = ROOT / "evals" / "reports"


class Actor(BaseModel):
    id: str
    role: str


def actor(x_actor_id: str = Header("demo-user"), x_actor_role: str = Header("ops_rep")) -> Actor:
    """Demo identity: the role switcher sets these headers. Production would derive them from SSO claims."""
    if x_actor_role not in {r.value for r in Role}:
        raise HTTPException(400, f"unknown role {x_actor_role}")
    return Actor(id=x_actor_id[:64], role=x_actor_role)


class NewCase(BaseModel):
    text: str


class Message(BaseModel):
    text: str


class Decision(BaseModel):
    decision: str  # approve | reject | revise
    comment: str = ""


class Resolution(BaseModel):
    resolution: str  # keep_existing | adopt_new
    note: str = ""


class TicketPatch(BaseModel):
    status: Optional[str] = None
    assignee: Optional[str] = None
    blocker_reason: Optional[str] = None


class Correction(BaseModel):
    label: str
    note: str = ""


class ClockAdvance(BaseModel):
    hours: float = 24


class Chaos(BaseModel):
    pytest_failure: bool = False
    tool_timeout: Optional[str] = None


def redact_view(data: dict, role: str) -> dict:
    if allowed(role, "view_full_trace"):
        return data
    data = copy.deepcopy(data)
    for call in data["tool_calls"].values():
        call["output"] = None
    for attempt in data["attempts"]:
        for key in ("diff", "suite", "repro_before_patch", "oracle", "failing_tests"):
            attempt.pop(key, None)
    for approval in data["approvals"].values():
        approval.pop("diff", None)
    if data.get("escalation"):
        for attempt in data["escalation"].get("attempts", []):
            attempt.pop("diff", None)
    data["redacted"] = True
    return data


def redact_event(event: dict, role: str) -> dict:
    if allowed(role, "view_full_trace"):
        return event
    event = copy.deepcopy(event)
    payload = event["payload"]
    if event["type"] == "tool_called":
        payload["output"] = None
    if event["type"] == "fix_attempt":
        for key in ("diff", "suite", "repro_before_patch", "oracle", "failing_tests"):
            payload.pop(key, None)
    if event["type"] == "approval_requested":
        payload.pop("diff", None)
    return event


def create_app(runtime: Optional[Runtime] = None) -> FastAPI:
    app = FastAPI(title="OpsPilot", version="1.0.0")
    state = {"rt": runtime, "eval": {"running": False, "last_error": None}}
    lock = threading.Lock()

    def rt() -> Runtime:
        with lock:
            if state["rt"] is None:
                state["rt"] = Runtime(Settings())
        return state["rt"]

    def orch() -> Orchestrator:
        return Orchestrator(rt())

    @app.exception_handler(AuthorizationError)
    async def _forbidden(_: Request, exc: AuthorizationError):
        return JSONResponse({"error": "forbidden", "detail": str(exc), "allowed_roles": sorted(r.value for r in PERMISSIONS.get(exc.action, set()))},
                            status_code=403)

    @app.exception_handler(PolicyViolation)
    async def _policy(_: Request, exc: PolicyViolation):
        return JSONResponse({"error": "policy_violation", "detail": str(exc)}, status_code=422)

    @app.exception_handler(NotFound)
    async def _missing(_: Request, exc: NotFound):
        return JSONResponse({"error": "not_found", "detail": str(exc)}, status_code=404)

    @app.exception_handler(IllegalTransition)
    async def _conflict(_: Request, exc: IllegalTransition):
        return JSONResponse({"error": "illegal_transition", "detail": str(exc)}, status_code=409)

    # ---- meta -------------------------------------------------------------------
    @app.get("/api/meta")
    def meta():
        r = rt()
        return {"llm_mode": r.settings.llm_mode, "models": MODEL_TIERS if r.settings.llm_mode != "scripted" else {"all": "scripted"},
                "nudges_sent": sum(1 for e in r.store.events(types=["notification"]) if e.payload.get("kind") == "nudge"),
                "fallback": {"enabled": r.settings.fallback, "count": r.llm.fallback_count, "last_reason": r.llm.last_fallback_reason},
                "clock": r.clock.iso(), "roles": [x.value for x in Role], "chaos": r.chaos,
                "permissions": {k: sorted(x.value for x in v) for k, v in PERMISSIONS.items()}}

    # ---- cases --------------------------------------------------------------------
    @app.get("/api/cases")
    def list_cases():
        out = []
        for view in rt().views():
            waiting_on = {a["required_role"] for a in view.pending_approvals()}
            waiting_on |= {r for c in view.open_conflicts() for r in c["resolvable_by"]}
            if view.pr and view.pr.get("state") == "open":
                waiting_on.add("eng_lead")
            if view.status in ("gathering_context", "awaiting_validation"):
                waiting_on.add(view.requester_role)
            out.append({"id": view.id, "title": view.title, "status": view.status, "label": view.label, "requester": view.requester_id,
                        "waiting_on": sorted(waiting_on), "requester_role": view.requester_role,
                        "conflicts_total": len(view.conflicts), "escalation_reason": (view.escalation or {}).get("reason"),
                        "corrections": len(view.corrections), "reclassified": any(h.get("reclassified") for h in view.classification_history),
                        "pr_state": (view.pr or {}).get("state"), "prd_status": (view.prd or {}).get("status"),
                        "updated_at": view.last_activity_at, "pending_approvals": len(view.pending_approvals()),
                        "open_conflicts": len(view.open_conflicts()), "cost_usd": view.cost_usd, "resolution": view.resolution})
        return sorted(out, key=lambda c: c["updated_at"], reverse=True)

    @app.post("/api/cases", status_code=201)
    def create_case(body: NewCase, who: Actor = Depends(actor)):
        if not body.text.strip():
            raise HTTPException(400, "text is required")
        case_id = orch().create_case(who.id, who.role, body.text)
        return redact_view(rt().view(case_id).to_dict(), who.role)

    @app.get("/api/cases/{case_id}")
    def get_case(case_id: str, who: Actor = Depends(actor)):
        if not rt().store.case_exists(case_id):
            raise NotFound(case_id)
        return redact_view(rt().view(case_id).to_dict(), who.role)

    @app.get("/api/cases/{case_id}/events")
    def get_events(case_id: str, after: int = 0, who: Actor = Depends(actor)):
        return [redact_event(e.to_dict(), who.role) for e in rt().store.events(case_id, after_rowid=after)]

    @app.get("/api/cases/{case_id}/stream")
    async def stream(case_id: str, request: Request, role: str = "ops_rep", after: int = 0):
        async def generate():
            cursor = after
            while not await request.is_disconnected():
                events = rt().store.events(case_id, after_rowid=cursor)
                for event in events:
                    cursor = event.rowid
                    yield f"id: {event.rowid}\nevent: case_event\ndata: {json.dumps(redact_event(event.to_dict(), role))}\n\n"
                if not events:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.4)
        return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/cases/{case_id}/messages")
    def post_message(case_id: str, body: Message, who: Actor = Depends(actor)):
        orch().post_message(case_id, who.id, who.role, body.text)
        return redact_view(rt().view(case_id).to_dict(), who.role)

    @app.post("/api/cases/{case_id}/approvals/{approval_id}")
    def decide(case_id: str, approval_id: str, body: Decision, who: Actor = Depends(actor)):
        if body.decision not in ("approve", "reject", "revise"):
            raise HTTPException(400, "decision must be approve, reject or revise")
        orch().decide_approval(case_id, approval_id, who.id, who.role, body.decision, body.comment)
        return redact_view(rt().view(case_id).to_dict(), who.role)

    @app.post("/api/cases/{case_id}/merge")
    def merge(case_id: str, who: Actor = Depends(actor)):
        outcome = orch().merge(case_id, who.id, who.role)
        return {"outcome": outcome, "case": redact_view(rt().view(case_id).to_dict(), who.role)}

    @app.post("/api/cases/{case_id}/conflicts/{conflict_id}")
    def resolve(case_id: str, conflict_id: str, body: Resolution, who: Actor = Depends(actor)):
        orch().resolve_conflict(case_id, conflict_id, who.id, who.role, body.resolution, body.note)
        return redact_view(rt().view(case_id).to_dict(), who.role)

    @app.patch("/api/cases/{case_id}/tickets/{key}")
    def patch_ticket(case_id: str, key: str, body: TicketPatch, who: Actor = Depends(actor)):
        orch().update_ticket(case_id, key, who.id, who.role, body.model_dump(exclude_none=True))
        return redact_view(rt().view(case_id).to_dict(), who.role)

    @app.post("/api/cases/{case_id}/ownership")
    def take_ownership(case_id: str, body: Message = Message(text=""), who: Actor = Depends(actor)):
        orch().take_ownership(case_id, who.id, who.role, body.text)
        return redact_view(rt().view(case_id).to_dict(), who.role)

    @app.post("/api/cases/{case_id}/corrections")
    def correct(case_id: str, body: Correction, who: Actor = Depends(actor)):
        orch().correct(case_id, who.id, who.role, body.label, body.note)
        return redact_view(rt().view(case_id).to_dict(), who.role)

    # ---- ownership, ops board, notifications ----------------------------------------
    @app.post("/api/clock/advance")
    def advance(body: ClockAdvance, who: Actor = Depends(actor)):
        require(who.role, "advance_clock")
        return {"now": rt().advance_clock(body.hours, who.id, who.role)}

    @app.post("/api/watchdog/run")
    def watchdog(who: Actor = Depends(actor)):
        return orch().run_watchdog(who.id, who.role)

    @app.get("/api/ops")
    def ops():
        r = rt()
        now = r.clock.now()
        approvals, tickets, conflicts, escalations = [], [], [], []
        for view in r.views():
            for a in view.pending_approvals():
                approvals.append({"case_id": view.id, **{k: a[k] for k in ("approval_id", "action", "required_role", "summary", "requested_at", "nudges")},
                                  "age_hours": round((now - parse_iso(a["requested_at"])).total_seconds() / 3600, 1)})
            for t in view.tickets.values():
                tickets.append({"case_id": view.id, **{k: t.get(k) for k in ("key", "title", "status", "assignee", "blocker_reason", "updated_at", "nudges", "depends_on")}})
            for c in view.conflicts.values():
                conflicts.append({"case_id": view.id, **{k: c.get(k) for k in ("conflict_id", "tier", "status", "field_path", "opened_at")}})
            if view.status == "escalated":
                escalations.append({"case_id": view.id, "title": view.title, "reason": (view.escalation or {}).get("reason"), "since": view.status_changed_at,
                                    "owner": (view.owner or {}).get("id")})
        return {"now": r.clock.iso(), "sla_hours": r.settings.sla_hours, "approvals": approvals, "tickets": tickets,
                "conflicts": conflicts, "escalations": escalations}

    @app.get("/api/notifications")
    def notifications(role: Optional[str] = None, limit: int = 50):
        events = rt().store.events(types=["notification"])
        out = [{"rowid": e.rowid, "case_id": e.case_id, "at": e.created_at, **e.payload} for e in events
               if role is None or e.payload["recipient_role"] in (role, "requester")]
        return list(reversed(out))[:limit]

    @app.get("/api/kb")
    def kb_docs():
        return rt().kb.all()

    # ---- chaos & evals -------------------------------------------------------------------
    @app.post("/api/chaos")
    def chaos(body: Chaos, who: Actor = Depends(actor)):
        require(who.role, "chaos")
        rt().set_chaos(body.model_dump(), who.id, who.role)
        return {"chaos": rt().chaos}

    @app.get("/api/evals/latest")
    def eval_latest():
        latest = REPORTS / "latest.json"
        report = json.loads(latest.read_text(encoding="utf-8")) if latest.exists() else None
        return {"running": state["eval"]["running"], "last_error": state["eval"]["last_error"], "report": report}

    @app.post("/api/evals/run", status_code=202)
    def eval_run(who: Actor = Depends(actor)):
        require(who.role, "run_evals")
        if state["eval"]["running"]:
            return {"running": True}

        def work():
            state["eval"].update(running=True, last_error=None)
            proc = subprocess.run([sys.executable, "-m", "evals.runner"], cwd=str(ROOT), capture_output=True, text=True)
            state["eval"].update(running=False, last_error=None if proc.returncode in (0, 1) else proc.stderr[-800:])
        threading.Thread(target=work, daemon=True).start()
        return {"running": True}

    # ---- UI ----------------------------------------------------------------------------------
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    return app


app = create_app()
