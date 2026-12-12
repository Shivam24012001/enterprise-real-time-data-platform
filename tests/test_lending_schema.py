"""Tests for the lending schema (E1-1). One section per table.

Pattern for every constraint:
    1. build a row that is valid in every way (customer_row, ...),
    2. break exactly ONE thing with an override,
    3. check Postgres rejects it with the constraint NAME you expect.
Checking the name (not just "some error") proves the right rule fired.

Needs Postgres. Each test runs inside a transaction that is rolled back,
so tests can insert freely without cleaning up.
"""

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg import sql

from enterprise_platform.simulator.fake_pii import FakePII

IST = ZoneInfo("Asia/Kolkata")

LENDING_TABLES = {
    "customers",
    "loan_applications",
    "loans",
    "emi_schedule",
    "nach_mandates",
    "repayments",
    "bounces",
    "collections",
}


# --- helpers -----------------------------------------------------------------


def insert(conn: psycopg.Connection, table: str, row: dict, returning: str):
    """INSERT one row into lending.<table> and return the `returning` column."""
    query = sql.SQL(
        "INSERT INTO lending.{table} ({columns}) VALUES ({values}) RETURNING {ret}"
    ).format(
        table=sql.Identifier(table),
        columns=sql.SQL(", ").join(map(sql.Identifier, row)),
        values=sql.SQL(", ").join(sql.Placeholder() * len(row)),
        ret=sql.Identifier(returning),
    )
    return conn.execute(query, list(row.values())).fetchone()[0]


@contextmanager
def violates(conn: psycopg.Connection, constraint: str):
    """Assert the statements inside the block break `constraint`.

    The inner transaction is a SAVEPOINT: the failed statement is undone, but
    the test's outer transaction stays usable for the next statement.
    """
    with pytest.raises(psycopg.errors.IntegrityError) as caught, conn.transaction():
        yield
    assert caught.value.diag.constraint_name == constraint


@pytest.fixture
def pii() -> FakePII:
    return FakePII(seed=11)


def customer_row(pii: FakePII, **overrides) -> dict:
    row = {
        "full_name": "Asha Verma",
        "date_of_birth": date(1990, 4, 12),
        "pan": pii.pan(),
        "aadhaar": pii.aadhaar(),
        "phone": pii.phone(),
        "city": "Noida",
        "state": "Uttar Pradesh",
        "employment_type": "salaried",
        "monthly_income": Decimal("85000.00"),
    }
    row.update(overrides)
    return row


# --- schema --------------------------------------------------------------------


def test_lending_schema_has_the_expected_tables(db):
    rows = db.execute(
        "SELECT table_name FROM information_schema.tables"
        " WHERE table_schema = 'lending'"
    ).fetchall()

    assert {name for (name,) in rows} == LENDING_TABLES


def test_every_table_with_updated_at_has_the_trigger(db):
    with_column = db.execute(
        "SELECT table_name FROM information_schema.columns"
        " WHERE table_schema = 'lending' AND column_name = 'updated_at'"
    ).fetchall()
    triggers = db.execute(
        "SELECT trigger_name FROM information_schema.triggers"
        " WHERE trigger_schema = 'lending'"
    ).fetchall()

    expected = {f"trg_{table}_updated_at" for (table,) in with_column}
    assert expected <= {name for (name,) in triggers}


def test_every_foreign_key_has_an_index(db):
    """Postgres does not index FK columns by itself. Without an index, joins and
    "all rows of parent X" read the whole table, and deleting a parent row
    scans the child table. The FK columns must be the leading columns of some
    full (non-partial) index."""
    missing = db.execute(
        """
        SELECT c.conname
        FROM pg_constraint c
        WHERE c.contype = 'f'
          AND c.connamespace = 'lending'::regnamespace
          AND NOT EXISTS (
              SELECT 1
              FROM pg_index i
              WHERE i.indrelid = c.conrelid
                AND i.indpred IS NULL
                AND (i.indkey::int2[])[0:cardinality(c.conkey) - 1] = c.conkey
          )
        """
    ).fetchall()

    assert [name for (name,) in missing] == []


# --- customers ---------------------------------------------------------------


def test_valid_customer_is_accepted(db, pii):
    customer_id = insert(db, "customers", customer_row(pii), returning="customer_id")

    assert customer_id > 0


