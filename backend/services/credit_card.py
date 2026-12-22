"""Credit card statements: what the monthly charge on the bank account was spent on.

The bank only shows one charge a month. Its statement holds the separate purchases, which
then count in the month and category they belong to, while the charge itself no longer does.
Written for the statements of ING credit cards.
"""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import median_low

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.enums import (
    AccountType,
    BudgetScope,
    LinkRole,
    LinkStatus,
    TrackingMode,
    TransferKind,
)
from backend.models import (
    Account,
    CardStatement,
    Transaction,
    TransferLink,
    TransferLinkMember,
)
from backend.money import parse_cents
from backend.services.matcher import (
    BANK_TYPES,
    CARD_CHARGE,
    account_number,
    link_manually,
    unlink,
)
from backend.services.subscription_detector import add_months

# What is usual at ING, until a statement of the card itself says otherwise.
LAST_DAY = 3  # a period runs up to and including this day
CHARGE_DAY = 5
# Between the overview and the final statement a purchase can still move a few days.
MOVED = timedelta(days=7)
CHARGE_EARLY, CHARGE_LATE = timedelta(days=3), timedelta(days=7)
RECENT = timedelta(days=75)


class StatementError(ValueError):
    pass


# --- Reading a statement ----------------------------------------------------


@dataclass(frozen=True)
class Entry:
    booked_on: date
    name: str
    amount_cents: int
    description: str
    is_repayment: bool


@dataclass
class Statement:
    agreement: str | None
    period_start: date
    period_end: date
    charged_on: date | None = None
    charged_cents: int | None = None
    entries: list[Entry] = field(default_factory=list)

    @property
    def is_final(self) -> bool:
        return self.charged_on is not None

    @property
    def spent_cents(self) -> int:
        return -sum(e.amount_cents for e in self.entries if not e.is_repayment)


_DAY = r"\d{2}-\d{2}-\d{4}"
_SUM = r"\d[\d.]*,\d{2}"
_ENTRY = re.compile(
    rf"^\s*({_DAY})\s+(\S.*?)\s+([A-Z][a-z]+)\s+([+-])\s?({_SUM})\s*$", re.MULTILINE
)
_PERIOD = re.compile(rf"({_DAY})\s+t/m\s+({_DAY})")
_CHARGE = re.compile(rf"Op\s+({_DAY})\s+schrijven\s+wij\s+€?\s*({_SUM})\s+af", re.I)
_AGREEMENT = re.compile(r"Overeenkomstnummer\s+(\d{4}\s?\d{4}\s?\d{4})\b", re.I)
# Label and amount below each other, or both labels first.
_TOTALS = re.compile(
    rf"Totaal bij \(EUR\)\s+({_SUM})\s+Totaal af \(EUR\)\s+({_SUM})"
    rf"|Totaal bij \(EUR\)\s+Totaal af \(EUR\)\s+({_SUM})\s+({_SUM})",
    re.I,
)
_DETAIL = re.compile(r"^\s*(?:Transactiedatum|Bedrag|Koers|Koersopslag \(EUR\)):\s*\S.*$", re.M)


def looks_like_statement(text: str) -> bool:
    return bool(
        re.search(r"afschrift.*credit\s?card", text, re.I) and re.search(r"geboekt op", text, re.I)
    )


