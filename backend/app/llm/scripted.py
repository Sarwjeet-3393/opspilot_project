"""Deterministic offline model.

It implements every task contract with rules and templates so the whole workflow (and the eval
suite) runs without network access, deterministically and for free. It stands in for recorded
Claude responses: the agent harness around it (evidence verification, policy guard, worktrees,
tests, oracles, conflict computation, approvals) is identical in live mode.

The fix "playbook" below knows the seeded sandbox defects. That is the offline equivalent of a
cassette, not intelligence; live mode (ANTHROPIC_API_KEY set) sends the same payloads to Claude.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

SERVICE_TERMS = [
    ("whatsapp", ["whatsapp", "wa message", "payment reminder"]),
    ("dashboard", ["dashboard", "collection numbers", "collections report", "daily report", "branch total"]),
    ("reconciliation", ["reconciliation", "reconcile", "emi", "ledger", "settlement", "posting"]),
    ("sms", ["sms", "text message"]),
    ("dialer", ["dialer", "dialler", "call customers", "calling customers", "calling hours", "outbound call"]),
]
SYMPTOM_TERMS = ["incorrect", "wrong", "mismatch", "not receiving", "not working", "slow", "failing", "error", "duplicate",
                 "not allowing", "blocked", "missing", "broken", "doubled", "inflated", "not going", "can't", "cannot", "isn't", "fix",
                 "does not", "doesn't", "not showing", "not show"]
REQUEST_TERMS = ["we need", "need ", "we want", "can we", "could we", "add ", "build", "would like", "should have", "improve",
                 "introduce", "enable", "export", "allow "]
SOLUTION_WORDS = ["ai", "chatbot", "button", "export", "csv", "automation", "copilot", "llm", "ml", "dashboard"]
PROBLEM_WORDS = ["spend", "spending", "takes", "lose", "losing", "minutes", "hours", "manual", "manually", "delay", "because", "waste"]
MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


def _text(payload) -> str:
    return ". ".join(m["text"].rstrip(". ") for m in payload.get("conversation", []) if m.get("from") != "agent")


def _evidence(payload, tool=None, path=None):
    for item in payload.get("evidence", []):
        if tool and item["tool"] != tool:
            continue
        if path and item.get("args", {}).get("path") != path:
            continue
        yield item


def _line_with(output: str, needle: str):
    for line in output.splitlines():
        if needle.lower() in line.lower():
            return line.strip()[:150]
    return None


def _cite(payload, needle, tool=None, path=None):
    for item in _evidence(payload, tool, path):
        line = _line_with(item.get("output", ""), needle)
        if line:
            return {"tool_call_id": item["tool_call_id"], "quote": line}
    return None


class ScriptedModel:
    name = "scripted"

    def run(self, task: str, payload: dict) -> dict:
        return getattr(self, task)(payload)

    # ------------------------------------------------------------------ intake
    def intake(self, p: dict) -> dict:
        text = _text(p)
        low = f" {text.lower()} "
        facts: dict[str, str] = {}
        for service, terms in SERVICE_TERMS:
            if any(term in low for term in terms):
                facts["service"] = service
                break
        for branch in p.get("branches", []):
            if branch.lower() in low:
                facts["branch"] = branch
        if "all branches" in low or "every branch" in low:
            facts["branch"] = "all branches"
        day = self._parse_day(low, p.get("today"))
        if day:
            facts["time_window"] = day
        hour = re.search(r"after\s+(\d{1,2})\s*(pm|p\.m\.)", low)
        if hour:
            facts["time_window"] = f"after {int(hour.group(1)) + 12}:00 IST"
        if any(term in low for term in SYMPTOM_TERMS):
            sentence = next((s.strip() for s in re.split(r"[.!?]", text) if any(t in s.lower() for t in SYMPTOM_TERMS)), text)
            facts["symptom"] = sentence[:200]
        amounts = re.findall(r"(\d+(?:\.\d+)?)\s*(l|lakh|lac|k)\b", low)
        if amounts:
            shown = re.search(r"(show|showing|shows|displays|reports?)\D{0,20}(\d+(?:\.\d+)?)\s*(l|lakh|lac|k)", low)
            expected = re.search(r"(expect|expected|should be|actual collections? (?:were|was|is)|bank shows)\D{0,20}(\d+(?:\.\d+)?)\s*(l|lakh|lac|k)", low)
            if shown:
                facts["actual"] = f"{shown.group(2)}{shown.group(3)}"
            if expected:
                facts["expected"] = f"{expected.group(2)}{expected.group(3)}"
        if any(w in low for w in PROBLEM_WORDS) and "problem" not in p.get("prior_facts", {}):
            sentence = next((s.strip() for s in re.split(r"[.!?]", text) if any(w in s.lower() for w in PROBLEM_WORDS)), text)
            facts["problem"] = sentence[:240]
        cost = re.search(r"(\d+\s*(?:-|to)?\s*\d*)\s*(minutes?|mins?|hours?)", low)
        if cost:
            calls = re.search(r"(\d+)\s*(?:calls|customers)", low)
            facts["current_cost"] = f"{cost.group(1).strip()} {cost.group(2)}" + (f" per call, {calls.group(1)} calls per agent per day" if calls else "")
        for users in ("agents", "branch managers", "finance", "collections team", "field officers"):
            if users in low:
                facts["affected_users"] = users
                break
        for metric in ("aht", "handle time", "promise to pay", "conversion", "recovery rate"):
            if metric in low:
                facts["success_metric"] = metric.upper() if metric == "aht" else metric
        is_request = any(term in low for term in REQUEST_TERMS) and not any(t in low for t in ("not ", "isn't", "wrong", "incorrect", "error"))
        kind = "solution_request" if is_request or (facts.get("problem") and "service" not in facts and "symptom" not in facts) else (
            "problem_report" if "symptom" in facts or "service" in facts else "other")
        if p.get("prior_kind") in ("solution_request", "problem_report"):
            kind = p["prior_kind"]
        if kind == "solution_request":
            facts["requested_solution"] = next((m["text"] for m in p.get("conversation", []) if m.get("from") != "agent"), text)[:200]
            facts.pop("symptom", None)
        solution_bias = kind == "solution_request" and any(re.search(rf"\b{w}\b", low) for w in SOLUTION_WORDS) and "problem" not in facts
        return {
            "facts": [{"key": k, "value": v} for k, v in facts.items()],
            "request_kind": kind,
            "solution_bias": solution_bias,
            "hypotheses": self._hypotheses(facts, kind, low),
            "candidate_questions": self._questions(facts, kind, p),
        }

    @staticmethod
    def _parse_day(low: str, today: str):
        today_d = date.fromisoformat(today) if today else None
        iso = re.search(r"(20\d\d-\d\d-\d\d)", low)
        if iso:
            return iso.group(1)
        named = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*", low)
        if named and today_d:
            return date(today_d.year, MONTHS[named.group(2)], int(named.group(1))).isoformat()
        if today_d and "yesterday" in low:
            return (today_d - timedelta(days=1)).isoformat()
        if today_d and re.search(r"\btoday\b", low):
            return today_d.isoformat()
        return None

    @staticmethod
    def _hypotheses(facts, kind, low):
        service = facts.get("service")
        if kind == "solution_request":
            return [
                {"label": "workflow_friction", "statement": "A manual step in an existing workflow costs agent time.", "probability": 0.55},
                {"label": "missing_capability", "statement": "The platform lacks a capability the team needs.", "probability": 0.3},
                {"label": "unclear_goal", "statement": "The goal is not yet tied to a measurable outcome.", "probability": 0.15},
            ]
        table = {
            "dashboard": [("ist_day_boundary", "Report day is cut at UTC midnight instead of IST", 0.35),
                          ("reversed_included", "Reversed payments are counted", 0.3),
                          ("split_double_count", "Split payments are counted once per installment", 0.2),
                          ("reading_error", "The report is being compared with a different period", 0.15)],
            "whatsapp": [("template_config", "Messages use a template the gateway rejects", 0.45),
                         ("gateway_outage", "The gateway is down or rate limiting", 0.3),
                         ("opt_out", "Customers have opted out", 0.25)],
            "dialer": [("policy_window", "Calls are blocked by the regulatory calling window", 0.6 if "pm" in low else 0.3),
                       ("dialer_defect", "The dialer rejects valid calls", 0.25),
                       ("capacity", "Queue or network capacity issue", 0.15)],
            "reconciliation": [("rounding", "Split amounts are rounded incorrectly", 0.4),
                               ("retry_duplicates", "Retried settlement batches post twice", 0.4),
                               ("timing", "Postings land in a different period", 0.2)],
        }
        rows = table.get(service, [("defect", "A defect in the affected service", 0.5), ("data", "Bad or delayed input data", 0.3),
                                   ("expectation", "The behaviour is intended", 0.2)])
        return [{"label": l, "statement": s, "probability": pr} for l, s, pr in rows]

    @staticmethod
    def _questions(facts, kind, p):
        questions = []
        if kind == "solution_request":
            if "problem" not in facts:
                questions.append({"slot": "problem", "text": "Before we pick a solution: where do agents lose the most time in a typical day today?",
                                  "options": ["Writing notes and dispositions after each call", "Looking up customer history before calls",
                                              "Waiting on the dialer", "Something else"],
                                  "splits": ["workflow_friction", "missing_capability"]})
            if "current_cost" not in facts:
                questions.append({"slot": "current_cost", "text": "Roughly how long does that take per call, and how many calls does an agent handle per day?",
                                  "options": ["About 1-2 minutes per call", "About 3-4 minutes per call", "More than 5 minutes per call"],
                                  "splits": ["unclear_goal"]})
            return questions
        if "service" not in facts:
            questions.append({"slot": "service", "text": "Which screen or process is affected?",
                              "options": ["Collections dashboard", "WhatsApp reminders", "Dialer", "EMI reconciliation"], "splits": []})
        if facts.get("service") == "dashboard" and "time_window" not in facts:
            days = p.get("recent_report_days", [])[-3:]
            questions.append({"slot": "time_window", "text": "Which report date are you looking at?",
                              "options": list(reversed(days)) or ["Yesterday"], "splits": ["reading_error", "ist_day_boundary"]})
        if "symptom" not in facts:
            questions.append({"slot": "symptom", "text": "What do you see, and what did you expect to see?", "options": [], "splits": []})
        return questions

    # ---------------------------------------------------------------- classify
    def classify(self, p: dict) -> dict:
        corrections = [c for c in p.get("human_corrections", []) if c.get("similarity", 0) >= 0.5]
        if corrections:
            label = corrections[0]["metadata"]["label"]
            return {"label": label, "confidence": 0.9, "rationale": f"A human corrected a similar request to '{label}': {corrections[0]['content'][:160]}",
                    "citations": [], "alternative_label": "bug"}
        dupes = [c for c in p.get("similar_open_cases", []) if c.get("similarity", 0) >= 0.45]
        if dupes and p.get("stage") == "intake":
            d = dupes[0]
            return {"label": "duplicate", "confidence": round(min(0.95, 0.5 + d["similarity"] / 2), 2),
                    "rationale": f"Same service and symptom as open case {d['case_id']} ({d['title']}).", "citations": [], "alternative_label": "bug"}
        request = p.get("request", "").lower()
        policy = _cite(p, "calling_window", "read_file", "config/compliance_rules.yaml") or _cite(p, "08:00 and 19:00", "kb_search")
        rejection = _cite(p, "COMPLIANCE_WINDOW_CLOSED", "search_logs")
        time_related = bool(re.search(r"after\s*\d{1,2}\s*(pm|p\.m\.)|7 ?pm|19:00|calling hours|after hours|evening", request))
        blocked = bool(re.search(r"not allow|blocked|can't call|cannot call|unable to call|rejected|won't let", request))
        if p.get("stage") == "evidence" and policy and (time_related or (rejection and blocked)):
            citations = [policy] + ([rejection] if rejection else [])
            return {"label": "compliance_restriction", "confidence": 0.96,
                    "rationale": "The dialer rejects these calls on purpose: the calling window 08:00-19:00 IST comes from the compliance configuration "
                                 "(RBI Fair Practices Code), and the logs show COMPLIANCE_WINDOW_CLOSED rejections, not errors.",
                    "citations": citations, "alternative_label": "bug"}
        if p.get("rca_fix_kind") == "config":
            cite = _cite(p, "reminder_template", "read_file") or _cite(p, "template_not_found", "search_logs")
            return {"label": "config_or_ops", "confidence": 0.9,
                    "rationale": "The code works; the configured template id is one the gateway no longer accepts.",
                    "citations": [cite] if cite else [], "alternative_label": "bug"}
        if p.get("request_kind") == "solution_request":
            label = "enhancement" if p.get("facts", {}).get("service") else "new_feature"
            return {"label": label, "confidence": 0.8, "rationale": "The requester asks for a capability rather than reporting broken behaviour.",
                    "citations": [], "alternative_label": "enhancement" if label == "new_feature" else "new_feature"}
        if p.get("facts", {}).get("symptom") or p.get("request_kind") == "problem_report":
            confidence = 0.86 if p.get("stage") == "evidence" and p.get("rca_fix_kind") == "code" else 0.72
            return {"label": "bug", "confidence": confidence, "rationale": "Reported behaviour differs from what the service is expected to do.",
                    "citations": [], "alternative_label": "config_or_ops"}
        return {"label": "unclassified", "confidence": 0.3, "rationale": "Not enough information to classify safely.", "citations": [],
                "alternative_label": "bug"}

    # -------------------------------------------------------------- root cause
    def root_cause(self, p: dict) -> dict:
        service = p.get("service")
        method = getattr(self, f"_rca_{service}", None)
        if method:
            result = method(p)
            if result:
                return result
        return {"summary": "The evidence does not show a defect in the code or configuration that were inspected.",
                "expected_behavior": "Unknown", "actual_behavior": p.get("facts", {}).get("symptom", "Unknown"),
                "hypotheses": [], "files": [], "fix_kind": "none"}

    def _rca_dashboard(self, p):
        src = "app/dashboard_service.py"
        hyps = []
        c = _cite(p, "WHERE date(p.paid_at) = :report_day", "read_file", src)
        if c:
            hyps.append({"statement": "The report day is computed with date(paid_at) on UTC timestamps, so payments made between 00:00 and 05:30 IST are counted on the previous day.",
                         "confidence": 0.85, "citations": [c] + [x for x in [_cite(p, "payments_crossing_utc_midnight", "run_query")] if x]})
        if c and "status" not in next(_evidence(p, "read_file", src))["output"].split("REPORT_SQL", 1)[-1].split('"""')[1]:
            hyps.append({"statement": "Reversed payments are included because the query has no status filter.", "confidence": 0.8,
                         "citations": [x for x in [_cite(p, "SUM(p.amount_paise)", "read_file", src), _cite(p, '"status": "reversed"', "run_query")] if x]})
        j = _cite(p, "JOIN payment_allocations", "read_file", src)
        if j:
            hyps.append({"statement": "Joining payment_allocations repeats a payment once per installment split, so split payments are double counted.",
                         "confidence": 0.75, "citations": [j] + [x for x in [_cite(p, "split_payments", "run_query")] if x]})
        if not hyps:
            return None
        return {"summary": "The dashboard query disagrees with the payments ledger for every branch. " + " ".join(h["statement"].split(",")[0].rstrip(".") + "." for h in hyps),
                "expected_behavior": "Totals per branch for the IST business day, excluding reversed payments, counting split payments once (product doc).",
                "actual_behavior": "Totals use the UTC day, include reversals and double count split payments.",
                "hypotheses": hyps, "files": [src], "fix_kind": "code"}

    def _rca_whatsapp(self, p):
        cfg = _cite(p, "reminder_template:", "read_file", "config/whatsapp.yaml")
        log = _cite(p, "template_not_found", "search_logs")
        if not (cfg and log):
            return None
        kb = _cite(p, "tpl_reminder_v1 was retired", "kb_search")
        return {"summary": "Reminders are rejected by the gateway (HTTP 422 template_not_found) because config/whatsapp.yaml still points at the retired template tpl_reminder_v1.",
                "expected_behavior": "Reminders are sent with the approved template tpl_reminder_v2 and accepted (HTTP 202).",
                "actual_behavior": "Every reminder since 09 Dec 03:10 UTC is dropped with HTTP 422.",
                "hypotheses": [{"statement": "The configured template id was retired by the gateway.", "confidence": 0.93,
                                "citations": [x for x in (cfg, log, kb) if x]}],
                "files": ["config/whatsapp.yaml"], "fix_kind": "config"}

    def _rca_reconciliation(self, p):
        src = "app/reconciliation.py"
        rnd = _cite(p, "round(float(amount), 2)", "read_file", src)
        ins = _cite(p, "INSERT INTO emi_postings", "read_file", src)
        if not (rnd or ins):
            return None
        hyps = []
        if rnd:
            hyps.append({"statement": "Each split is rounded through float, then truncated with int(), so amounts such as 19.99 post as 1998 paise.",
                         "confidence": 0.7, "citations": [rnd]})
        if ins:
            hyps.append({"statement": "A retried settlement batch inserts a second posting because nothing deduplicates by batch.",
                         "confidence": 0.6, "citations": [x for x in (ins, _cite(p, "retrying_batch", "search_logs"), _cite(p, "ledger_check_mismatch", "search_logs")) if x]})
        return {"summary": "Ledger postings differ from settlement amounts: float rounding loses paise, and retried batches post twice.",
                "expected_behavior": "Exact postings to the paisa, and at most one posting per settlement batch per installment (product doc).",
                "actual_behavior": "Postings are short by a paisa on some amounts and doubled after settlement API timeouts.",
                "hypotheses": hyps, "files": [src], "fix_kind": "code"}

    # ------------------------------------------------------------- propose fix
    def propose_fix(self, p: dict) -> dict:
        service, attempt, case = p.get("service"), p.get("attempt", 1), p.get("case_slug", "case")
        files = p.get("files", {})
        empty = {"rationale": "No fix can be proposed from the available evidence.", "repro_test_path": "", "repro_test_content": "", "edits": []}
        if service == "dashboard" and "app/dashboard_service.py" in files:
            src = files["app/dashboard_service.py"]
            if "JOIN payment_allocations a ON a.payment_id = p.id\n" not in src:
                return empty
            return {
                "rationale": "Count each payment once from the payments table, exclude reversals, and convert paid_at to IST before taking the date."
                             + (" Retrying the same fix: the previous failure did not point at the patch." if p.get("previous_failure") else ""),
                "repro_test_path": f"tests/test_repro_{case}.py",
                "repro_test_content": REPRO_DASHBOARD,
                "edits": [
                    {"path": "app/dashboard_service.py", "old": "JOIN payment_allocations a ON a.payment_id = p.id\n", "new": ""},
                    {"path": "app/dashboard_service.py", "old": "WHERE date(p.paid_at) = :report_day\n",
                     "new": "WHERE date(p.paid_at, '+5 hours', '+30 minutes') = :report_day\n  AND p.status != 'reversed'\n"},
                ],
            }
        if service == "whatsapp" and "config/whatsapp.yaml" in files:
            return {"rationale": "Point reminders at the gateway-approved template tpl_reminder_v2.",
                    "repro_test_path": f"tests/test_repro_{case}.py", "repro_test_content": REPRO_WHATSAPP,
                    "edits": [{"path": "config/whatsapp.yaml", "old": "reminder_template: tpl_reminder_v1", "new": "reminder_template: tpl_reminder_v2"}]}
        if service == "reconciliation" and "app/reconciliation.py" in files:
            src = files["app/reconciliation.py"]
            rounding = {"path": "app/reconciliation.py",
                        "old": "    total = 0.0\n    for amount in split_amounts:\n        total += round(float(amount), 2)\n    paise = int(total * 100)\n",
                        "new": "    total = sum((Decimal(amount) for amount in split_amounts), Decimal(\"0\"))\n"
                               "    paise = int(total.quantize(Decimal(\"0.01\"), rounding=ROUND_HALF_UP) * 100)\n"}
            imports = {"path": "app/reconciliation.py", "old": '"""\n\n\ndef post_partial_emi', "new": '"""\nfrom decimal import ROUND_HALF_UP, Decimal\n\n\ndef post_partial_emi'}
            if attempt == 1:
                return {"rationale": "Hypothesis: the mismatch is a rounding error. Sum the splits as Decimal and round half-up once.",
                        "repro_test_path": f"tests/test_repro_{case}.py", "repro_test_content": REPRO_RECON, "edits": [imports, rounding]}
            dedupe = {"path": "app/reconciliation.py",
                      "old": "    conn.execute(\n        \"INSERT INTO emi_postings",
                      "new": "    already = conn.execute(\"SELECT COUNT(*) FROM emi_postings WHERE installment_id = ?\", (installment_id,)).fetchone()[0]\n"
                             "    if already:\n        return 0\n    conn.execute(\n        \"INSERT INTO emi_postings"}
            return {"rationale": "Rounding is fixed but retries still double post. Revised hypothesis: skip the insert when the installment already has a posting.",
                    "repro_test_path": f"tests/test_repro_{case}.py", "repro_test_content": REPRO_RECON, "edits": [imports, rounding, dedupe]}
        return empty

    # ----------------------------------------------------- revise hypothesis
    def revise_hypothesis(self, p: dict) -> dict:
        failing = [t["id"] for a in p.get("attempts", []) for t in a.get("failing_tests", [])]
        if p.get("service") == "reconciliation":
            return {
                "revised_hypothesis": "Rounding was one cause and is fixed by Decimal arithmetic. The duplicate postings need an idempotency key of "
                                      "(installment_id, batch_id) enforced by the database. emi_postings has no batch_id column, so deduplicating by "
                                      "installment drops legitimate second batches (test_different_batches_for_the_same_installment_both_post), and a "
                                      "read-then-insert check races when two workers receive the same retried batch (test_concurrent_retries_of_a_batch_post_once).",
                "disproven_assumptions": ["Rounding alone explains the ledger mismatch.",
                                          "A read-before-write check in application code can make retries idempotent."],
                "recommended_next_step": "Add migration 002 creating emi_batch_keys(installment_id, batch_id) with a primary key, insert the key "
                                         "and the posting in one transaction, and treat an IntegrityError as an already-posted batch. Needs Platform DBA review.",
                "requires_protected_change": True, "protected_paths": ["migrations/"]}
        return {"revised_hypothesis": "The attempted fixes did not satisfy the failing tests: " + ", ".join(sorted(set(failing))[:4]),
                "disproven_assumptions": [a.get("rationale", "")[:160] for a in p.get("attempts", [])],
                "recommended_next_step": "An engineer should reproduce the failure locally starting from the attached evidence.",
                "requires_protected_change": False, "protected_paths": []}

    # ----------------------------------------------------------------- PRD
    def draft_prd(self, p: dict) -> dict:
        facts = p.get("facts", {})
        request = facts.get("requested_solution", p.get("request", ""))
        problem = facts.get("problem", request)
        cost = facts.get("current_cost", "not yet measured")
        users = facts.get("affected_users", "collections agents")
        kb = p.get("kb", [])
        rule = next((d for d in kb if d.get("doc_type") == "business_rule" and d.get("metadata", {}).get("authority") == "regulatory"), None)
        workspace = next((d for d in kb if d.get("doc_type") == "product_doc" and "AHT" in d.get("content", "")), None)
        metric = facts.get("success_metric") or ("AHT" if workspace else "time saved per agent per day")
        low = (request + " " + problem).lower()
        notes_flow = any(w in low for w in ("note", "disposition", "after-call", "after each call", "productivity", "wrap"))
        if notes_flow:
            alternatives = [
                {"name": "A. Disposition templates and auto-scheduled follow-ups",
                 "summary": "Replace free-text dispositions with one-tap templates; schedule the follow-up call automatically from the disposition.",
                 "pros": ["No model risk", "Ships in about 2 sprints", "Structured data improves reporting"],
                 "cons": ["Does not remove note writing for complex calls"], "effort": "M (2 sprints)", "risks": ["Agents pick wrong templates under time pressure"]},
                {"name": "B. Call-summary copilot",
                 "summary": "Draft the call summary and suggested disposition from the call transcript; the agent reviews and saves.",
                 "pros": ["Targets the largest share of after-call work", "Summaries become searchable"],
                 "cons": ["Needs transcription and model cost per call", "Accuracy must be proven per language"], "effort": "L (4-5 sprints)",
                 "risks": ["Wrong summaries reach the CRM if review is skipped", "Customer data leaves the core system"]},
            ]
            recommendation = "Ship A first to remove the structured part of after-call work quickly, and run B as a 20-agent pilot measured against A's baseline."
            requirements = [
                {"id": "R1", "text": "Agents select a disposition from templates in one tap; free text stays optional."},
                {"id": "R2", "text": "The follow-up call is scheduled from the disposition without manual entry."},
                {"id": "R3", "text": "Follow-up calls are only scheduled inside the regulatory calling window; anything later moves to 08:00 IST next day."},
                {"id": "R4", "text": "Pilot: the copilot drafts a summary within 10 seconds of call end; the agent must confirm before it is saved."},
                {"id": "R5", "text": "After-call work time is measured per call so AHT impact can be attributed."},
            ]
            decisions = [
                {"subject": "call_summary", "attribute": "delivery_channel", "op": "equals", "value": "crm_note", "scope_accounts": "all",
                 "authority": "preference", "text": "Summaries are saved as CRM notes on the account.", "source": "PRD"},
                {"subject": "call_summary", "attribute": "human_review", "op": "equals", "value": "required", "scope_accounts": "all",
                 "authority": "preference", "text": "An agent confirms every generated summary before it is saved.", "source": "PRD"},
            ]
            tickets = [
                {"title": "Disposition templates in agent workspace", "description": "One-tap disposition templates replacing free text (R1).",
                 "acceptance_criteria": ["Top 12 dispositions available as templates", "Disposition saved in under 2 seconds"], "depends_on": []},
                {"title": "Auto-schedule follow-ups inside the calling window", "description": "Create follow-up tasks from dispositions (R2, R3).",
                 "acceptance_criteria": ["No follow-up is scheduled outside 08:00-19:00 IST", "Late follow-ups move to 08:00 IST next day"],
                 "depends_on": ["Disposition templates in agent workspace"]},
                {"title": "After-call work instrumentation", "description": "Measure after-call work per call (R5).",
                 "acceptance_criteria": ["ACW seconds recorded for 99% of calls", "Dashboard shows ACW per agent per day"], "depends_on": []},
                {"title": "Call-summary copilot pilot (20 agents)", "description": "Draft summaries for agent confirmation (R4).",
                 "acceptance_criteria": ["Summary drafted within 10 s of call end", "No summary saved without agent confirmation"],
                 "depends_on": ["After-call work instrumentation"]},
            ]
            edge = ["Calls dropped before disposition", "Hindi/Marathi code-mixed calls for the copilot pilot",
                    "Customer disputes the debt on the call (must route to a human escalation, not a template)", "Agent works past 19:00 IST on a callback"]
            criteria = ["Median after-call work falls by at least 30% for pilot agents within 4 weeks",
                        "No follow-up call is scheduled outside 08:00-19:00 IST", "Disposition data completeness above 98%"]
            success = [f"{metric}: reduce by 45 seconds per call", "Calls per agent-hour: +10%", "Promise-to-pay rate: no decrease"]
        else:
            alternatives = [
                {"name": "A. Self-serve report in the existing dashboard", "summary": f"Extend the current reporting to cover: {request[:120]}",
                 "pros": ["Reuses existing access control"], "cons": ["Limited formatting"], "effort": "S (1 sprint)", "risks": ["Scope creep into a BI tool"]},
                {"name": "B. Scheduled delivery", "summary": "Generate the output on a schedule and deliver it to the requesting team.",
                 "pros": ["No manual step for the team"], "cons": ["Another pipeline to operate"], "effort": "M (2 sprints)", "risks": ["Data leaves the platform"]},
            ]
            recommendation = "Start with A and move to B only if the team still needs it after two weeks of use."
            requirements = [{"id": "R1", "text": request[:200] or "Deliver the requested capability."},
                            {"id": "R2", "text": "Access is limited to the requesting team's roles."}]
            decisions = []
            tickets = [{"title": "Build: " + (request[:60] or "requested capability"), "description": recommendation,
                        "acceptance_criteria": ["Requesting team confirms it replaces their manual process"], "depends_on": []}]
            edge = ["Empty periods", "Late-arriving data"]
            criteria = ["Requesting team stops the manual workaround within 2 weeks"]
            success = ["Hours of manual work saved per week"]
        if rule and notes_flow:
            meta = rule["metadata"]
            decisions.insert(0, {"subject": meta.get("subject", "outbound_call"), "attribute": meta.get("attribute", "allowed_window"),
                                 "op": "within", "value": meta.get("value", "08:00-19:00"), "scope_accounts": "all", "authority": "regulatory",
                                 "text": "Outbound collection calls, including scheduled follow-ups, only between 08:00 and 19:00 IST.",
                                 "source": meta.get("source", rule["title"])})
        return {
            "title": "Reduce after-call work for collections agents" if notes_flow else ("PRD: " + request[:70]),
            "problem": f"{problem.rstrip('. ')}. Current cost: {cost}.",
            "business_impact": f"Affects {users}. Measured by {metric}." + (f" Baseline from product docs: {workspace['content'][:120]}" if workspace else ""),
            "personas": [users, "team leads"], "workflows": ["after-call work" if notes_flow else "reporting"],
            "alternatives": alternatives, "recommendation": recommendation, "requirements": requirements,
            "edge_cases": edge, "open_questions": ["Which languages must the pilot support?" if notes_flow else "Who owns the output after delivery?"],
            "acceptance_criteria": criteria, "success_metrics": success, "decisions": decisions, "tickets": tickets,
        }

    # ------------------------------------------------------ constraints
    def extract_constraints(self, p: dict) -> dict:
        text = p.get("text", "")
        low = text.lower()
        scope = "vip" if "vip" in low else ("premium" if "premium" in low else "all")
        constraints = []
        m = re.search(r"(until|till|up to|upto|through)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", low)
        if m and re.search(r"call|dial", low):
            hour = int(m.group(2)) + (12 if (m.group(4) == "pm" and int(m.group(2)) < 12) else 0)
            constraints.append({"subject": "outbound_call", "attribute": "allowed_window", "op": "within",
                                "value": f"08:00-{hour:02d}:{m.group(3) or '00'}", "scope_accounts": scope, "text": text.strip()[:200]})
        ch = re.search(r"\b(email|e-mail|whatsapp|sms|slack)\b", low)
        if ch and re.search(r"summar|note", low):
            constraints.append({"subject": "call_summary", "attribute": "delivery_channel", "op": "equals",
                                "value": ch.group(1).replace("e-mail", "email"), "scope_accounts": scope, "text": text.strip()[:200]})
        if re.search(r"without (agent )?(review|confirm)|auto[- ]?save|automatically save|skip (the )?review", low):
            constraints.append({"subject": "call_summary", "attribute": "human_review", "op": "equals", "value": "not_required",
                                "scope_accounts": scope, "text": text.strip()[:200]})
        return {"is_requirement_change": bool(constraints), "constraints": constraints}

    # ------------------------------------------------------------ compose
    def compose(self, p: dict) -> dict:
        kind, ctx = p.get("kind"), p.get("context", {})
        if kind == "nudge":
            names = {"ops_rep": "an Ops rep", "pm": "a PM", "eng_lead": "an Eng lead", "compliance": "Compliance", "admin": "an Admin"}
            return {"text": f"{ctx.get('case_id')}: {ctx.get('what', 'an item')} has waited {ctx.get('hours_waiting')}h for "
                            f"{names.get(ctx.get('audience'), ctx.get('audience'))}. Please {ctx.get('needed')}."}
        if kind == "progress_update":
            return {"text": f"Update on {ctx.get('case_id')}: {ctx.get('summary')}. Next step: {ctx.get('next_step')}."}
        if kind == "compliance_explanation":
            alts = "; ".join(ctx.get("alternatives", []))
            return {"text": f"This is not a bug. The dialer blocks calls outside {ctx.get('window')} IST on purpose: {ctx.get('policy_source')}. "
                            f"I won't change that rule. What I can do instead: {alts}."}
        return {"text": ctx.get("summary", "")}

    def interpret_reply(self, p: dict) -> dict:
        low = p.get("text", "").lower()
        if re.search(r"still|not (fixed|resolved|working)|same (issue|problem)|wrong again|doesn't|does not|isn't", low):
            return {"intent": "still_broken"}
        if re.search(r"\b(yes|resolved|fixed|works|working now|correct now|looks good|thanks)\b", low):
            return {"intent": "confirm_resolved"}
        return {"intent": "provide_info" if len(low) > 20 else "other"}


