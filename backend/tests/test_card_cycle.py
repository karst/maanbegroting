"""The billing period and charge day of a card: from its statements, or set by hand."""

from datetime import date

import pytest

from backend.enums import AccountType
from backend.models import CardStatement
from backend.services.credit_card import card_cycle, card_month, charge_after, upcoming_charges
from backend.tests.factories import account, tx


@pytest.fixture
def card(seeded):
    return account(seeded, AccountType.CREDIT_CARD, name="Card", match_aliases=["900011112222"])


def final(session, card, start, end, charged):
    session.add(
        CardStatement(
            account_id=card.id,
            period_start=date.fromisoformat(start),
            period_end=date.fromisoformat(end),
            is_final=True,
            charged_on=date.fromisoformat(charged),
            charged_cents=1000,
        )
    )
    session.flush()


def cycle(session, card):
    c = card_cycle(session, card)
    return c.period_end_day, c.charge_day, c.has_statements


def test_without_a_statement_the_usual_days_are_assumed(seeded, card):
    assert cycle(seeded, card) == (3, 5, False)


def test_another_card_follows_its_own_statements(seeded, card):
    final(seeded, card, "2026-10-21", "2026-11-20", "2026-11-27")
    assert cycle(seeded, card) == (20, 27, True)
    now = card_month(seeded, "2026-12", date(2026, 12, 10)).current
    assert (now.period_start, now.period_end, now.charge_on) == (
        date(2026, 11, 21),
        date(2026, 12, 20),
        date(2026, 12, 28),  # the 27th is a Sunday
    )


def test_a_charge_moved_by_the_weekend_does_not_change_the_day(seeded, card):
    final(seeded, card, "2026-11-04", "2026-12-03", "2026-12-07")  # Monday after the 5th
    assert cycle(seeded, card) == (3, 5, True)


def test_more_statements_settle_which_day_it_is(seeded, card):
    final(seeded, card, "2026-11-01", "2026-11-30", "2026-12-14")  # the 12th, 13th or 14th
    final(seeded, card, "2026-10-01", "2026-10-31", "2026-11-12")
    assert cycle(seeded, card) == (31, 12, True)
    now = card_month(seeded, "2026-12", date(2026, 12, 22)).current
    assert (now.period_start, now.period_end, now.charge_on) == (
        date(2026, 12, 1),
        date(2026, 12, 31),
        date(2027, 1, 12),
    )


def test_a_period_to_the_end_of_the_month_stays_so_after_february(seeded, card):
    final(seeded, card, "2026-02-01", "2026-02-28", "2026-03-10")
    assert card_cycle(seeded, card).period_end_day == 31


@pytest.mark.parametrize(
    ("end", "day", "expected"),
    [
        (date(2026, 11, 3), 5, date(2026, 11, 5)),
        (date(2026, 11, 28), 5, date(2026, 12, 7)),  # next month, moved by the weekend
        (date(2027, 1, 20), 31, date(2027, 2, 1)),  # 31 January is a Sunday
        (date(2027, 2, 10), 31, date(2027, 3, 1)),  # 28 February is a Sunday
    ],
)
def test_the_charge_comes_after_the_period(end, day, expected):
    assert charge_after(end, day) == expected


def test_days_set_by_hand_win_everywhere(seeded, card):
    final(seeded, card, "2026-11-04", "2026-12-03", "2026-12-07")
    card.card_period_end_day, card.card_charge_day = 15, 20
    assert cycle(seeded, card) == (15, 20, True)
    today = date(2026, 12, 22)
    tx(seeded, card, "2026-12-18", -500, "Shop")
    now = card_month(seeded, "2026-12", today).current
    assert (now.period_start, now.period_end, now.charge_on, now.spent_cents) == (
        date(2026, 12, 16),
        date(2027, 1, 15),
        date(2027, 1, 20),
        500,
    )
    assert all(c.on.day != 5 for c in upcoming_charges(seeded, today))


def test_the_account_shows_the_days_and_can_change_them(client, db):
    row = account(db, AccountType.CREDIT_CARD, name="Card")
    bank = account(db)
    db.commit()
    url = f"/api/accounts/{row.id}"

    def shown():
        accounts = {a["id"]: a for a in client.get("/api/accounts").json()}
        assert accounts[bank.id]["card_cycle"] is None
        return accounts[row.id]["card_cycle"]

    automatic = {"period_end_day": 3, "charge_day": 5, "has_statements": False}
    assert shown() == {**automatic, "own_period_end_day": None, "own_charge_day": None}
    body = {"card_period_end_day": 20, "card_charge_day": 27}
    assert client.patch(url, json=body).status_code == 200
    assert shown() == {**automatic, "own_period_end_day": 20, "own_charge_day": 27}
    client.patch(url, json={"card_period_end_day": None})
    assert (shown()["own_period_end_day"], shown()["own_charge_day"]) == (None, 27)
    assert client.patch(url, json={"card_charge_day": 32}).status_code == 422
