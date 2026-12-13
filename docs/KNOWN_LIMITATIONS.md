# Known limitations

## Model
- **The offline model is rules and templates.** It knows the four seeded services and their defects (the fix playbook in `llm/scripted.py`). In offline mode, unseen requests are handled safely but not intelligently: it asks, escalates with "not localized", or drafts a generic PRD. Use live mode for real unseen problems.
- **Live mode hasn't been run against the real API.** No API key was available during development. The Claude adapter is tested against a stub client: request shape, structured-output parsing, refusals, usage, cost, cassettes, the budget cap and fallback. Run `make evals-record` before relying on live results.
- **Live prompts are untuned.** Expect some eval cases to need prompt iteration once real model output is measured.

## Engineering
- **Single node.** SQLite (WAL) with a process-local lock per case. Several API workers would need Postgres with row-level locking, or a queue.
- **Sandbox isolation is a subprocess.** Patched code and its tests run as the server's user, with a timeout but without network or filesystem isolation. Production needs an ephemeral container or microVM per attempt (gVisor or Firecracker). In Docker, the container provides the outer boundary.
- **PRs are local.** "Open PR" commits to a `fix/*` branch in the target repo and writes a summary to `.runtime/prs/`. "Merge" is a `git merge --no-ff`. There is no GitHub integration.
- **Identity is demo-grade.** The role switcher sets `X-Actor-Role` and `X-Actor-Id` headers. Production would take them from SSO claims. RBAC enforcement itself is server-side and wouldn't change.
- **Notifications stay in the app.** Nudges and updates appear in the timeline, the inbox and the Ops board. Nothing is sent to Slack or email.
- **Single repository.** Tracing across multiple repositories would need OpenTelemetry correlation.

## Product
- **Conflict extraction depends on a shared vocabulary.** Contradictions are caught mechanically when the extracted constraint uses the same `subject.attribute` as a locked decision. Paraphrases spread over many messages can still slip past extraction, so periodic human PRD review is still advisable.
- **Duplicate detection is service plus lexical similarity.** There are no semantic embeddings, so very differently worded reports of the same issue may not be linked.
- **Outcome validation reuses the acceptance oracles.** That's right for the sandbox. Production validation would compare live metrics before and after a deploy.

## UI
- **Assistive technology hasn't been tested by hand.** An accessibility audit drove fixes for keyboard use, focus, live regions, contrast and reflow, and browser tests cover the key flows. A manual pass with VoiceOver or NVDA is still recommended.
- **Phone layout is functional, not optimised.** At 400 px the page reflows into one column and the time controls are hidden.
