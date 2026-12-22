from datetime import date, timedelta

import pytest
from sqlalchemy import select

from backend.enums import AccountType
from backend.models import Category
from backend.services.income import expected_income
from backend.services.insights import month_calendar, safe_to_spend
from backend.tests.factories import account, tx

TODAY = date(2026, 12, 22)
END = date(2026, 12, 31)


@pytest.fixture
def acc(seeded):
    return account(seeded)


def pay(session, acc, name, *payments, **kwargs):
    return [tx(session, acc, day, cents, name, **kwargs) for day, cents in payments]


WEEKLY = [
    ("2026-11-11", 50250),
    ("2026-11-18", 50100),
    ("2026-11-25", 47500),
    ("2026-12-02", 50000),
    ("2026-12-09", 50000),
    ("2026-12-16", 50000),
]


def forecast(session, today=TODAY, until=END):
    return [(e.name, e.on, e.amount_cents) for e in expected_income(session, today, until)]


def test_weekly_wages_are_expected_on_every_payday_left(seeded, acc):
    pay(seeded, acc, "Employer B.V.", *WEEKLY)
    assert forecast(seeded) == [
        ("Employer B.V.", date(2026, 12, 23), 50000),
        ("Employer B.V.", date(2026, 12, 30), 50000),
    ]


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (["2026-10-30", "2026-11-13", "2026-11-27", "2026-12-11"], [date(2026, 12, 25)]),
        (["2026-10-01", "2026-10-29", "2026-11-26"], [date(2026, 12, 24)]),  # four-weekly
        (["2026-09-24", "2026-10-23", "2026-11-24"], [date(2026, 12, 24)]),  # monthly
        (["2026-09-30", "2026-10-31", "2026-11-30"], [date(2026, 12, 31)]),  # month end
    ],
)
def test_other_rhythms(seeded, acc, days, expected):
    pay(seeded, acc, "Employer", *[(day, 200000) for day in days])
    assert [on for _, on, _ in forecast(seeded)] == expected


def test_after_a_moved_payday_the_usual_weekday_returns(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY[:-1], ("2026-12-15", 50000))
    assert [on for _, on, _ in forecast(seeded)] == [date(2026, 12, 23), date(2026, 12, 30)]


def test_one_bonus_does_not_raise_the_expected_amount(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY, ("2026-12-16", 90000))
    assert {cents for _, _, cents in forecast(seeded)} == {50000}


def test_pay_that_is_a_little_late_is_still_expected_today(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY)
    assert [on for _, on, _ in forecast(seeded, date(2026, 12, 25))] == [
        date(2026, 12, 25),
        date(2026, 12, 30),
    ]


def test_income_that_stopped_is_no_longer_expected(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY[:-2])
    assert forecast(seeded) == []


@pytest.mark.parametrize(
    "payments",
    [
        [("2026-12-09", 5000), ("2026-12-16", 5000)],  # too few
        [("2026-11-02", 5000), ("2026-11-05", 5000), ("2026-11-29", 5000), ("2026-12-19", 5000)],
    ],
)
def test_money_without_a_clear_rhythm_is_not_expected(seeded, acc, payments):
    pay(seeded, acc, "Friend", *payments)
    assert forecast(seeded) == []


def test_transfers_and_refunds_are_not_income(seeded, acc):
    groceries = seeded.scalar(select(Category).where(Category.key == "groceries"))
    pay(seeded, acc, "Savings", *WEEKLY, is_internal_transfer=True)
    pay(seeded, acc, "Shop", *WEEKLY, category=groceries)
    assert forecast(seeded) == []


# --- In the monthly overview ---


def test_safe_to_spend_counts_received_and_expected_income(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY)
    tx(seeded, acc, "2026-12-03", 30000, "One-off")
    tx(seeded, acc, "2026-12-04", -170000, "Everything")
    result = safe_to_spend(seeded, TODAY)
    assert result["received_cents"] == 3 * 50000 + 30000
    assert [e["amount_cents"] for e in result["expected_income"]] == [50000, 50000]
    assert result["income_cents"] == 5 * 50000 + 30000
    assert result["free_cents"] == 5 * 50000 + 30000 - 170000


def test_a_higher_income_budget_still_counts(seeded, acc):
    seeded.scalar(select(Category).where(Category.key == "salary")).monthly_budget_cents = 300000
    pay(seeded, acc, "Employer", *WEEKLY)
    assert safe_to_spend(seeded, TODAY)["income_cents"] == 300000


def test_month_calendar_shows_paydays(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY)
    days = {d["date"]: d["expected_income"] for d in month_calendar(seeded, TODAY)}
    assert days[date(2026, 12, 23)] == [{"name": "Employer", "amount_cents": 50000}]
    assert days[date(2026, 12, 24)] == []


def test_savings_interest_on_a_savings_account_is_not_pay(seeded):
    savings = account(seeded, AccountType.SAVINGS)
    start = date(2026, 9, 1)
    for n in range(4):
        tx(seeded, savings, (start + timedelta(days=30 * n)).isoformat(), 120, "Interest")
    assert forecast(seeded) == []
