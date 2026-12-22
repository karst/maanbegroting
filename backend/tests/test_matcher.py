import pytest
from sqlalchemy import select

from backend.enums import AccountType, LinkRole, LinkStatus, TrackingMode, TransferKind
from backend.models import TransferLink
from backend.services.matcher import link_manually, run_matcher, unlink
from backend.tests.factories import account, tx

CHECKING_IBAN = "NL00TEST0000000001"
JOINT_IBAN = "NL00TEST0000000002"
SAVINGS_IBAN = "NL00TEST0000000003"


@pytest.fixture
def checking(session):
    return account(session, iban=CHECKING_IBAN)


@pytest.fixture
def joint(session):
    return account(session, AccountType.JOINT, iban=JOINT_IBAN)


@pytest.fixture
def paypal(session):
    return account(session, AccountType.PAYPAL)


@pytest.fixture
def card(session):
    return account(session, AccountType.CREDIT_CARD, match_aliases=["ICS"])


def links(session):
    return session.scalars(select(TransferLink).order_by(TransferLink.id)).all()


def roles(link):
    return {member.transaction_id: member.role for member in link.members}


# --- Own accounts ---


def test_transfer_between_own_accounts_is_linked_and_internal(session, checking, joint):
    out = tx(session, checking, "2026-03-01", -50000, counterparty_iban=JOINT_IBAN)
    back = tx(session, joint, "2026-03-02", 50000, counterparty_iban=CHECKING_IBAN)
    run_matcher(session)
    (link,) = links(session)
    assert link.kind == TransferKind.OWN_ACCOUNTS
    assert link.status == LinkStatus.CONFIRMED
    assert roles(link) == {out.id: LinkRole.OUTGOING, back.id: LinkRole.INCOMING}
    assert out.is_internal_transfer and back.is_internal_transfer
    assert out.transfer_account_id == joint.id
    assert back.transfer_account_id == checking.id


def test_iban_with_spaces_and_lowercase_is_recognised(session, checking, joint):
    out = tx(session, checking, "2026-03-01", -100, counterparty_iban="nl00 test 0000 0000 02")
    run_matcher(session)
    assert out.is_internal_transfer


def test_transfer_to_shadow_savings_is_internal_without_a_counterpart(session, checking):
    savings = account(
        session,
        AccountType.SAVINGS,
        tracking_mode=TrackingMode.SHADOW_LEDGER,
        match_aliases=["H 123-45678"],
    )
    out = tx(session, checking, "2026-03-01", -20000, description="Naar spaarrekening H 123-45678")
    run_matcher(session)
    assert out.is_internal_transfer
    assert out.transfer_account_id == savings.id


def test_equal_amounts_without_other_evidence_are_only_suggested(session, checking, joint):
    out = tx(session, checking, "2026-03-01", -5000)
    back = tx(session, joint, "2026-03-01", 5000)
    run_matcher(session)
    (link,) = links(session)
    assert link.status == LinkStatus.SUGGESTED
    assert not out.is_internal_transfer and not back.is_internal_transfer


def test_payment_to_someone_elses_iban_is_not_even_suggested(session, checking, joint):
    tx(session, checking, "2026-03-01", -5000, counterparty_iban="NL00SHOP0000000009")
    tx(session, joint, "2026-03-01", 5000)
    run_matcher(session)
    assert links(session) == []


# --- PayPal ---


def test_paypal_debit_is_internal_but_the_purchase_stays_spending(session, checking, paypal):
    debit = tx(session, checking, "2026-03-05", -1299, "PayPal Europe")
    funding = tx(session, paypal, "2026-03-02", 1299, description="Bankstorting")
    purchase = tx(session, paypal, "2026-03-02", -1299, "Webshop")
    run_matcher(session)
    (link,) = links(session)
    assert roles(link) == {
        debit.id: LinkRole.OUTGOING,
        funding.id: LinkRole.INCOMING,
        purchase.id: LinkRole.COVERED,
    }
    assert debit.is_internal_transfer and funding.is_internal_transfer
    assert not purchase.is_internal_transfer


@pytest.mark.parametrize(("day", "linked"), [("2026-03-09", True), ("2026-03-10", False)])
def test_paypal_matches_up_to_four_days_apart(session, checking, paypal, day, linked):
    tx(session, paypal, "2026-03-05", -1299, "Webshop")
    debit = tx(session, checking, day, -1299, "PAYPAL")
    run_matcher(session)
    assert debit.is_internal_transfer is linked


def test_paypal_refund_is_not_mistaken_for_funding(session, checking, paypal):
    debit = tx(session, checking, "2026-03-05", -1299, "PAYPAL")
    refund = tx(session, paypal, "2026-03-05", 1299, "Webshop", description="Terugbetaling")
    run_matcher(session)
    assert not refund.is_internal_transfer
    assert not debit.is_internal_transfer


def test_two_equal_paypal_purchases_each_get_their_closest_debit(session, checking, paypal):
    first = tx(session, paypal, "2026-03-01", -999, "A")
    second = tx(session, paypal, "2026-03-04", -999, "B")
    debit_second = tx(session, checking, "2026-03-04", -999, "PAYPAL")
    debit_first = tx(session, checking, "2026-03-02", -999, "PAYPAL")
    run_matcher(session)
    pairs = {frozenset(roles(link)) for link in links(session)}
    assert pairs == {
        frozenset({first.id, debit_first.id}),
        frozenset({second.id, debit_second.id}),
    }


