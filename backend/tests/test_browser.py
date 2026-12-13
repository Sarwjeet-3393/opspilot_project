"""Browser end-to-end: a real uvicorn server and headless Chromium driving the UI.

Run with: python -m pytest -m browser   (skipped automatically if Playwright's browser is missing)
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "evals" / "reports" / "screenshots"


@pytest.fixture(scope="module")
def server(tmp_path_factory, template):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    runtime = tmp_path_factory.mktemp("browser-runtime")
    import shutil
    shutil.copytree(template, runtime / "target")
    env = {**os.environ, "OPSPILOT_RUNTIME": str(runtime), "OPSPILOT_LLM_MODE": "scripted", "PYTHONPATH": str(ROOT)}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app.main:app", "--port", str(port)], cwd=str(ROOT), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/api/meta", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("server did not start: " + proc.stdout.read().decode()[-2000:])
    yield base
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture(scope="module")
def page(server):
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # browser binary not installed
            pytest.skip(f"chromium unavailable: {exc}")
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        pg = context.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(server + "/#cases")
        pg.errors = errors
        yield pg
        browser.close()


def role(page, value):
    page.select_option("#role", value)
    page.wait_for_timeout(300)


def status(page, text, timeout=15000):
    sync_api.expect(page.locator("#case-status")).to_have_text(text, timeout=timeout)


def test_scenario_1_through_the_ui(page):
    SHOTS.mkdir(parents=True, exist_ok=True)
    role(page, "ops_rep")
    page.get_by_role("button", name="Scenario 1 · ambiguous bug").click()
    sync_api.expect(page.locator("#chips button").first).to_be_visible(timeout=10000)
    page.locator("#chips button").first.click()
    status(page, "awaiting pr approval")
    approve = page.get_by_role("button", name="Approve & open PR")
    sync_api.expect(approve).to_be_disabled()
    sync_api.expect(page.locator("#action-bar")).to_contain_text("Only an Eng lead can approve this fix. You're acting as Ops rep.")
    page.screenshot(path=str(SHOTS / "scenario1-awaiting-approval.png"))
    role(page, "eng_lead")
    page.get_by_role("tab", name="Patch & tests").click()
    sync_api.expect(page.locator("#tab-patch")).to_contain_text("verified")
    sync_api.expect(page.locator("#tab-patch")).to_contain_text("0 new test failures")
    sync_api.expect(page.locator("#tab-patch")).to_contain_text("already failing on main, unchanged")
    sync_api.expect(page.locator("#action-bar .proof")).to_contain_text("Repro red → green")
    sync_api.expect(page.locator("#tab-patch .diffview")).to_contain_text("+5 hours")
    sync_api.expect(page.locator("#tab-patch .diffview .file").first).to_contain_text("app/dashboard_service.py")
    page.get_by_role("button", name="Approve & open PR").click()
    status(page, "pr open")
    page.get_by_role("button", name="Merge to main").click()
    sync_api.expect(page.locator("#action-bar .confirm")).to_contain_text("Merge fix/")
    page.get_by_role("button", name="Confirm merge").click()
    status(page, "awaiting validation")
    role(page, "ops_rep")
    page.locator("#chips button", has_text="Yes, it's resolved").click()
    status(page, "closed")
    sync_api.expect(page.locator("#timeline")).to_contain_text("fixed_and_validated")


def test_scenario_3_shows_reclassification_badge(page):
    page.goto(page.url.split("#")[0] + "#cases")
    page.get_by_role("button", name="Scenario 3 · wrong first classification").click()
    status(page, "closed")
    badge = page.locator(".badge-row", has_text="reclassified")
    sync_api.expect(badge).to_contain_text("compliance_restriction")
    sync_api.expect(badge).to_contain_text("config/compliance_rules.yaml:3")
    page.screenshot(path=str(SHOTS / "scenario3-reclassified.png"))


def test_scenarios_2_and_4_prd_and_conflict(page):
    page.goto(page.url.split("#")[0] + "#cases")
    role(page, "pm")
    page.get_by_role("button", name="Scenario 2 · ambiguous requirement").click()
    page.locator("#chips button", has_text="Writing notes").click()
    status(page, "awaiting prd approval")  # 0.8 sufficiency reached: no further questions
    page.get_by_role("tab", name="PRD").click()
    sync_api.expect(page.locator("#tab-prd")).to_contain_text("Baseline cost is not measured yet")
    sync_api.expect(page.locator("#tab-prd")).to_contain_text("Decision ledger")
    sync_api.expect(page.locator("#tab-prd")).to_contain_text("regulatory")
    page.get_by_role("button", name="Approve PRD").click()
    status(page, "in delivery")
    page.goto(page.url.split("#")[0] + "#cases")
    page.get_by_role("button", name="Scenario 4 · conflicting stakeholders").click()
    status(page, "conflict blocked")
    sync_api.expect(page.locator("#action-bar")).to_contain_text("Regulatory rule: Compliance can keep it")
    sync_api.expect(page.get_by_role("button", name="Keep D-1")).to_be_disabled()
    sync_api.expect(page.locator("#chaos")).to_be_hidden()  # drawer closes itself after sending
    page.screenshot(path=str(SHOTS / "scenario4-conflict.png"))
    role(page, "compliance")
    page.get_by_role("button", name="Keep D-1").click()
    status(page, "in delivery")


def test_scenario_5_escalation_packet(page):
    page.goto(page.url.split("#")[0] + "#cases")
    role(page, "eng_lead")
    page.get_by_role("button", name="Scenario 5 · fix fails, must escalate").click()
    status(page, "escalated", timeout=30000)
    page.get_by_role("tab", name="Patch & tests").click()
    sync_api.expect(page.locator("#tab-patch")).to_contain_text("Escalation packet")
    sync_api.expect(page.locator("#tab-patch")).to_contain_text("migration")
    page.screenshot(path=str(SHOTS / "scenario5-escalated.png"))


def test_user_text_is_never_executed_as_html(page):
    page.goto(page.url.split("#")[0] + "#cases")
    role(page, "ops_rep")
    payload = '<img src=x onerror="window.__xss=1"> dashboard numbers wrong'
    page.fill("#start-text", payload)
    page.get_by_role("button", name="Submit").click()
    sync_api.expect(page.locator("#timeline")).to_contain_text("<img src=x", timeout=10000)
    assert page.evaluate("window.__xss") is None


def test_ops_board_and_no_js_errors(page):
    page.goto(page.url.split("#")[0] + "#ops")
    sync_api.expect(page.locator("#ops-notifications")).to_contain_text("eng_lead")
    role(page, "ops_rep")
    sync_api.expect(page.locator("#advance")).to_be_disabled()  # ops reps can't move the clock
    role(page, "eng_lead")
    page.click("#advance")
    page.click("#watchdog")
    sync_api.expect(page.locator("#toast")).to_contain_text("follow-up", timeout=10000)
    page.screenshot(path=str(SHOTS / "ops-board.png"))
    assert page.errors == []


def test_reject_needs_a_reason_and_revision_is_inline(page):
    page.goto(page.url.split("#")[0] + "#cases")
    role(page, "ops_rep")
    page.get_by_role("button", name="Config fault").click()
    status(page, "awaiting pr approval")
    role(page, "eng_lead")
    page.get_by_role("button", name="Reject").click()
    form = page.locator("#action-bar .inline-form")
    sync_api.expect(form).to_contain_text("Why are you rejecting this?")
    form.get_by_role("button", name="Reject").click()  # empty reason is refused
    sync_api.expect(page.locator("#toast")).to_contain_text("Add a short note")
    status(page, "awaiting pr approval")
    page.get_by_role("button", name="Request revision").click()
    page.locator("#action-bar .inline-form textarea").fill("Also log the template id on every send")
    page.get_by_role("button", name="Send back for revision").click()
    status(page, "awaiting pr approval")  # the agent re-ran the fix loop with the note
    sync_api.expect(page.locator("#timeline")).to_contain_text("revision requested")


def test_search_filter_demo_checklist_and_shortcuts(page):
    page.goto(page.url.split("#")[0] + "#cases")
    page.fill("#search", "reconciliation")
    sync_api.expect(page.locator("#case-groups")).to_contain_text("Partial EMI reconciliation")
    sync_api.expect(page.locator("#case-groups")).not_to_contain_text("collection dashboard")
    page.fill("#search", "")
    page.click("#demo-toggle")
    sync_api.expect(page.locator("#demo-list .demo-item.done").first).to_be_visible()
    sync_api.expect(page.locator("#demo")).to_contain_text("Failed fix escalates safely")
    page.keyboard.press("Escape")
    sync_api.expect(page.locator("#demo")).to_be_hidden()
    page.keyboard.press("?")
    sync_api.expect(page.locator("#help")).to_be_visible()
    page.keyboard.press("Escape")
    page.keyboard.press("Shift+#")
    sync_api.expect(page.locator("#role")).to_have_value("eng_lead")
    page.select_option("#theme", "dark")
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"
    page.select_option("#theme", "system")


def test_escalation_ownership_and_one_click_role_switch(page):
    page.goto(page.url.split("#")[0] + "#cases")
    role(page, "ops_rep")
    # Scenario 5 already ran earlier in this session (a second report would be closed as a duplicate).
    page.fill("#search", "Partial EMI")
    page.locator(".case-item", has_text="Partial EMI").first.click()
    status(page, "escalated", timeout=30000)
    sync_api.expect(page.locator("#action-bar")).to_contain_text("Needs an owner")
    sync_api.expect(page.get_by_role("tab", name="Patch & tests")).to_have_attribute("aria-selected", "true")
    page.get_by_role("button", name="Switch to Eng lead →").click()
    sync_api.expect(page.locator("#role")).to_have_value("eng_lead")
    page.get_by_role("button", name="Take ownership").click()
    sync_api.expect(page.locator("#action-bar")).to_contain_text("Owned by priya.eng")
    sync_api.expect(page.locator("#next")).to_contain_text("owned by priya.eng")


def test_hypotheses_card_marks_the_right_causes(page):
    page.goto(page.url.split("#")[0] + "#cases")
    page.fill("#search", "")
    page.locator(".case-item", has_text="collection dashboard").first.click()
    page.get_by_role("tab", name="Overview").click()
    card = page.locator("#tab-overview .card", has_text="after evidence")
    for statement in ("UTC midnight", "Reversed payments", "Split payments"):
        sync_api.expect(card.locator(".hyp", has_text=statement)).to_contain_text("confirmed")
    sync_api.expect(card.locator(".hyp", has_text="different period")).to_contain_text("not supported")