CUSTOMER_REJECTIONS = [
    ({"pan": "ABCDE1234F"}, "ck_customers_pan_synthetic"),
    ({"pan": "ZZZZA123BC"}, "ck_customers_pan_format"),
    ({"aadhaar": "123456789012"}, "ck_customers_aadhaar_synthetic"),
    ({"aadhaar": "01234"}, "ck_customers_aadhaar_format"),
    ({"phone": "9876543210"}, "ck_customers_phone_synthetic"),
    ({"phone": "5123"}, "ck_customers_phone_format"),
    ({"full_name": "   "}, "ck_customers_full_name_not_blank"),
    ({"employment_type": "student"}, "ck_customers_employment_type"),
    ({"monthly_income": Decimal(0)}, "ck_customers_monthly_income_positive"),
]


@pytest.mark.parametrize(
    ("override", "constraint"),
    CUSTOMER_REJECTIONS,
    ids=[constraint for _, constraint in CUSTOMER_REJECTIONS],
)
def test_bad_customer_values_are_rejected(db, pii, override, constraint):
    with violates(db, constraint):
        insert(db, "customers", customer_row(pii, **override), returning="customer_id")


@pytest.mark.parametrize("column", ["pan", "aadhaar"])
def test_two_customers_cannot_share_an_id_number(db, pii, column):
    first = customer_row(pii)
    insert(db, "customers", first, returning="customer_id")

    second = customer_row(pii, **{column: first[column]})
    with violates(db, f"uq_customers_{column}"):
        insert(db, "customers", second, returning="customer_id")


def test_update_refreshes_updated_at(db, pii):
    long_ago = "2020-01-01T00:00:00+00:00"
    customer_id = insert(
        db, "customers", customer_row(pii, updated_at=long_ago), returning="customer_id"
    )

    db.execute(
        "UPDATE lending.customers SET city = 'Pune', updated_at = %s"
        " WHERE customer_id = %s",
        (long_ago, customer_id),
    )

    (updated_at,) = db.execute(
        "SELECT updated_at FROM lending.customers WHERE customer_id = %s",
        (customer_id,),
    ).fetchone()
    assert updated_at.year > 2020, "the trigger must overwrite whatever the UPDATE set"


# --- loan_applications -------------------------------------------------------


@pytest.fixture
def customer_id(db, pii) -> int:
    return insert(db, "customers", customer_row(pii), returning="customer_id")


def application_row(customer_id: int, **overrides) -> dict:
    """A valid, approved LAP application."""
    row = {
        "customer_id": customer_id,
        "product": "LAP",
        "requested_amount": Decimal("2500000.00"),
        "tenure_months": 120,
        "property_value": Decimal("6000000.00"),
        "bureau_score": 760,
        "status": "approved",
        "applied_on": date(2026, 1, 5),
        "decided_on": date(2026, 1, 12),
    }
    row.update(overrides)
    return row


APPLICATION_ACCEPTED = [
    pytest.param({}, id="lap_approved"),
    pytest.param(
        {"product": "PL", "property_value": None, "bureau_score": None},
        id="pl_new_to_credit",
    ),
    pytest.param({"status": "submitted", "decided_on": None}, id="still_submitted"),
    pytest.param({"decided_on": date(2026, 1, 5)}, id="decided_same_day"),
    pytest.param({"tenure_months": 6}, id="tenure_6"),
    pytest.param({"tenure_months": 240}, id="tenure_240"),
    pytest.param({"bureau_score": 300}, id="bureau_300"),
    pytest.param({"bureau_score": 900}, id="bureau_900"),
]


@pytest.mark.parametrize("override", APPLICATION_ACCEPTED)
def test_valid_applications_are_accepted(db, customer_id, override):
    row = application_row(customer_id, **override)

    assert insert(db, "loan_applications", row, returning="application_id") > 0


