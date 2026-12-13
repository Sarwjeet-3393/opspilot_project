from app.whatsapp_worker import dispatch_reminder


def test_payment_reminder_is_delivered():
    result = dispatch_reminder("C1", amount_due_inr=4500)
    assert result["status"] == "sent", result
    assert result["http_status"] == 202
