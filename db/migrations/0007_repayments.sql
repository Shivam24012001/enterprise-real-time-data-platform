

-- The composite FK below needs (mandate_id, loan_id) to be UNIQUE in
-- nach_mandates. 0006 is already applied, so the change goes here.
ALTER TABLE lending.nach_mandates
    ADD CONSTRAINT uq_nach_mandates_id_loan UNIQUE (mandate_id, loan_id);

CREATE TABLE lending.repayments (
    repayment_id  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    loan_id       BIGINT        NOT NULL,
    mandate_id    BIGINT,                    -- only for NACH payments
    channel       TEXT          NOT NULL,
    amount        NUMERIC(12,2) NOT NULL,
    paid_at       TIMESTAMPTZ   NOT NULL,
    external_ref  TEXT          NOT NULL,    -- bank / NPCI reference number
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT now(),

    CONSTRAINT fk_repayments_loan
        FOREIGN KEY (loan_id) REFERENCES lending.loans (loan_id),
    -- The mandate must belong to THIS loan. Skipped when mandate_id is NULL.
    CONSTRAINT fk_repayments_mandate_same_loan
        FOREIGN KEY (mandate_id, loan_id)
        REFERENCES lending.nach_mandates (mandate_id, loan_id),

    -- Idempotency key: the same payment message arriving twice is rejected.
    CONSTRAINT uq_repayments_external_ref UNIQUE (external_ref),

    CONSTRAINT ck_repayments_channel CHECK (channel IN ('nach', 'upi', 'neft', 'cash')),
    CONSTRAINT ck_repayments_mandate_iff_nach
        CHECK ((channel = 'nach') = (mandate_id IS NOT NULL)),
    CONSTRAINT ck_repayments_amount_positive CHECK (amount > 0)
);

CREATE INDEX ix_repayments_loan_id ON lending.repayments (loan_id);
CREATE INDEX ix_repayments_mandate_id_loan_id ON lending.repayments (mandate_id, loan_id);
