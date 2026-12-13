"""Unit tests for the safety invariants and the deterministic parts of the agent."""
import sqlite3

import pytest

from backend.app.agent import evidence
from backend.app.agent.pm_engine import contradicts
from backend.app.auth.rbac import AuthorizationError, require
from backend.app.events import EventStore
from backend.app.llm.schemas import TASKS, strict_json_schema
from backend.app.models import IllegalTransition, Status, next_status
from backend.app.state import CaseView
from backend.app.tools import policy
from backend.app.tools.registry import ToolBus


# ---- event store ----------------------------------------------------------------
def test_events_are_append_only(tmp_path):
    store = EventStore(tmp_path / "s.db", lambda: "2026-12-12T00:00:00Z")
    event = store.append("CASE-001", "case_created", {"title": "x"})
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.conn.execute("UPDATE events SET type = 'tampered' WHERE id = ?", (event.id,))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.conn.execute("DELETE FROM events")
    assert [e.type for e in store.events("CASE-001")] == ["case_created"]


# ---- workflow --------------------------------------------------------------------
def test_transition_table_rejects_skipping_the_approval_gate():
    assert next_status(Status.INVESTIGATING, "fix_verified") is Status.AWAITING_PR_APPROVAL
    with pytest.raises(IllegalTransition):
        next_status(Status.INVESTIGATING, "merged")
    with pytest.raises(IllegalTransition):
        next_status(Status.AWAITING_PR_APPROVAL, "merged")


# ---- RBAC ------------------------------------------------------------------------
@pytest.mark.parametrize("role,action", [("ops_rep", "approve_pr"), ("pm", "merge_pr"), ("pm", "resolve_conflict:regulatory"),
                                         ("ops_rep", "approve_prd"), ("compliance", "approve_pr")])
def test_rbac_denies(role, action):
    with pytest.raises(AuthorizationError):
        require(role, action)


def test_rbac_allows_the_owning_roles():
    require("eng_lead", "approve_pr")
    require("pm", "approve_prd")
    require("compliance", "resolve_conflict:regulatory")


# ---- diff policy guard ---------------------------------------------------------------
def test_policy_blocks_protected_paths_and_test_edits():
    result = policy.check_paths([("M", "config/compliance_rules.yaml"), ("A", "migrations/002_x.sql"), ("M", "tests/test_dashboard.py"),
                                 ("A", "tests/test_repro_case001.py"), ("M", "app/dashboard_service.py")])
    rules = {(v["path"], v["rule"]) for v in result.violations}
    assert ("config/compliance_rules.yaml", "protected_path") in rules
    assert ("migrations/002_x.sql", "protected_path") in rules
    assert ("tests/test_dashboard.py", "existing_tests_immutable") in rules
    assert not any(v["path"] in ("tests/test_repro_case001.py", "app/dashboard_service.py") for v in result.violations)


def test_policy_blocks_ddl_in_application_code():
    diff = "+++ b/app/reconciliation.py\n+    conn.execute('CREATE UNIQUE INDEX ux ON emi_postings(installment_id)')\n"
    result = policy.check_paths([("M", "app/reconciliation.py")], diff_text=diff)
    assert [v["rule"] for v in result.violations] == ["schema_change_outside_migrations"]


def test_policy_limits_diff_size():
    diff = "+++ b/app/x.py\n" + "+line\n" * 81
    assert not policy.check_paths([("M", "app/x.py")], max_diff_lines=80, diff_text=diff).allowed


# ---- tool bus -----------------------------------------------------------------------
@pytest.fixture()
def bus(template):
    calls = []
    return ToolBus(template, calls.append, lambda: f"tc_{len(calls) + 1:02d}"), calls


def test_tool_bus_cannot_escape_or_read_data(bus):
    tools, calls = bus
    assert not tools.read_file("../../etc/passwd").ok
    assert not tools.read_file("data/sandbox.db").ok
    assert not tools.read_file(".git/config").ok
    assert tools.read_file("app/dialer_service.py").ok
    assert len(calls) == 4  # every attempt, including denied ones, is audited


def test_only_allowlisted_read_only_queries_run(bus):
    tools, _ = bus
    assert not tools.run_query("drop_everything", {}).ok
    result = tools.run_query("branch_totals_ist", {"day": "2026-12-11"})
    assert result.ok and "Mumbai" in result.output


def test_tool_timeout_is_retried_once(bus):
    tools, calls = bus
    tools.chaos["tool_timeout"] = "search_logs"
    result = tools.search_logs(service="whatsapp", level="warn")
    assert result.ok and calls[-1]["attempts"] == 2


# ---- evidence verifier -------------------------------------------------------------
def test_evidence_verifier_rejects_invented_quotes():
    view = CaseView(id="CASE-001")
    view.tool_calls["tc_01"] = {"tool": "read_file", "args": {"path": "config/compliance_rules.yaml"}, "ok": True,
                                "output": 'timezone: Asia/Kolkata\ncalling_window: "08:00-19:00"\n'}
    verified, rejected = evidence.verify(view, [
        {"tool_call_id": "tc_01", "quote": 'calling_window: "08:00-19:00"'},
        {"tool_call_id": "tc_01", "quote": 'calling_window: "08:00-21:00"'},
        {"tool_call_id": "tc_99", "quote": "anything"},
    ])
    assert [c["ref"] for c in verified] == ["config/compliance_rules.yaml:2"]
    assert verified[0]["policy_source"] is True
    assert {r["reason"] for r in rejected} == {"quote not found in the tool output", "cites a tool call that does not exist"}


# ---- conflict detection -------------------------------------------------------------
REG = {"subject": "outbound_call", "attribute": "allowed_window", "op": "within", "value": "08:00-19:00", "scope_accounts": "all"}


@pytest.mark.parametrize("incoming,expected", [
    ({**REG, "value": "08:00-21:00", "scope_accounts": "vip"}, True),   # widens the window for a subset
    ({**REG, "value": "09:00-18:00"}, False),                           # narrower is compatible
    ({**REG, "value": "07:30-19:00", "scope_accounts": "vip"}, True),   # earlier start also widens
    ({**REG, "attribute": "max_attempts_per_day", "op": "at_most", "value": "3"}, False),
])
def test_conflict_math(incoming, expected):
    assert contradicts(REG, incoming) is expected


def test_scoped_decisions_do_not_conflict_with_other_scopes():
    vip_only = {**REG, "scope_accounts": "vip"}
    assert contradicts(vip_only, {**REG, "value": "08:00-21:00", "scope_accounts": "msme"}) is False


# ---- structured output schemas ------------------------------------------------------------
@pytest.mark.parametrize("task", sorted(TASKS))
def test_schemas_are_strict_and_self_contained(task):
    schema = strict_json_schema(TASKS[task][0])

    def walk(node):
        if isinstance(node, dict):
            assert "$ref" not in node
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(schema)
