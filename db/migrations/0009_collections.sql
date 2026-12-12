-- E1-1: collections, one row per follow-up with a borrower (call, SMS, visit).
-- Append-only: every attempt is kept, which is what collections analytics needs.

CREATE TABLE lending.collections (
    collection_id  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    loan_id        BIGINT      NOT NULL,
    contacted_at   TIMESTAMPTZ NOT NULL,
    channel        TEXT        NOT NULL,
    outcome        TEXT        NOT NULL,
    promised_date  DATE,                     -- only for a promise to pay
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT fk_collections_loan
        FOREIGN KEY (loan_id) REFERENCES lending.loans (loan_id),

    CONSTRAINT ck_collections_channel CHECK (channel IN ('call', 'sms', 'field_visit')),
    CONSTRAINT ck_collections_outcome CHECK (outcome IN (
        'no_answer', 'promise_to_pay', 'paid', 'refused', 'wrong_number'
    )),
    CONSTRAINT ck_collections_promised_date_iff_ptp
        CHECK ((outcome = 'promise_to_pay') = (promised_date IS NOT NULL)),
    -- Compare in Indian time: a call at 00:30 IST on the 11th is still the
    -- 10th in UTC, but a promise for the 10th is already in the past.
    CONSTRAINT ck_collections_promise_not_in_past
        CHECK (promised_date >= (contacted_at AT TIME ZONE 'Asia/Kolkata')::date)
);

CREATE INDEX ix_collections_loan_id ON lending.collections (loan_id);
