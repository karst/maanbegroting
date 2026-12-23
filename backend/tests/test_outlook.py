"""How a month is expected to end, and how it compares with the months before."""

from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import AccountType, BudgetScope
from backend.models import CardStatement, Category
from backend.services.outlook import outlook
from backend.tests.factories import account, tx
from backend.tests.test_insights import sub

TODAY = date(2026, 6, 20)  # 10 of 30 days left


@pytest.fixture
def acc(seeded):
    return account(seeded)


def month(session, acc, number, *amounts, day="02", **kwargs):
    for name, cents in amounts:
        tx(session, acc, f"2026-{number:02}-{day}", cents, name, **kwargs)


def test_the_month_end_adds_predictions_and_usual_spending(seeded, acc):
    for number in (3, 4, 5):
        month(seeded, acc, number, ("Shop", -30000))
        month(seeded, acc, number, ("Employer", 200000), day="25")
    music = sub(seeded, "Music", 1000, "2026-06-25")
    tx(seeded, acc, "2026-05-25", -1000, "Music", subscription_id=music.id)
    month(seeded, acc, 6, ("Shop", -18000))
    result = outlook(seeded, "2026-06", TODAY)["month_end"]
    assert result == {
        "expected_income_cents": 200000,
        "expected_charges_cents": 1000,
        # €300 a month, so €100 for the last ten days. The subscription is not in it twice.
        "usual_spending_cents": 10000,
        "saved_cents": 0,
        "months_used": 3,
        "result_cents": 200000 - 18000 - 1000 - 10000,
    }


def test_one_expensive_month_does_not_set_the_usual_spending(seeded, acc):
    for number, cents in ((3, 30000), (4, 30000), (5, 330000)):
        month(seeded, acc, number, ("Shop", -cents))
    assert outlook(seeded, "2026-06", TODAY)["month_end"]["usual_spending_cents"] == 10000


def test_past_months_have_no_prediction(seeded, acc):
    month(seeded, acc, 4, ("Shop", -100))
    assert outlook(seeded, "2026-05", TODAY)["month_end"] is None


def test_predictions_are_given_per_category(seeded, acc):
    rent = seeded.scalar(select(Category).where(Category.key == "rent"))
    sub(seeded, "Landlord", 90000, "2026-06-28", category_id=rent.id)
    assert outlook(seeded, "2026-06", TODAY)["expected_by_category"] == {rent.id: -90000}


def test_only_the_accounts_of_the_chosen_budget_count(seeded, acc):
    joint = account(seeded, AccountType.JOINT, budget_scope=BudgetScope.SHARED)
    for number in (3, 4, 5):
        month(seeded, acc, number, ("Employer", 200000), ("Shop", -30000))
        month(seeded, joint, number, ("Market", -60000))
    shared = outlook(seeded, "2026-06", TODAY, BudgetScope.SHARED)["month_end"]
    assert (shared["expected_income_cents"], shared["usual_spending_cents"]) == (0, 20000)


def test_a_credit_card_counts_from_where_its_last_statement_ends(seeded, acc):
    card = account(seeded, AccountType.CREDIT_CARD, match_aliases=["900011112222"])
    for number in (3, 4, 5):
        month(seeded, card, number, ("Webshop", -30000))
        month(seeded, acc, number, ("Shop", -1))
        # The charge is no usual spending: it is predicted by itself.
        month(seeded, acc, number, ("Incasso ING creditcard", -50000), day="05")
    seeded.add(
        CardStatement(
            account_id=card.id,
            period_start=date(2026, 5, 4),
            period_end=date(2026, 6, 10),
            is_final=False,
        )
    )
    seeded.flush()
    # Twenty days of the card are not known yet, against ten of the bank account.
    assert outlook(seeded, "2026-06", TODAY)["month_end"]["usual_spending_cents"] == 20000


def test_past_months_are_added_up(seeded, acc):
    for number, income in ((3, 100000), (4, 400000), (5, 110000)):
        month(seeded, acc, number, ("Payer", income), ("Shop", -200000))
    month(seeded, acc, 6, ("Shop", -5000))
    assert outlook(seeded, "2026-04", TODAY)["together"] == {
        "months": 3,
        "first": "2026-03",
        "last": "2026-05",
        "result_cents": 10000,
        "average_cents": 3333,
    }


def test_says_what_made_a_month_different(seeded, acc):
    for number in (2, 3, 4, 5):
        month(seeded, acc, number, ("Employer", 200000), ("Shop", -30000))
    month(seeded, acc, 4, ("Tax office", 150000), ("Garage", -80000), ("Bakery", -500))
    assert outlook(seeded, "2026-04", TODAY)["different"] == [
        {"name": "Tax office", "amount_cents": 150000, "usual_cents": 0},
        {"name": "Garage", "amount_cents": -80000, "usual_cents": 0},
    ]
    # Something that stayed away is different too.
    month(seeded, acc, 1, ("Shop", -30000))
    (missing,) = outlook(seeded, "2026-01", TODAY)["different"]
    assert missing == {"name": "Employer", "amount_cents": 0, "usual_cents": 200000}


def test_a_month_before_the_bank_history_is_marked_and_not_used(seeded, acc):
    card = account(seeded, AccountType.CREDIT_CARD)
    month(seeded, card, 3, ("Webshop", -90000))  # a statement reaches further back
    month(seeded, acc, 4, ("Employer", 200000), day="20")
    month(seeded, acc, 5, ("Employer", 200000))
    march, april = (outlook(seeded, p, TODAY) for p in ("2026-03", "2026-04"))
    assert (march["bank_from"], april["bank_from"]) == (date(2026, 4, 20), date(2026, 4, 20))
    assert april["different"] == []
    assert (april["together"]["months"], april["together"]["first"]) == (1, "2026-05")
    assert outlook(seeded, "2026-05", TODAY)["bank_from"] is None


def test_a_missing_card_statement_is_reported(seeded, acc):
    month(seeded, acc, 5, ("Incasso ING creditcard", -50000), day="05")
    # The purchases were made in April and May, so both months are affected.
    counts = [outlook(seeded, p, TODAY)["missing_statements"] for p in ("2026-04", "2026-05")]
    assert counts == [1, 1]
    assert outlook(seeded, "2026-06", TODAY)["missing_statements"] == 0


def test_over_http(client, db):
    tx(db, account(db), "2026-05-02", -100, "Shop")
    db.commit()
    assert client.get("/api/briefing?period=2026-05").json()["outlook"]["month_end"] is None
    assert "month_end_cents" in client.get("/api/dashboard").json()