def parse_statement(text: str) -> Statement:
    """Refuses a statement that does not add up, so a missed line never goes unnoticed."""
    found = list(_ENTRY.finditer(text))
    if not looks_like_statement(text) or not found:
        raise StatementError("not_a_card_statement")
    entries = []
    for match, following in zip(found, [*found[1:], None], strict=True):
        after = text[match.end() : following.start() if following else len(text)]
        original = match[2].strip()
        cents = parse_cents(match[5]) * (1 if match[4] == "+" else -1)
        details = [line.group().strip() for line in _DETAIL.finditer(after)]
        entries.append(
            Entry(
                booked_on=_date(match[1]),
                name=_clean_name(original),
                amount_cents=cents,
                description=", ".join([original, *details]),
                is_repayment=cents > 0
                and (match[3].casefold() == "incasso" or original.casefold() == "aflossing"),
            )
        )

    if totals := _TOTALS.search(text):
        total_in, total_out = (parse_cents(value) for value in totals.groups() if value)
        came_in = sum(e.amount_cents for e in entries if e.amount_cents > 0)
        went_out = -sum(e.amount_cents for e in entries if e.amount_cents < 0)
        if (came_in, went_out) != (total_in, total_out):
            raise StatementError("statement_incomplete")

    days = [e.booked_on for e in entries]
    period = _PERIOD.search(text)
    agreement, charge = _AGREEMENT.search(text), _CHARGE.search(text)
    return Statement(
        agreement=account_number(agreement[1]) if agreement else None,
        period_start=_date(period[1]) if period else min(days),
        period_end=_date(period[2]) if period else max(days),
        charged_on=_date(charge[1]) if charge else None,
        charged_cents=parse_cents(charge[2]) if charge else None,
        entries=entries,
    )


def _date(text: str) -> date:
    try:
        return datetime.strptime(text, "%d-%m-%Y").date()
    except ValueError:  # misread from a photo
        raise StatementError("statement_incomplete") from None


def _clean_name(name: str) -> str:
    """Without order numbers, so that every purchase at one shop has the same name."""
    name = re.sub(r"^PAYPAL\s*\*\s*", "", name, flags=re.I)
    name = re.sub(r"\s+\d{7,}$", "", name)
    name = re.sub(r"[.*\s]*\*\s*(?=[A-Z]*\d)[A-Z0-9]{8,}(?=\s|$)", "", name)
    return name.strip()


# --- Comparing with what is there -------------------------------------------


@dataclass
class Comparison:
    status: str  # "new", "same" or "different"
    only_in_file: list[Entry] = field(default_factory=list)
    only_in_app: list[Transaction] = field(default_factory=list)


def compare(session: Session, statement: Statement) -> Comparison:
    """Whether a final statement of this period was added before, and if it said the same."""
    card = find_card(session, statement.agreement)
    if card is None:
        return Comparison("new")
    finals = select(CardStatement).where(
        CardStatement.account_id == card.id, CardStatement.is_final.is_(True)
    )
    if not statement.is_final:
        # An overview that a final statement has caught up with has nothing to add.
        covered = finals.where(
            CardStatement.period_start <= statement.period_end,
            CardStatement.period_end >= statement.period_end,
        )
        return Comparison("same" if session.scalar(covered) else "new")
    if session.scalar(finals.where(CardStatement.period_end == statement.period_end)) is None:
        return Comparison("new")

    left = list(
        session.scalars(
            select(Transaction)
            .where(
                Transaction.account_id == card.id,
                Transaction.booked_on.between(statement.period_start, statement.period_end),
            )
            .order_by(Transaction.booked_on, Transaction.id)
        )
    )
    only_in_file = []
    for entry in statement.entries:
        content = (entry.booked_on, entry.amount_cents, entry.name[:255])
        same = next(
            (t for t in left if (t.booked_on, t.amount_cents, t.counterparty_name) == content), None
        )
        if same:
            left.remove(same)
        else:
            only_in_file.append(entry)
    return Comparison("different" if only_in_file or left else "same", only_in_file, left)


# --- Storing a statement ----------------------------------------------------


@dataclass
class Added:
    card: Account
    statement: CardStatement
    new: list[Transaction] = field(default_factory=list)
    removed: int = 0
    settlement: Transaction | None = None

    @property
    def added(self) -> int:
        return len(self.new)


