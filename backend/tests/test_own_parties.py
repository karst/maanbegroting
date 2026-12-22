"""Own accounts that are not in the app: money to and from them is no income or spending."""

from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import AccountType
from backend.models import Category, Transaction, TransferLink
from backend.services.ingest import IncomingTransaction, Source, ingest
from backend.services.insights import briefing
from backend.services.ledger import balance
from backend.services.matcher import forget_account, run_matcher, unlink
from backend.services.outlook import outlook
from backend.services.own_parties import (
    add_account,
    answer,
    forget,
    own_parties,
    suggestions,
)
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


def pot(session, acc, name="Oranje spaarrekening X12345678"):
    """An own account outside the app with 250 euros moved to it and 100 back."""
    first = tx(session, acc, "2026-05-02", -25000, name)
    tx(session, acc, "2026-05-09", 10000, name)
    answer(session, first, True)
    return own_parties(session)[0]


def test_an_own_account_can_be_added_to_the_app(seeded, acc):
    party = pot(seeded, acc)
    added = add_account(seeded, party, "Holiday", AccountType.SAVINGS, 90000, TODAY)
    assert (added.name, added.match_aliases) == ("Holiday", ["X12345678"])
    assert own_parties(seeded) == []
    assert {t.transfer_account_id for t in acc_transactions(seeded, acc)} == {added.id}
    assert net(seeded) == (0, 0)
    # The balance is today's; what moves later is added, whatever the bank calls it.
    assert balance(seeded, added) == 90000
    assert balance(seeded, added, until=date(2026, 5, 1)) == 75000
    later = [
        IncomingTransaction(date(2026, 6, 21), -5000, "Oranje spaarrekening X12345678", ""),
        IncomingTransaction(date(2026, 6, 22), -1000, "To X 123-45678", ""),
    ]
    ingest(seeded, acc, later, Source.BANK)
    assert balance(seeded, added) == 96000


def acc_transactions(session, acc):
    return session.scalars(select(Transaction).where(Transaction.account_id == acc.id)).all()


def test_an_account_without_a_number_only_gets_its_own_transactions(seeded, acc):
    party = pot(seeded, acc, "T Tester")
    other = tx(seeded, acc, "2026-05-10", -7000, "Gift shop", description="For T Tester")
    added = add_account(seeded, party, "Other bank", AccountType.SAVINGS, 0, TODAY)
    assert added.match_aliases == []
    assert other.transfer_account_id is None
    assert net(seeded) == (0, 7000)


def test_a_payment_account_keeps_the_balance_that_was_given(seeded, acc):
    first = tx(seeded, acc, "2026-05-02", 100000, "T Tester", counterparty_iban=IBAN)
    answer(seeded, first, True)
    added = add_account(
        seeded, own_parties(seeded)[0], "Other bank", AccountType.PERSONAL, 5000, TODAY
    )
    assert (added.iban, first.transfer_account_id) == (IBAN, added.id)
    ingest(
        seeded,
        added,
        [IncomingTransaction(date(2026, 4, 1), -900, "Shop", "")],
        Source.CSV,
    )
    assert balance(seeded, added) == 5000


def test_a_transfer_unlinked_by_hand_stays_that_way(seeded, acc):
    party = pot(seeded, acc)
    link = seeded.scalar(select(TransferLink))
    unlinked = link.members[0].transaction
    unlink(seeded, link)
    add_account(seeded, party, "Holiday", AccountType.SAVINGS, 0, TODAY)
    assert (unlinked.is_internal_transfer, unlinked.transfer_account_id) == (
        False,
        None,
    )


def test_deleting_the_added_account_puts_it_back_outside_the_app(seeded, acc):
    added = add_account(seeded, pot(seeded, acc), "Holiday", AccountType.SAVINGS, 0, TODAY)
    forget_account(seeded, added)
    seeded.delete(added)
    seeded.flush()
    seeded.expire_all()
    run_matcher(seeded)
    assert [p.name for p in own_parties(seeded)] == ["Oranje spaarrekening X12345678"]
    assert net(seeded) == (0, 0)


def test_adding_one_over_http(client, db):
    acc = account(db)
    party = pot(db, acc)
    account(db, iban=IBAN)
    clash = tx(db, acc, "2026-05-02", 100, "T Tester", counterparty_iban="NL00TEST0000000077")
    answer(db, clash, True)
    db.commit()
    url = f"/api/own-parties/{party.id}/account"
    body = {"name": "Holiday", "account_type": "savings", "balance_cents": 90000}
    assert client.post(url, json={**body, "account_type": "paypal"}).status_code == 422
    made = client.post(url, json=body)
    assert made.status_code == 201
    shown = {a["name"]: a for a in client.get("/api/accounts").json()}["Holiday"]
    assert (shown["id"], shown["balance_cents"]) == (made.json()["id"], 90000)
    assert (shown["tracking_mode"], shown["budget_scope"]) == (
        "shadow_ledger",
        "savings",
    )
    assert client.post(url, json=body).status_code == 409
    (left,) = client.get("/api/own-parties").json()["own"]
    account(db, iban="NL00TEST0000000077")
    db.commit()
    again = client.post(f"/api/own-parties/{left['id']}/account", json=body)
    assert (again.status_code, again.json()["detail"]) == (409, "iban_already_in_use")
