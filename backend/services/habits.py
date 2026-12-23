"""Tells habits, such as groceries, from one-offs, such as a holiday or a new sofa.

People often pay for a splurge with a bonus or with savings. It says nothing about what
the coming weeks will cost, so it may not raise what is usual.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from statistics import median

from backend.enums import AccountType, GroupKind
from backend.models import Category, Transaction
from backend.services.subscription_detector import normalize_counterparty

# A payment stands out when it is this large, and this many times the usual one.
ONE_OFF_CENTS = 10000
ONE_OFF_TIMES = 3


@dataclass
class Habit:
    category: Category | None
    cents: float  # a month
    card_share: float  # which part of it is paid by credit card

    @property
    def category_id(self) -> int | None:
        return self.category.id if self.category else None


@dataclass
class Habits:
    habits: list[Habit] = field(default_factory=list)  # largest first
    one_offs: list[Transaction] = field(default_factory=list)  # largest first
    months: int = 0

    def of(self, category_id: int | None) -> float:
        return next((h.cents for h in self.habits if h.category_id == category_id), 0)


def find_habits(history: Mapping[date, list[Transaction]]) -> Habits:
    """`history` has the transactions of full months, without fixed costs."""
    result = Habits(months=len(history))
    groups: dict[int | None, dict[date, list[Transaction]]] = defaultdict(dict)
    for month, transactions in history.items():
        for t in transactions:
            if _is_spending(t):
                groups[t.category_id].setdefault(month, []).append(t)

    for by_month in groups.values():
        one_offs = _one_offs(by_month, len(history))
        result.one_offs += one_offs
        gone = {t.id for t in one_offs}
        kept = {m: [t for t in found if t.id not in gone] for m, found in by_month.items()}
        kept = {m: found for m, found in kept.items() if found}
        payments = [t for found in kept.values() for t in found]
        totals = [-sum(t.amount_cents for t in kept.get(m, [])) for m in history]
        cents = median(totals)
        # The middle month, and only for what comes back in most months.
        if len(kept) * 2 <= len(history) or cents <= 0:
            result.one_offs += [t for t in payments if t.amount_cents < 0]
            continue
        paid = -sum(t.amount_cents for t in payments)
        by_card = -sum(
            t.amount_cents for t in payments if t.account.account_type == AccountType.CREDIT_CARD
        )
        share = min(max(by_card / paid, 0), 1) if paid > 0 else 0
        result.habits.append(Habit(payments[0].category, cents, share))
    result.habits.sort(key=lambda h: -h.cents)
    result.one_offs.sort(key=lambda t: (t.amount_cents, t.id))
    return result


def _is_spending(t: Transaction) -> bool:
    """A refund counts in its own category; without one it cannot be told from income."""
    if t.category is None:
        return t.amount_cents < 0
    return t.category.group.kind == GroupKind.EXPENSE


def _one_offs(by_month: Mapping[date, list[Transaction]], months: int) -> list[Transaction]:
    payments = [t for found in by_month.values() for t in found if t.amount_cents < 0]
    if not payments:
        return []
    limit = max(ONE_OFF_CENTS, ONE_OFF_TIMES * median(-t.amount_cents for t in payments))
    large_by_party: dict[str, dict[date, int]] = defaultdict(dict)
    for month, found in by_month.items():
        for t in found:
            party = _party(t)
            largest = large_by_party[party].get(month, 0)
            large_by_party[party][month] = max(largest, -t.amount_cents)

    def comes_back(t: Transaction) -> bool:
        """The same party gets about as much in most months, such as a day care."""
        similar = [c for c in large_by_party[_party(t)].values() if c * 2 >= -t.amount_cents]
        return len(similar) * 2 > months

    return [t for t in payments if -t.amount_cents > limit and not comes_back(t)]


def _party(t: Transaction) -> str:
    return normalize_counterparty(t.counterparty_name) or t.description
