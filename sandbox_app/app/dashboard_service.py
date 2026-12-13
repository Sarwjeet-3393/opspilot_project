"""Daily collections dashboard.

Branch managers read this report every morning for the previous business day.
"""
from .db import connect

REPORT_SQL = """
SELECT b.name AS branch, SUM(p.amount_paise) AS total_paise
FROM payments p
JOIN payment_allocations a ON a.payment_id = p.id
JOIN branches b ON b.id = p.branch_id
WHERE date(p.paid_at) = :report_day
GROUP BY b.name
ORDER BY b.name
"""


def daily_collections(report_day: str, conn=None) -> dict:
    """Return {branch_name: total collected in paise} for one business day (YYYY-MM-DD)."""
    own = conn is None
    conn = conn or connect()
    try:
        rows = conn.execute(REPORT_SQL, {"report_day": report_day}).fetchall()
        return {branch: int(total) for branch, total in rows}
    finally:
        if own:
            conn.close()
