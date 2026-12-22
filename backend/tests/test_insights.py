from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import (
    AccountType,
    BudgetScope,
    Cadence,
    DocType,
    Essentiality,
    Origin,
    ParseStatus,
    SubscriptionReview,
    SubscriptionTag,
)
from backend.models import Category, Subscription, TransactionAttachment
from backend.services.insights import (
    briefing,
    check_inbox,
    month_calendar,
    propose_budget,
    safe_to_spend,
    trend,
)
from backend.tests.factories import account, tx

TODAY = date(2026, 4, 10)


@pytest.fixture
def acc(seeded):
    return account(seeded)


def cat(session, key, budget=None):
    category = session.scalar(select(Category).where(Category.key == key))
    if budget is not None:
        category.monthly_budget_cents = budget
    return category


def line(report, key):
    return next(c for g in report["groups"] for c in g["categories"] if c["key"] == key)


# --- Briefing ---


def test_briefing_compares_actual_with_budget_and_three_month_average(seeded, acc):
    groceries = cat(seeded, "groceries", 40000)
    for day, cents in [
        ("2026-01-05", -30000),
        ("2026-02-05", -30000),
        ("2026-03-05", -36000),
        ("2026-04-02", -20000),
        ("2026-04-03", 1500),  # refund
        ("2026-05-01", -99999),  # next month
    ]:
        tx(seeded, acc, day, cents, category=groceries)
    result = line(briefing(seeded, "2026-04", TODAY), "groceries")
    assert result["actual_cents"] == 18500
    assert result["budget_cents"] == 40000
    assert result["average_cents"] == 32000
    assert result["pace_cents"] == 13333  # 10 of 30 days


def test_briefing_net_result_ignores_internal_transfers(seeded, acc):
    tx(seeded, acc, "2026-04-01", 200000, category=cat(seeded, "salary"))
    tx(seeded, acc, "2026-04-02", -150000, category=cat(seeded, "housing"))
    tx(seeded, acc, "2026-04-02", -10000)  # no category yet still counts
    tx(seeded, acc, "2026-04-03", -30000, is_internal_transfer=True)
    net = briefing(seeded, "2026-04", TODAY)["net"]
    assert net == {
        "income_cents": 200000,
        "expense_cents": 160000,
        "result_cents": 40000,
        "result_percent": 20.0,
    }


def test_briefing_without_income_has_no_percentage(seeded, acc):
    tx(seeded, acc, "2026-04-02", -100)
    assert briefing(seeded, "2026-04", TODAY)["net"]["result_percent"] is None


def test_money_moved_to_savings_counts_as_saved_not_spent(seeded, acc):
    savings = account(seeded, AccountType.SAVINGS)
    move = dict(is_internal_transfer=True, transfer_account_id=savings.id)
    tx(seeded, acc, "2026-04-03", -30000, **move)
    tx(seeded, acc, "2026-04-05", 5000, **move)
    report = briefing(seeded, "2026-04", TODAY)
    assert (report["saved_cents"], report["net"]["expense_cents"]) == (25000, 0)


def test_briefing_splits_spending_by_essentiality(seeded, acc):
    tx(seeded, acc, "2026-04-01", -7500, essentiality=Essentiality.ESSENTIAL)
    tx(seeded, acc, "2026-04-01", -2500, essentiality=Essentiality.DISCRETIONARY)
    split = briefing(seeded, "2026-04", TODAY)["essentiality"]
    assert split["essential"] == {"cents": 7500, "percent": 75.0}
    assert split["flexible"] == {"cents": 0, "percent": 0.0}


def test_briefing_can_look_at_shared_accounts_only(seeded, acc):
    joint = account(seeded, AccountType.JOINT, budget_scope=BudgetScope.SHARED)
    tx(seeded, acc, "2026-04-01", -100)
    tx(seeded, joint, "2026-04-01", -900)
    report = briefing(seeded, "2026-04", TODAY, BudgetScope.SHARED)
    assert report["net"]["expense_cents"] == 900


