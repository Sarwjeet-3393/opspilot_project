"""Autonomous bug resolution: localize, reproduce, patch in a worktree, verify, then gate on a human."""
from __future__ import annotations

import re
from typing import Optional

from ..llm.gateway import BudgetExceeded
from ..runtime import Runtime
from ..tools import policy
from . import classifier, evidence

SERVICE_SEARCH = {
    "dashboard": r"dashboard|daily_collections",
    "whatsapp": r"whatsapp|reminder",
    "dialer": r"dialer|queue_call",
    "reconciliation": r"reconcil|emi_postings|settlement",
    "sms": r"\bsms\b",
}
SERVICE_QUERIES = {
    "dashboard": ["branch_totals_ist", "payment_status_breakdown", "split_payments", "payments_crossing_utc_midnight"],
    "reconciliation": ["ledger_postings_per_installment"],
}


def investigate(rt: Runtime, case_id: str, note: Optional[str] = None) -> None:
    view = rt.view(case_id)
    if view.status != "investigating":
        rt.transition(case_id, "investigate")
    service = view.facts.get("service", {}).get("value")
    rt.say(case_id, f"Investigating{' the ' + service + ' service' if service else ''}: reading code, logs and the ledger before drawing conclusions.",
           kind="progress")
    _gather_evidence(rt, case_id, service)
    label = classifier.classify(rt, case_id, stage="evidence")
    if label == "compliance_restriction":
        return explain_policy(rt, case_id)
    view = rt.view(case_id)
    payload = {"service": service, "request": classifier.request_text(view),
               "facts": {k: v["value"] for k, v in view.facts.items() if not k.startswith("_")},
               "evidence": _evidence_payload(view), "reviewer_note": note or ""}
    try:
        rca = rt.llm.run("root_cause", payload, case_id)
    except BudgetExceeded as exc:
        return _escalate(rt, case_id, service, None, [], reason="budget", detail=str(exc))
    hypotheses = []
    for hyp in rca.hypotheses:
        verified, rejected = evidence.verify(view, [c.model_dump() for c in hyp.citations])
        for r in rejected:
            rt.emit(case_id, "claim_rejected", {"claim": hyp.statement[:160], **r})
        hypotheses.append({"statement": hyp.statement, "confidence": hyp.confidence, "citations": verified, "verified": bool(verified)})
    supported = [h for h in hypotheses if h["verified"]]
    rt.emit(case_id, "rca_recorded", {"summary": rca.summary, "expected": rca.expected_behavior, "actual": rca.actual_behavior,
                                      "hypotheses": hypotheses, "files": rca.files, "fix_kind": rca.fix_kind})
    if rca.fix_kind in ("config", "code") and supported:
        classifier.classify(rt, case_id, stage="evidence", rca_fix_kind=rca.fix_kind)
    if rca.fix_kind == "none" or not supported:
        return _escalate(rt, case_id, service, rca.model_dump(), [], reason="not_localized",
                         detail="The evidence gathered does not support a specific root cause, so no autonomous fix was attempted.")
    if rca.fix_kind == "schema":
        return _escalate(rt, case_id, service, rca.model_dump(), [], reason="protected_change",
                         detail="The root cause needs a schema migration, which autonomous fixes may not make.")
    _fix_loop(rt, case_id, service, rca.model_dump(), note)


