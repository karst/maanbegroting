"""What is a habit, and what is a one-off such as a holiday."""

from datetime import date

import pytest

from backend.enums import AccountType, BudgetScope
from backend.models import CardStatement, Category
from backend.services.details import details
from backend.services.habits import find_habits
from backend.services.insights import left_to_save
from backend.services.matcher import link_manually
from backend.services.outlook import full_months, outlook, transactions_in
from backend.services.plan import make_plan
from backend.tests.factories import account, tx

TODAY = date(2026, 7, 21)  # 10 of 31 days left
JULY = "2026-07"


@pytest.fixture
def session(seeded):
    return seeded


@pytest.fixture
def acc(session):
    return account(session)


def category(session, key):
    return session.query(Category).filter_by(key=key).one()


def groceries(session, acc, months=range(1, 7), cents=(3000, 4500, 2500, 5000)):
    kind = category(session, "groceries")
    for month in months:
        for week, amount in enumerate(cents):
            day = f"2026-{month:02}-{2 + 7 * week:02}"
            tx(session, acc, day, -amount, "Market", category=kind)
    return kind


def habits(session):
    months = full_months(session, TODAY.replace(day=1))
    return find_habits({m: transactions_in(session, m) for m in months})


def test_a_holiday_is_no_habit(session, acc):
    kind = groceries(session, acc)
    tx(session, acc, "2026-02-10", -120000, "Sunny Flights")
    tx(session, acc, "2026-03-12", -80000, "Beach Hotel")
    tx(session, acc, "2026-05-09", -65000, "Bike Shop")
    found = habits(session)
    assert [(h.category_id, h.cents) for h in found.habits] == [(kind.id, 15000)]
    assert [t.counterparty_name for t in found.one_offs] == [
        "Sunny Flights",
        "Beach Hotel",
        "Bike Shop",
    ]


def test_a_splurge_every_month_in_the_same_category_stays_out(session, acc):
    leisure = category(session, "eating_out")
    for month, splurge in enumerate((30000, 45000, 0, 28000, 90000, 35000), start=1):
        for day in ("05", "15", "25"):
            tx(session, acc, f"2026-0{month}-{day}", -2000, "Cafe", category=leisure)
        if splurge:
            name = f"Party {month}"
            tx(session, acc, f"2026-0{month}-20", -splurge, name, category=leisure)
    (habit,) = habits(session).habits
    assert habit.cents == 6000


def test_a_large_payment_that_comes_back_is_a_habit(session, acc):
    groceries(session, acc)
    for month in range(1, 7):
        tx(session, acc, f"2026-0{month}-15", -(40000 + month * 700), "Day care")
        tx(session, acc, f"2026-0{month}-16", -900, "Kiosk")
    assert sum(h.cents for h in habits(session).habits) > 15000 + 41000


def test_small_shops_without_a_category_count_together(session, acc):
    for month in range(1, 7):
        for day in (3, 13, 23):
            tx(session, acc, f"2026-{month:02}-{day:02}", -1000, f"Cafe {month}{day}")
    (habit,) = habits(session).habits
    assert (habit.category_id, habit.cents) == (None, 3000)


def test_something_from_a_few_months_is_not_expected(session, acc):
    clothes = category(session, "eating_out")
    groceries(session, acc)
    for month in (2, 5):
        tx(session, acc, f"2026-0{month}-10", -5000, "Clothes", category=clothes)
    assert [h.cents for h in habits(session).habits] == [15000]


def test_the_rest_of_the_month_only_counts_habits(session, acc):
    groceries(session, acc)
    tx(session, acc, "2026-02-10", -120000, "Sunny Flights")
    tx(session, acc, "2026-06-10", -99000, "Sofa")
    end = outlook(session, JULY, TODAY)["month_end"]
    assert end["usual_spending_cents"] == round(15000 * 10 / 31)


def test_no_more_than_what_is_left_in_the_jar(session, acc):
    kind = groceries(session, acc)
    kind.has_budget, kind.monthly_budget_cents = True, 14000
    tx(session, acc, "2026-07-03", -13000, "Market", category=kind)
    result = details(session, "usual", JULY, TODAY)["usual"]
    assert result["habits"][0]["cents"] == 1000
    assert result["habits"][0]["is_capped"]
    tx(session, acc, "2026-07-04", -9000, "Market", category=kind)
    assert outlook(session, JULY, TODAY)["month_end"]["usual_spending_cents"] == 0


def test_a_habit_on_a_card_counts_from_the_end_of_its_overview(session, acc):
    card = account(session, AccountType.CREDIT_CARD, match_aliases=["900011112222"])
    tx(session, acc, "2026-01-01", -1, "Start")
    groceries(session, card)
    session.add(
        CardStatement(
            account_id=card.id,
            period_start=date(2026, 6, 4),
            period_end=date(2026, 7, 11),
            is_final=False,
        )
    )
    session.flush()
    end = outlook(session, JULY, TODAY)["month_end"]
    assert end["usual_spending_cents"] == round(15000 * 20 / 31)


def test_money_from_savings_can_be_spent(session, acc):
    savings = account(session, AccountType.SAVINGS)
    tx(session, acc, "2026-07-01", 200000, "Employer")
    tx(session, acc, "2026-07-05", -230000, "Sunny Flights")
    out = tx(session, savings, "2026-07-04", -50000)
    into = tx(session, acc, "2026-07-04", 50000)
    link_manually(session, "own_accounts", {out: "outgoing", into: "incoming"})
    end = outlook(session, JULY, TODAY)["month_end"]
    assert end["saved_cents"] == -50000
    assert end["result_cents"] == 20000
    shared = outlook(session, JULY, TODAY, BudgetScope.SHARED)["month_end"]
    assert shared["saved_cents"] == 0


def test_the_popup_shows_habits_and_what_was_left_out(session, acc):
    groceries(session, acc)
    tx(session, acc, "2026-02-10", -120000, "Sunny Flights")
    result = details(session, "usual", JULY, TODAY)
    usual = result["usual"]
    assert [(h["key"], h["monthly_cents"]) for h in usual["habits"]] == [("groceries", 15000)]
    assert result["total_cents"] == sum(h["cents"] for h in usual["habits"])
    assert [i["name"] for i in result["items"]] == ["Sunny Flights"]
    assert usual["one_offs_monthly_cents"] == 20000


def test_a_jar_is_not_raised_by_a_splurge(session, acc):
    kind = groceries(session, acc)
    tx(session, acc, "2026-02-10", -90000, "Party caterer", category=kind)
    jar = next(j for j in make_plan(session, TODAY)["jars"] if j["category_id"] == kind.id)
    assert jar["average_cents"] == 15000


def test_savings_that_were_meant_to_be_spent_need_not_be_saved_again():
    assert left_to_save(20000, 0, -35000) == 20000
    assert left_to_save(20000, 0, 5000) == 15000
    # Money for a bill comes back first, and does not count as saving less.
    assert left_to_save(1000, 20000, 0) == -19000
    assert left_to_save(1000, 20000, -20000) == 1000
