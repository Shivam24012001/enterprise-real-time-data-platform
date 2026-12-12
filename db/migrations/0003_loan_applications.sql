-- E1-1: loan_applications, one row per application.
-- One customer can apply many times (customers 1 -> many loan_applications).

CREATE TABLE lending.loan_applications (
    application_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id       BIGINT        NOT NULL,
    product           TEXT          NOT NULL,
    requested_amount  NUMERIC(14,2) NOT NULL,
    tenure_months     INTEGER       NOT NULL,
    property_value    NUMERIC(14,2),            -- LAP only: the property is the security
    bureau_score      INTEGER,                  -- NULL = new to credit, no CIBIL history
    status            TEXT          NOT NULL DEFAULT 'submitted',
    applied_on        DATE          NOT NULL,
    decided_on        DATE,                     -- NULL while still submitted

    created_at        TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ   NOT NULL DEFAULT now(),

    CONSTRAINT fk_loan_applications_customer
        FOREIGN KEY (customer_id) REFERENCES lending.customers (customer_id),

    CONSTRAINT ck_loan_applications_product CHECK (product IN ('LAP', 'PL')),
    CONSTRAINT ck_loan_applications_requested_amount_positive CHECK (requested_amount > 0),
    CONSTRAINT ck_loan_applications_tenure_range CHECK (tenure_months BETWEEN 6 AND 240),

    -- Two separate rules on purpose: "is it filled" and "is it positive".
    CONSTRAINT ck_loan_applications_property_value_iff_lap
        CHECK ((product = 'LAP') = (property_value IS NOT NULL)),
    CONSTRAINT ck_loan_applications_property_value_positive CHECK (property_value > 0),

    CONSTRAINT ck_loan_applications_bureau_score_range CHECK (bureau_score BETWEEN 300 AND 900),
    CONSTRAINT ck_loan_applications_status
        CHECK (status IN ('submitted', 'approved', 'rejected')),

    -- A decision date exists exactly when a decision was made.
    CONSTRAINT ck_loan_applications_decided_iff_not_submitted
        CHECK ((status = 'submitted') = (decided_on IS NULL)),
    CONSTRAINT ck_loan_applications_decided_after_applied CHECK (decided_on >= applied_on)
);

-- Postgres indexes PRIMARY KEY and UNIQUE columns itself, but not foreign keys.
-- Without this, "all applications of customer X" reads the whole table.
CREATE INDEX ix_loan_applications_customer_id ON lending.loan_applications (customer_id);

CREATE TRIGGER trg_loan_applications_updated_at
    BEFORE UPDATE ON lending.loan_applications
    FOR EACH ROW
    EXECUTE FUNCTION lending.set_updated_at();
