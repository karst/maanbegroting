from datetime import date

from backend.enums import AccountType, DiffKind, TrackingMode
from backend.services.ledger import balance, reconcile
from backend.tests.factories import account, tx


def shadow(session, **kwargs):
    return account(session, AccountType.SAVINGS, tracking_mode=TrackingMode.SHADOW_LEDGER, **kwargs)


def test_shadow_balance_follows_transfers_seen_on_the_other_account(session):
    checking, savings = account(session), shadow(session, opening_balance_cents=100000)
    move = dict(is_internal_transfer=True, transfer_account_id=savings.id)
    tx(session, checking, "2026-01-05", -20000, **move)
    tx(session, checking, "2026-01-09", 5000, **move)
    tx(session, checking, "2026-01-10", -999)
    assert balance(session, savings) == 115000


def test_reconciling_sets_a_new_starting_point_and_stores_the_difference(session):
    checking, savings = account(session), shadow(session, opening_balance_cents=100000)
    move = dict(is_internal_transfer=True, transfer_account_id=savings.id)
    tx(session, checking, "2026-01-05", -20000, **move)
    tx(session, checking, "2026-02-05", -1000, **move)
    row = reconcile(session, savings, 120150, date(2026, 1, 31), DiffKind.INTEREST)
    assert (row.expected_balance_cents, row.diff_cents) == (120000, 150)
    assert balance(session, savings) == 121150  # only the February transfer is added


def test_other_accounts_use_their_own_transactions_or_the_banks_balance(session):
    csv = account(session, opening_balance_cents=1000)
    tx(session, csv, "2026-01-05", -300)
    assert balance(session, csv) == 700
    bank = account(session, tracking_mode=TrackingMode.PSD2, bank_balance_cents=4242)
    tx(session, bank, "2026-01-05", -300)
    assert balance(session, bank) == 4242