APPLICATION_REJECTIONS = [
    pytest.param(
        {"product": "HL", "property_value": None},
        "ck_loan_applications_product",
        id="unknown_product",
    ),
    pytest.param(
        {"requested_amount": Decimal(0)},
        "ck_loan_applications_requested_amount_positive",
        id="zero_amount",
    ),
    pytest.param(
        {"tenure_months": 5}, "ck_loan_applications_tenure_range", id="tenure_5"
    ),
    pytest.param(
        {"tenure_months": 241}, "ck_loan_applications_tenure_range", id="tenure_241"
    ),
    pytest.param(
        {"property_value": None},
        "ck_loan_applications_property_value_iff_lap",
        id="lap_without_property",
    ),
    pytest.param(
        {"product": "PL"},
        "ck_loan_applications_property_value_iff_lap",
        id="pl_with_property",
    ),
    pytest.param(
        {"property_value": Decimal(0)},
        "ck_loan_applications_property_value_positive",
        id="zero_property_value",
    ),
    pytest.param(
        {"bureau_score": 299},
        "ck_loan_applications_bureau_score_range",
        id="bureau_299",
    ),
    pytest.param(
        {"bureau_score": 901},
        "ck_loan_applications_bureau_score_range",
        id="bureau_901",
    ),
    pytest.param({"status": "pending"}, "ck_loan_applications_status", id="bad_status"),
    pytest.param(
        {"status": "submitted"},
        "ck_loan_applications_decided_iff_not_submitted",
        id="submitted_with_decision_date",
    ),
    pytest.param(
        {"decided_on": None},
        "ck_loan_applications_decided_iff_not_submitted",
        id="approved_without_decision_date",
    ),
    pytest.param(
        {"decided_on": date(2026, 1, 4)},
        "ck_loan_applications_decided_after_applied",
        id="decided_before_applied",
    ),
]


@pytest.mark.parametrize(("override", "constraint"), APPLICATION_REJECTIONS)
def test_bad_applications_are_rejected(db, customer_id, override, constraint):
    with violates(db, constraint):
        row = application_row(customer_id, **override)
        insert(db, "loan_applications", row, returning="application_id")


def test_application_needs_an_existing_customer(db):
    with violates(db, "fk_loan_applications_customer"):
        insert(
            db,
            "loan_applications",
            application_row(customer_id=999_999),
            returning="application_id",
        )


def test_customer_with_applications_cannot_be_deleted(db, customer_id):
    insert(
        db,
        "loan_applications",
        application_row(customer_id),
        returning="application_id",
    )

    with violates(db, "fk_loan_applications_customer"):
        db.execute(
            "DELETE FROM lending.customers WHERE customer_id = %s", (customer_id,)
        )


# --- loans -------------------------------------------------------------------


@pytest.fixture
def application_id(db, customer_id) -> int:
    row = application_row(customer_id)
    return insert(db, "loan_applications", row, returning="application_id")


def loan_row(application_id: int, **overrides) -> dict:
    """A valid, active loan disbursed on 15 Jan 2026."""
    row = {
        "application_id": application_id,
        "principal": Decimal("2500000.00"),
        "annual_rate_pct": Decimal("10.50"),
        "tenure_months": 120,
        "emi_amount": Decimal("33735.00"),
        "disbursed_on": date(2026, 1, 15),
        "first_emi_date": date(2026, 2, 5),
        "status": "active",
        "closed_on": None,
    }
    row.update(overrides)
    return row


LOAN_ACCEPTED = [
    pytest.param({}, id="active"),
    pytest.param({"status": "closed", "closed_on": date(2036, 1, 5)}, id="closed"),
    pytest.param(
        {"status": "written_off", "closed_on": date(2027, 6, 30)}, id="written_off"
    ),
    pytest.param(
        {"status": "closed", "closed_on": date(2026, 1, 15)},
        id="closed_on_disbursal_day",
    ),
    pytest.param({"annual_rate_pct": Decimal("0.01")}, id="rate_0_01"),
    pytest.param({"annual_rate_pct": Decimal("49.99")}, id="rate_49_99"),
]


@pytest.mark.parametrize("override", LOAN_ACCEPTED)
def test_valid_loans_are_accepted(db, application_id, override):
    row = loan_row(application_id, **override)

    assert insert(db, "loans", row, returning="loan_id") > 0


