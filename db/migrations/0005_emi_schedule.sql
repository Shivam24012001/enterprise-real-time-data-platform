create table lending.emi_schedule(
    loan_id BIGINT not null,
    instalment_no INTEGER not null,
    due_date date not null,
    principal_due numeric(12,2) not null,
    interest_due numeric(12,2) not null,
    emi_due NUMERIC(12,2) GENERATED ALWAYS AS (principal_due + interest_due) STORED,
    created_at TIMESTAMPTZ not null default now(),

    constraint fk_emi_schedule_loan foreign key(loan_id) REFERENCES lending.loans(loan_id),
    constraint ck_emi_schedule_instalment_no_positive check (instalment_no>=1),
    CONSTRAINT pk_emi_schedule PRIMARY KEY (loan_id, instalment_no),
    constraint uq_emi_schedule_loan_due_date UNIQUE(loan_id,due_date),
    constraint ck_emi_schedule_principal_due_non_negative check (principal_due>=0),
    constraint ck_emi_schedule_interest_due_non_negative check (interest_due>=0)

);
