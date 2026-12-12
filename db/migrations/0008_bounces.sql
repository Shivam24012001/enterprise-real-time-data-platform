-- E1-1: bounces, one row per failed NACH presentation of an EMI. Append-only.
-- An EMI can bounce, be presented again a few days later and bounce again,
-- so one instalment can have several rows (one per presentation date).

CREATE TABLE lending.bounces (
    bounce_id      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    loan_id        BIGINT       NOT NULL,
    instalment_no  INTEGER      NOT NULL,
    mandate_id     BIGINT       NOT NULL,   -- a bounce only happens on a NACH debit
    presented_on   DATE         NOT NULL,
    reason_code    TEXT         NOT NULL,
    bounce_charge  NUMERIC(8,2) NOT NULL DEFAULT 0,   -- 0 when waived
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT now(),

    -- The bounced EMI must exist in the schedule of this loan.
    CONSTRAINT fk_bounces_instalment
        FOREIGN KEY (loan_id, instalment_no)
        REFERENCES lending.emi_schedule (loan_id, instalment_no),
    -- The mandate that was debited must belong to this loan.
    CONSTRAINT fk_bounces_mandate_same_loan
        FOREIGN KEY (mandate_id, loan_id)
        REFERENCES lending.nach_mandates (mandate_id, loan_id),

    CONSTRAINT uq_bounces_instalment_presentation
        UNIQUE (loan_id, instalment_no, presented_on),

    CONSTRAINT ck_bounces_reason_code CHECK (reason_code IN (
        'insufficient_funds', 'account_closed', 'mandate_cancelled',
        'signature_mismatch', 'technical'
    )),
    CONSTRAINT ck_bounces_charge_non_negative CHECK (bounce_charge >= 0)
);

-- fk_bounces_instalment is already covered: the UNIQUE index above starts
-- with (loan_id, instalment_no). The mandate FK needs its own index.
CREATE INDEX ix_bounces_mandate_id_loan_id ON lending.bounces (mandate_id, loan_id);
