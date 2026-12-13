# Architecture

## One source of truth: the case event log

Every change to a case is an append-only event in SQLite (`events` table). Triggers reject `UPDATE` and `DELETE`. The current state of a case is computed by `state.fold(events)`. Classification history, PRD versions, the decision ledger, approvals, the audit trail, cost and the UI timeline are all views of the same log.

The clock and chaos switches are global events too, so a restarted server recovers the simulated time and the active faults.

```mermaid
flowchart LR
  UI[Browser UI] -- REST actions --> API[FastAPI]
  API --> ORC[Orchestrator]
  ORC --> IN[Intake] --> CLS[Classifier]
  CLS -->|bug / config| BUG[Bug engine]
  CLS -->|feature| PM[PM engine]
  CLS -->|duplicate| DUP[Link + subscribe]
  BUG --> TOOLS[Read-only tool bus]
  BUG --> WS[Worktree + pytest + oracles]
  BUG -->|evidence says policy| CLS
  PM --> LEDGER[Typed decision ledger]
  WD[Ownership watchdog] --> ORC
  IN & CLS & BUG & PM & WD --> LLM[LLM gateway]
  ORC & BUG & PM & WD --> EV[(Event log)]
  EV -- SSE --> UI
```

## Workflow

`models.TRANSITIONS` maps `(status, trigger)` to the next status. Engines emit triggers; anything not in the table raises `IllegalTransition`. For example, there is no path from `investigating` to `pr_open` that skips the approval.

To add a workflow step, add an enum value and a table row, then emit the trigger. For example, a `security_incident` class that always routes to an admin is one enum value, one row, one branch in `orchestrator._advance`, one line in `prompts/classify.md`, and one eval case.

## Model gateway

Nine tasks, each with a strict Pydantic schema (`llm/schemas.py`):

| Task | Tier | Used for |
|---|---|---|
| `intake` | fast | facts, request kind, solution bias, hypotheses, candidate questions |
| `classify` | reasoning | label + citations + alternative |
| `root_cause` | reasoning | ranked hypotheses with citations, files, fix kind |
| `propose_fix` | reasoning | repro test + exact search/replace edits |
| `revise_hypothesis` | reasoning | escalation analysis after failed attempts |
| `draft_prd` | reasoning | PRD sections, alternatives, typed decisions, tickets |
| `extract_constraints` | fast | turn a stakeholder message into typed constraints |
| `compose` | fast | nudges, progress updates, policy explanations |
| `interpret_reply` | fast | did the requester confirm the fix? |

In live mode the gateway sends one structured-output request per task to Claude. The fast tier uses `claude-haiku-5-5` at effort `low`. The reasoning tier uses `claude-opus-5-5` at effort `medium` (`high` for root cause and patches), with server-side refusal fallbacks.

The system prompt is cached, and case data is wrapped in `<case_data>` and declared untrusted. Each call records model, latency, tokens and cost as an `llm_called` event. A per-case budget (default $0.50) stops live calls and escalates.

## Decisions the model doesn't make

The model proposes; code decides:

- **Sufficiency.** Weighted required slots per request kind. Some slots are filled from tools or the knowledge base instead of being asked (for example the incident window from logs, or metrics from product docs). Questions are ranked by slot weight plus how many hypotheses the answer separates, with at most 3 per case.
- **Evidence.** `agent/evidence.py` checks every quote against stored tool output. Unverified hypotheses can't drive a fix, and an unverified compliance label is downgraded.
- **Verification.** Repro red before the patch, then a suite diff against a baseline run on `main`, component tests green, and hidden oracles green.
- **Policy.** `tools/policy.py` checks the proposed paths before the worktree exists and the real diff after edits.
- **Conflicts.** `pm_engine.contradicts()` compares typed constraints: same subject and attribute, overlapping scope, and a window that is wider or a value that differs. The tier comes from the existing decision's authority.
- **Escalation.** Triggered by exhausted attempts, a protected change, no localizable cause, or an exhausted budget.

## Target system

`sandbox_app/` is copied into `.runtime/target`, seeded deterministically (6 branches, about 5,000 payments, 1,350 log lines with red herrings and one prompt-injection line) and committed to its own git repo. Its public tests describe correct behavior and fail today for three seeded defects.

The hidden oracles in `evals/oracles/` run from a temp directory outside the worktree, so the agent can never read them. The tool bus root is the target repo.

## Ownership and people
- **Approvals, merges and conflict resolutions** are authenticated API calls checked against `auth/rbac.py`. The UI only mirrors those permissions: disabled actions explain who can act, with a one-click role switch for demos.
- **Escalations** carry a packet and need an owner (`POST /api/cases/{id}/ownership`, Eng lead or Admin). The watchdog nudges unowned escalations once per SLA window and stops once someone owns them.
- **The watchdog** (`agent/ownership.py`) runs on demand, with **+24h** advancing the recorded scenario clock. It nudges stale approvals, blocked tickets and open conflicts, re-checks merged fixes on `main`, asks requesters to validate, and posts progress on PRDs in delivery.

## UI
`backend/app/static/` is a single page with no build step: `app.js`, `app.css`, and a brand layer (`brand.css`, `brand/`). It has three panes:
- the case queue, with search and a "waiting on me" filter;
- the timeline (SSE), where agent steps are grouped and milestones stay visible;
- a state rail with the action bar, Overview, Evidence, Patch & tests and PRD.

The Ops board and Evals are separate views. Redaction is server-side: roles without `view_full_trace` never receive raw tool output or diffs.
