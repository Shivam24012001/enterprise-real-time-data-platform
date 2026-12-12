create table lending.nach_mandates(
    mandate_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    loan_id bigint not null,
    umrn text not null,
    bank_ifsc text not null,
    max_amount numeric(12,2) not null,
    status text not null default 'pending',
    registered_on date not null,
    created_at TIMESTAMPTZ not null default now(),
    updated_at TIMESTAMPTZ not null default now(),

    constraint fk_nach_mandates_loan foreign key(loan_id) REFERENCES lending.loans(loan_id),
    constraint uq_nach_mandates_umrn UNIQUE(umrn),
    constraint ck_nach_mandates_umrn_format check(umrn ~ '^[A-Z]{4}[0-9]{16}$'),
    constraint ck_nach_mandates_ifsc_format check (bank_ifsc ~ '^[A-Z]{4}[0][A-Z0-9]{6}$'),
    constraint ck_nach_mandates_max_amount_positive check(max_amount>0),
    constraint ck_nach_mandates_status check(status in ('pending','active','cancelled'))
);


create index ix_nach_mandates_loan_id on lending.nach_mandates(loan_id);
CREATE UNIQUE INDEX uq_nach_mandates_one_active_per_loan
    ON lending.nach_mandates (loan_id)
    WHERE status = 'active';

create trigger trg_nach_mandates_updated_at
before update on lending.nach_mandates
for each row
EXECUTE function lending.set_updated_at();