def add_statement(session: Session, statement: Statement, today: date, card_name: str) -> Added:
    """Save the purchases. A final statement also corrects what an earlier overview of the
    same period showed; categories and notes that were already given are kept."""
    card = _card_for(session, statement, card_name)
    new, removed = _store_entries(session, card, statement)

    for row in session.scalars(select(CardStatement).where(CardStatement.account_id == card.id)):
        replaced = row.period_end == statement.period_end
        if replaced if row.is_final else (not statement.is_final or _within(row, statement)):
            session.delete(row)
    session.flush()
    row = CardStatement(
        account_id=card.id,
        period_start=statement.period_start,
        period_end=statement.period_end if statement.is_final else min(statement.period_end, today),
        is_final=statement.is_final,
        charged_on=statement.charged_on,
        charged_cents=statement.charged_cents,
    )
    session.add(row)
    session.flush()
    link_statements(session)
    return Added(card, row, new, removed, session.get(Transaction, row.settlement_id or 0))


def _within(row: CardStatement, statement: Statement) -> bool:
    return row.period_end <= statement.period_end


def find_card(session: Session, agreement: str | None) -> Account | None:
    cards = session.scalars(
        select(Account)
        .where(Account.account_type == AccountType.CREDIT_CARD, Account.is_archived.is_(False))
        .order_by(Account.id)
    ).all()
    numbers = {
        c.id: {account_number(a) for a in c.match_aliases if re.search(r"\d", a)} for c in cards
    }
    if agreement and (known := next((c for c in cards if agreement in numbers[c.id]), None)):
        return known
    open_cards = [c for c in cards if not agreement or not numbers[c.id]]
    return open_cards[0] if len(open_cards) == 1 else None


def _card_for(session: Session, statement: Statement, name: str) -> Account:
    card = find_card(session, statement.agreement)
    if card is None:
        payer = _settlement_for(session, statement.agreement, statement)
        card = Account(
            name=name,
            account_type=AccountType.CREDIT_CARD,
            budget_scope=payer.account.budget_scope if payer else BudgetScope.SOLO,
            tracking_mode=TrackingMode.CSV_ONLY,
            match_aliases=[],
        )
        session.add(card)
    if statement.agreement and statement.agreement not in map(account_number, card.match_aliases):
        card.match_aliases = [*card.match_aliases, statement.agreement]
    session.flush()
    return card


def _store_entries(
    session: Session, card: Account, statement: Statement
) -> tuple[list[Transaction], int]:
    days = [e.booked_on for e in statement.entries]
    start, end = min(statement.period_start, *days), max(statement.period_end, *days)
    # What other final statements hold is settled; a look-alike there is another purchase.
    settled = [
        (row.period_start, row.period_end)
        for row in session.scalars(
            select(CardStatement).where(
                CardStatement.account_id == card.id,
                CardStatement.is_final.is_(True),
                CardStatement.period_end != statement.period_end,
            )
        )
    ]
    left = list(
        session.scalars(
            select(Transaction)
            .where(
                Transaction.account_id == card.id,
                Transaction.booked_on.between(start - MOVED, end + MOVED),
            )
            .order_by(Transaction.booked_on, Transaction.id)
        )
    )
    matched: dict[int, Transaction] = {}

    def match(fits) -> None:
        for index, entry in enumerate(statement.entries):
            if index in matched:
                continue
            same = [
                t
                for t in left
                if (t.amount_cents, t.counterparty_name) == (entry.amount_cents, entry.name)
                and fits(t, entry)
            ]
            if same:
                matched[index] = min(same, key=lambda t: abs(t.booked_on - entry.booked_on))
                left.remove(matched[index])

    match(lambda t, entry: t.booked_on == entry.booked_on)
    match(
        lambda t, entry: (
            abs(t.booked_on - entry.booked_on) <= MOVED
            and not any(first <= t.booked_on <= last for first, last in settled)
        )
    )

    removed = [t for t in left if start <= t.booked_on <= end] if statement.is_final else []
    for t in removed:
        session.delete(t)
    session.flush()

    new, seen = [], Counter()
    for index, entry in enumerate(statement.entries):
        content = (entry.booked_on.isoformat(), entry.amount_cents, entry.name, entry.description)
        seen[content] += 1
        transaction = matched.get(index)
        if transaction is None:
            transaction = Transaction(
                account=card,
                amount_cents=entry.amount_cents,
                counterparty_name=entry.name[:255],
                # The other side of the charge on the bank account: never income.
                is_internal_transfer=entry.is_repayment,
            )
            session.add(transaction)
            new.append(transaction)
        transaction.booked_on = entry.booked_on
        transaction.description = entry.description
        key = repr(("card", *content, seen[content]))
        transaction.import_hash = hashlib.sha256(key.encode()).hexdigest()
    session.flush()
    return new, len(removed)


