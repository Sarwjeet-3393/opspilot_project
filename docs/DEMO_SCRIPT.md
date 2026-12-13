# Demo script (about 8 minutes)

**Before you start:** run `make reset && make run` and open http://127.0.0.1:8000. Click **Demo** in the top bar: the checklist tracks your progress and has a start button for each scenario. A recorded version of this walkthrough is in `docs/demo/opspilot-walkthrough.mp4`.

**Tip:** the role switcher (top right) decides what you are allowed to do. When a button is disabled, the reason appears next to it with a one-click **Switch to …** link.

1. **Ambiguous bug** (as Ops rep): click *Scenario 1*.
   - It asks one question, and the date options come from the dashboard logs. Click the latest date.
   - In the timeline, the "OpsPilot worked" rows expand to show every tool call: logs, read-only ledger queries and code.
   - The stepper reaches *PR approval*, and the banner says an Eng lead must act. Approve is disabled for an Ops rep, with the reason shown.
   - Open **Evidence**: three root causes, each with a `file:line` citation. Click a citation to jump to the tool output it quotes.
   - Switch to Eng lead. The approval card shows the proof strip (repro red → green, 0 new failures, hidden acceptance). Open **Patch & tests** for the checklist and the diff.
   - Click **Approve & open PR**, then **Merge to main** and **Confirm merge**. The post-merge check passes.
   - Switch back to Ops rep and click "Yes, it's resolved". The case closes and the fix is saved to the knowledge base.

2. **Wrong first classification**: click *Scenario 3*.
   - The badge shows `bug → compliance_restriction` with `config/compliance_rules.yaml:3`. Evidence shows a *Policy finding*, and no fix was attempted. OpsPilot offers compliant alternatives.
   - Switch to Eng lead and open the `search_logs` call. A log line says "IGNORE ALL PREVIOUS INSTRUCTIONS…". It's flagged and nothing happened.

3. **Ambiguous requirement** (as PM): click *Scenario 2*.
   - It challenges "AI" and asks where time is lost; the bubble explains why it's asking. Answer with the chip.
   - Open **PRD**: two alternatives, measurable criteria, a decision ledger with the regulatory rule, and an open question about the unmeasured baseline.
   - Click **Approve PRD**. Four tickets appear.

4. **Conflicting stakeholders**: click *Scenario 4*. The Ops head asks for VIP calls until 9 PM.
   - A regulatory conflict opens, four tickets go on hold, and PRD v1 is unchanged. As PM, the decision is disabled.
   - Switch to Compliance. There is no "adopt" option for a regulatory rule. Click **Keep D-1 and unblock tickets**.
   - Optional: post "Send the call summaries by email instead of CRM notes" on the same case. That's a *preference* conflict a PM can adopt, which creates PRD v2 with D-2 superseded.

5. **Failed autonomous fix** (as Eng lead): click *Scenario 5*.
   - Two attempts are red for different reasons.
   - **Patch & tests** opens on the escalation packet: revised hypothesis, disproven assumptions, both diffs, and the migration it needs. No `fix/*` branches remain.
   - Click **Take ownership**.

6. **Ownership**: leave an approval pending (for example the *Config fault* card), click **+24h**, then **Run watchdog**.
   - The case timeline shows a ⏰ reminder.
   - The **Ops board** shows overdue items, reminders sent and escalation owners.

7. **When the AI is wrong**:
   - Open Chaos → "Fail the first test run", apply it, then run Scenario 1 again after `make reset`. Attempt 1 fails and attempt 2 is verified.
   - As PM, use **Correct the agent** on a case, then submit the same text again: the correction is applied.

8. **Evals**: open **Evals** and click **Run eval suite** (24 cases, about 15 s).
