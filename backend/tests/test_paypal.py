"""PayPal beside a bank account: every purchase counts once, under the name of the shop."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from backend.enums import (
    AccountType,
    Cadence,
    LinkRole,
    LinkStatus,
    Origin,
    SubscriptionReview,
    TransferKind,
)
from backend.models import Subscription, TransferLink
from backend.services.csv_import import read_csv
from backend.services.ingest import IncomingTransaction, Source, ingest, process_new
from backend.services.matcher import link_manually, run_matcher
from backend.services.subscription_detector import run_detector
from backend.tests.factories import account, tx

HEAD = (
    '"Datum","Tijd","Tijdzone","Naam","Type","Status","Valuta","Bruto","Kosten","Net",'
    '"Transactiereferentie","Reference Txn ID"\n'
)
BANK_NAME = "PayPal Europe S.a.r.l. et Cie S.C.A"


@pytest.fixture
def checking(session):
    return account(session, AccountType.PERSONAL)


@pytest.fixture
def paypal(session):
    return account(session, AccountType.PAYPAL)


@pytest.fixture
def card(session):
    return account(session, AccountType.CREDIT_CARD, match_aliases=["Demo Card"])


def spent(*transactions):
    return sum(t.amount_cents for t in transactions if not t.is_internal_transfer)


def line(name, kind, currency, amount, number, parent="", status="Voltooid", day="02/03/2026"):
    return (
        f'"{day}","10:00:00","CET","{name}","{kind}","{status}","{currency}",'
        f'"{amount}","0,00","{amount}","{number}","{parent}"\n'
    )


# --- Other currencies ---


def test_a_purchase_in_dollars_counts_in_euros_under_the_name_of_the_shop(paypal):
    file = (
        HEAD
        + line("Pixel Tools", "Betaling", "USD", "-10,00", "A")
        + line("", "Algemene valutaomrekening", "USD", "10,00", "B", "A")
        + line("", "Algemene valutaomrekening", "EUR", "-9,30", "C", "A")
        + line("", "Bankstorting naar PayPal-rekening", "EUR", "9,30", "D", "A")
    )
    result = read_csv(file.encode(), paypal)
    purchase, deposit = result.rows
    assert (purchase.counterparty_name, purchase.amount_cents) == ("Pixel Tools", -930)
    assert "10,00 USD" in purchase.description
    assert deposit.amount_cents == 930
    assert result.ignored == 0


def test_two_purchases_on_a_day_keep_their_own_conversion(paypal):
    file = (
        HEAD
        + line("Pixel Tools", "Betaling", "USD", "-10,00", "A")
        + line("Cloud Attic", "Betaling", "GBP", "-3,00", "B")
        + line("", "Algemene valutaomrekening", "EUR", "-3,50", "C", "B")
        + line("", "Algemene valutaomrekening", "EUR", "-9,30", "D", "A")
    )
    rows = {r.counterparty_name: r.amount_cents for r in read_csv(file.encode(), paypal).rows}
    assert rows == {"Pixel Tools": -930, "Cloud Attic": -350}


def test_without_a_conversion_the_foreign_purchase_is_reported(paypal):
    file = HEAD + line("Pixel Tools", "Betaling", "USD", "-10,00", "A")
    result = read_csv(file.encode(), paypal)
    assert (result.rows, result.ignored) == ([], 1)


def test_a_reservation_is_not_a_second_purchase(paypal):
    file = (
        HEAD
        + line("Hotel Demo", "Algemene autorisatie", "EUR", "-80,00", "A")
        + line("Hotel Demo", "Betaling", "EUR", "-80,00", "B", "A")
    )
    assert len(read_csv(file.encode(), paypal).rows) == 1


# --- Money put into PayPal ---


def test_a_deposit_is_never_income_even_before_the_bank_has_booked_it(session, checking, paypal):
    deposit = tx(session, paypal, "2026-03-02", 1299, description="Bankstorting")
    purchase = tx(session, paypal, "2026-03-02", -1299, "Webshop")
    run_matcher(session)
    assert spent(deposit, purchase) == -1299
    debit = tx(session, checking, "2026-03-05", -1299, BANK_NAME)
    run_matcher(session)
    assert spent(deposit, purchase, debit) == -1299
    (link,) = session.scalars(select(TransferLink))
    assert {m.role for m in link.members} == set(LinkRole)


def test_an_unnamed_deposit_is_recognised_by_its_purchase(session, checking, paypal):
    deposit = tx(session, paypal, "2026-03-02", 1299, "", description="T0300")
    purchase = tx(session, paypal, "2026-03-02", -1299, "Webshop")
    debit = tx(session, checking, "2026-03-04", -1299, BANK_NAME)
    run_matcher(session)
    assert spent(deposit, purchase, debit) == -1299


def test_a_refund_still_counts(session, paypal):
    purchase = tx(session, paypal, "2026-03-02", -1299, "Webshop")
    refund = tx(session, paypal, "2026-03-02", 1299, "Webshop")
    run_matcher(session)
    assert spent(purchase, refund) == 0
    assert not refund.is_internal_transfer


def test_money_from_a_friend_still_counts(session, paypal):
    gift = tx(session, paypal, "2026-03-02", 2000, "A. Friend")
    run_matcher(session)
    assert not gift.is_internal_transfer


def test_an_unlinked_deposit_stays_unlinked(session, paypal):
    deposit = tx(session, paypal, "2026-03-02", 1299, description="Bankstorting")
    run_matcher(session)
    (link,) = session.scalars(select(TransferLink))
    link.status = LinkStatus.REJECTED
    deposit.is_internal_transfer = False
    session.flush()
    run_matcher(session)
    assert not deposit.is_internal_transfer


# --- Paid with a credit card ---


def test_a_card_purchase_through_paypal_counts_once(session, card, paypal):
    purchase = tx(session, paypal, "2026-03-02", -1500, "Demo Tools")
    deposit = tx(session, paypal, "2026-03-02", 1500, description="General Card Deposit")
    charge = tx(session, card, "2026-03-03", -1500, "Demo Tools", description="PAYPAL *DEMO TOOLS")
    run_matcher(session)
    assert spent(purchase, deposit, charge) == -1500
    assert purchase.is_internal_transfer and deposit.is_internal_transfer
    assert not charge.is_internal_transfer


def test_that_card_purchase_still_adds_up_to_its_statement(session, checking, card, paypal):
    purchase = tx(session, paypal, "2026-03-02", -1500, "Demo Tools")
    charge = tx(session, card, "2026-03-03", -1500, "Demo Tools", description="PAYPAL *DEMO TOOLS")
    other = tx(session, card, "2026-03-04", -500, "Bakery")
    run_matcher(session)
    settlement = tx(session, checking, "2026-04-05", -2000, "Demo Card")
    run_matcher(session)
    run_matcher(session)
    assert settlement.is_internal_transfer
    assert spent(purchase, charge, other, settlement) == -2000


def test_a_statement_that_came_first_does_not_hide_the_double(session, checking, card, paypal):
    charge = tx(session, card, "2026-03-03", -1500, "Demo Tools", description="PAYPAL *DEMO TOOLS")
    settlement = tx(session, checking, "2026-04-05", -1500, "Demo Card")
    link_manually(
        session,
        TransferKind.CREDIT_CARD,
        {settlement: LinkRole.OUTGOING, charge: LinkRole.COVERED},
    )
    purchase = tx(session, paypal, "2026-03-02", -1500, "Demo Tools")
    run_matcher(session)
    assert spent(charge, settlement, purchase) == -1500


# --- Subscriptions ---


def monthly(name, cents, months=(1, 2, 3), day=10):
    return [IncomingTransaction(date(2026, m, day), -cents, name) for m in months]


def subscriptions(session):
    return {
        (s.name, s.amount_cents, s.review_status)
        for s in session.scalars(select(Subscription).order_by(Subscription.id))
    }


def test_a_paypal_subscription_gets_the_name_of_the_shop(session, checking, paypal):
    ingest(session, checking, monthly(BANK_NAME, 999) + monthly(BANK_NAME, 450), Source.BANK)
    assert {name for name, *_ in subscriptions(session)} == {BANK_NAME}
    first = session.scalars(select(Subscription).where(Subscription.amount_cents == 999)).one()
    first.review_status = SubscriptionReview.ACCEPTED
    first_id = first.id

    ingest(
        session,
        paypal,
        monthly("Streamflix", 999, day=8) + monthly("Cloud Attic", 450, day=8),
        Source.BANK,
    )
    assert subscriptions(session) == {
        ("Streamflix", 999, SubscriptionReview.ACCEPTED),
        ("Cloud Attic", 450, SubscriptionReview.DISCOVERED),
    }
    assert session.get_one(Subscription, first_id).name == "Streamflix"


def test_your_own_name_for_it_is_kept(session, checking, paypal):
    ingest(session, checking, monthly(BANK_NAME, 999), Source.BANK)
    session.scalars(select(Subscription)).one().name = "Films"
    ingest(session, paypal, monthly("Streamflix", 999, day=8), Source.BANK)
    (row,) = session.scalars(select(Subscription))
    assert (row.name, row.normalized_counterparty) == ("Films", "streamflix")


def test_a_removed_paypal_entry_is_asked_again_once_it_has_a_name(session, checking, paypal):
    ingest(session, checking, monthly(BANK_NAME, 999), Source.BANK)
    row = session.scalars(select(Subscription)).one()
    row.review_status = SubscriptionReview.DISMISSED
    ingest(session, paypal, monthly("Streamflix", 999, day=8), Source.BANK)
    assert subscriptions(session) == {("Streamflix", 999, SubscriptionReview.DISCOVERED)}


def test_charges_from_before_the_paypal_history_do_not_come_back_as_paypal(
    session, checking, paypal
):
    ingest(session, checking, monthly(BANK_NAME, 999, months=range(1, 10)), Source.BANK)
    ingest(session, paypal, monthly("Streamflix", 999, months=(8, 9), day=8), Source.BANK)
    process_new(session, [])
    (row,) = session.scalars(select(Subscription))
    assert row.name == "Streamflix"
    assert row.next_expected_on >= date(2026, 10, 8)


def test_a_shop_that_was_already_known_does_not_get_a_twin(session, checking, paypal):
    known = Subscription(
        name="Streamflix",
        normalized_counterparty="streamflix",
        amount_cents=999,
        cadence=Cadence.MONTHLY,
        review_status=SubscriptionReview.ACCEPTED,
        origin=Origin.MANUAL,
    )
    session.add(known)
    ingest(session, checking, monthly(BANK_NAME, 999), Source.BANK)
    ingest(session, paypal, monthly("Streamflix", 999, day=8), Source.BANK)
    assert subscriptions(session) == {("Streamflix", 999, SubscriptionReview.ACCEPTED)}


def test_paid_by_card_through_paypal_is_one_subscription(session, card, paypal):
    for m in (1, 2, 3):
        tx(session, paypal, f"2026-0{m}-10", -999, "Demo Tools")
    process_new(session, [])
    for m in (1, 2, 3):
        tx(session, card, f"2026-0{m}-11", -999, "Demo Tools", description="PAYPAL *DEMO TOOLS")
    process_new(session, [])
    run_detector(session)
    (row,) = session.scalars(select(Subscription))
    assert row.last_seen_on == date(2026, 3, 11)


# --- Money taken out of PayPal ---


def test_a_payout_to_the_bank_is_not_a_second_income(session, checking, paypal):
    paypal.last_synced_at = datetime(2026, 3, 21, tzinfo=UTC)
    tx(session, paypal, "2026-03-01", -500, "Webshop")
    earned = tx(session, paypal, "2026-03-02", 3000, "Song Shop")
    payout = tx(session, checking, "2026-03-20", 3000, "PAYPAL")
    run_matcher(session)
    run_matcher(session)
    assert spent(earned, payout) == 3000
    assert payout.is_internal_transfer and payout.transfer_account_id == paypal.id


@pytest.mark.parametrize("text", ["Withdrawal", "T0400"])
def test_a_payout_that_paypal_lists_is_no_spending_either(session, checking, paypal, text):
    earned = tx(session, paypal, "2026-03-02", 3000, "Song Shop")
    out = tx(session, paypal, "2026-03-19", -3000, "", description=text)
    payout = tx(session, checking, "2026-03-20", 3000, "PAYPAL")
    run_matcher(session)
    assert spent(earned, out, payout) == 3000


def test_a_payout_does_not_hide_a_purchase_of_the_same_amount(session, checking, paypal):
    tx(session, paypal, "2026-03-01", 3000, "Song Shop")
    purchase = tx(session, paypal, "2026-03-19", -3000, "Webshop")
    tx(session, checking, "2026-03-20", 3000, "PAYPAL")
    run_matcher(session)
    assert not purchase.is_internal_transfer


@pytest.mark.parametrize("day", ["2026-02-20", "2026-05-01"])
def test_a_payout_counts_when_the_paypal_side_is_unknown(session, checking, paypal, day):
    tx(session, paypal, "2026-03-01", -500, "Webshop")
    payout = tx(session, checking, day, 3000, "PAYPAL")
    run_matcher(session)
    assert not payout.is_internal_transfer