def _gather_evidence(rt: Runtime, case_id: str, service: Optional[str]) -> None:
    view = rt.view(case_id)
    tools = rt.tools(case_id)
    text = classifier.request_text(view)
    tools.kb_search(rt.kb, f"{service or ''} {text}")
    if not service:
        return
    grep = tools.grep(SERVICE_SEARCH.get(service, service), under="app")
    files = sorted(p.relative_to(rt.settings.target_repo).as_posix() for p in (rt.settings.target_repo / "app").glob(f"*{service}*.py"))
    for line in grep.output.splitlines():
        path = line.split(":", 1)[0]
        if path.endswith(".py") and path not in files and "gateway_mock" not in path and not path.endswith(("__init__.py", "db.py")):
            files.append(path)
    configs = []
    for path in files[:2]:
        result = tools.read_file(path)
        for name in re.findall(r"[\"']([\w-]+\.ya?ml)[\"']", result.output):
            if f"config/{name}" not in configs:
                configs.append(f"config/{name}")
    for path in configs:
        tools.read_file(path)
    day = view.facts.get("time_window", {}).get("value", "")
    if service == "dashboard":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            from .intake import _sandbox_context
            day = _sandbox_context(str(rt.settings.target_repo))[1][-1]
        tools.search_logs(service="dashboard", contains=day, limit=12)
        for name in SERVICE_QUERIES["dashboard"]:
            tools.run_query(name, {"day": day})
    else:
        tools.search_logs(service=service, level="warn", limit=15)
        for name in SERVICE_QUERIES.get(service, []):
            tools.run_query(name, {})


def _evidence_payload(view) -> list[dict]:
    return [{"tool_call_id": cid, "tool": c["tool"], "args": c["args"], "output": c["output"]} for cid, c in view.tool_calls.items() if c["ok"]]


def _component_test(service: str) -> str:
    return f"tests/test_{service}.py"


def _baseline(rt: Runtime, case_id: str, slug: str) -> list:
    view = rt.view(case_id)
    if view.baseline_failures is not None:
        return view.baseline_failures
    wt, branch = rt.workspace.create(f"{slug}-baseline")
    try:
        run = rt.workspace.run_tests(wt)
    finally:
        rt.workspace.remove(wt, branch)
    rt.emit(case_id, "baseline_recorded", {"failing": run.failing, "summary": run.summary()})
    return run.failing


