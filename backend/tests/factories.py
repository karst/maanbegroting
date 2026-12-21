"""Small builders so tests only spell out what matters to them."""

from datetime import date

from backend.enums import AccountType, BudgetScope, TrackingMode
from backend.models import Account, Transaction


def account(session, account_type=AccountType.PERSONAL, **kwargs):
    row = Account(
        **{
            "name": str(account_type),
            "account_type": account_type,
            "budget_scope": BudgetScope.SOLO,
            "tracking_mode": TrackingMode.CSV_ONLY,
            "match_aliases": [],
            **kwargs,
        }
    )
    session.add(row)
    session.flush()
    return row


def tx(session, acc, day, cents, name="", **kwargs):
    row = Transaction(
        account=acc,
        booked_on=date.fromisoformat(day),
        amount_cents=cents,
        counterparty_name=name,
        **kwargs,
    )
    session.add(row)
    session.flush()
    return row
