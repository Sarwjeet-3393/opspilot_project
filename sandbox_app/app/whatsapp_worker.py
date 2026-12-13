"""Dispatches payment reminders over WhatsApp."""
import logging
from pathlib import Path

import yaml

from . import gateway_mock

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "whatsapp.yaml"
log = logging.getLogger("whatsapp")


def load_config() -> dict:
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


def dispatch_reminder(customer_id: str, amount_due_inr: int = 0) -> dict:
    config = load_config()
    template = config["reminder_template"]
    status, body = gateway_mock.send_template(template, customer_id, {"amount": amount_due_inr})
    if status >= 400:
        log.warning("reminder dropped customer=%s status=%s body=%s", customer_id, status, body)
        return {"customer_id": customer_id, "status": "dropped", "http_status": status, "template": template}
    return {"customer_id": customer_id, "status": "sent", "http_status": status, "template": template}