# --- Credit card ---


def test_card_settlement_covers_the_expenses_that_add_up_to_it(session, checking, card):
    old = tx(session, card, "2026-01-28", -700, "Before statement")
    a = tx(session, card, "2026-02-03", -2500, "Shop")
    b = tx(session, card, "2026-02-14", -4000, "Hotel")
    refund = tx(session, card, "2026-02-20", 500, "Shop refund")
    later = tx(session, card, "2026-03-01", -900, "Next statement")
    debit = tx(session, checking, "2026-03-03", -6000, "ICS")
    payment = tx(session, card, "2026-03-04", 6000, "Payment received")
    run_matcher(session)
    (link,) = links(session)
    assert link.status == LinkStatus.CONFIRMED
    assert roles(link) == {
        debit.id: LinkRole.OUTGOING,
        payment.id: LinkRole.INCOMING,
        a.id: LinkRole.COVERED,
        b.id: LinkRole.COVERED,
        refund.id: LinkRole.COVERED,
    }
    assert debit.is_internal_transfer and payment.is_internal_transfer
    assert not any(t.is_internal_transfer for t in (old, a, b, refund, later))


def test_card_settlement_without_imported_expenses_keeps_counting_as_spending(
    session, checking, card
):
    debit = tx(session, checking, "2026-03-03", -6000, "ICS")
    run_matcher(session)
    (link,) = links(session)
    assert link.status == LinkStatus.SUGGESTED
    assert not debit.is_internal_transfer


def test_suggestion_becomes_confirmed_once_the_expenses_are_imported(session, checking, card):
    debit = tx(session, checking, "2026-03-03", -6000, "ICS")
    run_matcher(session)
    tx(session, card, "2026-02-10", -6000, "Shop")
    run_matcher(session)
    (link,) = links(session)
    assert link.status == LinkStatus.CONFIRMED
    assert debit.is_internal_transfer


def test_alias_does_not_match_inside_another_word(session, checking, card):
    tx(session, checking, "2026-03-03", -6000, "Basics Store")
    run_matcher(session)
    assert links(session) == []


# --- Running again, unlinking and linking by hand ---


def test_running_twice_does_not_duplicate_links(session, checking, joint):
    tx(session, checking, "2026-03-01", -100, counterparty_iban=JOINT_IBAN)
    tx(session, joint, "2026-03-01", 100, counterparty_iban=CHECKING_IBAN)
    run_matcher(session)
    run_matcher(session)
    assert len(links(session)) == 1


def test_unlinked_transactions_count_again_and_are_not_relinked(session, checking, joint):
    out = tx(session, checking, "2026-03-01", -100, counterparty_iban=JOINT_IBAN)
    back = tx(session, joint, "2026-03-01", 100, counterparty_iban=CHECKING_IBAN)
    run_matcher(session)
    unlink(session, links(session)[0])
    run_matcher(session)
    assert not out.is_internal_transfer and not back.is_internal_transfer
    assert out.transfer_account_id is None
    assert [link.status for link in links(session)] == [LinkStatus.REJECTED]


def test_manual_link_marks_both_sides_and_survives_a_rerun(session, checking, joint):
    out = tx(session, checking, "2026-03-01", -100, "unclear")
    back = tx(session, joint, "2026-03-20", 100, "unclear")
    link_manually(
        session,
        TransferKind.OWN_ACCOUNTS,
        {out: LinkRole.OUTGOING, back: LinkRole.INCOMING},
    )
    run_matcher(session)
    assert out.is_internal_transfer and back.is_internal_transfer
    assert out.transfer_account_id == joint.id


def test_manual_link_refuses_a_transaction_that_is_already_linked(session, checking, joint):
    out = tx(session, checking, "2026-03-01", -100, counterparty_iban=JOINT_IBAN)
    run_matcher(session)
    with pytest.raises(ValueError, match="already linked"):
        link_manually(session, TransferKind.OWN_ACCOUNTS, {out: LinkRole.OUTGOING})


@pytest.mark.parametrize("alias", ["H 123-45678", "H12345678", "h 123 45678"])
@pytest.mark.parametrize("printed", ["H12345678", "H 123-45678", "H 123.45678"])
def test_account_number_matches_however_it_is_written(session, checking, alias, printed):
    savings = account(session, AccountType.SAVINGS, iban=SAVINGS_IBAN, match_aliases=[alias])
    out = tx(session, checking, "2026-03-01", -100, f"Oranje spaarrekening {printed}")
    run_matcher(session)
    assert out.is_internal_transfer and out.transfer_account_id == savings.id


@pytest.mark.parametrize("printed", ["H123456789", "XH12345678", "H12345679"])
def test_longer_or_different_account_numbers_do_not_match(session, checking, printed):
    account(session, AccountType.SAVINGS, match_aliases=["H 123-45678"])
    out = tx(session, checking, "2026-03-01", -100, f"Oranje spaarrekening {printed}")
    run_matcher(session)
    assert not out.is_internal_transfer
