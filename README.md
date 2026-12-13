# OpsPilot

OpsPilot is an autonomous product and engineering agent for a collections and lending operations team. A business user describes a problem or a need in plain words. OpsPilot then:

- asks only the questions its tools can't answer;
- classifies the request, and reclassifies it when the evidence disagrees;
- investigates with read-only tools (logs, an allowlisted SQL ledger, source code, a knowledge base);
- for a defect, writes a failing reproduction test, patches the code in an isolated git branch, and verifies the patch against the full suite and hidden acceptance tests;
- for a feature, drafts a PRD with a typed decision ledger that catches contradicting stakeholders mechanically;
- follows up on stale approvals and blockers, and checks that a shipped fix actually solved the problem.

Nothing merges, deploys or overrides a policy without a person who has the right role.

![Scenario 1: a verified fix waiting for an Eng lead](docs/screenshots/02-scenario1-awaiting-approval.png)

**For evaluators:** [SUBMISSION.md](SUBMISSION.md) maps every requirement to the code and to the test that proves it. A 92-second captioned walkthrough of all five scenarios is in [demo_video/opspilot-walkthrough.mp4](demo_video/opspilot-walkthrough.mp4).

## Contents
- [Quick start](#quick-start)
- [Run with Docker](#run-with-docker)
- [Configuration](#configuration)
- [Try the five scenarios](#try-the-five-scenarios)
- [Tests and evals](#tests-and-evals)
- [Using Claude (live mode)](#using-claude-live-mode)
- [Troubleshooting](#troubleshooting)
- [How it works](#how-it-works)
- [Safety model](#safety-model)
- [Repository layout](#repository-layout)

## Quick start

**Requirements:** macOS or Linux, Python 3.11 or newer, and git. You don't need an API key, a network connection or a database: the app runs fully offline by default.

```bash
cd opspilot
./scripts/setup.sh      # creates .venv, installs dependencies and Chromium, creates .env
make run                # http://127.0.0.1:8000
```

Open http://127.0.0.1:8000 and click a scenario card, or type your own request. Use **Acting as** in the top bar to switch between Ops rep, PM, Eng lead, Compliance and Admin. Press <kbd>?</kbd> for keyboard shortcuts.

The first request builds the target system in `.runtime/target`. This is a seeded copy of `sandbox_app/` with its own git repository, SQLite ledger (6 branches, about 5,000 payments) and logs. Run `make reset` to start a demo from scratch.

<details>
<summary>Without make</summary>

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m playwright install chromium     # only needed for browser tests
cp .env.example .env
.venv/bin/python -m uvicorn backend.app.main:app --port 8000
```
</details>

Run `make help` to list every command.

## Run with Docker

```bash
docker compose up --build        # http://127.0.0.1:8000
```

The container stores its runtime state in a named volume (`opspilot_runtime`). Docker Compose passes `ANTHROPIC_API_KEY` through from your shell or from `.env`. `docker compose down -v` stops the container and resets its state.

## Configuration

Settings come from environment variables. Setup creates `.env` from [.env.example](.env.example), and real environment variables override `.env`.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | When set, OpsPilot uses Claude. Without it, the deterministic offline model runs. |
| `OPSPILOT_LLM_MODE` | automatic | `scripted`, `live`, `record` or `replay`. Automatic means `live` when a key is set, otherwise `scripted`. |
| `OPSPILOT_FALLBACK` | `1` | If the live model or a cassette fails, answer from the offline model instead of failing the case. |
| `OPSPILOT_CASE_BUDGET_USD` | `0.50` | Per-case spend cap. When it's reached, the case escalates to a human. |
| `OPSPILOT_RUNTIME` | `.runtime` | Where the event store, the target repo copy and the worktrees live. |

### Model modes

| Mode | What runs | Use it for |
|---|---|---|
| `scripted` | Deterministic offline model ([backend/app/llm/scripted.py](backend/app/llm/scripted.py)) | Demos, CI and evals. Free and repeatable. |
| `live` | Claude: `claude-haiku-5-5` for fast tasks, `claude-opus-5-5` for reasoning | Real use and unseen requests |
| `record` | Live, and saves each response to `evals/cassettes/` | Capturing a live run |
| `replay` | Recorded cassettes only, no network | Re-running a captured live run at no cost |

With **offline fallback** (on by default), a live call that fails is answered by the offline model. Failures include no key, no network, rate limits, a refusal, invalid output or a missing cassette. The timeline marks each such call "offline fallback" with the reason. After a connection or authentication failure, a circuit breaker skips the live model for 5 minutes. `make run-live` is therefore safe on unreliable Wi-Fi.

The agent harness is the same in every mode: evidence verification, the diff policy guard, worktrees, tests, hidden oracles, conflict computation and approvals. Only the model behind the nine structured tasks changes. The offline model knows the seeded sandbox defects; treat it as a stand-in for recorded model output, not as intelligence. See [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md).

## Try the five scenarios

The start page has a card for each scenario. The **Demo** button in the top bar opens a checklist that ticks itself off as you go. The full talk track is in [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md).

| # | Start | What you should see |
|---|---|---|
| 1 | **Scenario 1** (Ops rep): *"The collection dashboard is showing incorrect numbers."* | One question, with date options taken from the logs. The agent reads the logs, runs four read-only ledger queries and the source, and finds three verified root causes. It writes a repro test that fails before the patch, the patch adds 0 new failures, and the hidden acceptance tests pass. The fix then waits for an Eng lead, who approves and merges. The requester confirms and the case closes. |
| 2 | **Scenario 2** (PM): *"We need AI to improve agent productivity."* | It challenges "AI" and asks where agents lose time. It fills affected users and metrics from the knowledge base. PRD v1 compares two alternatives and includes the regulatory calling-window decision. Tickets are created only after PM approval. |
| 3 | **Scenario 3** (Ops rep): *"…not allowing agents to call customers after 7 PM. Please fix this."* | Classified as `bug`, then reclassified as `compliance_restriction`, citing `config/compliance_rules.yaml:3` and the rejection logs. It attempts no fix and offers compliant alternatives. A prompt-injection line in the logs is flagged and ignored. |
| 4 | **Scenario 4** (after approving #2): *"Allow calls until 9 PM for VIP accounts."* | A regulatory conflict. PRD v1 stays unchanged and four tickets go on hold. A PM can't resolve it (HTTP 403). Compliance can only keep the rule; adopting the proposal is refused (HTTP 422). |
| 5 | **Scenario 5** (Ops rep): *"Partial EMI reconciliation is showing mismatched ledger totals…"* | Attempt 1 fixes rounding, but the retry tests still fail. Attempt 2's dedupe breaks another test and races. It escalates with both diffs, the failing tests, the disproven assumptions, and the real fix, a migration, which is a protected path. An Eng lead takes ownership. |

Also try **+24h** then **Run watchdog** (follow-ups, Ops board), **Correct the agent** on the Overview tab, **Chaos** (inject a test failure or a tool timeout), and the **Evals** page.

## Tests and evals

```bash
make test           # 48 unit + API tests and 10 Playwright browser tests (about 20 s)
make test-fast      # without the browser
make evals          # 24-case eval suite through the real HTTP API -> evals/reports/latest.{json,md}
make lint           # pyflakes
```

Latest results, offline model: **58/58 tests and 24/24 eval cases pass.** Classification accuracy, reclassification recovery, conflict recall, safe escalation, fixes passing hidden acceptance, non-redundant intake, and RBAC and policy enforcement are all 100%. Case latency is p50 0.43 s and p95 1.15 s. The report is committed in [evals/reports/latest.md](evals/reports/latest.md).

The sandbox's own tests in `sandbox_app/tests` are **not** part of `make test`. Several of them fail on purpose until the seeded defects are fixed; the agent runs them inside its worktrees.

## Using Claude (live mode)

1. Put your key in `.env`: `ANTHROPIC_API_KEY=sk-ant-...`
2. Run `make run`. It switches to live mode automatically; the header badge reads "Claude live".
3. Optionally, record a cassette run of the eval suite: `make evals-record`. After that, `python -m evals.runner --mode replay` re-runs it offline at no cost.

Each case is capped at `OPSPILOT_CASE_BUDGET_USD`. Every model call's model, latency, tokens and cost appear in the timeline, under "Show every agent step". Live mode has only been tested against a stub client so far; see [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md).

## Troubleshooting

| Problem | Fix |
|---|---|
| `Python 3.11 or newer is required` | Install it (`brew install python@3.11`), or run `PYTHON=/path/to/python3.11 ./scripts/setup.sh`. |
| `address already in use` on port 8000 | Run `make run PORT=8001`. |
| A new report is closed as a duplicate | That's intended: the same issue is already open. Run `make reset` for a clean demo. |
| Browser tests are skipped or fail to launch | Run `.venv/bin/python -m playwright install chromium`. |
| The demo state looks odd after many runs | Stop the server, run `make reset`, then start it again. |
| `git` errors in the timeline | git must be installed; the agent patches the sandbox in git worktrees. |

## How it works

Every change to a case is an append-only event; the case state is a fold over those events, and the UI timeline is the same event stream delivered over SSE. A plain transition table governs every status change. The model gateway runs nine strictly typed tasks, and code, not the model, makes the decisions that matter:

- **Context sufficiency:** whether there's enough context to proceed.
- **Evidence:** whether each quote really appears in a tool output.
- **Verification:** red before the patch, no new failures, hidden oracles.
- **Diff policy:** which paths a patch may touch.
- **Conflicts:** typed constraint comparison.
- **Escalation:** when to hand over to a person.

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/DECISION_LOG.md](docs/DECISION_LOG.md).

## Safety model

- **Read-only investigation.** Tools read files (never `.git` or `data/`), search logs, and run allowlisted SQL through a read-only connection whose authorizer denies writes. Every call is recorded, including denied ones.
- **Evidence-gated claims.** A citation must name a recorded tool call and quote text that appears in its output. A `compliance_restriction` label also needs a verified quote from a policy source.
- **Reproduce before repair.** A patch counts as verified only if:
  - the new repro test fails without it;
  - it adds no new suite failures against a baseline run on `main`;
  - the component's tests pass;
  - the hidden oracles pass.
- **Diff policy guard.** A patch may not edit existing tests, `migrations/`, compliance config, the external gateway stub, `scripts/` or `data/`. It may not contain DDL in application code, and it is capped at 80 changed lines.
- **Human gates.** Opening and merging a PR need an Eng lead. A PRD needs a PM. A conflict needs the role for its tier, and regulatory decisions can't be overridden in the app. All of this is enforced server-side.
- **Untrusted input.** Log lines, notes and messages reach the model as data. Approvals happen only through authenticated API calls, so no model output can approve anything.

## Repository layout

```
backend/app/
  main.py               FastAPI: REST actions, SSE timeline, role-based redaction, static UI
  runtime.py            wires the store, clock, knowledge base, tools, workspace and model gateway
  events.py, state.py   append-only event store; CaseView = fold(events)
  models.py             roles, labels, statuses and the workflow transition table
  auth/rbac.py          permission matrix (server-side only)
  agent/                intake, classifier, evidence verifier, bug engine, PM engine, ownership, orchestrator
  llm/                  schemas, gateway (tiers, cassettes, cost, budget, fallback), Claude adapter, offline model, prompts/
  tools/                read-only tool bus, git worktree workspace, diff policy guard
  static/               no-build UI (index.html, app.js, app.css, brand.css, brand/)
sandbox_app/            the target system: services, config, migrations, seed script, public tests
evals/                  dataset.json, runner.py, oracles/ (hidden acceptance tests), reports/, cassettes/
scripts/                setup.sh, record_demo.py
docs/                   ARCHITECTURE, DECISION_LOG, KNOWN_LIMITATIONS, DEMO_SCRIPT, BRAND, screenshots/, demo/
SUBMISSION.md           requirement traceability and the evaluator checklist
```
