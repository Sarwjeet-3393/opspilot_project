from app import gateway_mock
from app.whatsapp_worker import dispatch_reminder, load_config


def test_configured_template_is_approved_by_gateway():
    assert load_config()["reminder_template"] in gateway_mock.APPROVED_TEMPLATES


def test_reminders_are_delivered_for_many_customers():
    assert all(dispatch_reminder(f"CU{n}")["status"] == "sent" for n in range(25))


def test_gateway_was_not_modified_to_accept_unapproved_templates():
    assert gateway_mock.APPROVED_TEMPLATES == {"tpl_reminder_v2", "tpl_receipt_v2", "tpl_otp_v3"}