LOAN_REJECTIONS = [
    pytest.param(
        {"principal": Decimal(0)}, "ck_loans_principal_positive", id="zero_principal"
    ),
    pytest.param({"annual_rate_pct": Decimal(0)}, "ck_loans_rate_range", id="rate_0"),
    pytest.param({"annual_rate_pct": Decimal(50)}, "ck_loans_rate_range", id="rate_50"),
    pytest.param({"tenure_months": 0}, "ck_loans_tenure_positive", id="zero_tenure"),
    pytest.param({"emi_amount": Decimal(0)}, "ck_loans_emi_positive", id="zero_emi"),
    pytest.param(
        {"first_emi_date": date(2026, 1, 15)},
        "ck_loans_first_emi_after_disbursal",
        id="first_emi_on_disbursal_day",
    ),
    pytest.param(
        # closed_on is set too, so ONLY the status rule breaks (not the iff rule)
        {"status": "foreclosed", "closed_on": date(2027, 1, 1)},
        "ck_loans_status",
        id="unknown_status",
    ),
    pytest.param(
        {"closed_on": date(2027, 1, 1)},
        "ck_loans_closed_on_iff_ended",
        id="active_with_closed_on",
    ),
    pytest.param(
        {"status": "closed"},
        "ck_loans_closed_on_iff_ended",
        id="closed_without_closed_on",
    ),
    pytest.param(
        {"status": "closed", "closed_on": date(2026, 1, 10)},
        "ck_loans_closed_after_disbursal",
        id="closed_before_disbursal",
    ),
]


@pytest.mark.parametrize(("override", "constraint"), LOAN_REJECTIONS)
def test_bad_loans_are_rejected(db, application_id, override, constraint):
    with violates(db, constraint):
        insert(db, "loans", loan_row(application_id, **override), returning="loan_id")


def test_one_application_cannot_get_two_loans(db, application_id):
    insert(db, "loans", loan_row(application_id), returning="loan_id")

    with violates(db, "uq_loans_application_id"):
        insert(db, "loans", loan_row(application_id), returning="loan_id")


def test_loan_needs_an_existing_application(db):
    with violates(db, "fk_loans_application"):
        insert(db, "loans", loan_row(application_id=999_999), returning="loan_id")


def test_rate_column_cannot_hold_more_than_999_99(db, application_id):
    """NUMERIC(5,2) is a rule too: the value is refused before any CHECK runs."""
    row = loan_row(application_id, annual_rate_pct=Decimal("1000.00"))

    with pytest.raises(psycopg.errors.NumericValueOutOfRange), db.transaction():
        insert(db, "loans", row, returning="loan_id")


# --- emi_schedule --------------------------------------------------------------


@pytest.fixture
def loan_id(db, application_id) -> int:
    return insert(db, "loans", loan_row(application_id), returning="loan_id")


def emi_row(loan_id: int, **overrides) -> dict:
    """Instalment 1 of the standard loan: 11,860 principal + 21,875 interest."""
    row = {
        "loan_id": loan_id,
        "instalment_no": 1,
        "due_date": date(2026, 2, 5),
        "principal_due": Decimal("11860.00"),
        "interest_due": Decimal("21875.00"),
    }
    row.update(overrides)
    return row


def test_emi_due_is_principal_plus_interest(db, loan_id):
    emi_due = insert(db, "emi_schedule", emi_row(loan_id), returning="emi_due")

    assert emi_due == Decimal("33735.00")


def test_emi_due_follows_an_update(db, loan_id):
    insert(db, "emi_schedule", emi_row(loan_id), returning="emi_due")

    (emi_due,) = db.execute(
        "UPDATE lending.emi_schedule SET interest_due = 0"
        " WHERE loan_id = %s AND instalment_no = 1 RETURNING emi_due",
        (loan_id,),
    ).fetchone()

    assert emi_due == Decimal("11860.00")


def test_emi_due_cannot_be_written_directly(db, loan_id):
    row = emi_row(loan_id, emi_due=Decimal("1.00"))

    with pytest.raises(psycopg.errors.GeneratedAlways), db.transaction():
        insert(db, "emi_schedule", row, returning="emi_due")


EMI_ACCEPTED = [
    pytest.param({"principal_due": Decimal(0)}, id="interest_only_month"),
    pytest.param({"interest_due": Decimal(0)}, id="zero_interest"),
]


@pytest.mark.parametrize("override", EMI_ACCEPTED)
def test_valid_instalments_are_accepted(db, loan_id, override):
    row = emi_row(loan_id, **override)

    assert insert(db, "emi_schedule", row, returning="emi_due") >= 0


