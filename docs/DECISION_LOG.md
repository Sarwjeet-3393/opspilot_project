# Decision log

## 2026-12-12: Event-sourced case log instead of mutable tables
Classification history, PRD versions, conflicts, approvals and audit all need to be immutable and explainable. A single append-only log with triggers gives that by construction, along with time travel and a UI timeline at no extra cost.
**Rejected:** the blueprint's nine mutable Postgres tables. They need discipline to stay append-only and must be kept in sync with one another.

## 2026-12-12: Plain transition table instead of LangGraph
Evaluators ask for live workflow changes. A `(status, trigger) -> status` dict is about 40 lines, is testable, and makes illegal shortcuts impossible. Human-in-the-loop gates are ordinary statuses (`awaiting_*`), so no interrupt mechanism is needed.
**Trade-off:** no built-in graph visualisation; the transition table serves that role in the docs.

## 2026-12-12: SQLite (WAL) instead of Postgres + pgvector
This is a single-node demo, and FTS5 with BM25 covers duplicate detection and knowledge retrieval on a corpus this small. There's no service to run and evals get a fresh store per case in milliseconds.
**Revisit when:** there are multiple API instances, or the knowledge base grows past a few thousand docs and needs semantic recall (add embeddings + RRF).

## 2026-12-12: Reproduce-before-repair with hidden oracles
"Tests pass" is easy to game: delete the test, or write a test that never fails. Requiring a repro that is red before the patch, comparing against a baseline, and running acceptance tests the agent can't read makes "verified" mean something.

## 2026-12-12: Escalation is driven by policy, not only by attempt count
The reconciliation defect needs an idempotency key enforced by the database, which means a migration, and migrations are protected. Escalation also triggers on protected changes, unlocalizable causes and budget.

## 2026-12-12: Typed decision ledger and mechanical conflict detection
The model only extracts constraints; code decides whether they contradict. This makes conflict recall testable, and the tiers (preference, policy, regulatory) decide who may resolve each conflict. Regulatory conflicts cannot be resolved in favor of the new proposal by anyone.

## 2026-12-12: Deterministic offline model + record/replay cassettes
Demos and CI must not depend on network access or spend money. The offline model implements every task contract; `record` and `replay` capture live Claude runs. The harness is shared across all modes.

## 2026-12-12: No-build UI served by FastAPI
One page with three panes (queue, timeline, state rail), driven by Server-Sent Events. No Node toolchain to install for evaluators.
**Rejected:** Next.js. It adds a second runtime and a build step for a single-route application.

## 2026-12-12: Claude models for the two tiers
`claude-haiku-5-5` for high-volume extraction and messaging; `claude-opus-5-5` for root cause, patches, PRDs and classification with evidence. Both use structured outputs. Opus 5.5 rejects forced `tool_choice`, so JSON comes from `output_config.format`, not from forcing a tool call.

## 2026-12-12: Preserve seeded faults; tests describe correct behaviour
The sandbox's public tests fail on `main` for the seeded defects. A correct fix therefore turns them green, and a regression shows up as a *new* failure relative to the baseline.

## 2026-12-12: Offline fallback with a circuit breaker
A live demo must survive bad Wi-Fi, a missing key or a refusal. Any primary-model failure is answered by the offline model, and the fallback is recorded on the event with its reason and shown in the UI. Connection and authentication failures open a 5-minute circuit so every step doesn't pay a timeout. `OPSPILOT_FALLBACK=0` surfaces the errors instead.

## 2026-12-12: Specialist reviews for brand, accessibility and UX
Three specialist passes ran in parallel, with ownership split by file to avoid edit conflicts. A branding pass owned `brand.css`, `static/brand/` and `docs/BRAND.md`. An accessibility audit and a UX critique were read-only and fed fixes into the shared files. Their findings changed product behaviour, not just styling:
- The verification checklist no longer puts a green tick next to "4 failed" (baseline failures are explained).
- Relabelling a case can't make the stepper show steps that never happened.
- Escalations get an explicit owner.
- Panels never rebuild while someone is typing a reason.

## 2026-12-13: A broken test environment is never "red"
Verifying the Docker image exposed a hole: with pytest missing, every run crashed at collection, and the loop counted that crash as "the repro test fails before the patch". "Red" now requires a failure inside the repro test itself. A runner that can't execute tests escalates as `test_environment_error`. pytest moved to the runtime requirements because the agent runs it.