def test_payslip_is_checked_against_payment_and_budget(seeded, acc):
    salary = tx(seeded, acc, "2026-04-02", 199000, category=cat(seeded, "salary", 195000))
    for status, net in [(ParseStatus.CONFIRMED, 200000), (ParseStatus.NEEDS_REVIEW, 1)]:
        seeded.add(
            TransactionAttachment(
                transaction=salary,
                doc_type=DocType.PAYSLIP,
                parse_status=status,
                parsed_json={"net_cents": net, "period_month": "2026-04"},
            )
        )
    seeded.flush()
    assert briefing(seeded, "2026-04", TODAY)["payslip"] == {
        "net_cents": 200000,
        "received_cents": 199000,
        "difference_cents": -1000,
        "budgeted_income_cents": 195000,
    }


# --- Safe to spend ---


def sub(session, name, cents, expected, **kwargs):
    row = Subscription(
        **{
            "name": name,
            "normalized_counterparty": name.lower(),
            "amount_cents": cents,
            "cadence": Cadence.MONTHLY,
            "review_status": SubscriptionReview.ACCEPTED,
            "origin": Origin.DETECTED,
            "next_expected_on": date.fromisoformat(expected),
            **kwargs,
        }
    )
    session.add(row)
    session.flush()
    return row


def test_safe_to_spend_sets_aside_what_is_still_coming(seeded, acc):
    cat(seeded, "salary", 200000)
    housing = cat(seeded, "housing", 90000)
    cat(seeded, "energy", 15000)
    cat(seeded, "emergency_fund", 20000)
    tx(seeded, acc, "2026-04-01", -90000, category=housing)
    tx(seeded, acc, "2026-04-05", -13000)
    sub(seeded, "Music", 1000, "2026-04-20")
    sub(seeded, "Energy", 14000, "2026-04-25", category_id=cat(seeded, "energy").id)
    sub(seeded, "Next month", 5000, "2026-05-02")
    sub(seeded, "Paused", 5000, "2026-04-20", tag=SubscriptionTag.PAUSED)
    sub(seeded, "Dismissed", 5000, "2026-04-20", review_status=SubscriptionReview.DISMISSED)
    result = safe_to_spend(seeded, TODAY)
    # 200000 - 103000 spent - 15000 energy budget - 1000 music - 20000 savings
    assert result["upcoming_cents"] == 16000
    assert result["free_cents"] == 61000
    assert result["days_left"] == 21
    assert result["per_day_cents"] == 2904


def test_safe_to_spend_uses_real_income_when_it_is_higher(seeded, acc):
    cat(seeded, "salary", 100)
    tx(seeded, acc, "2026-04-01", 5000)
    assert safe_to_spend(seeded, TODAY)["free_cents"] == 5000


def test_overspending_gives_a_daily_budget_of_zero(seeded, acc):
    tx(seeded, acc, "2026-04-01", -5000)
    result = safe_to_spend(seeded, TODAY)
    assert (result["free_cents"], result["per_day_cents"]) == (-5000, 0)


# --- Check inbox ---


def test_inbox_asks_about_unlabelled_spending_and_says_why(seeded, acc):
    for day in ("2026-01-05", "2026-02-05", "2026-03-05"):
        tx(seeded, acc, day, -1000, "Cafe", essentiality=Essentiality.FLEXIBLE)
    unusual = tx(seeded, acc, "2026-04-05", -5000, "Cafe", essentiality=Essentiality.FLEXIBLE)
    new = tx(seeded, acc, "2026-04-06", -4000, "Never seen")
    tx(seeded, acc, "2026-04-06", -1000, "Cafe", essentiality=Essentiality.FLEXIBLE)
    plain = tx(seeded, acc, "2026-04-07", -1000, "Cafe")
    tx(seeded, acc, "2026-04-07", -9000, "Transfer", is_internal_transfer=True)
    tx(seeded, acc, "2026-04-07", 9000, "Income")
    items = check_inbox(seeded, TODAY)
    assert {i["transaction"].id: i["reason"] for i in items} == {
        unusual.id: "unusual_amount",
        new.id: "new_counterparty",
        plain.id: "unlabelled",
    }