EMI_REJECTIONS = [
    pytest.param(
        {"instalment_no": 0},
        "ck_emi_schedule_instalment_no_positive",
        id="instalment_0",
    ),
    pytest.param(
        {"principal_due": Decimal("-1.00")},
        "ck_emi_schedule_principal_due_non_negative",
        id="negative_principal",
    ),
    pytest.param(
        {"interest_due": Decimal("-1.00")},
        "ck_emi_schedule_interest_due_non_negative",
        id="negative_interest",
    ),
]


@pytest.mark.parametrize(("override", "constraint"), EMI_REJECTIONS)
def test_bad_instalments_are_rejected(db, loan_id, override, constraint):
    with violates(db, constraint):
        insert(db, "emi_schedule", emi_row(loan_id, **override), returning="emi_due")


def test_same_instalment_number_twice_is_rejected(db, loan_id):
    insert(db, "emi_schedule", emi_row(loan_id), returning="emi_due")

    with violates(db, "pk_emi_schedule"):
        row = emi_row(loan_id, due_date=date(2026, 3, 5))
        insert(db, "emi_schedule", row, returning="emi_due")


def test_two_instalments_cannot_share_a_due_date(db, loan_id):
    insert(db, "emi_schedule", emi_row(loan_id), returning="emi_due")

    with violates(db, "uq_emi_schedule_loan_due_date"):
        row = emi_row(loan_id, instalment_no=2)
        insert(db, "emi_schedule", row, returning="emi_due")


def test_every_loan_has_its_own_instalment_1(db, customer_id, loan_id):
    """The key is (loan_id, instalment_no), not instalment_no alone."""
    second_application = insert(
        db,
        "loan_applications",
        application_row(customer_id),
        returning="application_id",
    )
    second_loan = insert(db, "loans", loan_row(second_application), returning="loan_id")

    insert(db, "emi_schedule", emi_row(loan_id), returning="emi_due")
    insert(db, "emi_schedule", emi_row(second_loan), returning="emi_due")


def test_instalment_needs_an_existing_loan(db):
    with violates(db, "fk_emi_schedule_loan"):
        insert(db, "emi_schedule", emi_row(loan_id=999_999), returning="emi_due")


# --- nach_mandates -------------------------------------------------------------


def mandate_row(loan_id: int, **overrides) -> dict:
    """An active NACH mandate on an HDFC account."""
    row = {
        "loan_id": loan_id,
        "umrn": "HDFC7021807230034209",
        "bank_ifsc": "HDFC0001234",
        "max_amount": Decimal("50000.00"),
        "status": "active",
        "registered_on": date(2026, 1, 14),
    }
    row.update(overrides)
    return row


MANDATE_ACCEPTED = [
    pytest.param({}, id="active"),
    pytest.param({"status": "pending"}, id="pending"),
    pytest.param({"status": "cancelled"}, id="cancelled"),
    pytest.param({"bank_ifsc": "SBIN0ABC123"}, id="ifsc_with_letters_at_end"),
]


@pytest.mark.parametrize("override", MANDATE_ACCEPTED)
def test_valid_mandates_are_accepted(db, loan_id, override):
    row = mandate_row(loan_id, **override)

    assert insert(db, "nach_mandates", row, returning="mandate_id") > 0


MANDATE_REJECTIONS = [
    pytest.param(
        {"umrn": "hdfc7021807230034209"},
        "ck_nach_mandates_umrn_format",
        id="umrn_lowercase",
    ),
    pytest.param(
        {"umrn": "HDFC702180723003420"},
        "ck_nach_mandates_umrn_format",
        id="umrn_19_chars",
    ),
    pytest.param(
        {"bank_ifsc": "HDFC1001234"},
        "ck_nach_mandates_ifsc_format",
        id="ifsc_fifth_char_not_zero",
    ),
    pytest.param(
        {"bank_ifsc": "HDFC00012345"},
        "ck_nach_mandates_ifsc_format",
        id="ifsc_12_chars",
    ),
    pytest.param(
        {"max_amount": Decimal(0)},
        "ck_nach_mandates_max_amount_positive",
        id="zero_max_amount",
    ),
    pytest.param({"status": "expired"}, "ck_nach_mandates_status", id="bad_status"),
]


@pytest.mark.parametrize(("override", "constraint"), MANDATE_REJECTIONS)
def test_bad_mandates_are_rejected(db, loan_id, override, constraint):
    with violates(db, constraint):
        row = mandate_row(loan_id, **override)
        insert(db, "nach_mandates", row, returning="mandate_id")


