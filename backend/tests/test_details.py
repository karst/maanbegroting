"""What is behind the numbers of the budget page. Every list adds up to its number."""

from datetime import date

import pytest

from backend.enums import (
    AccountType,
    BudgetScope,
    Cadence,
    Essentiality,
    Origin,
    SubscriptionReview,
)
from backend.models import Category, Subscription
from backend.services.details import details, in_weeks
from backend.services.insights import briefing
from backend.services.matcher import link_manually
from backend.services.outlook import outlook
from backend.services.weeks import to_week
from backend.tests.factories import account, tx

TODAY = date(2026, 6, 17)  # a Wednesday
JUNE = "2026-06"


@pytest.fixture
def session(seeded):
    return seeded


@pytest.fixture
def checking(session):
    return account(session)


def category(session, key):
    return session.query(Category).filter_by(key=key).one()


def test_spending_is_split_over_its_categories(session, checking):
    groceries = category(session, "groceries")
    tx(session, checking, "2026-06-02", -4000, "Market", category=groceries)
    tx(session, checking, "2026-06-03", 500, "Market", category=groceries)  # a refund
    tx(session, checking, "2026-06-04", -9000, "Garage")
    tx(session, checking, "2026-06-05", 100000, "Employer")
    result = details(session, "spent", JUNE, TODAY)
    assert [(c["key"], c["cents"], c["count"]) for c in result["categories"]] == [
        (None, 9000, 1),
        ("groceries", 3500, 2),
    ]
    assert [i["name"] for i in result["items"]] == ["Garage", "Market"]
    assert result["total_cents"] == briefing(session, JUNE, TODAY)["net"]["expense_cents"]


def test_each_part_of_the_chart_has_its_own_spending(session, checking):
    tx(session, checking, "2026-06-02", -4000, "Market", essentiality=Essentiality.ESSENTIAL)
    tx(session, checking, "2026-06-03", -700, "Cinema", essentiality=Essentiality.DISCRETIONARY)
    result = details(session, "discretionary", JUNE, TODAY)
    assert result["total_cents"] == 700
    assert [i["name"] for i in result["items"]] == ["Cinema"]


def test_another_budget_is_left_out(session, checking):
    joint = account(session, AccountType.JOINT, budget_scope=BudgetScope.SHARED)
    tx(session, checking, "2026-06-02", -4000, "Mine")
    tx(session, joint, "2026-06-02", -100, "Ours")
    result = details(session, "spent", JUNE, TODAY, BudgetScope.SHARED)
    assert [i["name"] for i in result["items"]] == ["Ours"]


def test_what_is_still_expected(session, checking):
    session.add(
        Subscription(
            name="Rent",
            normalized_counterparty="rent",
            amount_cents=80000,
            cadence=Cadence.MONTHLY,
            review_status=SubscriptionReview.ACCEPTED,
            origin=Origin.MANUAL,
            next_expected_on=date(2026, 6, 28),
        )
    )
    for month in (3, 4, 5):
        tx(session, checking, f"2026-0{month}-25", 200000, "Employer")
    end = outlook(session, JUNE, TODAY)["month_end"]
    charges = details(session, "charges_expected", JUNE, TODAY)
    income = details(session, "income_expected", JUNE, TODAY)
    assert charges["total_cents"] == end["expected_charges_cents"] == 80000
    assert income["total_cents"] == end["expected_income_cents"] == 200000
    assert [(i["name"], i["date"]) for i in charges["items"]] == [("Rent", date(2026, 6, 28))]


def test_usual_spending_shows_the_months_it_comes_from(session, checking):
    for month, cents in ((3, 30000), (4, 90000), (5, 60000)):
        tx(session, checking, f"2026-0{month}-01", -cents, "Market")
    result = details(session, "usual", JUNE, TODAY)
    (part,) = result["usual"]
    assert [m["cents"] for m in part["months"]] == [30000, 90000, 60000]
    assert (part["middle_cents"], part["days_left"], part["days"]) == (60000, 13, 30)
    end = outlook(session, JUNE, TODAY)["month_end"]
    assert result["total_cents"] == end["usual_spending_cents"] == 26000


def test_savings_list_what_was_moved(session, checking):
    savings = account(session, AccountType.SAVINGS, name="Buffer")
    for day, cents in (("2026-06-02", 20000), ("2026-06-09", -5000)):
        out = tx(session, checking, day, -cents, "Own")
        into = tx(session, savings, day, cents, "Own")
        a, b = (out, into) if cents > 0 else (into, out)
        link_manually(session, "own_accounts", {a: "outgoing", b: "incoming"})
    result = details(session, "saved", JUNE, TODAY)
    assert [(i["name"], i["amount_cents"]) for i in result["items"]] == [
        ("Buffer", -5000),
        ("Buffer", 20000),
    ]
    assert result["total_cents"] == briefing(session, JUNE, TODAY)["saved_cents"] == 15000


# --- By the week ---


def test_weekly_wages_are_not_spread_over_the_month(session, checking):
    wages = category(session, "salary")
    for day in ("05-06", "05-13", "05-20", "05-27", "06-03", "06-10", "06-17"):
        tx(session, checking, f"2026-{day}", 50000, "Weekly Works", category=wages)
    tx(session, checking, "2026-06-04", 5200, "Gift")
    # Four paydays in June: 200.000 a month would be 46.154 a week.
    week = in_weeks(session, JUNE, TODAY)
    assert week["income_cents"] + week["expected_income_cents"] == 50000 + 1200
    assert week["income_cents"] == 37500 + 1200
    assert week["income_by_category"] == {wages.id: 37500}


def test_four_weekly_wages_count_for_four_weeks(session, checking):
    for day in ("03-20", "04-17", "05-15", "06-12"):
        tx(session, checking, f"2026-{day}", 200000, "Four Weeks Ltd")
    assert in_weeks(session, JUNE, TODAY)["income_cents"] == 50000


def test_monthly_wages_are_simply_converted(session, checking):
    for month in (3, 4, 5, 6):
        tx(session, checking, f"2026-0{month}-10", 260000, "Employer")
    assert in_weeks(session, JUNE, TODAY)["income_cents"] == to_week(260000) == 60000


def test_this_week_starts_on_monday_even_in_another_month(session, checking):
    groceries = category(session, "groceries")
    for day, cents in (("2026-06-28", 900), ("2026-06-29", 1000), ("2026-07-01", 2000)):
        tx(session, checking, day, -cents, "Market", category=groceries)
    week = in_weeks(session, "2026-07", date(2026, 7, 2))
    assert week["this_week"] == {
        "from": date(2026, 6, 29),
        "spent_cents": 3000,
        "by_category": {groceries.id: 3000},
        "left_by_category": {},
    }


def test_a_weekly_budget_says_what_is_left_until_sunday(session, checking):
    groceries = category(session, "groceries")
    groceries.weekly_budget_cents, groceries.monthly_budget_cents = 7000, 30333
    groceries.has_budget = True
    tx(session, checking, "2026-06-02", -10000, "Market", category=groceries)
    week = in_weeks(session, JUNE, TODAY)
    assert week["this_week"]["left_by_category"] == {groceries.id: 21000 - 10000}
    assert week["budget_by_category"] == {groceries.id: 7000}


def test_an_earlier_month_has_no_this_week(session, checking):
    assert in_weeks(session, "2026-05", TODAY)["this_week"] is None