# --- The charge on the bank account -----------------------------------------

_SETTLEMENT_NUMBER = re.compile(r"Accountnr\.?:?\s*(\d[\d\s]{5,}\d)", re.I)


def is_settlement(transaction: Transaction) -> bool:
    return transaction.amount_cents < 0 and bool(CARD_CHARGE.search(_text(transaction)))


def _text(transaction: Transaction) -> str:
    return f"{transaction.counterparty_name} {transaction.description}"


def _agreement(transaction: Transaction) -> str | None:
    number = _SETTLEMENT_NUMBER.search(_text(transaction))
    return account_number(number[1]) if number else None


def _settlements(session: Session, start: date, end: date) -> list[Transaction]:
    charges = session.scalars(
        select(Transaction)
        .join(Transaction.account)
        .where(
            Transaction.booked_on.between(start, end),
            Transaction.amount_cents < 0,
            Account.account_type.in_(BANK_TYPES),
        )
        .order_by(Transaction.booked_on, Transaction.id)
    )
    return [t for t in charges if is_settlement(t)]


def _settlement_for(
    session: Session, agreement: str | None, statement: Statement | CardStatement
) -> Transaction | None:
    if statement.charged_on is None:
        return None
    taken = set(session.scalars(select(CardStatement.settlement_id)))
    fitting = [
        t
        for t in _settlements(
            session, statement.charged_on - CHARGE_EARLY, statement.charged_on + CHARGE_LATE
        )
        if -t.amount_cents == statement.charged_cents
        and t.id not in taken
        and (not agreement or _agreement(t) in (None, agreement))
    ]
    return min(fitting, key=lambda t: abs(t.booked_on - statement.charged_on), default=None)


def find_settlement(session: Session, statement: Statement) -> Transaction | None:
    """The charge a statement belongs to, also when it was added before."""
    card = find_card(session, statement.agreement)
    if card:
        known = session.scalar(
            select(CardStatement.settlement_id).where(
                CardStatement.account_id == card.id,
                CardStatement.is_final.is_(True),
                CardStatement.period_end == statement.period_end,
            )
        )
        if known:
            return session.get(Transaction, known)
    return _settlement_for(session, statement.agreement, statement)


def link_statements(session: Session) -> None:
    """Connect final statements to their charge, which often arrives a few days later."""
    for row in session.scalars(
        select(CardStatement).where(
            CardStatement.is_final.is_(True), CardStatement.settlement_id.is_(None)
        )
    ).all():
        card = session.get_one(Account, row.account_id)
        number = next((account_number(a) for a in card.match_aliases if re.search(r"\d", a)), None)
        settlement = _settlement_for(session, number, row)
        if settlement is None:
            continue
        roles = {settlement: LinkRole.OUTGOING}
        for t in session.scalars(
            select(Transaction).where(
                Transaction.account_id == card.id,
                Transaction.booked_on.between(row.period_start, row.period_end),
            )
        ):
            repaid = t.is_internal_transfer and t.amount_cents == -settlement.amount_cents
            if repaid and LinkRole.INCOMING not in roles.values():
                roles[t] = LinkRole.INCOMING
            elif not t.is_internal_transfer:
                roles[t] = LinkRole.COVERED
        _release(session, list(roles))
        link_manually(session, TransferKind.CREDIT_CARD, roles)
        row.settlement_id = settlement.id
    session.flush()


def _release(session: Session, transactions: list[Transaction]) -> None:
    """Drop earlier links of these transactions; the statement knows better."""
    links = session.scalars(
        select(TransferLink)
        .join(TransferLink.members)
        .where(
            TransferLinkMember.transaction_id.in_([t.id for t in transactions]),
            TransferLink.status != LinkStatus.REJECTED,
        )
        .distinct()
    ).all()
    for link in links:
        unlink(session, link)
        session.delete(link)
    session.flush()


