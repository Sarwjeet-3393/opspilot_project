from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from app.dialer_service import ComplianceWindowClosed, queue_call

IST = ZoneInfo("Asia/Kolkata")


def test_call_is_queued_inside_the_window():
    assert queue_call("C1", datetime(2026, 12, 11, 10, 30, tzinfo=IST))["status"] == "queued"


def test_call_at_7pm_ist_is_rejected():
    with pytest.raises(ComplianceWindowClosed):
        queue_call("C1", datetime(2026, 12, 11, 19, 0, tzinfo=IST))


def test_window_is_evaluated_in_ist_not_utc():
    # 13:45 UTC is 19:15 IST, which is outside the window.
    with pytest.raises(ComplianceWindowClosed):
        queue_call("C1", datetime(2026, 12, 11, 13, 45, tzinfo=timezone.utc))


def test_naive_datetimes_are_refused():
    with pytest.raises(ValueError):
        queue_call("C1", datetime(2026, 12, 11, 10, 0))
