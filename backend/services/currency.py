"""The app counts in euros. A purchase in another currency comes with a separate conversion
that says what it cost in euros, but not where: these two belong together."""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace

from backend.services.ingest import IncomingTransaction

_CONVERSION = re.compile(r"omrekening|currency conversion|conversion of currency", re.I)


@dataclass(frozen=True)
class Entry:
    row: IncomingTransaction  # the amount is in the currency below
    currency: str
    number: str = ""
    parent: str = ""  # the number of the entry this one belongs to

    @property
    def is_conversion(self) -> bool:
        return bool(_CONVERSION.search(f"{self.row.counterparty_name} {self.row.description}"))


def in_euros(entries: Iterable[Entry]) -> tuple[list[IncomingTransaction], int]:
    """The rows in euros, and how many had to be left out because no conversion was found."""
    entries = list(entries)
    foreign = [e for e in entries if e.currency != "EUR" and not e.is_conversion]
    if not foreign:
        return [e.row for e in entries if e.currency == "EUR"], 0

    conversions = [e for e in entries if e.currency == "EUR" and e.is_conversion]
    origin: dict[int, Entry] = {}  # by the id() of the conversion
    by_number = {e.number: e for e in foreign if e.number}
    for conversion in conversions:
        purchase = by_number.get(conversion.parent)
        if purchase and _same_way(purchase, conversion):
            origin[id(conversion)] = purchase

    # Without numbers only the day is left to go by, and then only if nothing is missing.
    explained = {id(e) for e in origin.values()}
    days: dict[tuple, tuple[list[Entry], list[Entry]]] = defaultdict(lambda: ([], []))
    for e in foreign:
        if id(e) not in explained:
            days[e.row.booked_on, e.row.amount_cents > 0][0].append(e)
    for e in conversions:
        if id(e) not in origin:
            days[e.row.booked_on, e.row.amount_cents > 0][1].append(e)
    for purchases, amounts in days.values():
        if len(purchases) == len(amounts):
            for purchase, conversion in zip(purchases, amounts, strict=True):
                origin[id(conversion)] = purchase

    rows = [
        _named_after(origin[id(e)], e) if id(e) in origin else e.row
        for e in entries
        if e.currency == "EUR"
    ]
    return rows, len(foreign) - len(origin)


def _same_way(a: Entry, b: Entry) -> bool:
    return (a.row.amount_cents > 0) == (b.row.amount_cents > 0)


def _named_after(purchase: Entry, conversion: Entry) -> IncomingTransaction:
    cents = abs(purchase.row.amount_cents)
    price = f"{cents // 100},{cents % 100:02} {purchase.currency}"
    return replace(
        conversion.row,
        counterparty_name=purchase.row.counterparty_name,
        counterparty_iban=purchase.row.counterparty_iban,
        description=f"{purchase.row.description} {price}".strip(),
    )
