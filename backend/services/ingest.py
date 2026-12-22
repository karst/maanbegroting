"""One way in for all transactions, from the bank and from CSV files.

Importing the same period twice, or once from each source, must not create doubles.
"""

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Account, Transaction
from backend.services.categorizer import categorize
from backend.services.credit_card import link_statements
from backend.services.matcher import clean_iban, run_matcher
from backend.services.subscription_detector import run_detector


class Source(StrEnum):
    BANK = "bank"
    CSV = "csv"


@dataclass(frozen=True)
class IncomingTransaction:
    booked_on: date
    amount_cents: int
    counterparty_name: str = ""
    counterparty_iban: str | None = None
    description: str = ""
    reference: str | None = None


@dataclass
class IngestResult:
    added: int = 0
    skipped: int = 0


def ingest(
    session: Session, account: Account, rows: list[IncomingTransaction], source: Source
) -> IngestResult:
    new = store(session, account, rows, source)
    process_new(session, new)
    return IngestResult(added=len(new), skipped=len(rows) - len(new))


def process_new(session: Session, new: list[Transaction]) -> None:
    link_statements(session)
    run_matcher(session)
    categorize(session, new)
    run_detector(session)


def store(
    session: Session, account: Account, rows: list[IncomingTransaction], source: Source
) -> list[Transaction]:
    """Save the rows that are not known yet and return them."""
    if not rows:
        return []
    key_name = "external_id" if source == Source.BANK else "import_hash"
    existing = session.scalars(
        select(Transaction)
        .where(
            Transaction.account_id == account.id,
            Transaction.booked_on.between(
                min(r.booked_on for r in rows), max(r.booked_on for r in rows)
            ),
        )
        .order_by(Transaction.id)
    ).all()
    known = {getattr(t, key_name) for t in existing}
    # Rows that so far were only seen by the other source.
    unclaimed = defaultdict(list)
    for t in existing:
        if getattr(t, key_name) is None:
            unclaimed[t.booked_on, t.amount_cents].append(t)

    new = []
    for row, key in zip(rows, _keys(rows, source), strict=True):
        if key in known:
            continue
        twins = unclaimed[row.booked_on, row.amount_cents]
        twin = next((t for t in twins if _ibans_agree(t, row)), None)
        if twin:
            twins.remove(twin)
            setattr(twin, key_name, key)
            continue
        transaction = Transaction(
            account=account,
            booked_on=row.booked_on,
            amount_cents=row.amount_cents,
            counterparty_name=row.counterparty_name[:255],
            counterparty_iban=clean_iban(row.counterparty_iban)[:34] or None,
            description=row.description,
            **{key_name: key},
        )
        session.add(transaction)
        new.append(transaction)
    session.flush()
    return new


def _keys(rows: list[IncomingTransaction], source: Source) -> list[str]:
    """A hash per row. Identical rows get a number, because two equal purchases on one
    day are real. Banks may also repeat a reference, so it never stands alone."""
    seen: Counter[tuple] = Counter()
    keys = []
    for row in rows:
        content: tuple = (row.booked_on.isoformat(), row.amount_cents)
        if source == Source.BANK and row.reference:
            content += ("reference", row.reference)
        else:
            iban = clean_iban(row.counterparty_iban)
            content += (iban, row.counterparty_name, row.description)
        seen[content] += 1
        keys.append(hashlib.sha256(repr((*content, seen[content])).encode()).hexdigest())
    return keys


def _ibans_agree(transaction: Transaction, row: IncomingTransaction) -> bool:
    ours, theirs = clean_iban(transaction.counterparty_iban), clean_iban(row.counterparty_iban)
    return not ours or not theirs or ours == theirs
