from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import AccountType, Cadence, SubscriptionReview, SubscriptionTag
from backend.models import Category
from backend.services.forecast import dismiss, dismissed, predictions, restore
from backend.services.insights import (
    month_calendar,
    propose_budget,
    safe_to_spend,
    subscription_radar,
)
from backend.tests.factories import account, tx
from backend.tests.test_income import WEEKLY, pay
from backend.tests.test_insights import sub

TODAY = date(2026, 12, 22)
END = date(2026, 12, 31)


@pytest.fixture
def acc(seeded):
    return account(seeded)


def shown(session, today=TODAY, until=END):
    return [(p.name, p.on, p.amount_cents) for p in predictions(session, today, until)]


def find(session, name, today=TODAY, until=END):
    return next(p for p in predictions(session, today, until) if p.name == name)


def test_income_and_charges_are_listed_together_by_date(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY)
    sub(seeded, "Music", 1099, "2026-12-28")
    sub(seeded, "Paused", 500, "2026-12-28", tag=SubscriptionTag.PAUSED)
    sub(seeded, "Dismissed", 500, "2026-12-28", review_status=SubscriptionReview.DISMISSED)
    sub(seeded, "January", 500, "2027-01-02")
    assert shown(seeded) == [
        ("Employer", date(2026, 12, 23), 50000),
        ("Music", date(2026, 12, 28), -1099),
        ("Employer", date(2026, 12, 30), 50000),
    ]


def test_a_charge_that_is_late_this_month_is_marked(seeded, acc):
    sub(seeded, "Late", 700, "2026-12-15")
    sub(seeded, "Gone", 700, "2026-11-15")
    (late,) = predictions(seeded, TODAY, END)
    assert (late.name, late.on, late.is_late) == ("Late", date(2026, 12, 15), True)


def test_predictions_know_their_account(seeded, acc):
    music = sub(seeded, "Music", 1099, "2026-12-28")
    other = account(seeded, AccountType.JOINT)
    tx(seeded, other, "2026-11-28", -1099, "Music", subscription_id=music.id)
    pay(seeded, acc, "Employer", *WEEKLY)
    assert find(seeded, "Music").account_id == other.id
    assert find(seeded, "Employer").account_id == acc.id


def test_removing_one_payday_keeps_the_next(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY)
    dismiss(seeded, find(seeded, "Employer"))
    assert [on for _, on, _ in shown(seeded)] == [date(2026, 12, 30)]
    # Still so once the removed payday has passed without pay.
    assert [on for _, on, _ in shown(seeded, date(2026, 12, 29))] == [date(2026, 12, 30)]


def test_removing_a_charge_only_skips_this_month(seeded, acc):
    sub(seeded, "Music", 1099, "2026-12-28")
    dismiss(seeded, find(seeded, "Music"))
    assert shown(seeded) == []
    january = shown(seeded, date(2027, 1, 3), date(2027, 1, 31))
    assert january == [("Music", date(2027, 1, 28), -1099)]


def test_removing_a_yearly_charge_does_not_bring_it_back_next_month(seeded, acc):
    sub(seeded, "Yearly", 9900, "2026-12-28", cadence=Cadence.YEARLY)
    dismiss(seeded, find(seeded, "Yearly"))
    assert shown(seeded, date(2027, 1, 3), date(2027, 1, 31)) == []


def test_a_removed_prediction_can_be_restored(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY)
    before = shown(seeded)
    dismiss(seeded, find(seeded, "Employer"))
    (removed,) = dismissed(seeded, date(2026, 12, 1), END)
    assert (removed.name, removed.expected_on, removed.amount_cents) == (
        "Employer",
        date(2026, 12, 23),
        50000,
    )
    restore(seeded, removed)
    assert shown(seeded) == before
    assert dismissed(seeded, date(2026, 12, 1), END) == []


def test_removed_predictions_leave_the_overview(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY)
    sub(seeded, "Music", 1099, "2026-12-28")
    before = safe_to_spend(seeded, TODAY)["free_cents"]
    dismiss(seeded, find(seeded, "Employer"))
    dismiss(seeded, find(seeded, "Music"))
    assert safe_to_spend(seeded, TODAY)["free_cents"] == before - 50000 + 1099
    days = {d["date"]: d for d in month_calendar(seeded, TODAY)}
    assert days[date(2026, 12, 23)]["expected_income"] == []
    assert days[date(2026, 12, 28)]["expected"] == []


def test_removed_fixed_cost_is_no_longer_reserved_from_the_budget(seeded, acc):
    rent = seeded.scalar(select(Category).where(Category.key == "housing"))
    rent.monthly_budget_cents = 90000
    sub(seeded, "Rent", 85000, "2026-12-28", category_id=rent.id)
    assert safe_to_spend(seeded, TODAY)["upcoming_cents"] == 90000
    dismiss(seeded, find(seeded, "Rent"))
    assert safe_to_spend(seeded, TODAY)["upcoming_cents"] == 5000


