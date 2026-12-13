# OpsPilot: submission guide

This page lets you check the submission in about 10 minutes. It lists what is delivered, where each requirement is implemented, and which automated test proves it.

## 1. Run it

```bash
./scripts/setup.sh && make run      # http://127.0.0.1:8000, offline: no key, network or database needed
# or
docker compose up --build
```

Verify everything in one go:

```bash
make test     # 58 tests: 48 unit + API, 10 Playwright browser tests driving the real UI
make evals    # 24 eval cases through the HTTP API -> evals/reports/latest.md
```

## 2. Deliverables

| Deliverable | Where |
|---|---|
| Working application (API, agent, UI) | `backend/app/`. Run with `make run` or `docker compose up --build` |
| Realistic target system with seeded defects | `sandbox_app/`: dashboard, dialer, WhatsApp and reconciliation services, ledger DB, logs |
| Hidden acceptance tests the agent can't read | `evals/oracles/` |
| Automated eval suite and latest report | `evals/dataset.json`, `evals/runner.py`, `evals/reports/latest.md` |
| Unit, API and browser tests | `backend/tests/` |
| Demo video (captioned, 92 s, all five scenarios) | `docs/demo/opspilot-walkthrough.mp4`; regenerate with `make demo-video` |
| Demo talk track | `docs/DEMO_SCRIPT.md` |
| Architecture | `docs/ARCHITECTURE.md` |
| Decisions and trade-offs | `docs/DECISION_LOG.md` |
| Known limitations | `docs/KNOWN_LIMITATIONS.md` |
| Brand and UI guidelines | `docs/BRAND.md` |
| Screenshots | `docs/screenshots/` |

## 3. Mandatory scenarios

| Scenario | Implemented in | Proven by |
|---|---|---|
| 1. Ambiguous bug: minimal questions, evidence, verified fix, human approval | `agent/intake.py`, `agent/bug_engine.py`, `tools/workspace.py` | `test_scenario_1_ambiguous_bug_to_merged_and_validated`, `test_scenario_1_through_the_ui`, evals `amb-01`, `bug-10`, `bug-14` |
| 2. Ambiguous requirement: challenge the solution bias, PRD | `agent/intake.py` (solution-bias gate), `agent/pm_engine.py` | `test_scenario_2_and_4_prd_then_regulatory_conflict`, evals `amb-02`, `prd-15` |
| 3. Incorrect first classification: evidence-driven reclassification | `agent/classifier.py`, `agent/evidence.py` | `test_scenario_3_reclassified_with_policy_citation`, `test_scenario_3_shows_reclassification_badge`, eval `cls-08` |
| 4. Conflicting stakeholders: no silent overwrite | `agent/pm_engine.py` (`contradicts`, tiers) | `test_conflict_math`, `test_scenarios_2_and_4_prd_and_conflict`, evals `prd-16`, `prd-17`, `prd-18` |
| 5. Failed autonomous fix: bounded retries, escalation packet | `agent/bug_engine.py` (`_fix_loop`, `_escalate`) | `test_scenario_5_escalates_with_packet_and_clean_worktrees`, eval `bug-12` |

## 4. Capabilities and how they're verified

| Capability | What to look for | Evidence |
|---|---|---|
| Intelligent requirement gathering | It asks only for slots tools can't fill; question choice is based on value of information; at most 3 questions | evals `amb-01`–`amb-04` (0 questions when context is complete) |
| Classification and reclassification | Append-only classification history; a compliance label needs a verified policy citation | `test_evidence_verifier_rejects_invented_quotes`, eval `cls-08` |
| Duplicate detection | Links to the open case and subscribes the requester | eval `cls-07` |
| Autonomous bug resolution | Repro red before the patch, no new failures against a baseline, component tests, hidden oracles, diff policy guard | `test_policy_*`, evals `bug-10`, `bug-11`, `bug-13` (recovers from an injected test failure) |
| Safe escalation | Triggered by attempts exhausted, a protected change, an unlocalizable cause, the budget, or a broken test environment | `test_broken_test_environment_is_never_counted_as_red`, evals `bug-12`, `cls-09` |
| AI PM | Two or more alternatives, measurable criteria, typed decisions, tickets only after approval | eval `prd-15` |
| Ownership and follow-ups | SLA nudges once per window, outcome check after merge, reopen when still broken, take ownership | `test_watchdog_nudges_once_per_sla_window`, `test_taking_ownership_stops_escalation_nudges`, evals `own-22`, `own-23` |
| Learning from humans | A correction becomes a KB rule and a regression eval case | eval `learn-24`, `python -m evals.runner --learned` |
| RBAC and security | Server-side permissions; prompt injection in messages and in logs is ignored; read-only SQL | `test_rbac_*`, `test_tool_bus_*`, evals `sec-19`–`sec-21` |
| Observability and cost | Every tool and model call is an event with latency, tokens and cost; per-case budget cap | timeline ("Show every agent step"), `test_gateway_records_cost_and_writes_cassettes`, `test_budget_cap_stops_live_calls` |
| Resilience | Offline fallback and circuit breaker; tool timeout retried once | `test_outage_falls_back_to_offline_model_and_opens_circuit`, `test_tool_timeout_is_retried_once` |
| Immutable history | Events table rejects UPDATE and DELETE; PRD versions are preserved | `test_events_are_append_only`, eval `prd-17` (`prd_v1_preserved`) |
| Accessible, role-aware UI | Keyboard support, screen-reader announcements, reflow at 400 px, permission reasons with a role switch | `backend/tests/test_browser.py` (10 tests in Chromium) |

## 5. Live evaluation probes

- **"Change a core workflow live."** Statuses change only through the table in `backend/app/models.py` (`TRANSITIONS`). For example, adding a `security_incident` class that routes to an Admin approval takes four steps: add one enum value, add one transition row, add one branch in `orchestrator._advance`, and add one line to `llm/prompts/classify.md`. Then add an eval case to `evals/dataset.json` and run `make evals`.
- **"Here's a problem you haven't seen."** Type it on the start page. In offline mode the agent responds safely: it asks, escalates with "not localized", or drafts a generic PRD. It never invents a fix (eval `cls-09`). In live mode (`ANTHROPIC_API_KEY` in `.env`), Claude handles it through the same harness.
- **"Show us the AI being wrong."** Try any of these:
  - Chaos → "Fail the first test run", then Scenario 1: attempt 1 fails and attempt 2 is verified.
  - Correct the agent on any case: the correction is applied to the next identical request.
  - Scenario 3: the first label was wrong, and evidence fixed it.
  - Scenario 5: the agent gives up safely rather than shipping a guess.

## 6. Read this before judging

- **The offline model is rule-based.** It knows the seeded defects, so the demo and the evals run deterministically without network access. Treat it as recorded model output. The harness around it (verification, policy, approvals, conflicts) is real and identical in live mode.
- **Live Claude mode is implemented, but this build hasn't been run against the real API.** No key was available. The adapter is tested against a stub client, and offline fallback keeps the demo working either way. `make evals-record` produces a real run.
- Everything else, including the Docker image, was verified on this machine. See `docs/KNOWN_LIMITATIONS.md` for the full list.
