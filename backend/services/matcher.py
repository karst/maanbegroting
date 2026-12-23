"""Finds money that only moved between the user's own accounts.

Three stages, most specific first: credit card settlements, PayPal, own accounts.
A confirmed link sets `is_internal_transfer` on the movement itself, so it drops out
of the budget. The purchases it paid for (role `covered`) keep counting as spending.

When the evidence is thin the link is only `suggested` and nothing leaves the budget:
counting something twice is visible to the user, silently hiding spending is not.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import AccountType, LinkRole, LinkStatus, Origin, TransferKind
from backend.models import Account, OwnParty, Transaction, TransferLink, TransferLinkMember

MATCH_WINDOW = timedelta(days=4)
STATEMENT_MAX_SPAN = timedelta(days=35)
STATEMENT_MAX_AGE = timedelta(days=75)

BANK_TYPES = {AccountType.PERSONAL, AccountType.JOINT}
OWN_TYPES = BANK_TYPES | {AccountType.SAVINGS}

_PAYPAL_FUNDING = re.compile(
    r"bankstorting|\bstorting|opwaardering|bank deposit|general card deposit|\bfunding", re.I
)
_REFUND = re.compile(r"terugbetaling|terugstorting|restitutie|refund|reversal", re.I)
_OWN_BANK = re.compile(r"paypal|\bbank\b", re.I)
CARD_CHARGE = re.compile(r"\bING\s+credit\s?card\b", re.I)
_PAYPAL_WITHDRAWAL = re.compile(r"\bopname|withdraw|overboeking naar bank|transfer to bank", re.I)


@dataclass
class Proposal:
    kind: TransferKind
    status: LinkStatus
    roles: dict[Transaction, LinkRole] = field(default_factory=dict)
    # Needed when the other side has no transaction to point at.
    other_account: Account | None = None


def run_matcher(session: Session) -> list[TransferLink]:
    """Link everything that is not linked yet. Safe to run after every import."""
    # Suggestions are recomputed, because new imports can confirm or refute them.
    for link in session.scalars(
        select(TransferLink).where(
            TransferLink.status == LinkStatus.SUGGESTED, TransferLink.origin == Origin.DETECTED
        )
    ):
        session.delete(link)
    # Money put into PayPal is linked before the bank has booked it: look again.
    for link in session.scalars(
        select(TransferLink).where(
            TransferLink.kind == TransferKind.PAYPAL,
            TransferLink.status == LinkStatus.CONFIRMED,
            TransferLink.origin == Origin.DETECTED,
        )
    ).all():
        if len(link.members) == 1:
            unlink(session, link)
            session.delete(link)
    session.flush()

    accounts = session.scalars(select(Account)).all()
    transactions = session.scalars(
        select(Transaction).order_by(Transaction.booked_on, Transaction.id)
    ).all()
    # A card purchase through PayPal is on both. The one on the card counts, because it also
    # belongs to a statement; that link and this one do not exclude each other.
    cards = {a.id for a in accounts if a.account_type == AccountType.CREDIT_CARD}
    charges = {
        t.id: t
        for t in transactions
        if t.account_id in cards and t.amount_cents < 0 and "paypal" in _text(t).casefold()
    }

    # A transaction that moved in a confirmed link is done. One the user has unlinked is
    # left to the user. Covered purchases of a rejected link are free to match again.
    taken: set[int] = set()
    for member, status, kind in session.execute(
        select(TransferLinkMember, TransferLink.status, TransferLink.kind).join(
            TransferLinkMember.link
        )
    ):
        if kind == TransferKind.PAYPAL and member.transaction_id in charges:
            del charges[member.transaction_id]
        elif member.role != LinkRole.COVERED or status != LinkStatus.REJECTED:
            taken.add(member.transaction_id)

    free = [t for t in transactions if t.id not in taken]
    own = {
        key: account_id
        for key, account_id in session.execute(
            select(OwnParty.key, OwnParty.account_id).where(OwnParty.is_own.is_(True))
        )
    }
    proposals = find_proposals(
        free, accounts, own, list(charges.values()), _paypal_history(transactions, accounts)
    )
    links = [_store(session, p, Origin.DETECTED) for p in proposals]
    session.flush()
    return links


def find_proposals(
    transactions: Iterable[Transaction],
    accounts: Iterable[Account],
    own_parties: Mapping[str, int | None] | None = None,
    card_charges: Sequence[Transaction] = (),
    wallets: Mapping[int, tuple[date, date]] | None = None,
) -> list[Proposal]:
    """Pure matching logic; nothing is stored. `own_parties` has the account of each party,
    or None when that is not in the app. `card_charges` were paid through PayPal.
    `wallets` has the first and last day that each PayPal account is known for."""
    matcher = _Matcher(list(transactions), list(accounts), own_parties or {})
    matcher.match_credit_cards()
    matcher.match_paypal(card_charges, wallets or {})
    matcher.match_own_accounts()
    return matcher.proposals


def _paypal_history(
    transactions: Iterable[Transaction], accounts: Iterable[Account]
) -> dict[int, tuple[date, date]]:
    synced = {
        a.id: a.last_synced_at.date() if a.last_synced_at else date.min
        for a in accounts
        if a.account_type == AccountType.PAYPAL
    }
    days = defaultdict(list)
    for t in transactions:
        if t.account_id in synced:
            days[t.account_id].append(t.booked_on)
    return {i: (min(found), max(*found, synced[i])) for i, found in days.items()}


def unlink(session: Session, link: TransferLink) -> None:
    """Undo a link. It is kept as rejected so the matcher does not bring it back."""
    if link.status == LinkStatus.CONFIRMED:
        for member in link.members:
            if member.role != LinkRole.COVERED:
                # Paying off a credit card is never income on that card.
                member.transaction.is_internal_transfer = (
                    link.kind == TransferKind.CREDIT_CARD and member.role == LinkRole.INCOMING
                )
                member.transaction.transfer_account_id = None
    link.status = LinkStatus.REJECTED
    session.flush()


def link_manually(
    session: Session, kind: TransferKind, roles: Mapping[Transaction, LinkRole]
) -> TransferLink:
    if all(role == LinkRole.COVERED for role in roles.values()):
        raise ValueError("a link needs an outgoing or incoming transaction")
    _refuse_linked(session, [t.id for t in roles])
    link = _store(session, Proposal(kind, LinkStatus.CONFIRMED, dict(roles)), Origin.MANUAL)
    session.flush()
    return link


def confirm_link(session: Session, link: TransferLink) -> None:
    """Accept a suggestion."""
    if link.status != LinkStatus.SUGGESTED:
        raise ValueError("link is not a suggestion")
    _refuse_linked(session, [member.transaction_id for member in link.members])
    link.status = LinkStatus.CONFIRMED
    _mark_internal(link)
    session.flush()


def forget_account(session: Session, account: Account) -> None:
    """Undo every link with an account that is about to be deleted, so that money that
    went there counts again. The matcher may link the rest anew."""
    for link in session.scalars(select(TransferLink)).all():
        touches = link.transfer_account_id == account.id or any(
            member.transaction.account_id == account.id for member in link.members
        )
        if touches:
            unlink(session, link)
            session.delete(link)
    session.flush()


def _refuse_linked(session: Session, transaction_ids: list[int]) -> None:
    already = session.scalars(
        select(TransferLinkMember)
        .join(TransferLinkMember.link)
        .where(
            TransferLinkMember.transaction_id.in_(transaction_ids),
            TransferLink.status == LinkStatus.CONFIRMED,
        )
    ).first()
    if already:
        raise ValueError(f"transaction {already.transaction_id} is already linked")


def _store(session: Session, proposal: Proposal, origin: Origin) -> TransferLink:
    link = TransferLink(
        kind=proposal.kind,
        status=proposal.status,
        origin=origin,
        transfer_account_id=proposal.other_account.id if proposal.other_account else None,
        members=[
            TransferLinkMember(transaction=t, role=role) for t, role in proposal.roles.items()
        ],
    )
    session.add(link)
    if proposal.status == LinkStatus.CONFIRMED:
        _mark_internal(link)
    return link


def _mark_internal(link: TransferLink) -> None:
    by_role = {member.role: member.transaction for member in link.members}
    opposite = {LinkRole.OUTGOING: LinkRole.INCOMING, LinkRole.INCOMING: LinkRole.OUTGOING}
    for member in link.members:
        if member.role == LinkRole.COVERED:
            continue
        counterpart = by_role.get(opposite[member.role])
        member.transaction.is_internal_transfer = True
        member.transaction.transfer_account_id = (
            counterpart.account_id if counterpart else link.transfer_account_id
        )


def clean_iban(iban: str | None) -> str:
    return re.sub(r"\s", "", iban or "").upper()


def party_key(transaction: Transaction) -> str:
    """Who is on the other side: an account when it is known, or else a name."""
    if iban := clean_iban(transaction.counterparty_iban):
        return f"iban:{iban}"
    name = " ".join((transaction.counterparty_name or transaction.description).casefold().split())
    return f"name:{name[:255]}" if name else ""


def account_number(text: str | None) -> str:
    """An IBAN or account number without its spaces, dashes and dots."""
    return re.sub(r"[\s.\-]", "", text or "").upper()


def _alias_pattern(alias: str) -> re.Pattern[str]:
    if re.search(r"\d", alias):
        # Banks print one number in several ways: V 123-45678 is also V12345678.
        body = r"[\s.\-]?".join(map(re.escape, account_number(alias)))
    else:
        body = re.escape(alias.strip())
    return re.compile(rf"(?<!\w){body}(?!\w)", re.I)


def _text(transaction: Transaction) -> str:
    return f"{transaction.counterparty_name} {transaction.description}"


def _is_deposit(transaction: Transaction, spent_on: set[tuple]) -> bool:
    """Money put into PayPal, by its text or else because it exactly pays for a purchase."""
    text = _text(transaction)
    if _REFUND.search(text):
        return False
    if _PAYPAL_FUNDING.search(text):
        return True
    if _from_someone(transaction):
        return False
    return (transaction.account_id, transaction.booked_on, transaction.amount_cents) in spent_on


def _from_someone(transaction: Transaction) -> bool:
    """Whether PayPal names another party, and not just the bank or itself. Without a name,
    the first line of the description was used instead."""
    name = transaction.counterparty_name.strip()
    is_name = name and not transaction.description.startswith(name)
    return bool(is_name and not _OWN_BANK.search(name))


class _Matcher:
    def __init__(
        self,
        transactions: list[Transaction],
        accounts: list[Account],
        own_parties: Mapping[str, int | None],
    ):
        self._own_parties = own_parties
        self.proposals: list[Proposal] = []
        self._used: set[int] = set()
        self._transactions = transactions
        self._account = {a.id: a for a in accounts}
        self._by_iban = {clean_iban(a.iban): a for a in accounts if a.iban}
        # Whole words only: the alias "ICS" must not match "Basics".
        self._aliases = [
            (_alias_pattern(alias), account)
            for account in accounts
            for alias in account.match_aliases
            if account_number(alias)
        ]

    # --- Stages ---

    def match_credit_cards(self) -> None:
        settlements = [
            (t, card)
            for t in self._free(BANK_TYPES, sign=-1)
            if (card := self._named_account(t)) and card.account_type == AccountType.CREDIT_CARD
        ]
        payments = self._pair_up(
            [t for t, _ in settlements],
            self._free({AccountType.CREDIT_CARD}, sign=1),
            lambda debit, credit: self._named_account(debit).id == credit.account_id,
        )
        self._used.update(credit.id for credit in payments.values())

        for debit, card in settlements:
            roles = {debit: LinkRole.OUTGOING}
            if credit := payments.get(debit):
                roles[credit] = LinkRole.INCOMING
            expenses = self._statement(debit, card)
            roles.update(dict.fromkeys(expenses, LinkRole.COVERED))
            if not expenses and CARD_CHARGE.search(_text(debit)):
                continue  # the app asks for its statement instead
            status = LinkStatus.CONFIRMED if expenses else LinkStatus.SUGGESTED
            self._propose(Proposal(TransferKind.CREDIT_CARD, status, roles, card))

    def match_paypal(
        self, card_charges: Sequence[Transaction], wallets: Mapping[int, tuple[date, date]]
    ) -> None:
        paypal = self._free({AccountType.PAYPAL})
        withdrawals = [
            t for t in paypal if t.amount_cents < 0 and _PAYPAL_WITHDRAWAL.search(_text(t))
        ]
        purchases = [t for t in paypal if t.amount_cents < 0 and t not in withdrawals]
        spent_on = {(t.account_id, t.booked_on, -t.amount_cents) for t in purchases}
        funding = [t for t in paypal if t.amount_cents > 0 and _is_deposit(t, spent_on)]

        def mentions_paypal(transaction: Transaction) -> bool:
            return "paypal" in _text(transaction).casefold()

        debits = [t for t in self._free(BANK_TYPES, sign=-1) if mentions_paypal(t)]
        funded = self._pair_up(debits, funding)
        bought = self._pair_up(debits, purchases)
        for debit in debits:
            if debit not in funded and debit not in bought:
                continue  # PayPal side not imported: keep counting the bank debit
            roles = {debit: LinkRole.OUTGOING}
            if debit in funded:
                roles[funded[debit]] = LinkRole.INCOMING
            if debit in bought:
                roles[bought[debit]] = LinkRole.COVERED
            wallet = self._account[(funded.get(debit) or bought[debit]).account_id]
            self._propose(Proposal(TransferKind.PAYPAL, LinkStatus.CONFIRMED, roles, wallet))

        left = [t for t in purchases if t not in bought.values()]
        for purchase, charge in self._pair_up(left, list(card_charges)).items():
            roles = {purchase: LinkRole.OUTGOING, charge: LinkRole.COVERED}
            card = self._account[charge.account_id]
            self._propose(Proposal(TransferKind.PAYPAL, LinkStatus.CONFIRMED, roles, card))

        credits = [t for t in self._free(BANK_TYPES, sign=1) if mentions_paypal(t)]
        paid_out = self._pair_up(withdrawals, credits)
        # PayPal does not always say in words that money went to the bank.
        unnamed = [t for t in left if t.id not in self._used and not _from_someone(t)]
        rest = [t for t in credits if t not in paid_out.values()]
        paid_out |= self._pair_up(unnamed, rest)
        for withdrawal, credit in paid_out.items():
            roles = {withdrawal: LinkRole.OUTGOING, credit: LinkRole.INCOMING}
            self._propose(Proposal(TransferKind.PAYPAL, LinkStatus.CONFIRMED, roles))

        # Or it does not list it at all. What came in at PayPal has been counted there.
        for credit in credits:
            wallet = next(
                (
                    self._account[i]
                    for i, (first, last) in wallets.items()
                    if first <= credit.booked_on <= last + MATCH_WINDOW
                ),
                None,
            )
            is_paypal = "paypal" in credit.counterparty_name.casefold()
            if wallet and is_paypal and credit.id not in self._used:
                roles = {credit: LinkRole.INCOMING}
                self._propose(Proposal(TransferKind.PAYPAL, LinkStatus.CONFIRMED, roles, wallet))

        # The other side may still be on its way, but this is never income or spending.
        for own, role in ((funding, LinkRole.INCOMING), (withdrawals, LinkRole.OUTGOING)):
            for t in own:
                if t.id not in self._used:
                    self._propose(Proposal(TransferKind.PAYPAL, LinkStatus.CONFIRMED, {t: role}))

    def match_own_accounts(self) -> None:
        def other_side(transaction: Transaction) -> Account | None:
            named = self._named_account(transaction)
            is_own = named and named.account_type in OWN_TYPES
            return named if is_own and named.id != transaction.account_id else None

        def proven(debit: Transaction, credit: Transaction) -> bool:
            to, origin = other_side(debit), other_side(credit)
            if to and to.id != credit.account_id or origin and origin.id != debit.account_id:
                return False
            return bool(to or origin) and debit.account_id != credit.account_id

        def plausible(debit: Transaction, credit: Transaction) -> bool:
            unnamed = not any(
                t.counterparty_iban or self._named_account(t) for t in (debit, credit)
            )
            return unnamed and debit.account_id != credit.account_id

        def link_pairs(status: LinkStatus, compatible) -> None:
            pairs = self._pair_up(
                self._free(OWN_TYPES, sign=-1), self._free(OWN_TYPES, sign=1), compatible
            )
            for debit, credit in pairs.items():
                roles = {debit: LinkRole.OUTGOING, credit: LinkRole.INCOMING}
                self._propose(Proposal(TransferKind.OWN_ACCOUNTS, status, roles))

        link_pairs(LinkStatus.CONFIRMED, proven)

        # Named, but the other side has no transaction: a shadow-ledger savings account,
        # or an account that has not been imported yet.
        for transaction in self._free(OWN_TYPES):
            if account := other_side(transaction):
                role = LinkRole.OUTGOING if transaction.amount_cents < 0 else LinkRole.INCOMING
                self._propose(
                    Proposal(
                        TransferKind.OWN_ACCOUNTS,
                        LinkStatus.CONFIRMED,
                        {transaction: role},
                        account,
                    )
                )

        # Own accounts that are not in the app, because the user said so.
        for transaction in self._free(OWN_TYPES):
            if party_key(transaction) in self._own_parties:
                role = LinkRole.OUTGOING if transaction.amount_cents < 0 else LinkRole.INCOMING
                self._propose(
                    Proposal(TransferKind.OWN_ACCOUNTS, LinkStatus.CONFIRMED, {transaction: role})
                )

        link_pairs(LinkStatus.SUGGESTED, plausible)

    # --- Helpers ---

    def _propose(self, proposal: Proposal) -> None:
        self.proposals.append(proposal)
        self._used.update(t.id for t in proposal.roles)

    def _free(self, types: set[AccountType], sign: int = 0) -> list[Transaction]:
        return [
            t
            for t in self._transactions
            if t.id not in self._used
            and self._account[t.account_id].account_type in types
            and (t.amount_cents * sign > 0 if sign else t.amount_cents != 0)
        ]

    def _named_account(self, transaction: Transaction) -> Account | None:
        """The own account a transaction refers to by IBAN or alias, or as the user said."""
        if iban := clean_iban(transaction.counterparty_iban):
            if account := self._by_iban.get(iban):
                return account
        text = _text(transaction)
        named = next((account for alias, account in self._aliases if alias.search(text)), None)
        return named or self._account.get(self._own_parties.get(party_key(transaction)))

    @staticmethod
    def _pair_up(
        left: list[Transaction],
        right: list[Transaction],
        compatible: Callable[[Transaction, Transaction], bool] = lambda a, b: True,
    ) -> dict[Transaction, Transaction]:
        """Pair equal absolute amounts within the window, closest dates first."""
        by_amount = defaultdict(list)
        for candidate in right:
            by_amount[abs(candidate.amount_cents)].append(candidate)
        options = [
            (abs(a.booked_on - b.booked_on), a.id, b.id, a, b)
            for a in left
            for b in by_amount[abs(a.amount_cents)]
            if abs(a.booked_on - b.booked_on) <= MATCH_WINDOW and compatible(a, b)
        ]
        pairs: dict[Transaction, Transaction] = {}
        paired_right: set[int] = set()
        for *_, a, b in sorted(options, key=lambda option: option[:3]):
            if a not in pairs and b.id not in paired_right:
                pairs[a] = b
                paired_right.add(b.id)
        return pairs

    def _statement(self, debit: Transaction, card: Account) -> list[Transaction]:
        """The consecutive card transactions that add up to exactly this settlement.

        If several runs fit, the oldest wins, because statements are settled in order.
        """
        expenses = [
            t
            for t in self._free({AccountType.CREDIT_CARD})
            if t.account_id == card.id
            and debit.booked_on - STATEMENT_MAX_AGE <= t.booked_on <= debit.booked_on
        ]
        for start, first in enumerate(expenses):
            total, best = 0, []
            for end in range(start, len(expenses)):
                if expenses[end].booked_on - first.booked_on > STATEMENT_MAX_SPAN:
                    break
                total += expenses[end].amount_cents
                if total == debit.amount_cents:
                    best = expenses[start : end + 1]
            if best:
                return best
        return []
