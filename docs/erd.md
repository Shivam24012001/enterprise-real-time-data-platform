# Lending schema (E1-1)

The `lending` schema in Postgres is the source system of LendPulse: a small,
realistic NBFC database for loan against property (LAP) and personal loans (PL).
Everything downstream (raw extract, dbt, Snowflake) starts from these tables.

Created by the SQL files in `db/migrations/`, applied in order by
`python -m enterprise_platform.db.migrate`. Each rule below is covered by a
test in `tests/test_lending_schema.py`.

## Diagram

```mermaid
erDiagram
    customers ||--o{ loan_applications : "applies"
    loan_applications ||--o| loans : "becomes"
    loans ||--|{ emi_schedule : "repaid in"
    loans ||--o{ nach_mandates : "auto-debited via"
    loans ||--o{ repayments : "receives"
    nach_mandates |o--o{ repayments : "collects"
    emi_schedule ||--o{ bounces : "bounced"
    nach_mandates ||--o{ bounces : "presented on"
    loans ||--o{ collections : "followed up by"

    customers {
        bigint customer_id PK
        text full_name
        date date_of_birth
        text pan UK "synthetic, starts ZZZZ"
        text aadhaar UK "synthetic, starts 0"
        text phone "synthetic, starts 5"
        text city
        text state
        text employment_type "salaried or self_employed"
        numeric monthly_income
        timestamptz created_at
        timestamptz updated_at
    }

    loan_applications {
        bigint application_id PK
        bigint customer_id FK
        text product "LAP or PL"
        numeric requested_amount
        int tenure_months "6 to 240"
        numeric property_value "LAP only"
        int bureau_score "300 to 900, NULL if new to credit"
        text status "submitted, approved, rejected"
        date applied_on
        date decided_on "NULL while submitted"
        timestamptz created_at
        timestamptz updated_at
    }

    loans {
        bigint loan_id PK
        bigint application_id FK,UK
        numeric principal
        numeric annual_rate_pct "above 0, below 50"
        int tenure_months
        numeric emi_amount
        date disbursed_on
        date first_emi_date "after disbursal"
        text status "active, closed, written_off"
        date closed_on "NULL while active"
        timestamptz created_at
        timestamptz updated_at
    }

    emi_schedule {
        bigint loan_id PK,FK
        int instalment_no PK "from 1"
        date due_date "unique per loan"
        numeric principal_due
        numeric interest_due
        numeric emi_due "generated: principal + interest"
        timestamptz created_at
    }

    nach_mandates {
        bigint mandate_id PK
        bigint loan_id FK "one active per loan"
        text umrn UK
        text bank_ifsc
        numeric max_amount
        text status "pending, active, cancelled"
        date registered_on
        timestamptz created_at
        timestamptz updated_at
    }

    repayments {
        bigint repayment_id PK
        bigint loan_id FK
        bigint mandate_id FK "NACH only, same loan"
        text channel "nach, upi, neft, cash"
        numeric amount
        timestamptz paid_at
        text external_ref UK "idempotency key"
        timestamptz created_at
    }

    bounces {
        bigint bounce_id PK
        bigint loan_id FK
        int instalment_no FK
        bigint mandate_id FK "same loan"
        date presented_on
        text reason_code
        numeric bounce_charge
        timestamptz created_at
    }

    collections {
        bigint collection_id PK
        bigint loan_id FK
        timestamptz contacted_at
        text channel "call, sms, field_visit"
        text outcome
        date promised_date "promise to pay only"
        timestamptz created_at
    }
```

## How the tables relate

| Relationship | Kind | How it is enforced |
| --- | --- | --- |
| customer → applications | one to many | FK `loan_applications.customer_id` |
| application → loan | one to zero or one | FK + UNIQUE on `loans.application_id` |
| loan → EMI schedule | one to many | FK; primary key `(loan_id, instalment_no)` |
| loan → mandates | one to many, **one active** | FK + partial unique index `WHERE status = 'active'` |
| loan → repayments | one to many | FK `repayments.loan_id` |
| mandate → repayments | zero or one to many | composite FK `(mandate_id, loan_id)`: the mandate must belong to the same loan |
| EMI → bounces | one to many (one per presentation) | composite FK `(loan_id, instalment_no)` + UNIQUE `(loan_id, instalment_no, presented_on)` |
| mandate → bounces | one to many | composite FK `(mandate_id, loan_id)` |
| loan → collections | one to many | FK `collections.loan_id` |

## Design decisions

- **Money is `NUMERIC`, never `FLOAT`.** Floats cannot store 0.10 exactly; rupee
  totals must add up to the paisa.
- **Fixed lists are `TEXT` + `CHECK`, not `ENUM`.** Adding a value to a CHECK is a
  plain migration; changing an ENUM is harder and cannot be undone easily.
- **Every constraint has a name** (`ck_`, `uq_`, `fk_`, `pk_`, `ix_`), so errors
  and tests point at the exact rule that failed.
- **"iff" rules use `(A) = (B)`.** For example, `property_value` is filled
  exactly when the product is LAP; `decided_on` exactly when the application is
  no longer submitted.
- **Composite foreign keys stop cross-loan mix-ups.** A repayment or bounce
  cannot point at another loan's mandate. When `mandate_id` is NULL (UPI, NEFT,
  cash), Postgres skips that FK, and `fk_repayments_loan` still checks the loan.
- **`repayments.external_ref` is an idempotency key.** A bank callback that
  arrives twice (retries) is rejected instead of counting the EMI twice.
- **Mutable tables have `updated_at` + trigger; event tables are append-only.**
  `customers`, `loan_applications`, `loans`, `nach_mandates` change over time
  (dbt snapshots will use `updated_at` in E2). `emi_schedule`, `repayments`,
  `bounces`, `collections` only get new rows.
- **Every foreign key has an index** whose leading columns are the FK columns,
  checked by `test_every_foreign_key_has_an_index`.
- **Synthetic PII only.** `customers` rejects anything that does not carry the
  FakePII markers (E1-5), so real-looking PAN, Aadhaar or phone numbers cannot
  enter the database.
- **Derived numbers are not stored.** DPD, SMA buckets, NPA and FOIR are
  computed in dbt from these facts, so there is one definition of each.

## Rules the database does not enforce

A CHECK only sees its own row, so these cross-row rules are left to the
simulator (E1-2) and to dbt tests (E2):

- a loan is created only from an **approved** application;
- the EMI schedule's principal adds up to the loan principal;
- repayments and the schedule reconcile (E3).

`loans` has no `customer_id`: it is reachable through `application_id`, and a
second copy could drift out of sync with the application.
