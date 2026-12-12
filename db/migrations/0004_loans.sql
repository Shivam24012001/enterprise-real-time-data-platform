create table lending.loans(
    loan_id BIGINT GENERATED ALWAYS as IDENTITY PRIMARY key,
    application_id BIGINT not null,
    principal NUMERIC(14,2) not null,
    annual_rate_pct NUMERIC(5,2) not null,
    tenure_months INTEGER not null,
    emi_amount NUMERIC(12,2) not null,
    disbursed_on DATE not null,
    first_emi_date date not null,
    status text not null DEFAULT 'active',
    closed_on date ,
    created_at TIMESTAMPTZ not null DEFAULT now(),
    updated_at TIMESTAMPTZ not null default now(),

    constraint fk_loans_application foreign key(application_id) REFERENCES lending.loan_applications(application_id),
    constraint uq_loans_application_id UNIQUE(application_id),
    constraint ck_loans_principal_positive check(principal>0),
    constraint ck_loans_rate_range check(annual_rate_pct> 0 and annual_rate_pct <50),
    constraint ck_loans_tenure_positive check(tenure_months>0),
    constraint ck_loans_emi_positive check (emi_amount>0),
    constraint ck_loans_first_emi_after_disbursal check (first_emi_date>disbursed_on),
    constraint ck_loans_status check (status in ('active','closed','written_off')),
    constraint ck_loans_closed_on_iff_ended check ((status = 'active')=(closed_on is null)),
    constraint ck_loans_closed_after_disbursal check (closed_on>=disbursed_on)
);
create trigger trg_loans_updated_at
    before UPDATE on lending.loans
    for each row
    EXECUTE function lending.set_updated_at();
