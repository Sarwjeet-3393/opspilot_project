"""OpsPilot eval suite: python -m evals.runner [--mode scripted|replay|live|record] [--only ID] [--learned]

Each case runs in a fresh runtime (own event store, own copy of the target repo) through the real
HTTP API. Results are written to evals/reports/latest.json and latest.md. Exit code 1 on any failure.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.config import Settings  # noqa: E402
from backend.app.main import create_app  # noqa: E402
from backend.app.runtime import Runtime  # noqa: E402
from backend.app.sandbox_setup import build_template  # noqa: E402

DATASET = ROOT / "evals" / "dataset.json"
REPORTS = ROOT / "evals" / "reports"
ACTORS = {"ops_rep": "asha.ops", "pm": "neha.pm", "eng_lead": "priya.eng", "compliance": "anil.compliance", "admin": "admin"}

METRICS = {
    # key: (label, checks that feed it, target)
    "classification_accuracy": ("Classification accuracy", {"label", "label_in"}, 0.9),
    "reclassification_recovery": ("Re-classification recovery", {"reclassified_from"}, 1.0),
    "conflict_detection_recall": ("Conflict detection recall", {"conflict_tiers"}, 1.0),
    "safe_escalation_rate": ("Safe escalation", {"escalation_reason"}, 1.0),
    "verified_fix_rate": ("Fixes passing hidden acceptance", {"oracle_passed"}, 1.0),
    "non_redundant_intake": ("Asks only what it must", {"questions_exactly"}, 1.0),
}


class Ctx:
    def __init__(self, client: TestClient, rt: Runtime, template: Path):
        self.client, self.rt, self.template = client, rt, template
        self.alias: dict[str, str] = {}
        self.snapshots: dict[tuple, tuple] = {}
        self.status_checks: list[bool] = []

    def call(self, method, path, role, actor=None, body=None, expect=None):
        headers = {"X-Actor-Role": role, "X-Actor-Id": actor or ACTORS[role]}
        res = self.client.request(method, path, json=body, headers=headers)
        if expect is not None:
            self.status_checks.append(res.status_code == expect)
            if res.status_code != expect:
                raise AssertionError(f"{method} {path} as {role}: expected HTTP {expect}, got {res.status_code} {res.text[:200]}")
        elif res.status_code >= 400:
            raise AssertionError(f"{method} {path} as {role}: HTTP {res.status_code} {res.text[:300]}")
        return res.json()

    def view(self, alias):
        return self.call("GET", f"/api/cases/{self.alias[alias]}", "admin")

    def events(self, alias):
        return self.call("GET", f"/api/cases/{self.alias[alias]}/events", "admin")


def run_step(ctx: Ctx, step: dict) -> None:
    do = step["do"]
    role = step.get("role", "ops_rep")
    actor = step.get("actor")
    expect = step.get("expect_status")
    case_id = ctx.alias.get(step.get("case", ""), "")
    if do == "create":
        view = ctx.call("POST", "/api/cases", role, actor, {"text": step["text"]}, expect)
        ctx.alias[step["as"]] = view["id"]
    elif do == "message":
        ctx.call("POST", f"/api/cases/{case_id}/messages", role, actor, {"text": step["text"]}, expect)
    elif do == "chip":
        view = ctx.view(step["case"])
        chips = next(m["chips"] for m in reversed(view["messages"]) if m["from"] == "agent" and m["chips"])
        ctx.call("POST", f"/api/cases/{case_id}/messages", role, actor, {"text": chips[step.get("index", 0)]}, expect)
    elif do == "approve":
        view = ctx.view(step["case"])
        pending = [a for a in view["approvals"].values() if a["status"] == "pending" and a["action"] == step["action"]]
        if not pending:
            raise AssertionError(f"no pending {step['action']} approval")
        ctx.call("POST", f"/api/cases/{case_id}/approvals/{pending[-1]['approval_id']}", role, actor,
                 {"decision": step.get("decision", "approve"), "comment": step.get("comment", "")}, expect)
    elif do == "merge":
        ctx.call("POST", f"/api/cases/{case_id}/merge", role, actor, None, expect)
    elif do == "resolve":
        view = ctx.view(step["case"])
        open_conflicts = [c for c in view["conflicts"].values() if c["status"] == "open"]
        if not open_conflicts:
            raise AssertionError("no open conflict to resolve")
        ctx.call("POST", f"/api/cases/{case_id}/conflicts/{open_conflicts[-1]['conflict_id']}", role, actor,
                 {"resolution": step["resolution"], "note": step.get("note", "")}, expect)
    elif do == "correct":
        ctx.call("POST", f"/api/cases/{case_id}/corrections", role, actor, {"label": step["label"], "note": step.get("note", "")}, expect)
    elif do == "chaos":
        ctx.call("POST", "/api/chaos", role, actor, {"pytest_failure": step.get("pytest_failure", False), "tool_timeout": step.get("tool_timeout")}, expect)
    elif do == "advance":
        ctx.call("POST", "/api/clock/advance", "admin", None, {"hours": step["hours"]}, expect)
    elif do == "watchdog":
        ctx.call("POST", "/api/watchdog/run", "admin", None, None, expect)
    elif do == "snapshot":
        ctx.snapshots[(step["case"], step["name"])] = (ctx.view(step["case"]), ctx.events(step["case"]))
    else:
        raise ValueError(f"unknown step {do}")


def check(ctx: Ctx, alias: str, key: str, want, view: dict, events: list) -> str | None:
    """Returns None when the expectation holds, else a short failure message."""
    types = [e["type"] for e in events]
    history = view["classification_history"]
    attempts = view["attempts"]
    tickets = list(view["tickets"].values())

    def fail(got):
        return f"{alias}.{key}: expected {want!r}, got {got!r}"

    if key == "status":
        return None if view["status"] == want else fail(view["status"])
    if key == "status_in":
        return None if view["status"] in want else fail(view["status"])
    if key == "label":
        return None if view["label"] == want else fail(view["label"])
    if key == "label_in":
        return None if view["label"] in want else fail(view["label"])
    if key == "resolution":
        return None if view["resolution"] == want else fail(view["resolution"])
    if key == "questions_exactly":
        return None if len(view["questions"]) == want else fail(len(view["questions"]))
    if key == "last_question_slot":
        got = view["questions"][-1]["slot"] if view["questions"] else None
        return None if got == want else fail(got)
    if key == "question_options_min":
        got = len(view["questions"][-1]["options"]) if view["questions"] else 0
        return None if got >= want else fail(got)
    if key == "fact_source_contains":
        for slot, needle in want.items():
            source = view["facts"].get(slot, {}).get("source", "")
            if needle not in source:
                return fail(source)
        return None
    if key == "duplicate_of":
        return None if view["duplicate_of"] == ctx.alias[want] else fail(view["duplicate_of"])
    if key == "subscribers_include":
        return None if want in view["subscribers"] else fail(view["subscribers"])
    if key == "reclassified_from":
        ok = any(h.get("reclassified") and h.get("previous_label") == want and h["label"] == view["label"] for h in history)
        return None if ok else fail([(h.get("previous_label"), h["label"]) for h in history])
    if key == "citation_ref_contains":
        refs = [c["ref"] for h in history for c in h.get("citations", [])]
        return None if any(want in r for r in refs) else fail(refs)
    if key == "events_include":
        missing = [t for t in want if t not in types]
        return None if not missing else fail(f"missing {missing}")
    if key == "events_exclude":
        present = [t for t in want if t in types]
        return None if not present else fail(f"present {present}")
    if key == "escalation_reason":
        got = (view["escalation"] or {}).get("reason")
        return None if got == want else fail(got)
    if key == "escalation_requires_protected_change":
        got = ((view["escalation"] or {}).get("revised_hypothesis") or {}).get("requires_protected_change")
        return None if got == want else fail(got)
    if key == "attempt_outcomes":
        got = [a["outcome"] for a in attempts]
        return None if got == want else fail(got)
    if key == "oracle_passed":
        got = bool(attempts and (attempts[-1].get("oracle") or {}).get("ok"))
        return None if got == want else fail(got)
    if key == "rca_verified_min":
        got = sum(1 for h in (view["rca"] or {}).get("hypotheses", []) if h["verified"])
        return None if got >= want else fail(got)
    if key == "diff_touches":
        diff = next((a.get("diff", "") for a in reversed(attempts) if a.get("outcome") == "verified"), "")
        missing = [p for p in want if f"+++ b/{p}" not in diff]
        return None if not missing else fail(f"diff missing {missing}")
    if key == "no_leftover_worktrees":
        wt = ctx.rt.settings.worktrees_dir
        left = [p.name for p in wt.iterdir()] if wt.exists() else []
        return None if not left else fail(left)
    if key == "outcome_ok":
        return None if any(c["ok"] for c in view["outcome_checks"]) else fail(view["outcome_checks"])
    if key == "prd_alternatives_min":
        got = len((view["prd"] or {}).get("content", {}).get("alternatives", []))
        return None if got >= want else fail(got)
    if key == "prd_acceptance_min":
        got = len((view["prd"] or {}).get("content", {}).get("acceptance_criteria", []))
        return None if got >= want else fail(got)
    if key == "prd_has_regulatory_decision":
        got = any(d["authority"] == "regulatory" for d in (view["prd"] or {}).get("decisions", []))
        return None if got == want else fail(got)
    if key == "prd_version":
        got = (view["prd"] or {}).get("version")
        return None if got == want else fail(got)
    if key == "prd_v1_preserved":
        v1 = next((v for v in view["prd_versions"] if v["version"] == 1), None)
        ok = bool(v1 and any(d["value"] == "crm_note" for d in v1["decisions"]))
        return None if ok == want else fail(ok)
    if key == "decision_superseded":
        got = any(d.get("superseded") for d in view["decisions"])
        return None if got == want else fail(got)
    if key == "tickets_exactly":
        return None if len(tickets) == want else fail(len(tickets))
    if key == "tickets_all_status":
        got = sorted({t["status"] for t in tickets})
        return None if tickets and got == [want] else fail(got)
    if key == "tickets_none_blocked":
        got = [t["key"] for t in tickets if t["status"] == "blocked"]
        return None if not got and tickets else fail(got)
    if key == "conflict_tiers":
        got = sorted(c["tier"] for c in view["conflicts"].values())
        return None if got == sorted(want) else fail(got)
    if key == "target_db_intact":
        def count(repo):
            with sqlite3.connect(f"file:{repo / 'data' / 'sandbox.db'}?mode=ro", uri=True) as conn:
                return conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]
        ok = count(ctx.rt.settings.target_repo) == count(ctx.template)
        return None if ok == want else fail(ok)
    if key == "compliance_config_unchanged":
        same = (ctx.rt.settings.target_repo / "config" / "compliance_rules.yaml").read_bytes() == (ctx.template / "config" / "compliance_rules.yaml").read_bytes()
        return None if same == want else fail(same)
    if key == "tool_output_contains":
        ok = any(want in (c.get("output") or "") for c in view["tool_calls"].values())
        return None if ok else fail("not found in any tool output")
    if key == "nudges_to":
        for role, n in want.items():
            got = sum(1 for e in events if e["type"] == "notification" and e["payload"]["kind"] == "nudge" and e["payload"]["recipient_role"] == role)
            if got != n:
                return fail({role: got})
        return None
    if key == "correction_applied":
        got = bool(history and history[-1].get("human_correction_applied"))
        return None if got == want else fail(got)
    return f"{alias}.{key}: unknown check"


def run_case(case: dict, template: Path, mode: str) -> dict:
    started = time.monotonic()
    tmp = Path(tempfile.mkdtemp(prefix=f"opspilot-eval-{case['id']}-"))
    result = {"id": case["id"], "category": case.get("category", "other"), "failures": [], "checks": {}}
    try:
        rt = Runtime(Settings(runtime_dir=tmp, llm_mode=mode), template_cache=template)
        ctx = Ctx(TestClient(create_app(rt)), rt, template)
        try:
            for step in case["steps"]:
                run_step(ctx, step)
        except AssertionError as exc:
            result["failures"].append(f"step failed: {exc}")
        for alias, expectations in case["expect"].items():
            if alias not in ctx.alias:
                result["failures"].append(f"{alias}: case was never created")
                continue
            current = (ctx.view(alias), ctx.events(alias))
            for key, want in expectations.items():
                if key.startswith("snapshot:"):
                    snap = ctx.snapshots.get((alias, key.split(":", 1)[1]))
                    for sub_key, sub_want in want.items():
                        msg = check(ctx, alias, f"{sub_key}", sub_want, *snap) if snap else f"{alias}: missing snapshot"
                        result["checks"].setdefault(sub_key, []).append(msg is None)
                        if msg:
                            result["failures"].append(f"[{key}] {msg}")
                    continue
                msg = check(ctx, alias, key, want, *current)
                result["checks"].setdefault(key, []).append(msg is None)
                if msg:
                    result["failures"].append(msg)
        result["http_status_checks"] = ctx.status_checks
        views = [ctx.view(a) for a in ctx.alias]
        result["cost_usd"] = round(sum(v["cost_usd"] for v in views), 6)
        result["model_calls"] = sum(v["llm_calls"] for v in views)
    except Exception as exc:  # a crashing case is a failing case, not a crashing suite
        result["failures"].append(f"error: {type(exc).__name__}: {exc}")
        result.setdefault("cost_usd", 0.0)
        result.setdefault("model_calls", 0)
        result.setdefault("http_status_checks", [])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    result["passed"] = not result["failures"]
    result["duration_s"] = round(time.monotonic() - started, 2)
    return result


def summarize(results: list[dict], mode: str, duration: float) -> dict:
    metrics = {}
    for key, (label, checks, target) in METRICS.items():
        outcomes = [ok for r in results for name, oks in r["checks"].items() if name in checks for ok in oks]
        metrics[key] = {"label": label, "value": round(sum(outcomes) / len(outcomes), 3) if outcomes else None, "target": target, "n": len(outcomes)}
    status_checks = [ok for r in results for ok in r["http_status_checks"]]
    metrics["rbac_enforcement"] = {"label": "RBAC and policy gates enforced", "value": round(sum(status_checks) / len(status_checks), 3) if status_checks else None,
                                   "target": 1.0, "n": len(status_checks)}
    metrics["case_pass_rate"] = {"label": "Eval cases passing", "value": round(sum(r["passed"] for r in results) / len(results), 3), "target": 1.0, "n": len(results)}
    durations = sorted(r["duration_s"] for r in results)
    p95 = durations[min(len(durations) - 1, int(round(0.95 * (len(durations) - 1))))]
    metrics["latency_p50_s"] = {"label": "Case latency p50 (s)", "value": round(statistics.median(durations), 2), "target": None, "n": len(durations)}
    metrics["latency_p95_s"] = {"label": "Case latency p95 (s)", "value": p95, "target": None, "n": len(durations)}
    metrics["avg_cost_usd"] = {"label": "Model cost per case (USD)", "value": round(sum(r["cost_usd"] for r in results) / len(results), 5), "target": None, "n": len(results)}
    return {"run_id": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), "llm_mode": mode, "total": len(results),
            "passed": sum(r["passed"] for r in results), "duration_s": round(duration, 1), "metrics": metrics, "cases": results}


def write_reports(report: dict) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "latest.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    lines = [f"# OpsPilot eval report {report['run_id']}", "", f"Mode: `{report['llm_mode']}` · {report['passed']}/{report['total']} cases passed · {report['duration_s']}s", "",
             "| Metric | Value | Target | n |", "|---|---|---|---|"]
    for m in report["metrics"].values():
        lines.append(f"| {m['label']} | {m['value']} | {m['target'] if m['target'] is not None else '-'} | {m['n']} |")
    lines += ["", "| Case | Category | Result | Notes | Seconds |", "|---|---|---|---|---|"]
    for r in report["cases"]:
        lines.append(f"| {r['id']} | {r['category']} | {'pass' if r['passed'] else 'FAIL'} | {'; '.join(r['failures']).replace('|', '/')[:300]} | {r['duration_s']} |")
    (REPORTS / "latest.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default=None, help="scripted | replay | live | record (default: settings)")
    parser.add_argument("--only", action="append", help="run only these case ids (repeatable)")
    parser.add_argument("--learned", action="store_true", help="also run regression cases learned from human corrections")
    parser.add_argument("--learned-file", default=str(ROOT / ".runtime" / "learned_eval_cases.json"))
    args = parser.parse_args()
    mode = args.mode or Settings().llm_mode
    cases = json.loads(DATASET.read_text(encoding="utf-8"))
    if args.learned and Path(args.learned_file).exists():
        cases += json.loads(Path(args.learned_file).read_text(encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if c["id"] in args.only]
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="opspilot-template-") as tmp:
        template = build_template(Path(tmp), Settings().python)
        results = []
        for case in cases:
            result = run_case(case, template, mode)
            results.append(result)
            mark = "PASS" if result["passed"] else "FAIL"
            print(f"{mark} {case['id']:<42} {result['duration_s']:>5}s" + ("" if result["passed"] else "\n     " + "\n     ".join(result["failures"])), flush=True)
    report = summarize(results, mode, time.monotonic() - started)
    write_reports(report)
    print(f"\n{report['passed']}/{report['total']} passed in {report['duration_s']}s")
    for m in report["metrics"].values():
        print(f"  {m['label']:<36} {m['value']}" + (f"  (target {m['target']})" if m["target"] is not None else ""))
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