def test_removed_charge_is_not_reported_as_missing(seeded, acc):
    sub(seeded, "Late", 700, "2026-12-10")
    assert len(subscription_radar(seeded, TODAY)["overdue"]) == 1
    dismiss(seeded, find(seeded, "Late"))
    assert subscription_radar(seeded, TODAY)["overdue"] == []


def test_recurring_cost_follows_the_category_of_its_charges(seeded, acc):
    mortgage = seeded.scalar(select(Category).where(Category.key == "mortgage"))
    mortgage.monthly_budget_cents = 41000
    loan = sub(seeded, "Lender", 41000, "2026-12-25")
    tx(seeded, acc, "2026-11-25", -41000, "Lender", subscription_id=loan.id, category=mortgage)
    assert find(seeded, "Lender").category_id == mortgage.id
    # Reserved once: the budget and the expected charge are the same money.
    assert safe_to_spend(seeded, TODAY)["upcoming_cents"] == 41000
    dismiss(seeded, find(seeded, "Lender"))
    assert safe_to_spend(seeded, TODAY)["upcoming_cents"] == 0


def test_yearly_cost_is_proposed_in_the_category_of_its_charges(seeded, acc):
    insurance = seeded.scalar(select(Category).where(Category.key == "other_insurance"))
    yearly = sub(seeded, "Insurer", 24000, "2027-10-05", cadence=Cadence.YEARLY)
    tx(seeded, acc, "2026-10-01", -100, "Start")
    tx(seeded, acc, "2026-10-05", -24000, "Insurer", subscription_id=yearly.id, category=insurance)
    (line,) = propose_budget(seeded, TODAY)["categories"]
    assert (line["key"], line["proposed_cents"]) == ("other_insurance", 2000)


JANUARY = date(2027, 1, 31)
MARCH = date(2027, 3, 31)


def test_later_months_repeat_every_rhythm(seeded, acc):
    sub(seeded, "Monthly", 1000, "2026-12-31")
    sub(seeded, "Quarterly", 2000, "2027-01-05", cadence=Cadence.QUARTERLY)
    sub(seeded, "Yearly", 3000, "2027-02-10", cadence=Cadence.YEARLY)
    assert [(name, on) for name, on, _ in shown(seeded, until=MARCH)] == [
        ("Monthly", date(2026, 12, 31)),
        ("Quarterly", date(2027, 1, 5)),
        ("Monthly", date(2027, 1, 31)),
        ("Yearly", date(2027, 2, 10)),
        ("Monthly", date(2027, 2, 28)),
        ("Monthly", date(2027, 3, 31)),
    ]


def test_wages_continue_in_later_months(seeded, acc):
    pay(seeded, acc, "Employer", *WEEKLY)
    days = [on for _, on, _ in shown(seeded, until=JANUARY) if on.year == 2027]
    assert days == [date(2027, 1, day) for day in (6, 13, 20, 27)]


def test_a_charge_that_stopped_is_not_expected_in_later_months(seeded, acc):
    sub(seeded, "Gone", 700, "2026-11-15")
    assert shown(seeded, until=MARCH) == []


def test_a_charge_a_few_days_late_around_new_year_is_still_expected_next(seeded, acc):
    sub(seeded, "Late", 700, "2026-12-30")
    january = shown(seeded, date(2027, 1, 2), JANUARY)
    assert january == [("Late", date(2027, 1, 30), -700)]


def test_removing_a_charge_in_a_later_month_only_skips_that_month(seeded, acc):
    sub(seeded, "Music", 1099, "2026-12-28")
    january = next(p for p in predictions(seeded, TODAY, JANUARY) if p.on.year == 2027)
    dismiss(seeded, january)
    left = [on for _, on, _ in shown(seeded, until=date(2027, 2, 28))]
    assert left == [date(2026, 12, 28), date(2027, 2, 28)]


def test_income_prediction_shows_its_category_and_payments(seeded, acc):
    salary = seeded.scalar(select(Category).where(Category.key == "salary"))
    older = tx(seeded, acc, "2026-11-04", 50000, "Employer", category=salary)
    payments = pay(seeded, acc, "Employer", *WEEKLY, category=salary)
    found = find(seeded, "Employer")
    assert (found.category_id, found.rhythm) == (salary.id, "weekly")
    assert found.based_on == tuple(reversed(payments))
    assert older not in found.based_on


def test_charge_prediction_shows_its_payments(seeded, acc):
    music = sub(seeded, "Music", 1099, "2026-12-28")
    days = ("2026-10-28", "2026-11-28")
    charges = [tx(seeded, acc, d, -1099, "Music", subscription_id=music.id) for d in days]
    found = find(seeded, "Music")
    assert (found.rhythm, found.based_on) == ("monthly", tuple(reversed(charges)))


def test_prediction_added_by_hand_has_no_payments(seeded, acc):
    sub(seeded, "Own", 1099, "2026-12-28")
    assert find(seeded, "Own").based_on == ()
