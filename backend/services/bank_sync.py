"""Connects bank accounts and keeps them up to date."""

import logging
import threading
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.enums import AccountType, BudgetScope, ConnectionStatus, TrackingMode
from backend.models import Account, BankConnection, Transaction
from backend.providers.base import BankAccount, BankError, BankProvider, BankSession
from backend.services.ingest import Source, process_new, store
from backend.services.matcher import clean_iban

log = logging.getLogger(__name__)

# Late bookings may still get an earlier date, so always look back a little.
OVERLAP = timedelta(days=10)

# One sync at a time, and none during a reset.
sync_lock = threading.Lock()


def attach_session(session: Session, connection: BankConnection, bank_session: BankSession) -> None:
    """Store a fresh consent, on existing accounts where they are recognised."""
    connection.status = ConnectionStatus.ACTIVE
    connection.session_id = bank_session.session_id
    connection.consent_expires_at = bank_session.expires_at
    connection.last_error = None
    replaced = set()
    for found in bank_session.accounts:
        iban = clean_iban(found.iban) or None
        same = Account.provider_account_id == found.stable_id
        account = session.scalar(
            select(Account).where(or_(same, Account.iban == iban) if iban else same)
        )
        if account is None and _is_paypal(connection):
            account = _filled_by_hand(session)
        if account is None:
            account = _new_account(found, iban, connection)
            session.add(account)
        elif account.bank_connection_id not in (None, connection.id):
            replaced.add(account.bank_connection_id)
        account.iban = account.iban or iban
        account.provider_account_id = found.stable_id
        account.provider_uid = found.uid
        account.bank_connection_id = connection.id
        account.tracking_mode = TrackingMode.PSD2
    session.flush()
    for old_id in replaced:
        old = session.get_one(BankConnection, old_id)
        session.refresh(old)
        if not old.accounts:
            session.delete(old)
    session.flush()


def _is_paypal(connection: BankConnection) -> bool:
    return "paypal" in connection.bank_name.casefold()


def _filled_by_hand(session: Session) -> Account | None:
    """The PayPal account that so far got its transactions from files. It has no IBAN to
    recognise it by, so only when there is no doubt."""
    accounts = session.scalars(
        select(Account).where(
            Account.account_type == AccountType.PAYPAL, Account.provider_account_id.is_(None)
        )
    ).all()
    return accounts[0] if len(accounts) == 1 else None


def _new_account(found: BankAccount, iban: str | None, connection: BankConnection) -> Account:
    if _is_paypal(connection):
        return Account(
            name=connection.bank_name,  # the details can hold an email address
            account_type=AccountType.PAYPAL,
            budget_scope=BudgetScope.SOLO,
            tracking_mode=TrackingMode.PSD2,
            iban=iban,
        )
    is_savings = found.account_type == AccountType.SAVINGS
    return Account(
        name=found.label or connection.bank_name,
        account_type=found.account_type,
        budget_scope=BudgetScope.SAVINGS if is_savings else BudgetScope.SOLO,
        tracking_mode=TrackingMode.PSD2,
        iban=iban,
    )


def sync_connection(
    session: Session,
    provider: BankProvider,
    connection: BankConnection,
    now: datetime,
    psu: Mapping[str, str] | None = None,
) -> int:
    """Fetch every account of a connection. Returns the number of new transactions.

    Problems are stored on the connection for the user to see, not raised.
    """
    if connection.status != ConnectionStatus.ACTIVE:
        return 0
    connection.last_attempt_at = now
    connection.last_error = None
    if connection.consent_expires_at and connection.consent_expires_at <= now:
        connection.status = ConnectionStatus.EXPIRED
        session.commit()
        return 0

    new: list[Transaction] = []
    for account in connection.accounts:
        try:
            new += _sync_account(session, provider, account, now, psu)
        except BankError as error:
            connection.last_error = error.code
            log.warning("bank sync of connection %s failed: %s", connection.id, error.code)
            if error.consent_ended:
                connection.status = ConnectionStatus.EXPIRED
                break
    if connection.last_error is None:
        connection.last_synced_at = now
    process_new(session, new)
    session.commit()
    return len(new)


def _sync_account(
    session: Session,
    provider: BankProvider,
    account: Account,
    now: datetime,
    psu: Mapping[str, str] | None,
) -> list[Transaction]:
    since = (account.last_synced_at - OVERLAP).date() if account.last_synced_at else None
    # Transactions first: banks may limit full history to the first hour of a consent.
    rows = provider.transactions(account.provider_uid, since, psu)
    balance = provider.balance_cents(account.provider_uid, psu)
    if balance is None and account.account_type == AccountType.SAVINGS and not rows:
        account.tracking_mode = TrackingMode.SHADOW_LEDGER
    account.bank_balance_cents = balance
    account.last_synced_at = now
    return store(session, account, rows, Source.BANK)


def sync_due_connections(
    session: Session, provider: BankProvider, now: datetime, every_hours: int
) -> None:
    due = now - timedelta(hours=every_hours)
    for connection in session.scalars(
        select(BankConnection).where(
            BankConnection.status == ConnectionStatus.ACTIVE,
            or_(BankConnection.last_attempt_at.is_(None), BankConnection.last_attempt_at <= due),
        )
    ).all():
        sync_connection(session, provider, connection, now)


def disconnect(session: Session, provider: BankProvider | None, connection: BankConnection) -> None:
    """End the consent but keep accounts and transactions."""
    close_consent(provider, connection)
    for account in list(connection.accounts):
        if account.tracking_mode == TrackingMode.PSD2:
            account.tracking_mode = TrackingMode.CSV_ONLY
            if account.bank_balance_cents is not None:
                account.last_reconciled_balance_cents = account.bank_balance_cents
                account.last_reconciled_at = (account.last_synced_at or datetime.now(UTC)).date()
        account.bank_connection_id = None
        account.provider_uid = None
        account.bank_balance_cents = None
    session.delete(connection)
    session.flush()


def close_consent(provider: BankProvider | None, connection: BankConnection) -> None:
    """Best effort: the consent also ends by itself."""
    if provider is None or connection.session_id is None:
        return
    try:
        provider.close_consent(connection.session_id)
    except BankError as error:
        log.warning("could not close consent %s: %s", connection.id, error.code)
