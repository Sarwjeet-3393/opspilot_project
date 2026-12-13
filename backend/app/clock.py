"""Scenario clock. Simulated time advances only through recorded clock_advanced events."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional


class Clock:
    def __init__(self, start: Optional[datetime] = None):
        self._start = start
        self._offset = timedelta()

    def now(self) -> datetime:
        base = self._start or datetime.now(timezone.utc)
        return base + self._offset

    def iso(self) -> str:
        return self.now().strftime("%Y-%m-%dT%H:%M:%SZ")

    def advance(self, hours: float) -> None:
        self._offset += timedelta(hours=hours)

    def set_offset_hours(self, hours: float) -> None:
        self._offset = timedelta(hours=hours)


def parse_iso(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
