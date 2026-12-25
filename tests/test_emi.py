"""Tests for the EMI engine (E1-2).

Run one group at a time while you build:
    pytest tests/test_emi.py -k paise        # to_paise and monthly_rate
    pytest tests/test_emi.py -k emi_         # monthly_emi
    pytest tests/test_emi.py -k months       # add_months
    pytest tests/test_emi.py -k schedule     # build_schedule
    pytest tests/test_emi.py -k prepay       # apply_part_prepayment

The known EMIs match what bank EMI calculators show (rounded to the rupee there).
"""

from datetime import date
from decimal import Decimal
from itertools import pairwise

import pytest

from enterprise_platform.simulator.emi import (
    add_months,
    apply_part_prepayment,
    build_schedule,
    monthly_emi,
    monthly_rate,
    to_paise,
)

D = Decimal

# --- money helpers ------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("10.004", "10.00"), ("10.005", "10.01"), ("2.675", "2.68"), ("7", "7.00")],
)
def test_to_paise_rounds_half_up(raw, expected):
    # float(2.675) is really 2.67499999..., so round(2.675, 2) gives 2.67.
    # Decimal keeps 2.675 exact, and half-up gives 2.68 like a bank does.
    assert to_paise(D(raw)) == D(expected)
    assert to_paise(D(raw)).as_tuple().exponent == -2


def test_monthly_rate_for_paise_math():
    assert monthly_rate(D("12")) == D("0.01")
    assert monthly_rate(D("10.5")) == D("0.00875")


# --- monthly_emi ----------------------------------------------------------------

KNOWN_EMIS = [
    pytest.param(D("100000"), D("12"), 12, D("8884.88"), id="1L_1yr"),
    pytest.param(D("300000"), D("16"), 36, D("10547.11"), id="PL_3L_3yr"),
    pytest.param(D("2500000"), D("10.5"), 120, D("33733.75"), id="LAP_25L_10yr"),
    pytest.param(D("5000000"), D("9.75"), 240, D("47425.84"), id="LAP_50L_20yr"),
]


@pytest.mark.parametrize(("principal", "rate", "months", "expected"), KNOWN_EMIS)
def test_emi_matches_known_values(principal, rate, months, expected):
    assert monthly_emi(principal, rate, months) == expected


@pytest.mark.parametrize(
    ("principal", "rate", "months"),
    [
        pytest.param(D("0"), D("12"), 12, id="zero_principal"),
        pytest.param(D("100000"), D("0"), 12, id="zero_rate"),
        pytest.param(D("100000"), D("50"), 12, id="rate_50"),
        pytest.param(D("100000"), D("12"), 0, id="zero_tenure"),
    ],
)
def test_emi_rejects_values_the_database_would_reject(principal, rate, months):
    # Same limits as the CHECKs on lending.loans (E1-1).
    with pytest.raises(ValueError):
        monthly_emi(principal, rate, months)


# --- add_months -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        pytest.param(date(2026, 2, 5), 1, date(2026, 3, 5), id="plain"),
        pytest.param(date(2026, 2, 5), 0, date(2026, 2, 5), id="zero_months"),
        pytest.param(date(2026, 11, 15), 3, date(2027, 2, 15), id="next_year"),
        pytest.param(date(2026, 1, 31), 1, date(2026, 2, 28), id="31st_to_february"),
        pytest.param(date(2028, 1, 31), 1, date(2028, 2, 29), id="leap_year"),
        pytest.param(date(2026, 1, 31), 2, date(2026, 3, 31), id="back_to_the_31st"),
    ],
)
def test_add_months(start, months, expected):
    assert add_months(start, months) == expected


# --- build_schedule -------------------------------------------------------------

FIRST_EMI = date(2026, 2, 5)

LOANS = [
    pytest.param(D("300000"), D("16"), 36, id="PL_3yr"),
    pytest.param(D("2500000"), D("10.5"), 120, id="LAP_10yr"),
    pytest.param(D("5000000"), D("9.75"), 240, id="LAP_20yr"),
]


@pytest.mark.parametrize(("principal", "rate", "months"), LOANS)
def test_schedule_has_one_row_per_month(principal, rate, months):
    schedule = build_schedule(principal, rate, months, FIRST_EMI)

    assert [row.instalment_no for row in schedule] == list(range(1, months + 1))
    assert [row.due_date for row in schedule] == [
        add_months(FIRST_EMI, k) for k in range(months)
    ]