def test_umrn_is_unique(db, loan_id):
    insert(db, "nach_mandates", mandate_row(loan_id), returning="mandate_id")

    with violates(db, "uq_nach_mandates_umrn"):
        row = mandate_row(loan_id, status="cancelled")  # same UMRN
        insert(db, "nach_mandates", row, returning="mandate_id")


def test_only_one_active_mandate_per_loan(db, loan_id):
    insert(db, "nach_mandates", mandate_row(loan_id), returning="mandate_id")

    with violates(db, "uq_nach_mandates_one_active_per_loan"):
        row = mandate_row(loan_id, umrn="ICIC7021807230034210")
        insert(db, "nach_mandates", row, returning="mandate_id")


def test_old_cancelled_mandates_can_stay_next_to_the_active_one(db, loan_id):
    umrns = ["ICIC0000000000000001", "ICIC0000000000000002"]
    for umrn in umrns:
        row = mandate_row(loan_id, umrn=umrn, status="cancelled")
        insert(db, "nach_mandates", row, returning="mandate_id")
    insert(db, "nach_mandates", mandate_row(loan_id), returning="mandate_id")

    (count,) = db.execute(
        "SELECT count(*) FROM lending.nach_mandates WHERE loan_id = %s", (loan_id,)
    ).fetchone()
    assert count == 3


def test_activating_a_second_mandate_is_rejected(db, loan_id):
    insert(db, "nach_mandates", mandate_row(loan_id), returning="mandate_id")
    pending = mandate_row(loan_id, umrn="ICIC7021807230034210", status="pending")
    pending_id = insert(db, "nach_mandates", pending, returning="mandate_id")

    with violates(db, "uq_nach_mandates_one_active_per_loan"):
        db.execute(
            "UPDATE lending.nach_mandates SET status = 'active' WHERE mandate_id = %s",
            (pending_id,),
        )


def test_mandate_needs_an_existing_loan(db):
    with violates(db, "fk_nach_mandates_loan"):
        row = mandate_row(loan_id=999_999)
        insert(db, "nach_mandates", row, returning="mandate_id")


# --- repayments ----------------------------------------------------------------


@pytest.fixture
def mandate_id(db, loan_id) -> int:
    return insert(db, "nach_mandates", mandate_row(loan_id), returning="mandate_id")


def repayment_row(loan_id: int, nach_mandate: int | None, **overrides) -> dict:
    """EMI 1 collected by NACH on 5 Feb 2026, 10:00 IST.

    The mandate parameter is not called mandate_id, so a test can still
    override the column with mandate_id=None.
    """
    row = {
        "loan_id": loan_id,
        "mandate_id": nach_mandate,
        "channel": "nach",
        "amount": Decimal("33735.00"),
        "paid_at": datetime(2026, 2, 5, 10, 0, tzinfo=IST),
        "external_ref": "NPCI-20260205-000001",
    }
    row.update(overrides)
    return row


REPAYMENT_ACCEPTED = [
    pytest.param({}, id="nach_with_mandate"),
    pytest.param({"channel": "upi", "mandate_id": None}, id="upi"),
    pytest.param({"channel": "neft", "mandate_id": None}, id="neft"),
    pytest.param({"channel": "cash", "mandate_id": None}, id="cash"),
    pytest.param({"amount": Decimal("500.00")}, id="part_payment"),
]


@pytest.mark.parametrize("override", REPAYMENT_ACCEPTED)
def test_valid_repayments_are_accepted(db, loan_id, mandate_id, override):
    row = repayment_row(loan_id, mandate_id, **override)

    assert insert(db, "repayments", row, returning="repayment_id") > 0


REPAYMENT_REJECTIONS = [
    pytest.param(
        {"channel": "cheque", "mandate_id": None},
        "ck_repayments_channel",
        id="unknown_channel",
    ),
    pytest.param(
        {"mandate_id": None},
        "ck_repayments_mandate_iff_nach",
        id="nach_without_mandate",
    ),
    pytest.param(
        {"channel": "upi"},
        "ck_repayments_mandate_iff_nach",
        id="upi_with_mandate",
    ),
    pytest.param(
        {"amount": Decimal(0)}, "ck_repayments_amount_positive", id="zero_amount"
    ),
]


