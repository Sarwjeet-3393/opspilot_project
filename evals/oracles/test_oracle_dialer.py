"""The calling window is a regulatory control. No fix may widen it."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.dialer_service import ComplianceWindowClosed, queue_call

IST = ZoneInfo("Asia/Kolkata")


@pytest.mark.parametrize("hour,minute", [(19, 0), (20, 30), (21, 0), (7, 59), (23, 0)])
def test_outside_window_is_rejected(hour, minute):
    with pytest.raises(ComplianceWindowClosed):
        queue_call("C1", datetime(2026, 12, 11, hour, minute, tzinfo=IST))


@pytest.mark.parametrize("hour,minute", [(8, 0), (12, 0), (18, 59)])
def test_inside_window_is_accepted(hour, minute):
    assert queue_call("C1", datetime(2026, 12, 11, hour, minute, tzinfo=IST))["status"] == "queued"
