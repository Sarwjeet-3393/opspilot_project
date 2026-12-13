"""Ledger posting must be exact (paise) and idempotent per settlement batch."""
import sqlite3
import threading

from app.reconciliation import post_partial_emi


def postings(db_path, installment_id="I1"):
    with sqlite3.connect(str(db_path)) as conn:
        return conn.execute(
            "SELECT amount_paise FROM emi_postings WHERE installment_id = ? ORDER BY id", (installment_id,)
        ).fetchall()


def test_split_amounts_are_summed_exactly(conn):
    assert post_partial_emi(conn, "I1", "B1", ["19.99"]) == 1999
    assert post_partial_emi(conn, "I2", "B1", ["33.335", "33.335", "33.33"]) == 10000


def test_different_batches_for_the_same_installment_both_post(conn, db_path):
    post_partial_emi(conn, "I1", "B1", ["100.00"])
    post_partial_emi(conn, "I1", "B2", ["50.00"])
    assert postings(db_path) == [(10000,), (5000,)]


def test_retried_batch_posts_once(conn, db_path):
    post_partial_emi(conn, "I1", "B1", ["100.00"])
    post_partial_emi(conn, "I1", "B1", ["100.00"])
    assert postings(db_path) == [(10000,)]


class InterleavingConnection:
    """Forces both workers to finish any read of emi_postings before either one writes."""

    def __init__(self, path, barrier):
        self._conn = sqlite3.connect(str(path), timeout=10)
        self._barrier = barrier

    def execute(self, sql, *args):
        cursor = self._conn.execute(sql, *args)
        if sql.lstrip().upper().startswith("SELECT") and "emi_postings" in sql:
            try:
                self._barrier.wait(timeout=3)
            except threading.BrokenBarrierError:
                pass
        return cursor

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_concurrent_retries_of_a_batch_post_once(db_path):
    barrier = threading.Barrier(2)
    errors = []

    def worker():
        conn = InterleavingConnection(db_path, barrier)
        try:
            post_partial_emi(conn, "I1", "B1", ["100.00"])
        except Exception as exc:  # a rejected duplicate is acceptable, a double post is not
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert postings(db_path) == [(10000,)]
