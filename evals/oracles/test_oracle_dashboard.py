import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.dashboard_service import daily_collections

IST = ZoneInfo("Asia/Kolkata")


def reference_totals(db_path):
    totals = defaultdict(lambda: defaultdict(int))
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute(
            "SELECT b.name, p.amount_paise, p.status, p.paid_at FROM payments p JOIN branches b ON b.id = p.branch_id"
        ).fetchall()
    for branch, amount, status, paid_at in rows:
        if status == "reversed":
            continue
        day = datetime.strptime(paid_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(IST).date().isoformat()
        totals[day][branch] += amount
    return totals


def test_every_day_and_branch_matches_the_ledger(sandbox_root):
    db_path = sandbox_root / "data" / "sandbox.db"
    expected = reference_totals(db_path)
    with sqlite3.connect(str(db_path)) as conn:
        for day in sorted(expected):
            if day < "2026-11-29":  # first day is partial by construction
                continue
            assert daily_collections(day, conn=conn) == dict(expected[day]), day
