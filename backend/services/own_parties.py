"""Own accounts that are not in the app, such as savings at another bank.

Money to and from them is not income or spending. Only the user can say which these are;
the app at most asks, because hiding real income or spending silently would be worse.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import (
    AccountType,
    BudgetScope,
    GroupKind,
    LinkRole,
    LinkStatus,
    TrackingMode,
)
from backend.models import (
    Account,
    OwnParty,
    Subscription,
    Transaction,
    TransferLink,
    TransferLinkMember,
)
from backend.services.ledger import balance
from backend.services.matcher import (
    BANK_TYPES,
    account_number,
    clean_iban,
    party_key,
    run_matcher,
    unlink,
)
from backend.services.subscription_detector import run_detector

LOOK_BACK = timedelta(days=200)
NOTABLE_CENTS = 10000
MAX_SUGGESTIONS = 5
_SAVINGS = re.compile(r"spaarrekening|savings account", re.I)
# An account number inside a name, such as V 123-45678.
_NUMBER = re.compile(r"\b(?:[A-Z][\s.\-]?)?\d(?:[\s.\-]?\d){6,}\b")
_SCOPES = {
    AccountType.SAVINGS: BudgetScope.SAVINGS,
    AccountType.PERSONAL: BudgetScope.SOLO,
    AccountType.JOINT: BudgetScope.SHARED,
}


@dataclass
class Suggestion:
    name: str
    in_cents: int
    out_cents: int
    transaction_id: int


def own_parties(session: Session) -> list[OwnParty]:
    return list(
        session.scalars(
            select(OwnParty)
            .where(OwnParty.is_own.is_(True), OwnParty.account_id.is_(None))
            .order_by(OwnParty.name, OwnParty.id)
        )
    )


def answer(session: Session, transaction: Transaction, is_own: bool) -> int:
    """Remember whether the other side of this transaction is the user's own account.
    Returns how many transactions it is about."""
    key = party_key(transaction)
    same = [t for t in session.scalars(select(Transaction)) if party_key(t) == key]
    party = session.scalar(select(OwnParty).where(OwnParty.key == key))
    if party is None:
        party = OwnParty(
            key=key,
            name=transaction.counterparty_name or transaction.description,
            iban=clean_iban(transaction.counterparty_iban) or None,
        )
        session.add(party)
    party.is_own = is_own
    session.flush()
    if is_own:
        # An earlier "no" to these transfers no longer holds.
        for link in _links(session, same):
            if link.status == LinkStatus.REJECTED:
                session.delete(link)
        session.flush()
        # A transfer to an own account is not a recurring cost, whatever its rhythm.
        ids = {t.subscription_id for t in same if t.subscription_id}
        for t in same:
            t.subscription_id = None
        session.flush()
        for subscription in session.scalars(select(Subscription).where(Subscription.id.in_(ids))):
            others = select(Transaction.id).where(Transaction.subscription_id == subscription.id)
            if session.scalar(others) is None:
                session.delete(subscription)
        session.flush()
    run_matcher(session)
    return len(same)


def forget(session: Session, party: OwnParty) -> None:
    """The money counts again."""
    same = [t for t in session.scalars(select(Transaction)) if party_key(t) == party.key]
    session.delete(party)
    for link in _links(session, same):
        alone = len(link.members) == 1 and link.transfer_account_id is None
        if alone:
            unlink(session, link)
            session.delete(link)
    session.flush()
    run_matcher(session)
    run_detector(session)


def add_account(
    session: Session,
    party: OwnParty,
    name: str,
    account_type: AccountType,
    balance_cents: int,
    today: date,
) -> Account:
    """Bring it into the app, with everything that ever moved to and from it."""
    number = _NUMBER.search(party.name)
    is_savings = account_type == AccountType.SAVINGS
    account = Account(
        name=name,
        account_type=account_type,
        budget_scope=_SCOPES[account_type],
        # Savings follow from the transfers; for a payment account only its own CSV tells.
        tracking_mode=TrackingMode.SHADOW_LEDGER if is_savings else TrackingMode.CSV_ONLY,
        iban=party.iban,
        match_aliases=[account_number(number.group())] if number and not party.iban else [],
        opening_balance_cents=0,
    )
    session.add(account)
    session.flush()
    same = [t for t in session.scalars(select(Transaction)) if party_key(t) == party.key]
    for link in _links(session, same):
        # What the user unlinked by hand stays unlinked.
        alone = len(link.members) == 1 and link.transfer_account_id is None
        if alone and link.status == LinkStatus.CONFIRMED:
            unlink(session, link)
            session.delete(link)
    party.account_id = account.id
    session.flush()
    run_matcher(session)
    if is_savings:
        account.opening_balance_cents = balance_cents - balance(session, account)
    else:
        account.last_reconciled_balance_cents = balance_cents
        account.last_reconciled_at = today
    session.flush()
    return account


def _links(session: Session, transactions: list[Transaction]) -> list[TransferLink]:
    members = select(TransferLinkMember.link_id).where(
        TransferLinkMember.transaction_id.in_([t.id for t in transactions]),
        TransferLinkMember.role != LinkRole.COVERED,
    )
    return list(session.scalars(select(TransferLink).where(TransferLink.id.in_(members))))


def suggestions(session: Session, today: date) -> list[Suggestion]:
    """Parties that look like an own account: named so, or with real money both ways."""
    answered = set(session.scalars(select(OwnParty.key)))
    parties: dict[str, list[Transaction]] = defaultdict(list)
    for t in session.scalars(
        select(Transaction)
        .where(
            Transaction.booked_on >= today - LOOK_BACK,
            Transaction.is_internal_transfer.is_(False),
        )
        .order_by(Transaction.booked_on, Transaction.id)
    ):
        if t.account.account_type in BANK_TYPES and (key := party_key(t)):
            parties[key].append(t)
    found = []
    for key, transactions in parties.items():
        # Someone who gave it a category for spending knows it is a shop.
        is_shop = any(
            t.category and t.category.group.kind != GroupKind.INCOME for t in transactions
        )
        if key in answered or is_shop:
            continue
        came_in = sum(t.amount_cents for t in transactions if t.amount_cents > 0)
        went_out = -sum(t.amount_cents for t in transactions if t.amount_cents < 0)
        latest = transactions[-1]
        is_savings = _SAVINGS.search(f"{latest.counterparty_name} {latest.description}")
        if is_savings or min(came_in, went_out) >= NOTABLE_CENTS:
            found.append(
                Suggestion(
                    latest.counterparty_name or latest.description, came_in, went_out, latest.id
                )
            )
    found.sort(key=lambda s: -(s.in_cents + s.out_cents))
    return found[:MAX_SUGGESTIONS]