# --- What to ask for in a month ---------------------------------------------


@dataclass
class Settlement:
    transaction: Transaction
    period_start: date
    period_end: date
    has_statement: bool


@dataclass
class Running:
    """The period that has not been charged yet."""

    period_start: date
    period_end: date
    charge_on: date
    seen_until: date | None  # how far the last overview goes
    spent_cents: int
    purchases: int


@dataclass
class CardMonth:
    settlements: list[Settlement]
    current: Running | None


def card_month(session: Session, period: str, today: date) -> CardMonth:
    start = date.fromisoformat(f"{period}-01")
    end = add_months(start, 1) - timedelta(days=1)
    settlements = []
    for t in _settlements(session, start, end):
        row = session.scalar(
            select(CardStatement).where(
                CardStatement.settlement_id == t.id, CardStatement.is_final.is_(True)
            )
        )
        if row:
            settlements.append(Settlement(t, row.period_start, row.period_end, True))
        else:
            first, last = _period_before(
                t.booked_on, card_cycle(session, find_card(session, _agreement(t))).period_end_day
            )
            settlements.append(Settlement(t, first, last, False))
    current = _running(session, today) if f"{today:%Y-%m}" == period else None
    return CardMonth(settlements, current)


@dataclass(frozen=True)
class CardCycle:
    """The days of the month a card works with; 31 is the last day of any month."""

    period_end_day: int
    charge_day: int
    has_statements: bool


def card_cycle(session: Session, card: Account | None) -> CardCycle:
    """Set by hand, or else what the statements say, or else what is usual."""
    read = statement_cycle(session, card)
    if card is None:
        return read
    return CardCycle(
        card.card_period_end_day or read.period_end_day,
        card.card_charge_day or read.charge_day,
        read.has_statements,
    )


def statement_cycle(session: Session, card: Account | None) -> CardCycle:
    finals = card and session.scalars(
        select(CardStatement)
        .where(CardStatement.account_id == card.id, CardStatement.is_final.is_(True))
        .order_by(CardStatement.period_end.desc())
        .limit(6)
    ).all()
    if not finals:
        return CardCycle(LAST_DAY, CHARGE_DAY, False)
    latest = finals[0]
    # A period from the 1st ends with the month, whether that has 28 or 31 days.
    period_end_day = 31 if latest.period_start.day == 1 else latest.period_end.day

    # Weekends and holidays move single charges, so take the day that explains most of them.
    def explained(day: int) -> int:
        return sum(charge_after(row.period_end, day) == row.charged_on for row in finals)

    best = max(range(1, 32), key=lambda day: (explained(day), day == CHARGE_DAY, -day))
    return CardCycle(period_end_day, best if explained(best) else latest.charged_on.day, True)


def _period_before(day: date, last_day: int) -> tuple[date, date]:
    """The last period that ended before `day`."""
    end = add_months(day.replace(day=1), 0, last_day)
    if end >= day:
        end = add_months(end, -1, last_day)
    return add_months(end, -1, last_day) + timedelta(days=1), end


def _running(session: Session, today: date) -> Running | None:
    recent = _settlements(session, today - RECENT, today)
    agreement = _agreement(recent[-1]) if recent else None
    card = find_card(session, agreement)
    if card is None and not recent:
        return None
    cycle = card_cycle(session, card)
    last_day = cycle.period_end_day
    _, previous = _period_before(today, last_day)
    start, end = previous + timedelta(days=1), add_months(previous, 1, last_day)
    seen, purchases = None, []
    if card:
        seen = session.scalar(
            select(CardStatement.period_end).where(
                CardStatement.account_id == card.id,
                CardStatement.is_final.is_(False),
                CardStatement.period_end >= start,
            )
        )
        purchases = [t.amount_cents for t in _purchases(session, card, start, end)]
    return Running(start, end, charge_after(end, cycle.charge_day), seen, -sum(purchases), len(purchases))


