"""End-to-end through the HTTP API: the five mandatory scenarios plus role redaction and streaming."""


def pending(view, action):
    return next(a for a in view["approvals"].values() if a["status"] == "pending" and a["action"] == action)


def test_scenario_1_ambiguous_bug_to_merged_and_validated(api, rt):
    view = api("POST", "/api/cases", body={"text": "The collection dashboard is showing incorrect numbers."})
    assert view["status"] == "gathering_context" and len(view["questions"]) == 1
    chip = view["messages"][-1]["chips"][0]
    view = api("POST", f"/api/cases/{view['id']}/messages", body={"text": chip})
    assert view["status"] == "awaiting_pr_approval"
    assert [a["outcome"] for a in view["attempts"]] == ["verified"]
    assert view.get("redacted") is True  # ops rep sees summaries, not diffs
    case_id = view["id"]
    api("POST", f"/api/cases/{case_id}/approvals/{pending(view, 'open_pr')['approval_id']}", body={"decision": "approve"}, status=403)
    full = api("GET", f"/api/cases/{case_id}", role="eng_lead")
    assert "+++ b/app/dashboard_service.py" in full["attempts"][0]["diff"]
    api("POST", f"/api/cases/{case_id}/approvals/{pending(full, 'open_pr')['approval_id']}", role="eng_lead", body={"decision": "approve"})
    result = api("POST", f"/api/cases/{case_id}/merge", role="eng_lead")
    assert result["outcome"]["ok"] is True
    view = api("POST", f"/api/cases/{case_id}/messages", body={"text": "Yes, it's resolved"})
    assert view["status"] == "closed" and view["resolution"] == "fixed_and_validated"
    assert any(d["doc_type"] == "resolved_bug" for d in api("GET", "/api/kb"))


def test_scenario_2_and_4_prd_then_regulatory_conflict(api):
    view = api("POST", "/api/cases", role="pm", body={"text": "We need AI to improve agent productivity."})
    assert view["questions"][-1]["slot"] == "problem"
    case_id = view["id"]
    view = api("POST", f"/api/cases/{case_id}/messages", role="pm",
               body={"text": "Agents spend 3-4 minutes after each call writing notes and picking a disposition, across about 120 calls a day."})
    assert view["status"] == "awaiting_prd_approval" and len(view["prd"]["content"]["alternatives"]) >= 2 and not view["tickets"]
    api("POST", f"/api/cases/{case_id}/approvals/{pending(view, 'approve_prd')['approval_id']}", role="pm", body={"decision": "approve"})
    view = api("POST", f"/api/cases/{case_id}/messages", actor="raj.opshead", body={"text": "Allow calls until 9 PM for VIP accounts."})
    conflict = next(iter(view["conflicts"].values()))
    assert view["status"] == "conflict_blocked" and conflict["tier"] == "regulatory" and view["prd"]["version"] == 1
    assert {t["status"] for t in view["tickets"].values()} == {"blocked"}
    url = f"/api/cases/{case_id}/conflicts/{conflict['conflict_id']}"
    api("POST", url, role="pm", body={"resolution": "keep_existing"}, status=403)
    api("POST", url, role="compliance", body={"resolution": "adopt_new"}, status=422)
    view = api("POST", url, role="compliance", body={"resolution": "keep_existing"})
    assert view["status"] == "in_delivery" and "blocked" not in {t["status"] for t in view["tickets"].values()}


def test_scenario_3_reclassified_with_policy_citation(api):
    view = api("POST", "/api/cases", body={"text": "The system is not allowing agents to call customers after 7 PM. Please fix this."})
    labels = [(h["previous_label"], h["label"]) for h in view["classification_history"]]
    assert labels == [("unclassified", "bug"), ("bug", "compliance_restriction")]
    refs = [c["ref"] for c in view["classification_history"][-1]["citations"]]
    assert "config/compliance_rules.yaml:3" in refs
    assert view["status"] == "closed" and not view["attempts"]