@pytest.mark.parametrize(("principal", "rate", "months"), LOANS)
def test_schedule_principal_adds_up_to_the_loan(principal, rate, months):
    schedule = build_schedule(principal, rate, months, FIRST_EMI)

    assert sum(row.principal_due for row in schedule) == principal


@pytest.mark.parametrize(("principal", "rate", "months"), LOANS)
def test_schedule_balance_carries_forward(principal, rate, months):
    schedule = build_schedule(principal, rate, months, FIRST_EMI)

    assert schedule[0].opening_balance == principal
    for row in schedule:
        assert row.closing_balance == row.opening_balance - row.principal_due
    for this, following in pairwise(schedule):
        assert following.opening_balance == this.closing_balance
    assert schedule[-1].closing_balance == 0


@pytest.mark.parametrize(("principal", "rate", "months"), LOANS)
def test_schedule_charges_interest_on_the_balance_still_owed(principal, rate, months):
    schedule = build_schedule(principal, rate, months, FIRST_EMI)

    for row in schedule:
        assert row.interest_due == to_paise(row.opening_balance * monthly_rate(rate))


@pytest.mark.parametrize(("principal", "rate", "months"), LOANS)
def test_schedule_last_instalment_absorbs_rounding(principal, rate, months):
    schedule = build_schedule(principal, rate, months, FIRST_EMI)
    emi = monthly_emi(principal, rate, months)

    assert all(row.emi_due == emi for row in schedule[:-1])
    last = schedule[-1]
    assert last.principal_due == last.opening_balance  # clears whatever is left
    assert abs(last.emi_due - emi) < D("10")  # off by paise to a few rupees, not more


@pytest.mark.parametrize(("principal", "rate", "months"), LOANS)
def test_schedule_amounts_are_in_paise(principal, rate, months):
    for row in build_schedule(principal, rate, months, FIRST_EMI):
        for amount in (row.principal_due, row.interest_due, row.closing_balance):
            assert amount == to_paise(amount)


def test_schedule_first_instalment_of_a_lap_loan():
    first = build_schedule(D("2500000"), D("10.5"), 120, FIRST_EMI)[0]

    assert first.interest_due == D("21875.00")  # 25,00,000 x 0.875%
    assert first.principal_due == D("11858.75")  # 33,733.75 - 21,875.00


def test_schedule_early_emis_are_mostly_interest():
    schedule = build_schedule(D("2500000"), D("10.5"), 120, FIRST_EMI)

    assert schedule[0].interest_due > schedule[0].principal_due
    assert schedule[-1].principal_due > schedule[-1].interest_due


# --- apply_part_prepayment ------------------------------------------------------

LAP = (D("2500000"), D("10.5"), 60)
PREPAID = D("500000")


@pytest.fixture
def original():
    return build_schedule(*LAP, FIRST_EMI)


@pytest.fixture
def prepaid(original):
    """5 lakh paid extra right after EMI 12."""
    return apply_part_prepayment(original, LAP[1], 12, PREPAID)


def test_prepay_leaves_earlier_rows_unchanged(original, prepaid):
    assert prepaid[:12] == original[:12]


def test_prepay_reduces_the_balance(original, prepaid):
    assert prepaid[12].opening_balance == original[11].closing_balance - PREPAID


def test_prepay_keeps_the_emi_and_cuts_the_tenure(original, prepaid):
    emi = original[0].emi_due

    assert all(row.emi_due == emi for row in prepaid[:-1])
    assert len(prepaid) == 47  # 13 months fewer than 60
    assert prepaid[-1].emi_due < emi  # the last one is a partial EMI


def test_prepay_principal_plus_prepayment_adds_up_to_the_loan(prepaid):
    assert sum(row.principal_due for row in prepaid) + PREPAID == LAP[0]
    assert prepaid[-1].closing_balance == 0


def test_prepay_continues_numbers_and_dates(original, prepaid):
    assert [row.instalment_no for row in prepaid] == list(range(1, 48))
    assert prepaid[12].due_date == original[12].due_date


@pytest.mark.parametrize(
    ("after", "amount"),
    [
        pytest.param(0, D("1000"), id="before_the_first_emi"),
        pytest.param(60, D("1000"), id="after_the_last_emi"),
        pytest.param(12, D("0"), id="zero_amount"),
        pytest.param(12, D("99999999"), id="more_than_outstanding"),
    ],
)
def test_prepay_rejects_impossible_requests(original, after, amount):
    with pytest.raises(ValueError):
        apply_part_prepayment(original, LAP[1], after, amount)
