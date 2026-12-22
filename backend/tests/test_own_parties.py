"""Own accounts that are not in the app: money to and from them is no income or spending."""

from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import AccountType
from backend.models import Category, TransferLink
from backend.services.ingest import IncomingTransaction, Source, ingest
from backend.services.insights import briefing
from backend.services.matcher import run_matcher
from backend.services.outlook import outlook
from backend.services.own_parties import answer, forget, own_parties, suggestions
from backend.tests.factories import account, tx

TODAY = date(2026, 6, 20)
IBAN = "NL00TEST0000000088"


@pytest.fixture
def acc(seeded):
    return account(seeded)


def net(session, period="2026-05"):
    result = briefing(session, period, TODAY)["net"]
    return result["income_cents"], result["expense_cents"]


def test_marking_one_transfer_covers_that_account_before_and_after(seeded, acc):
    first = tx(seeded, acc, "2026-05-02", 100000, "T Tester", counterparty_iban=IBAN)
    tx(seeded, acc, "2026-05-09", -40000, "Tester T.", counterparty_iban=IBAN)
    tx(seeded, acc, "2026-05-10", 7000, "T Tester", counterparty_iban="NL00TEST0000000099")
    assert net(seeded) == (107000, 40000)
    answer(seeded, first, True)
    assert net(seeded) == (7000, 0)  # the same name on another account is someone else
    row = IncomingTransaction(date(2026, 5, 20), 50000, "T Tester", IBAN)
    ingest(seeded, acc, [row], Source.BANK)
    assert net(seeded) == (7000, 0)


def test_without_an_iban_the_name_is_used(seeded, acc):
    first = tx(seeded, acc, "2026-05-02", 100000, "Other Bank Savings")
    tx(seeded, acc, "2026-05-09", 50000, "OTHER BANK SAVINGS")
    answer(seeded, first, True)
    assert net(seeded) == (0, 0)


def test_it_can_be_undone(seeded, acc):
    first = tx(seeded, acc, "2026-05-02", 100000, "T Tester", counterparty_iban=IBAN)
    answer(seeded, first, True)
    (own,) = own_parties(seeded)
    forget(seeded, own)
    assert net(seeded) == (100000, 0)
    assert (own_parties(seeded), seeded.scalars(select(TransferLink)).all()) == ([], [])


def test_an_earlier_unlink_does_not_stand_in_the_way(seeded, acc):
    from backend.services.matcher import unlink

    first = tx(seeded, acc, "2026-05-02", 100000, "T Tester", counterparty_iban=IBAN)
    answer(seeded, first, True)
    unlink(seeded, seeded.scalar(select(TransferLink)))
    run_matcher(seeded)
    assert net(seeded) == (100000, 0)
    answer(seeded, first, True)
    assert net(seeded) == (0, 0)


def test_an_account_in_the_app_still_wins(seeded, acc):
    savings = account(seeded, AccountType.SAVINGS, iban=IBAN)
    move = tx(seeded, acc, "2026-05-02", -10000, "Pot", counterparty_iban=IBAN)
    answer(seeded, move, True)
    assert move.transfer_account_id == savings.id


def test_money_that_goes_both_ways_is_asked_about(seeded, acc):
    groceries = seeded.scalar(select(Category).where(Category.key == "groceries"))
    tx(seeded, acc, "2026-04-02", 100000, "T Tester", counterparty_iban=IBAN)
    tx(seeded, acc, "2026-05-09", -40000, "T Tester", counterparty_iban=IBAN)
    tx(seeded, acc, "2026-05-02", 200000, "Employer")
    tx(seeded, acc, "2026-05-02", -30000, "Webshop")
    tx(seeded, acc, "2026-05-03", 3000, "Webshop")  # a refund
    tx(seeded, acc, "2026-05-02", -30000, "Market", category=groceries)
    tx(seeded, acc, "2026-05-03", 30000, "Market", category=groceries)
    pot = tx(seeded, acc, "2026-05-04", 25000, "Oranje spaarrekening X12345678")
    found = suggestions(seeded, TODAY)
    assert [(s.name, s.in_cents, s.out_cents) for s in found] == [
        ("T Tester", 100000, 40000),
        ("Oranje spaarrekening X12345678", 25000, 0),
    ]
    answer(seeded, pot, False)
    assert [s.name for s in suggestions(seeded, TODAY)] == ["T Tester"]
    assert net(seeded)[0] >= 200000


def test_shows_who_the_income_came_from(seeded, acc):
    tx(seeded, acc, "2026-05-02", 50000, "Employer")
    last = tx(seeded, acc, "2026-05-09", 50000, "EMPLOYER")
    tx(seeded, acc, "2026-05-03", 2500, "Friend")
    tx(seeded, acc, "2026-05-03", 9900, "Pot", is_internal_transfer=True)
    first, second = outlook(seeded, "2026-05", TODAY)["income_from"]
    assert first == {"name": "EMPLOYER", "amount_cents": 100000, "transaction_id": last.id}
    assert second["name"] == "Friend"


def test_over_http(client, db):
    acc = account(db)
    first = tx(db, acc, "2026-05-02", 100000, "T Tester", counterparty_iban=IBAN)
    tx(db, acc, "2026-05-03", -50000, "T Tester", counterparty_iban=IBAN)
    db.commit()
    url = "/api/own-parties"
    body = {"transaction_id": first.id, "is_own": True}
    assert client.post(url, json=body).json() == {"transactions": 2}
    shown = client.get(url).json()
    assert [p["name"] for p in shown["own"]] == ["T Tester"]
    assert shown["suggested"] == []
    assert client.delete(f"{url}/{shown['own'][0]['id']}").status_code == 200
    assert client.get(url).json()["own"] == []


def test_a_monthly_transfer_is_no_longer_a_recurring_cost(seeded, acc):
    from backend.models import Subscription
    from backend.services.subscription_detector import run_detector

    for day in ("2026-03-05", "2026-04-05", "2026-05-05"):
        last = tx(seeded, acc, day, -20000, "T Tester", counterparty_iban=IBAN)
    run_detector(seeded)
    assert len(seeded.scalars(select(Subscription)).all()) == 1
    answer(seeded, last, True)
    assert (seeded.scalars(select(Subscription)).all(), last.subscription_id) == ([], None)
    forget(seeded, own_parties(seeded)[0])
    assert len(seeded.scalars(select(Subscription)).all()) == 1