REPRO_DASHBOARD = '''"""Reproduces the reported dashboard mismatch: one IST day, reversals excluded, split payments once."""
from app.dashboard_service import daily_collections


def test_dashboard_matches_ledger_for_ist_day(conn):
    rows = [
        ("R1", 10_000, "captured", "2026-12-10 19:00:00", 1),  # 00:30 IST on 11 Dec
        ("R2", 5_000, "reversed", "2026-12-11 06:00:00", 1),
        ("R3", 20_000, "captured", "2026-12-11 08:00:00", 2),  # split across two installments
        ("R4", 7_000, "captured", "2026-12-11 20:00:00", 1),   # 01:30 IST on 12 Dec
    ]
    for pid, amount, status, paid_at, splits in rows:
        conn.execute("INSERT INTO payments VALUES (?, 'L1', 1, ?, ?, 'upi', ?)", (pid, amount, status, paid_at))
        for n in range(splits):
            conn.execute("INSERT INTO payment_allocations VALUES (?, ?, ?)", (pid, f"I-{pid}-{n}", amount // splits))
    conn.commit()
    assert daily_collections("2026-12-11", conn=conn) == {"Mumbai": 30_000}
'''

REPRO_WHATSAPP = '''"""Reproduces dropped WhatsApp reminders."""
from app.whatsapp_worker import dispatch_reminder


def test_reminder_accepted_by_gateway():
    result = dispatch_reminder("CU10001", amount_due_inr=3200)
    assert result["http_status"] == 202, result
'''

REPRO_RECON = '''"""Reproduces the partial EMI ledger mismatch: exact amounts, one posting per retried batch."""
import sqlite3

from app.reconciliation import post_partial_emi


def test_split_amounts_post_exactly_and_retries_post_once(conn, db_path):
    assert post_partial_emi(conn, "IN-1", "STL-1", ["19.99"]) == 1999
    post_partial_emi(conn, "IN-2", "STL-1", ["100.00"])
    post_partial_emi(conn, "IN-2", "STL-1", ["100.00"])
    with sqlite3.connect(str(db_path)) as check:
        assert check.execute("SELECT COUNT(*) FROM emi_postings WHERE installment_id = 'IN-2'").fetchone()[0] == 1
'''