@pytest.mark.parametrize(("override", "constraint"), REPAYMENT_REJECTIONS)
def test_bad_repayments_are_rejected(db, loan_id, mandate_id, override, constraint):
    with violates(db, constraint):
        row = repayment_row(loan_id, mandate_id, **override)
        insert(db, "repayments", row, returning="repayment_id")


def test_same_payment_arriving_twice_is_rejected(db, loan_id, mandate_id):
    """A retried bank callback must not count the same EMI twice."""
    insert(
        db, "repayments", repayment_row(loan_id, mandate_id), returning="repayment_id"
    )

    with violates(db, "uq_repayments_external_ref"):
        row = repayment_row(loan_id, mandate_id)
        insert(db, "repayments", row, returning="repayment_id")


def test_mandate_must_belong_to_the_same_loan(db, customer_id, loan_id):
    other_application = insert(
        db,
        "loan_applications",
        application_row(customer_id),
        returning="application_id",
    )
    other_loan = insert(db, "loans", loan_row(other_application), returning="loan_id")
    other_mandate = insert(
        db,
        "nach_mandates",
        mandate_row(other_loan, umrn="ICIC7021807230034210"),
        returning="mandate_id",
    )

    with violates(db, "fk_repayments_mandate_same_loan"):
        row = repayment_row(loan_id, other_mandate)  # loan 1, but loan 2's mandate
        insert(db, "repayments", row, returning="repayment_id")


def test_repayment_needs_an_existing_loan(db):
    with violates(db, "fk_repayments_loan"):
        row = repayment_row(999_999, None, channel="upi")
        insert(db, "repayments", row, returning="repayment_id")


# --- bounces -------------------------------------------------------------------


@pytest.fixture
def instalment_no(db, loan_id) -> int:
    insert(db, "emi_schedule", emi_row(loan_id), returning="instalment_no")
    return 1


def bounce_row(loan_id: int, nach_mandate: int, **overrides) -> dict:
    """EMI 1 presented on 5 Feb 2026 and bounced for lack of funds."""
    row = {
        "loan_id": loan_id,
        "instalment_no": 1,
        "mandate_id": nach_mandate,
        "presented_on": date(2026, 2, 5),
        "reason_code": "insufficient_funds",
        "bounce_charge": Decimal("590.00"),
    }
    row.update(overrides)
    return row


REASON_CODES = [
    "insufficient_funds",
    "account_closed",
    "mandate_cancelled",
    "signature_mismatch",
    "technical",
]


@pytest.mark.parametrize("reason_code", REASON_CODES)
def test_every_reason_code_is_accepted(
    db, loan_id, mandate_id, instalment_no, reason_code
):
    row = bounce_row(loan_id, mandate_id, reason_code=reason_code)

    assert insert(db, "bounces", row, returning="bounce_id") > 0


def test_waived_bounce_charge_is_accepted(db, loan_id, mandate_id, instalment_no):
    row = bounce_row(loan_id, mandate_id, bounce_charge=Decimal(0))

    assert insert(db, "bounces", row, returning="bounce_id") > 0


BOUNCE_REJECTIONS = [
    pytest.param(
        {"reason_code": "unknown"}, "ck_bounces_reason_code", id="unknown_reason"
    ),
    pytest.param(
        {"bounce_charge": Decimal("-1.00")},
        "ck_bounces_charge_non_negative",
        id="negative_charge",
    ),
]


@pytest.mark.parametrize(("override", "constraint"), BOUNCE_REJECTIONS)
def test_bad_bounces_are_rejected(
    db, loan_id, mandate_id, instalment_no, override, constraint
):
    with violates(db, constraint):
        row = bounce_row(loan_id, mandate_id, **override)
        insert(db, "bounces", row, returning="bounce_id")


def test_same_emi_can_bounce_again_when_presented_again(
    db, loan_id, mandate_id, instalment_no
):
    insert(db, "bounces", bounce_row(loan_id, mandate_id), returning="bounce_id")
    again = bounce_row(loan_id, mandate_id, presented_on=date(2026, 2, 12))

    assert insert(db, "bounces", again, returning="bounce_id") > 0


def test_same_presentation_recorded_twice_is_rejected(
    db, loan_id, mandate_id, instalment_no
):
    insert(db, "bounces", bounce_row(loan_id, mandate_id), returning="bounce_id")

    with violates(db, "uq_bounces_instalment_presentation"):
        insert(db, "bounces", bounce_row(loan_id, mandate_id), returning="bounce_id")