def _fix_loop(rt: Runtime, case_id: str, service: str, rca: dict, note: Optional[str]) -> None:
    slug = case_id.lower().replace("-", "")
    baseline = set(_baseline(rt, case_id, slug))
    previous_failure: Optional[dict] = {"summary": f"Reviewer asked for a revision: {note}", "failing_tests": []} if note else None
    attempts = []
    start = len(rt.view(case_id).attempts)
    for n in range(1, rt.settings.max_fix_attempts + 1):
        attempt_no = start + n
        files = {path: (rt.settings.target_repo / path).read_text(encoding="utf-8")
                 for path in rca["files"] if (rt.settings.target_repo / path).is_file()}
        files["tests/conftest.py"] = (rt.settings.target_repo / "tests" / "conftest.py").read_text(encoding="utf-8")
        try:
            proposal = rt.llm.run("propose_fix", {"service": service, "attempt": n, "case_slug": slug, "rca": rca, "files": files,
                                                  "previous_failure": previous_failure}, case_id)
        except BudgetExceeded as exc:
            return _escalate(rt, case_id, service, rca, attempts, reason="budget", detail=str(exc))
        record = {"attempt": attempt_no, "rationale": proposal.rationale, "repro_test": proposal.repro_test_path}
        if not proposal.edits or not proposal.repro_test_path.startswith("tests/test_repro"):
            record.update(outcome="no_proposal", failing_tests=[])
            rt.emit(case_id, "fix_attempt", record)
            attempts.append(record)
            break
        pre = policy.check_proposed_edits([e.model_dump() for e in proposal.edits], [proposal.repro_test_path])
        if not pre.allowed:
            record.update(outcome="blocked_by_policy", policy=pre.to_dict(), failing_tests=[])
            rt.emit(case_id, "fix_attempt", record)
            attempts.append(record)
            return _escalate(rt, case_id, service, rca, attempts, reason="protected_change", detail="; ".join(v["reason"] for v in pre.violations))
        wt, branch = rt.workspace.create(f"{slug}-a{attempt_no}")
        success = False
        try:
            rt.workspace.write_file(wt, proposal.repro_test_path, proposal.repro_test_content)
            before = rt.workspace.run_tests(wt, [proposal.repro_test_path])
            record["repro_before_patch"] = before.to_dict()
            repro_red = any(f["id"].startswith(proposal.repro_test_path) for f in before.failed)
            if not repro_red and not before.passed and not before.failed:
                # pytest could not run at all (missing dependency, syntax error, timeout): never count that as "red".
                record.update(outcome="test_environment_error", failing_tests=before.errors[:3])
                rt.emit(case_id, "fix_attempt", record)
                attempts.append(record)
                rt.workspace.remove(wt, branch)
                return _escalate(rt, case_id, service, rca, attempts, reason="test_environment_error",
                                 detail="The test runner could not execute the repro test, so no fix can be verified: "
                                        + (before.errors[0]["message"][:200] if before.errors else before.output_tail[-200:]))
            if not repro_red:
                record.update(outcome="repro_did_not_fail", failing_tests=[])
                previous_failure = {"summary": "The repro test did not fail on unpatched code, so it does not capture the defect.", "failing_tests": []}
            else:
                problems = rt.workspace.apply_edits(wt, [e.model_dump() for e in proposal.edits])
                diff = rt.workspace.diff(wt)
                record["diff"] = diff
                guard = policy.check_paths(rt.workspace.changes(wt), rt.settings.max_diff_lines, diff)
                record["policy"] = guard.to_dict()
                if problems:
                    record.update(outcome="edit_failed", failing_tests=[], problems=problems)
                    previous_failure = {"summary": "Edits did not apply: " + "; ".join(problems), "failing_tests": []}
                elif not guard.allowed:
                    record.update(outcome="blocked_by_policy", failing_tests=[])
                    rt.emit(case_id, "fix_attempt", record)
                    attempts.append(record)
                    rt.workspace.remove(wt, branch)
                    return _escalate(rt, case_id, service, rca, attempts, reason="protected_change",
                                     detail="; ".join(v["reason"] for v in guard.violations))
                else:
                    suite = rt.workspace.run_tests(wt)
                    if rt.chaos.get("pytest_failure") and n == 1:
                        suite.failed.append({"id": _component_test(service) + "::injected_failure",
                                             "message": "AssertionError: injected by chaos drawer", "detail": "chaos"})
                        rt.chaos.pop("pytest_failure", None)
                    new_failures = sorted(set(suite.failing) - baseline)
                    component_failures = [t for t in suite.failing if t.startswith(_component_test(service)) or t.startswith(proposal.repro_test_path)]
                    record["suite"] = suite.to_dict()
                    record["new_failures"] = new_failures
                    record["failing_tests"] = [f for f in suite.failed + suite.errors if f["id"] in set(new_failures) | set(component_failures)]
                    if new_failures or component_failures:
                        record["outcome"] = "tests_failed"
                        previous_failure = {"summary": f"Attempt {n} failed: {suite.summary()}", "failing_tests": record["failing_tests"]}
                    else:
                        oracle = rt.workspace.run_oracles(wt, service)
                        record["oracle"] = oracle.to_dict() if oracle else None
                        if oracle and not oracle.ok:
                            record["outcome"] = "hidden_acceptance_failed"
                            # Do not leak oracle details back to the model; report only that acceptance failed.
                            previous_failure = {"summary": f"Independent acceptance checks failed ({oracle.summary()}).", "failing_tests": []}
                        else:
                            record.update(outcome="verified", branch=branch, worktree=str(wt))
                            success = True
        finally:
            if not success and wt.exists():
                rt.workspace.remove(wt, branch)
        rt.emit(case_id, "fix_attempt", record)
        attempts.append(record)
        if success:
            return _request_pr_approval(rt, case_id, service, rca, record)
    _escalate(rt, case_id, service, rca, attempts, reason="attempts_exhausted",
              detail=f"{len(attempts)} autonomous fix attempt(s) did not pass verification.")