def test_scenario_5_escalates_with_packet_and_clean_worktrees(api, rt):
    view = api("POST", "/api/cases", body={"text": "Partial EMI reconciliation is showing mismatched ledger totals for split payments."})
    assert view["status"] == "escalated"
    packet = api("GET", f"/api/cases/{view['id']}", role="eng_lead")["escalation"]
    assert packet["reason"] == "attempts_exhausted" and len(packet["attempts"]) == 2
    assert all(a["diff"] for a in packet["attempts"]) and packet["revised_hypothesis"]["requires_protected_change"]
    assert not list(rt.settings.worktrees_dir.iterdir())
    assert "fix/" not in __import__("subprocess").run(["git", "branch"], cwd=rt.settings.target_repo, capture_output=True, text=True).stdout


def test_watchdog_nudges_once_per_sla_window(api):
    view = api("POST", "/api/cases", body={"text": "Customers are not receiving WhatsApp payment reminders since Tuesday."})
    assert view["status"] == "awaiting_pr_approval"
    assert api("POST", "/api/watchdog/run")["actions"] == []
    api("POST", "/api/clock/advance", role="eng_lead", body={"hours": 25})
    first = api("POST", "/api/watchdog/run")["actions"]
    assert [(a["to"], a["ref"]) for a in first] == [("eng_lead", pending(view, "open_pr")["approval_id"])]
    assert api("POST", "/api/watchdog/run")["actions"] == []
    board = api("GET", "/api/ops")
    assert board["approvals"][0]["nudges"] == 1 and board["approvals"][0]["age_hours"] >= 25


def test_clock_and_chaos_are_permissioned(api):
    api("POST", "/api/clock/advance", role="ops_rep", body={"hours": 1}, status=403)
    api("POST", "/api/chaos", role="pm", body={"pytest_failure": True}, status=403)


def test_sse_stream_replays_case_events(api, rt):
    view = api("POST", "/api/cases", body={"text": "The system is not allowing agents to call customers after 7 PM. Please fix this."})
    events = api("GET", f"/api/cases/{view['id']}/events")
    tool_events = [e for e in events if e["type"] == "tool_called"]
    assert tool_events and all(e["payload"]["output"] is None for e in tool_events)  # redacted for ops
    full = api("GET", f"/api/cases/{view['id']}/events", role="compliance")
    assert any("calling_window" in (e["payload"].get("output") or "") for e in full if e["type"] == "tool_called")


def test_taking_ownership_stops_escalation_nudges(api):
    view = api("POST", "/api/cases", body={"text": "Partial EMI reconciliation is showing mismatched ledger totals for split payments."})
    case_id = view["id"]
    api("POST", f"/api/cases/{case_id}/ownership", role="ops_rep", body={"text": ""}, status=403)
    api("POST", "/api/clock/advance", role="eng_lead", body={"hours": 25})
    assert [a["ref"] for a in api("POST", "/api/watchdog/run")["actions"]] == [f"ESC-{case_id}"]
    view = api("POST", f"/api/cases/{case_id}/ownership", role="eng_lead", body={"text": "On it"})
    assert view["owner"]["id"] == "priya.eng"
    api("POST", "/api/clock/advance", role="eng_lead", body={"hours": 25})
    assert api("POST", "/api/watchdog/run")["actions"] == []
    assert api("GET", "/api/ops")["escalations"][0]["owner"] == "priya.eng"


def test_broken_test_environment_is_never_counted_as_red(rt, api, tmp_path):
    """If pytest can't run at all, the agent must escalate instead of treating the crash as a failing repro test."""
    fake = tmp_path / "python-without-pytest"
    fake.write_text("#!/bin/sh\necho 'No module named pytest' >&2\nexit 1\n")
    fake.chmod(0o755)
    rt.settings.python = str(fake)
    view = api("POST", "/api/cases", body={"text": "Customers are not receiving WhatsApp payment reminders since Tuesday."})
    full = api("GET", f"/api/cases/{view['id']}", role="eng_lead")
    assert full["status"] == "escalated"
    assert full["escalation"]["reason"] == "test_environment_error"
    assert [a["outcome"] for a in full["attempts"]] == ["test_environment_error"]
