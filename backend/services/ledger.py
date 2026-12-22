"""Account balances, including savings accounts the bank gives no data for."""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.enums import AccountType, DiffKind, TrackingMode
from backend.models import Account, AccountReconciliation, Transaction


def balance(session: Session, account: Account, until: date | None = None) -> int:
    """Expected balance in cents, at the end of `until` or by the latest data."""
    if (
        account.tracking_mode == TrackingMode.PSD2
        and account.bank_balance_cents is not None
        and until is None
    ):
        return account.bank_balance_cents

    if account.last_reconciled_balance_cents is not None:
        start, since = account.last_reconciled_balance_cents, account.last_reconciled_at
    else:
        start, since = account.opening_balance_cents, None

    if account.tracking_mode == TrackingMode.SHADOW_LEDGER:
        # What left another own account arrived here, and the other way round.
        change = select(-func.sum(Transaction.amount_cents)).where(
            Transaction.transfer_account_id == account.id,
            Transaction.is_internal_transfer.is_(True),
        )
    else:
        change = select(func.sum(Transaction.amount_cents)).where(
            Transaction.account_id == account.id
        )
    if since:
        change = change.where(Transaction.booked_on > since)
    if until:
        change = change.where(Transaction.booked_on <= until)
    return start + (session.scalar(change) or 0)


def usual_main_accounts(session: Session) -> dict[int, int]:
    """Per savings account the payment account it exchanges money with most often."""
    rows = session.execute(
        select(Transaction.transfer_account_id, Transaction.account_id)
        .join(Account, Account.id == Transaction.account_id)
        .where(
            Transaction.transfer_account_id.is_not(None),
            Transaction.is_internal_transfer.is_(True),
            Account.account_type.in_([AccountType.PERSONAL, AccountType.JOINT]),
        )
        .group_by(Transaction.transfer_account_id, Transaction.account_id)
        .order_by(func.count(), Transaction.account_id.desc())
    )
    return {savings: main for savings, main in rows}  # the last one wins


def reconcile(
    session: Session,
    account: Account,
    actual_balance_cents: int,
    on: date,
    diff_kind: DiffKind | None = None,
    note: str | None = None,
) -> AccountReconciliation:
    """Record the real balance. The difference is stored, never booked as income."""
    if account.last_reconciled_at and on < account.last_reconciled_at:
        raise ValueError("before_last_reconciliation")
    expected = balance(session, account, until=on)
    row = AccountReconciliation(
        account_id=account.id,
        reconciled_at=on,
        expected_balance_cents=expected,
        actual_balance_cents=actual_balance_cents,
        diff_cents=actual_balance_cents - expected,
        diff_kind=diff_kind,
        note=note,
    )
    session.add(row)
    account.last_reconciled_balance_cents = actual_balance_cents
    account.last_reconciled_at = on
    session.flush()
    return row