def test_inbox_shows_at_most_five_starting_with_the_largest(seeded, acc):
    for n in range(8):
        tx(seeded, acc, "2026-04-05", -100 * (n + 1), f"Shop {'abcdefgh'[n]}")
    amounts = [i["transaction"].amount_cents for i in check_inbox(seeded, TODAY)]
    assert amounts == [-800, -700, -600, -500, -400]


# --- Budget proposal ---


def test_proposal_averages_full_months_and_rounds_up_to_five_euro(seeded, acc):
    groceries, insurance = cat(seeded, "groceries"), cat(seeded, "other_insurance")
    tx(seeded, acc, "2025-12-20", -99900, category=groceries)  # partial first month
    for month, cents in ((1, -30000), (2, -31000), (3, -32100)):
        tx(seeded, acc, f"2026-{month:02}-05", cents, category=groceries)
    tx(seeded, acc, "2026-02-05", -30000, category=insurance)  # once in three months
    tx(seeded, acc, "2026-04-05", -99900, category=groceries)  # current month
    proposal = propose_budget(seeded, TODAY)
    assert proposal["months_used"] == 3
    assert {c["key"]: c["proposed_cents"] for c in proposal["categories"]} == {
        "groceries": 31500,
        "other_insurance": 10000,
    }


def test_yearly_subscription_becomes_a_monthly_reserve(seeded, acc):
    insurance = cat(seeded, "other_insurance")
    tx(seeded, acc, "2026-02-28", -100)
    sub(seeded, "Yearly", 24000, "2027-01-01", cadence=Cadence.YEARLY, category_id=insurance.id)
    proposal = propose_budget(seeded, TODAY)
    assert proposal["categories"] == [
        {"category_id": insurance.id, "key": "other_insurance", "proposed_cents": 2000}
    ]


def test_income_is_rounded_down_so_the_proposal_is_cautious(seeded, acc):
    tx(seeded, acc, "2026-02-27", 100, "start")
    tx(seeded, acc, "2026-03-05", 199900, category=cat(seeded, "salary"))
    assert propose_budget(seeded, TODAY)["categories"][0]["proposed_cents"] == 199500


# --- Month calendar, trend and shared budget ---


def test_month_calendar_has_every_day_with_spending_and_expected_charges(seeded, acc):
    tx(seeded, acc, "2026-04-02", -1000)
    tx(seeded, acc, "2026-04-02", -500)
    tx(seeded, acc, "2026-04-03", 90000)  # income is not spending
    tx(seeded, acc, "2026-04-04", -700, is_internal_transfer=True)
    sub(seeded, "Music", 999, "2026-04-20")
    sub(seeded, "Late", 100, "2026-04-05")  # expected before today, not seen yet
    days = month_calendar(seeded, TODAY)
    assert len(days) == 30
    assert days[1] == {
        "date": date(2026, 4, 2),
        "spent_cents": 1500,
        "expected": [],
        "expected_income": [],
    }
    assert days[2]["spent_cents"] == days[3]["spent_cents"] == 0
    assert days[19]["expected"] == [{"name": "Music", "amount_cents": 999}]
    assert days[4]["expected"] == [{"name": "Late", "amount_cents": 100}]


def test_trend_lists_months_oldest_first_without_transfers(seeded, acc):
    tx(seeded, acc, "2026-02-10", -1000)
    tx(seeded, acc, "2026-04-01", 5000)
    tx(seeded, acc, "2026-04-01", -300, is_internal_transfer=True)
    assert trend(seeded, "2026-04", months=3) == [
        {"period": "2026-02", "income_cents": 0, "expense_cents": 1000},
        {"period": "2026-03", "income_cents": 0, "expense_cents": 0},
        {"period": "2026-04", "income_cents": 5000, "expense_cents": 0},
    ]


def test_shared_view_only_shows_the_shared_part_of_the_budget(seeded, acc):
    cat(seeded, "groceries", 40000).budget_scope = BudgetScope.SHARED
    cat(seeded, "hobbies", 5000)
    seeded.flush()
    report = briefing(seeded, "2026-04", TODAY, BudgetScope.SHARED)
    assert line(report, "groceries")["budget_cents"] == 40000
    assert line(report, "hobbies")["budget_cents"] == 0
