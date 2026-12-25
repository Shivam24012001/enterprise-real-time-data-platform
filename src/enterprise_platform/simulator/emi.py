"""EMI schedules on reducing balance, the way Indian lenders compute them.

Money is Decimal and every amount is rounded to the paisa (0.01) with
ROUND_HALF_UP, like a bank statement. Floats are never used for money.

    EMI = P * r * (1 + r)^n / ((1 + r)^n - 1)
    P = principal, r = monthly rate (annual % / 12 / 100), n = months

Each month the interest is charged on the balance still owed, so early EMIs
are mostly interest and late EMIs mostly principal.
"""

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

PAISA = Decimal("0.01")


@dataclass(frozen=True)
class Instalment:
    """One row of the schedule; matches a row of lending.emi_schedule."""

    instalment_no: int
    due_date: date
    opening_balance: Decimal
    principal_due: Decimal
    interest_due: Decimal
    closing_balance: Decimal

    @property
    def emi_due(self) -> Decimal:
        return self.principal_due + self.interest_due


def to_paise(amount: Decimal) -> Decimal:
    """Round to two decimals, half up: 10.005 -> 10.01."""
    # Hint: Decimal has .quantize(); give it PAISA and rounding=ROUND_HALF_UP.
    return amount.quantize(PAISA, ROUND_HALF_UP)

    raise NotImplementedError


def monthly_rate(annual_rate_pct: Decimal) -> Decimal:
    """10.5 (% a year) -> 0.00875 (a month)."""
    return annual_rate_pct/12/100
    # Hint: divide by 12 for the month and by 100 for the percent. Keep it Decimal.
    raise NotImplementedError


def monthly_emi(
    principal: Decimal, annual_rate_pct: Decimal, tenure_months: int
) -> Decimal:
    """The fixed monthly instalment, rounded to the paisa."""
    # 1. Raise ValueError for what lending.loans would reject:
    if principal<=0:
        raise ValueError(f"Principal must be positive, got {principal}")
    if not 0 <annual_rate_pct <50:
        raise ValueError(f"rate must be above 50 and below 0, got {annual_rate_pct}")
    if tenure_months<=0:
        raise ValueError(f"tenure must be positive, got {tenure_months}")

    r=monthly_rate(annual_rate_pct)
    growth=(1+r)**tenure_months

    return to_paise(principal*r*growth/(growth-1))
    #    principal <= 0, rate not above 0 and below 50, tenure <= 0.
    # 2. r = monthly_rate(...); growth = (1 + r) ** tenure_months
    # 3. Apply the formula in the module docstring, then to_paise().
    raise NotImplementedError


def add_months(start: date, months: int) -> date:
    """Same day `months` later; a day the month lacks becomes its last day.

    add_months(date(2026, 1, 31), 1) -> date(2026, 2, 28)

    """
    index=(start.month-1)+months
    year=start.year+index//12
    month=index%12+1
    last_day=calendar.monthrange(year,month)[1]
    return date(year, month,min(start.day,last_day))

    # 1. Count months from January of start.year: (start.month - 1) + months.
    # 2. // 12 gives the years to add; % 12 + 1 gives the month (1 to 12).
    # 3. calendar.monthrange(year, month)[1] is the last day of that month.
    # 4. Use the smaller of start.day and that last day.
    raise NotImplementedError


def _amortise(
    balance: Decimal,
    rate: Decimal,
    emi: Decimal,
    first_no: int,
    first_due: date,
    last_no: int | None,
) -> list[Instalment]:
    """Instalments from `first_no` onwards until `balance` reaches zero.

    `last_no` is the number that must clear the loan (the full schedule);
    None means "keep paying the same EMI until the balance runs out"
    (after a part-prepayment).
    """
    rows: list[Instalment] = []
    number = first_no
    while balance>0:
        interest=to_paise(balance*rate)
        principal=emi-interest
        if principal>=balance or number==last_no:
            principal=balance
        closing=balance-principal
        due=add_months(first_due,number-first_no)
        rows.append(Instalment(number,due,balance,principal,interest, closing))
        balance=closing
        number+=1
    return rows
    # Loop while balance > 0:
    #   interest  = to_paise(balance * rate)
    #   principal = emi - interest
    #   If principal >= balance, or this is last_no: principal = balance
    #   (the last instalment clears whatever is left, rounding included).
    #   closing   = balance - principal
    #   due date  = add_months(first_due, number - first_no)
    #   Append an Instalment, then continue with balance = closing.
    raise NotImplementedError


def build_schedule(
    principal: Decimal,
    annual_rate_pct: Decimal,
    tenure_months: int,
    first_emi_date: date,
) -> list[Instalment]:
    """The full schedule: one row per month, exactly `tenure_months` rows."""
    emi=monthly_emi(principal, annual_rate_pct,tenure_months)
    return _amortise(
        balance=principal,
        rate=monthly_rate(annual_rate_pct),
        emi=emi,
        first_no=1,
        first_due=first_emi_date,
        last_no=tenure_months,
    )

    # monthly_emi(...) for the EMI, then _amortise from instalment 1,
    # with last_no = tenure_months.



def apply_part_prepayment(
    schedule: list[Instalment],
    annual_rate_pct: Decimal,
    after_instalment: int,
    amount: Decimal,
) -> list[Instalment]:
    """Pay `amount` extra right after `after_instalment`.

    The EMI stays the same and the tenure gets shorter, which is what most
    lenders do by default.
    """
    if not 1 <= after_instalment < len(schedule):
        raise ValueError(f"after_instalment must be from 1 to {len(schedule) - 1}")
    outstanding = schedule[after_instalment - 1].closing_balance
    if not 0 < amount < outstanding:
        raise ValueError(f"prepayment must be above 0 and below {outstanding}")

    rest = _amortise(
        balance=outstanding - amount,
        rate=monthly_rate(annual_rate_pct),
        emi=schedule[0].emi_due,  # same EMI as before
        first_no=after_instalment + 1,
        first_due=schedule[after_instalment].due_date,  # the date it already had
        last_no=None,  # run until the reduced balance is paid off
    )
    return schedule[:after_instalment] + rest
