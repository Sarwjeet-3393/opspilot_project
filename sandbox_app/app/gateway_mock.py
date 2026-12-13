"""Stand-in for the external WhatsApp Business gateway (not owned by this team)."""

APPROVED_TEMPLATES = {"tpl_reminder_v2", "tpl_receipt_v2", "tpl_otp_v3"}


def send_template(template_id: str, to: str, params: dict) -> tuple:
    if template_id not in APPROVED_TEMPLATES:
        return 422, {"error": "template_not_found", "template": template_id}
    return 202, {"message_id": f"wamid.{to}.{template_id}"}
