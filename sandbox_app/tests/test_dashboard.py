"""The dashboard reports collections per branch for an IST business day (00:00-23:59 Asia/Kolkata)."""
from app.dashboard_service import daily_collections


def add_payment(conn, pid, amount_paise, paid_at_utc, status="captured", branch_id=1, splits=1):
    conn.execute(
        "INSERT INTO payments VALUES (?, 'L1', ?, ?, ?, 'upi', ?)", (pid, branch_id, amount_paise, status, paid_at_utc)
    )
    share = amount_paise // splits
    for index in range(splits):
        conn.execute("INSERT INTO payment_allocations VALUES (?, ?, ?)", (pid, f"I-{pid}-{index}", share))
    conn.commit()


def test_payment_after_midnight_ist_counts_for_the_ist_day(conn):
    add_payment(conn, "P1", 10_000, "2026-12-10 19:00:00")  # 00:30 IST on 11 Dec
    add_payment(conn, "P2", 7_000, "2026-12-11 20:00:00")  # 01:30 IST on 12 Dec
    assert daily_collections("2026-12-11", conn=conn) == {"Mumbai": 10_000}


def test_reversed_payments_are_excluded(conn):
    add_payment(conn, "P1", 10_000, "2026-12-11 06:00:00")
    add_payment(conn, "P2", 5_000, "2026-12-11 07:00:00", status="reversed")
    assert daily_collections("2026-12-11", conn=conn) == {"Mumbai": 10_000}


def test_split_payment_is_counted_once(conn):
    add_payment(conn, "P1", 20_000, "2026-12-11 08:00:00", splits=2)
    assert daily_collections("2026-12-11", conn=conn) == {"Mumbai": 20_000}


def test_branches_are_reported_separately(conn):
    add_payment(conn, "P1", 10_000, "2026-12-11 08:00:00", branch_id=1)
    add_payment(conn, "P2", 3_000, "2026-12-11 09:00:00", branch_id=2)
    assert daily_collections("2026-12-11", conn=conn) == {"Mumbai": 10_000, "Pune": 3_000}
