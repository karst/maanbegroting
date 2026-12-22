"""What the credit card adds to the predictions: its next charge, and its subscriptions."""

from datetime import date

import pytest

from backend.enums import AccountType
from backend.models import CardStatement
from backend.services.forecast import dismiss, predictions
from backend.services.insights import month_calendar, safe_to_spend, subscription_radar
from backend.services.subscription_detector import run_detector
from backend.tests.factories import account, tx

DEBIT = "Incasso ING creditcard Accountnr 900011112222"
NUMBER = "900011112222"


@pytest.fixture
def bank(seeded):
    return account(seeded)


@pytest.fixture
def card(seeded):
    return account(seeded, AccountType.CREDIT_CARD, name="Card", match_aliases=[NUMBER])


def charge(session, bank, day, cents):
    return tx(session, bank, day, -cents, "Incasso ING creditcard", description=DEBIT)


def overview(session, card, start, end, charged=None):
    row = CardStatement(
        account_id=card.id,
        period_start=date.fromisoformat(start),
        period_end=date.fromisoformat(end),
        is_final=charged is not None,
        charged_on=date.fromisoformat(charged[0]) if charged else None,
        charged_cents=charged[1] if charged else None,
    )
    session.add(row)
    session.flush()
    return row


def charges(session, today, until=date(2027, 1, 31), **kwargs):
    found = predictions(session, today, until, **kwargs)
    return [p for p in found if p.source.startswith("card:")]


def test_the_next_charge_is_expected_with_what_was_spent_so_far(seeded, bank, card):
    charge(seeded, bank, "2026-12-07", 20000).is_internal_transfer = True
    shop = tx(seeded, card, "2026-12-10", -3000, "Shop")
    overview(seeded, card, "2026-12-04", "2026-12-20")
    (p,) = charges(seeded, date(2026, 12, 22))
    assert (p.on, p.amount_cents, p.rhythm) == (date(2027, 1, 5), -3000, "card_so_far")
    assert (p.is_internal, p.account_id, p.based_on) == (True, bank.id, (shop,))


def test_a_counted_charge_is_not_taken_off_again(seeded, bank, card):
    charge(seeded, bank, "2026-12-07", 20000).is_internal_transfer = True
    tx(seeded, card, "2027-01-02", -3000, "Shop")
    overview(seeded, card, "2026-12-04", "2027-01-02")
    today = date(2027, 1, 4)
    assert [p.amount_cents for p in charges(seeded, today)] == [-3000]
    result = safe_to_spend(seeded, today)
    assert (result["spent_cents"], result["upcoming_cents"]) == (3000, 0)
    fifth = next(d for d in month_calendar(seeded, today) if d["date"] == date(2027, 1, 5))
    assert fifth["expected"][0]["amount_cents"] == 3000


def test_without_an_overview_the_usual_amount_is_reserved(seeded, bank):
    earlier = [
        charge(seeded, bank, day, cents)
        for day, cents in (("2026-10-05", 10000), ("2026-11-05", 30000), ("2026-12-07", 20000))
    ]
    today = date(2027, 1, 4)
    (p,) = charges(seeded, today)
    assert (p.on, p.amount_cents, p.rhythm) == (date(2027, 1, 5), -20000, "card_estimate")
    assert (p.is_internal, p.based_on) == (False, tuple(reversed(earlier)))
    assert safe_to_spend(seeded, today)["upcoming_cents"] == 20000


def test_a_final_statement_gives_the_exact_charge(seeded, bank, card):
    charge(seeded, bank, "2026-12-07", 20000)
    overview(seeded, card, "2026-12-04", "2027-01-03", ("2027-01-05", 4500))
    (p,) = [p for p in charges(seeded, date(2027, 1, 4)) if p.on == date(2027, 1, 5)]
    assert (p.amount_cents, p.is_internal) == (-4500, True)


def test_a_charge_that_has_arrived_is_no_longer_expected(seeded, bank):
    charge(seeded, bank, "2026-12-07", 20000)
    charge(seeded, bank, "2027-01-05", 21000)
    assert charges(seeded, date(2027, 1, 6)) == []
    assert [p.on for p in charges(seeded, date(2027, 1, 6), date(2027, 2, 28))] == [
        date(2027, 2, 5)
    ]


def test_an_expected_charge_can_be_removed(seeded, bank):
    charge(seeded, bank, "2026-12-07", 20000)
    dismiss(seeded, charges(seeded, date(2026, 12, 22))[0])
    assert charges(seeded, date(2026, 12, 22)) == []


@pytest.fixture
def music(seeded, bank, card):
    """A subscription on the card, last seen in the statement up to 3 December."""
    charge(seeded, bank, "2026-12-07", 1000).is_internal_transfer = True
    for day in ("2026-09-20", "2026-10-20", "2026-11-20"):
        tx(seeded, card, day, -1000, "Music")
    run_detector(seeded)
    overview(seeded, card, "2026-11-04", "2026-12-03", ("2026-12-07", 1000))


def expected_music(session, today, until, **kwargs):
    found = predictions(session, today, until, **kwargs)
    return [(p.on, p.is_late, p.awaits_statement) for p in found if p.name == "Music"]


def test_a_card_subscription_waits_for_the_statement_that_can_show_it(seeded, music, card):
    # The card is only known up to 3 December, so this is not late and has not stopped.
    today = date(2027, 1, 10)
    expected = [(date(2026, 12, 20), False, True), (date(2027, 1, 20), False, False)]
    everything = expected_music(seeded, today, date(2027, 1, 31), since=date(2026, 12, 1))
    assert everything == expected
    assert expected_music(seeded, today, date(2027, 1, 31)) == expected[1:]
    assert subscription_radar(seeded, today)["overdue"] == []


def test_a_card_subscription_missing_from_the_statement_is_late(seeded, music, card):
    overview(seeded, card, "2026-12-04", "2026-12-30")
    today = date(2026, 12, 31)
    assert expected_music(seeded, today, today) == [(date(2026, 12, 20), True, False)]
    assert len(subscription_radar(seeded, today)["overdue"]) == 1


def test_the_coming_charge_includes_subscriptions_still_expected(seeded, music, card):
    tx(seeded, card, "2026-12-10", -3000, "Shop")
    overview(seeded, card, "2026-12-04", "2026-12-15")
    (p,) = charges(seeded, date(2026, 12, 16))
    assert p.amount_cents == -4000