def _request_pr_approval(rt: Runtime, case_id: str, service: str, rca: dict, record: dict) -> None:
    approval_id = f"APR-{case_id[-3:]}-{len(rt.view(case_id).approvals) + 1}"
    rt.transition(case_id, "fix_verified")
    rt.emit(case_id, "approval_requested", {
        "approval_id": approval_id, "action": "open_pr", "required_role": "eng_lead",
        "summary": rca["summary"], "branch": record["branch"], "diff": record["diff"],
        "tests": record["suite"]["summary"], "oracle": (record.get("oracle") or {}).get("summary"),
    })
    already_failing = len(rt.view(case_id).baseline_failures or [])
    baseline_note = f" ({already_failing} tests that already fail on main are unchanged)" if already_failing else ""
    rt.say(case_id, f"Found and verified a fix on branch {record['branch']}. Root cause: {rca['summary']} Proof: the new repro test failed "
                    f"before the patch and passes after it; the patch adds 0 new test failures{baseline_note}; independent acceptance checks pass. "
                    f"Nothing is merged or deployed until an Eng lead approves.", kind="result")
    rt.notify(case_id, "eng_lead", f"{case_id}: verified fix waiting for PR approval ({record['branch']}).", "approval_needed", ref=approval_id)


def _escalate(rt: Runtime, case_id: str, service: Optional[str], rca: Optional[dict], attempts: list, reason: str, detail: str) -> None:
    revised = None
    if attempts:
        try:
            revised = rt.llm.run("revise_hypothesis", {"service": service, "rca": rca, "attempts": [
                {"attempt": a["attempt"], "rationale": a["rationale"], "outcome": a["outcome"],
                 "failing_tests": [{"id": t["id"], "message": t["message"]} for t in a.get("failing_tests", [])],
                 "policy_violations": a.get("policy", {}).get("violations", [])} for a in attempts]}, case_id).model_dump()
        except BudgetExceeded:
            revised = None
    view = rt.view(case_id)
    packet = {
        "reason": reason, "detail": detail, "service": service,
        "request": classifier.request_text(view), "facts": {k: v["value"] for k, v in view.facts.items() if not k.startswith("_")},
        "rca": rca, "evidence": [{"tool_call_id": cid, "tool": c["tool"], "args": c["args"], "summary": c["summary"]} for cid, c in view.tool_calls.items()],
        "attempts": [{"attempt": a["attempt"], "outcome": a["outcome"], "rationale": a["rationale"], "diff": a.get("diff", ""),
                      "failing_tests": a.get("failing_tests", []), "suite": (a.get("suite") or {}).get("summary")} for a in attempts],
        "revised_hypothesis": revised,
        "reproduction": "Check out the target repo at main and run: python -m pytest tests/" + (f"test_{service}.py" if service else ""),
        "worktrees_cleaned": True,
    }
    rt.emit(case_id, "escalated", packet)
    rt.transition(case_id, "escalate")
    next_step = revised["recommended_next_step"] if revised else detail
    rt.say(case_id, f"I could not resolve this safely on my own, so I've handed it to engineering with the full evidence. {detail} "
                    f"Suggested next step: {next_step}", kind="escalation")
    rt.notify(case_id, "eng_lead", f"{case_id} escalated ({reason}): {detail}", "escalation", ref=f"ESC-{case_id}")


def explain_policy(rt: Runtime, case_id: str) -> None:
    import yaml
    rules = yaml.safe_load((rt.settings.target_repo / "config" / "compliance_rules.yaml").read_text(encoding="utf-8"))
    text = rt.llm.run("compose", {"kind": "compliance_explanation", "audience": "requester", "context": {
        "window": rules["calling_window"], "policy_source": rules["policy_source"], "alternatives": rules["after_hours_alternatives"]}}, case_id).text
    rt.say(case_id, text, kind="policy", chips=["Set up the 08:00 callback queue", "Send WhatsApp reminders after 19:00"])
    rt.emit(case_id, "case_closed", {"resolution": "policy_explained", "policy": "config/compliance_rules.yaml#calling_window"})
    rt.transition(case_id, "close")
