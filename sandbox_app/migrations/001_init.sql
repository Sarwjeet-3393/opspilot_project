-- Collections & Lending Ops sandbox schema.
-- Owner: Platform DBA. Schema changes go through a new numbered migration and DBA review.
CREATE TABLE IF NOT EXISTS branches (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS loans (
    id TEXT PRIMARY KEY,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    customer_id TEXT NOT NULL,
    emi_amount_paise INTEGER NOT NULL
);

-- paid_at is stored in UTC as 'YYYY-MM-DD HH:MM:SS'.
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY,
    loan_id TEXT NOT NULL REFERENCES loans(id),
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    amount_paise INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('captured', 'reversed')),
    channel TEXT NOT NULL,
    paid_at TEXT NOT NULL
);

-- A payment can be split across several installments.
CREATE TABLE IF NOT EXISTS payment_allocations (
    payment_id TEXT NOT NULL REFERENCES payments(id),
    installment_id TEXT NOT NULL,
    amount_paise INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS emi_postings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    installment_id TEXT NOT NULL,
    amount_paise INTEGER NOT NULL,
    posted_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_payments_paid_at ON payments(paid_at);
