import random
import sqlite3
import threading
from decimal import ROUND_HALF_UP, Decimal

from app.db import apply_migrations
from app.reconciliation import post_partial_emi


def fresh_db(tmp_path):
    path = tmp_path / "oracle.db"
    with sqlite3.connect(str(path)) as conn:
        apply_migrations(conn)
    return path


def test_rounding_matches_decimal_reference(tmp_path):
    rng = random.Random(7)
    conn = sqlite3.connect(str(fresh_db(tmp_path)))
    for n in range(200):
        splits = [f"{rng.randint(1, 9999)}.{rng.randint(0, 999):03d}" for _ in range(rng.randint(1, 4))]
        expected = int((sum(Decimal(s) for s in splits).quantize(Decimal("0.01"), ROUND_HALF_UP)) * 100)
        assert post_partial_emi(conn, f"I{n}", "B1", splits) == expected, splits


def test_four_concurrent_deliveries_post_once(tmp_path):
    path = fresh_db(tmp_path)
    start = threading.Barrier(4)

    def worker():
        conn = sqlite3.connect(str(path), timeout=10)
        start.wait(timeout=5)
        try:
            post_partial_emi(conn, "I1", "B7", ["120.00"])
        except Exception:
            pass
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM emi_postings WHERE installment_id = 'I1'").fetchone()[0] == 1
