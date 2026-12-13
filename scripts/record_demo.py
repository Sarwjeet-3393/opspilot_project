"""Record an automated, captioned walkthrough of all scenarios and capture README screenshots.

Usage: .venv/bin/python scripts/record_demo.py   (or `make demo-video`)
Outputs: docs/demo/opspilot-walkthrough.webm and docs/screenshots/*.png
Runs its own server on a free port with a fresh runtime and the offline model, so results are repeatable.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "docs" / "screenshots"
VIDEO = ROOT / "docs" / "demo" / "opspilot-walkthrough.webm"
MP4 = VIDEO.with_suffix(".mp4")
SIZE = {"width": 1440, "height": 900}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def caption(page, text: str, hold_ms: int = 1800) -> None:
    page.evaluate(
        """(text) => {
          let el = document.getElementById('demo-caption');
          if (!el) {
            el = document.createElement('div');
            el.id = 'demo-caption';
            el.style.cssText = 'position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:9999;max-width:880px;'
              + 'background:#13233a;color:#fff;font:600 16px/1.4 system-ui,sans-serif;padding:10px 18px;border-radius:10px;'
              + 'box-shadow:0 8px 24px rgba(0,0,0,.3);text-align:center';
            document.body.appendChild(el);
          }
          el.textContent = text;
        }""",
        text,
    )
    page.wait_for_timeout(hold_ms)


def hide_caption(page) -> None:
    page.evaluate("document.getElementById('demo-caption')?.remove()")


def shot(page, name: str) -> None:
    hide_caption(page)
    page.evaluate("document.getElementById('toast').hidden = true")
    page.wait_for_timeout(250)
    page.screenshot(path=str(SHOTS / f"{name}.png"))


def status(page, text: str, timeout: int = 30000) -> None:
    expect(page.locator("#case-status")).to_have_text(text, timeout=timeout)


def role(page, value: str) -> None:
    page.select_option("#role", value)
    page.wait_for_timeout(500)


def home(page, base: str) -> None:
    page.goto(base + "/#cases")
    page.wait_for_timeout(400)


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    VIDEO.parent.mkdir(parents=True, exist_ok=True)
    runtime = Path(tempfile.mkdtemp(prefix="opspilot-demo-"))
    video_tmp = Path(tempfile.mkdtemp(prefix="opspilot-video-"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ, "OPSPILOT_RUNTIME": str(runtime), "OPSPILOT_LLM_MODE": "scripted", "PYTHONPATH": str(ROOT)}
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app.main:app", "--port", str(port)], cwd=str(ROOT), env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            try:
                if httpx.get(base + "/api/meta", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            context = browser.new_context(viewport=SIZE, record_video_dir=str(video_tmp), record_video_size=SIZE)
            page = context.new_page()
            page.add_init_script("try { localStorage.setItem('opspilot.theme', '\"light\"') } catch (e) {}")
            home(page, base)
            role(page, "ops_rep")
            caption(page, "OpsPilot: an autonomous product & engineering agent for a collections ops team", 2600)
            shot(page, "01-start")

            # Scenario 1: ambiguous bug through to a validated fix
            caption(page, "Scenario 1 · An Ops rep reports a vague dashboard problem")
            page.get_by_role("button", name="Scenario 1 · ambiguous bug").click()
            expect(page.locator("#chips button").first).to_be_visible(timeout=15000)
            caption(page, "It asks one question. The answer options come from the dashboard logs.", 2400)
            page.locator("#chips button").first.click()
            status(page, "awaiting pr approval")
            caption(page, "Evidence from logs, SQL and code → three verified root causes → a fix verified in an isolated branch", 2800)
            caption(page, "The Ops rep cannot approve it. Only an Eng lead can.", 2200)
            shot(page, "02-scenario1-awaiting-approval")
            role(page, "eng_lead")
            page.get_by_role("tab", name="Patch & tests").click()
            caption(page, "Proof: repro test red before the patch, 0 new failures, hidden acceptance tests pass", 2800)
            shot(page, "03-scenario1-patch-and-tests")
            page.get_by_role("button", name="Approve & open PR").click()
            status(page, "pr open")
            page.get_by_role("button", name="Merge to main").click()
            caption(page, "Merging asks for confirmation and explains what happens next", 2000)
            page.get_by_role("button", name="Confirm merge").click()
            status(page, "awaiting validation")
            role(page, "ops_rep")
            caption(page, "OpsPilot re-checks the outcome on main, then asks the requester to confirm", 2200)
            page.locator("#chips button", has_text="Yes, it's resolved").click()
            status(page, "closed")
            caption(page, "Closed only after the requester confirms. The fix is saved to the knowledge base.", 2200)

            # Scenario 3: wrong first classification
            home(page, base)
            caption(page, "Scenario 3 · 'Calls are blocked after 7 PM, please fix this'")
            page.get_by_role("button", name="Scenario 3 · wrong first classification").click()
            status(page, "closed")
            caption(page, "Classified as a bug at first. Evidence flips it to a compliance restriction, citing config/compliance_rules.yaml:3", 3200)
            shot(page, "04-scenario3-reclassified")

            # Scenario 2: ambiguous requirement → PRD
            home(page, base)
            role(page, "pm")
            caption(page, "Scenario 2 · 'We need AI to improve agent productivity'")
            page.get_by_role("button", name="Scenario 2 · ambiguous requirement").click()
            expect(page.locator("#chips button", has_text="Writing notes")).to_be_visible(timeout=15000)
            caption(page, "It challenges the solution ('AI') and asks for the underlying problem first", 2600)
            page.locator("#chips button", has_text="Writing notes").click()
            status(page, "awaiting prd approval")
            page.get_by_role("tab", name="PRD").click()
            caption(page, "PRD v1: two alternatives, measurable criteria and a typed decision ledger with the regulatory rule", 3000)
            shot(page, "05-scenario2-prd")
            page.get_by_role("button", name="Approve PRD").click()
            status(page, "in delivery")
            caption(page, "Tickets exist only after a PM approves", 1800)

            # Scenario 4: conflicting stakeholders
            home(page, base)
            caption(page, "Scenario 4 · The Ops head asks for VIP calls until 9 PM")
            page.get_by_role("button", name="Scenario 4 · conflicting stakeholders").click()
            status(page, "conflict blocked")
            caption(page, "A regulatory conflict: PRD v1 stays unchanged and all tickets go on hold", 2800)
            caption(page, "A PM cannot resolve it. Only Compliance can, and only by keeping the rule.", 2600)
            shot(page, "06-scenario4-conflict")
            role(page, "compliance")
            page.get_by_role("button", name="Keep D-1").click()
            status(page, "in delivery")
            caption(page, "Compliance keeps the rule; tickets unblock", 1800)

            # Scenario 5: failed autonomous fix → escalation
            home(page, base)
            role(page, "eng_lead")
            caption(page, "Scenario 5 · A reconciliation bug that needs a database migration")
            page.get_by_role("button", name="Scenario 5 · fix fails, must escalate").click()
            status(page, "escalated")
            role(page, "eng_lead")
            caption(page, "Two attempts fail verification. It escalates with both diffs, failing tests and a revised hypothesis.", 3200)
            shot(page, "07-scenario5-escalation")
            page.get_by_role("button", name="Take ownership").click()
            expect(page.locator("#action-bar")).to_contain_text("Owned by", timeout=10000)
            caption(page, "An Eng lead takes ownership; the reminders stop", 1800)

            # Ownership follow-ups
            home(page, base)
            role(page, "ops_rep")
            page.get_by_role("button", name="Config fault").click()
            status(page, "awaiting pr approval")
            role(page, "eng_lead")
            caption(page, "Ownership: a verified fix is left waiting for approval…", 1800)
            page.click("#advance")
            page.wait_for_timeout(800)
            page.click("#watchdog")
            page.wait_for_timeout(1200)
            page.goto(base + "/#ops")
            caption(page, "…24 hours later the watchdog reminds the right person, and the Ops board shows what is overdue", 3000)
            shot(page, "08-ops-board")

            # Evals
            page.goto(base + "/#evals")
            page.get_by_role("button", name="Run eval suite").click()
            caption(page, "The eval suite: 24 cases through the real API, scored automatically", 2000)
            expect(page.locator("#eval-meta")).to_contain_text("cases passed", timeout=120000)
            expect(page.locator("#eval-meta")).not_to_contain_text("Running", timeout=120000)
            page.wait_for_timeout(800)
            shot(page, "09-evals")
            caption(page, "Every scenario above is also an automated test. Thanks for watching.", 2600)
            context.close()
            browser.close()
        videos = sorted(video_tmp.glob("*.webm"))
        if videos:
            shutil.move(str(videos[-1]), VIDEO)
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg:  # smaller and plays everywhere (QuickTime, browsers, Slack)
                subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(VIDEO), "-c:v", "libx264", "-preset", "slow", "-crf", "28",
                                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(MP4)], check=True)
                VIDEO.unlink()
                print(f"video: {MP4.relative_to(ROOT)} ({MP4.stat().st_size // 1024} KB)")
            else:
                print(f"video: {VIDEO.relative_to(ROOT)} ({VIDEO.stat().st_size // 1024} KB)")
        print(f"screenshots: {len(list(SHOTS.glob('*.png')))} in {SHOTS.relative_to(ROOT)}")
        return 0
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        shutil.rmtree(runtime, ignore_errors=True)
        shutil.rmtree(video_tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
