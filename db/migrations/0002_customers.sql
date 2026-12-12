-- E1-1: customers, one row per borrower.
-- Worked example for the other tables: named constraints, NUMERIC money,
-- TEXT + CHECK for fixed lists, synthetic-PII guards, updated_at trigger.

CREATE TABLE lending.customers (
    customer_id      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name        TEXT          NOT NULL,
    date_of_birth    DATE          NOT NULL,

    -- PII. Format checks match real Indian IDs; synthetic checks make sure
    -- only FakePII values (E1-5) can ever be stored here.
    pan              TEXT          NOT NULL,
    aadhaar          TEXT          NOT NULL,
    phone            TEXT          NOT NULL,

    city             TEXT          NOT NULL,
    state            TEXT          NOT NULL,
    employment_type  TEXT          NOT NULL,
    monthly_income   NUMERIC(12,2) NOT NULL,

    created_at       TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ   NOT NULL DEFAULT now(),

    CONSTRAINT ck_customers_full_name_not_blank CHECK (btrim(full_name) <> ''),

    CONSTRAINT ck_customers_pan_format CHECK (pan ~ '^[A-Z]{5}[0-9]{4}[A-Z]$'),
    CONSTRAINT ck_customers_pan_synthetic CHECK (pan LIKE 'ZZZZ%'),
    CONSTRAINT ck_customers_aadhaar_format CHECK (aadhaar ~ '^[0-9]{12}$'),
    CONSTRAINT ck_customers_aadhaar_synthetic CHECK (aadhaar LIKE '0%'),
    CONSTRAINT ck_customers_phone_format CHECK (phone ~ '^[0-9]{10}$'),
    CONSTRAINT ck_customers_phone_synthetic CHECK (phone LIKE '5%'),

    CONSTRAINT ck_customers_employment_type
        CHECK (employment_type IN ('salaried', 'self_employed')),
    CONSTRAINT ck_customers_monthly_income_positive CHECK (monthly_income > 0),

    CONSTRAINT uq_customers_pan UNIQUE (pan),
    CONSTRAINT uq_customers_aadhaar UNIQUE (aadhaar)
);

CREATE TRIGGER trg_customers_updated_at
    BEFORE UPDATE ON lending.customers
    FOR EACH ROW
    EXECUTE FUNCTION lending.set_updated_at();

COMMENT ON TABLE lending.customers IS
    'Borrowers. All PII is synthetic (FakePII, E1-5); real-looking values are rejected.';