@dataclass
class UpcomingCharge:
    source: str
    name: str
    on: date
    amount_cents: int  # positive
    # "card_exact" from a final statement, "card_so_far" from an overview of the running
    # period, or "card_estimate" from earlier charges.
    basis: str
    account_id: int | None
    card_id: int | None
    seen_until: date | None
    period_end: date
    based_on: tuple[Transaction, ...]  # newest first


def upcoming_charges(session: Session, today: date) -> list[UpcomingCharge]:
    """The charge of the period that is running, and that of the one before while it has
    not arrived yet."""
    recent = _settlements(session, today - 2 * RECENT, today)
    agreement = _agreement(recent[-1]) if recent else None
    card = find_card(session, agreement)
    if not recent and card is None:
        return []
    cycle = card_cycle(session, card)
    last_day = cycle.period_end_day
    _, before = _period_before(today, last_day)
    result = []
    for end in (before, add_months(before, 1, last_day)):
        start = add_months(end, -1, last_day) + timedelta(days=1)
        rows = _statements(session, card, start, end)
        final = next((row for row in rows if row.is_final), None)
        on = final.charged_on if final else charge_after(end, cycle.charge_day)
        if on < today - CHARGE_LATE or any(t.booked_on > end for t in recent):
            continue
        purchases = _purchases(session, card, start, end)
        if final:
            basis, amount, based_on = "card_exact", final.charged_cents, purchases
        elif rows:
            spent = -sum(t.amount_cents for t in purchases)
            basis, amount, based_on = "card_so_far", spent, purchases
        else:
            based_on = recent[-3:]
            usual = median_low(-t.amount_cents for t in based_on) if based_on else 0
            basis, amount = "card_estimate", usual
        result.append(
            UpcomingCharge(
                source=f"card:{agreement or (card.id if card else '')}",
                name=recent[-1].counterparty_name if recent else card.name,
                on=on,
                amount_cents=amount,
                basis=basis,
                account_id=recent[-1].account_id if recent else None,
                card_id=card.id if card else None,
                seen_until=max((row.period_end for row in rows), default=None),
                period_end=end,
                based_on=tuple(reversed(based_on)),
            )
        )
    return result


def _statements(
    session: Session, card: Account | None, start: date, end: date
) -> list[CardStatement]:
    if card is None:
        return []
    return list(
        session.scalars(
            select(CardStatement).where(
                CardStatement.account_id == card.id, CardStatement.period_end.between(start, end)
            )
        )
    )


def _purchases(session: Session, card: Account | None, start: date, end: date) -> list[Transaction]:
    if card is None:
        return []
    return list(
        session.scalars(
            select(Transaction)
            .where(
                Transaction.account_id == card.id,
                Transaction.booked_on.between(start, end),
                Transaction.is_internal_transfer.is_(False),
            )
            .order_by(Transaction.booked_on, Transaction.id)
        )
    )


def seen_until(session: Session) -> dict[int, date]:
    """Per card: the last day of which the purchases are known."""
    rows = session.execute(
        select(CardStatement.account_id, func.max(CardStatement.period_end)).group_by(
            CardStatement.account_id
        )
    )
    return {account_id: day for account_id, day in rows}


def charge_after(period_end: date, charge_day: int) -> date:
    """The first such day after a period, or the next on which banks collect direct debits."""
    day = add_months(period_end.replace(day=1), 0, charge_day)
    if day <= period_end:
        day = add_months(day, 1, charge_day)
    while day.weekday() >= 5 or _is_bank_holiday(day):
        day += timedelta(days=1)
    return day


def _is_bank_holiday(day: date) -> bool:
    """The days on which European banks do not settle payments."""
    easter = _easter(day.year)
    return (day.month, day.day) in {(1, 1), (5, 1), (12, 25), (12, 26)} or day in {
        easter - timedelta(days=2),
        easter + timedelta(days=1),
    }


def _easter(year: int) -> date:
    """The anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    month, day = divmod(h + k - 7 * m + 114, 31)
    return date(year, month, day + 1)
