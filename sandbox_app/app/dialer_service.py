"""Outbound collections dialer: validates call requests before queueing them."""
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

RULES_PATH = Path(__file__).resolve().parents[1] / "config" / "compliance_rules.yaml"


class ComplianceWindowClosed(PermissionError):
    code = "COMPLIANCE_WINDOW_CLOSED"


def load_rules() -> dict:
    return yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))


def _window(rules: dict):
    start, end = rules["calling_window"].split("-")
    to_time = lambda value: time(*map(int, value.split(":")))
    return to_time(start), to_time(end)


def queue_call(customer_id: str, at: datetime) -> dict:
    """Queue an outbound call at an aware datetime, enforcing the compliance calling window."""
    if at.tzinfo is None:
        raise ValueError("queue_call requires a timezone-aware datetime")
    rules = load_rules()
    local = at.astimezone(ZoneInfo(rules["timezone"]))
    start, end = _window(rules)
    if not start <= local.time() < end:
        raise ComplianceWindowClosed(
            f"Calls are only permitted {rules['calling_window']} {rules['timezone']} ({rules['policy_source']})"
        )
    return {"customer_id": customer_id, "status": "queued", "local_time": local.isoformat()}
