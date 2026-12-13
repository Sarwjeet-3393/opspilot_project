"""Posts partial EMI payments to the installment ledger.

Batches are produced by the nightly settlement job. The job retries a batch when
the settlement API times out, so the same batch can be delivered more than once,
possibly to two workers at the same time.
"""


def post_partial_emi(conn, installment_id: str, batch_id: str, split_amounts: list) -> int:
    """Post one settlement batch for an installment. Returns the amount posted in paise.

    split_amounts are rupee strings such as "33.335" from the settlement file.
    batch_id identifies the settlement batch and is currently only used for logging.
    """
    total = 0.0
    for amount in split_amounts:
        total += round(float(amount), 2)
    paise = int(total * 100)
    conn.execute(
        "INSERT INTO emi_postings (installment_id, amount_paise, posted_at) VALUES (?, ?, datetime('now'))",
        (installment_id, paise),
    )
    conn.commit()
    return paise