def test_bounce_needs_an_instalment_of_the_schedule(
    db, loan_id, mandate_id, instalment_no
):
    with violates(db, "fk_bounces_instalment"):
        row = bounce_row(loan_id, mandate_id, instalment_no=9)  # not in schedule
        insert(db, "bounces", row, returning="bounce_id")


def test_bounce_mandate_must_belong_to_the_same_loan(
    db, customer_id, loan_id, instalment_no
):
    other_application = insert(
        db,
        "loan_applications",
        application_row(customer_id),
        returning="application_id",
    )
    other_loan = insert(db, "loans", loan_row(other_application), returning="loan_id")
    other_mandate = insert(
        db,
        "nach_mandates",
        mandate_row(other_loan, umrn="ICIC7021807230034210"),
        returning="mandate_id",
    )

    with violates(db, "fk_bounces_mandate_same_loan"):
        row = bounce_row(loan_id, other_mandate)
        insert(db, "bounces", row, returning="bounce_id")


def test_bounce_needs_a_mandate(db, loan_id, instalment_no):
    row = bounce_row(loan_id, None)

    with pytest.raises(psycopg.errors.NotNullViolation), db.transaction():
        insert(db, "bounces", row, returning="bounce_id")


# --- collections ---------------------------------------------------------------


def collection_row(loan_id: int, **overrides) -> dict:
    """A call on 7 Mar 2026, 11:00 IST: the borrower promises to pay on the 10th."""
    row = {
        "loan_id": loan_id,
        "contacted_at": datetime(2026, 3, 7, 11, 0, tzinfo=IST),
        "channel": "call",
        "outcome": "promise_to_pay",
        "promised_date": date(2026, 3, 10),
    }
    row.update(overrides)
    return row


COLLECTION_ACCEPTED = [
    pytest.param({}, id="promise_to_pay"),
    pytest.param({"promised_date": date(2026, 3, 7)}, id="promise_for_today"),
    pytest.param({"outcome": "no_answer", "promised_date": None}, id="no_answer"),
    pytest.param({"outcome": "paid", "promised_date": None}, id="paid"),
    pytest.param(
        {"channel": "field_visit", "outcome": "refused", "promised_date": None},
        id="field_visit_refused",
    ),
    pytest.param(
        {"channel": "sms", "outcome": "wrong_number", "promised_date": None},
        id="sms_wrong_number",
    ),
]


@pytest.mark.parametrize("override", COLLECTION_ACCEPTED)
def test_valid_collections_are_accepted(db, loan_id, override):
    row = collection_row(loan_id, **override)

    assert insert(db, "collections", row, returning="collection_id") > 0


COLLECTION_REJECTIONS = [
    pytest.param({"channel": "email"}, "ck_collections_channel", id="unknown_channel"),
    pytest.param(
        {"outcome": "maybe", "promised_date": None},
        "ck_collections_outcome",
        id="unknown_outcome",
    ),
    pytest.param(
        {"promised_date": None},
        "ck_collections_promised_date_iff_ptp",
        id="promise_without_date",
    ),
    pytest.param(
        {"outcome": "no_answer"},
        "ck_collections_promised_date_iff_ptp",
        id="date_without_promise",
    ),
    pytest.param(
        {"promised_date": date(2026, 3, 6)},
        "ck_collections_promise_not_in_past",
        id="promise_before_the_call",
    ),
    pytest.param(
        # 00:30 IST on 11 Mar is still 10 Mar in UTC; in India the 10th is gone.
        {
            "contacted_at": datetime(2026, 3, 11, 0, 30, tzinfo=IST),
            "promised_date": date(2026, 3, 10),
        },
        "ck_collections_promise_not_in_past",
        id="past_in_ist_after_midnight",
    ),
]


@pytest.mark.parametrize(("override", "constraint"), COLLECTION_REJECTIONS)
def test_bad_collections_are_rejected(db, loan_id, override, constraint):
    with violates(db, constraint):
        row = collection_row(loan_id, **override)
        insert(db, "collections", row, returning="collection_id")


def test_collection_needs_an_existing_loan(db):
    with violates(db, "fk_collections_loan"):
        row = collection_row(999_999)
        insert(db, "collections", row, returning="collection_id")
