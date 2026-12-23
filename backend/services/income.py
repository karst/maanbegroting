"""Predicts income that comes in a steady rhythm, such as wages.

Careful on purpose: without a clear rhythm nothing is predicted, because counting on
money that does not come is worse than being surprised by money that does.
"""

import calendar
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median, median_low

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.enums import AccountType, GroupKind
from backend.models import Account, Category, CategoryGroup, Transaction
from backend.services.subscription_detector import normalize_counterparty

LOOK_BACK = timedelta(days=200)
RECENT_PAYMENTS = 6
MIN_FITTING = 0.7  # share of the intervals that has to follow the rhythm


@dataclass(frozen=True)
class ExpectedIncome:
    name: str
    on: date  # never before today
    amount_cents: int
    planned_on: date
    source: str
    account_id: int
    category_id: int | None
    rhythm: str
    based_on: tuple[Transaction, ...]  # newest first


@dataclass(frozen=True)
class _Rhythm:
    name: str
    days: int | None  # None: monthly
    slack: int  # days a payment may be early or late
    min_payments: int


_WEEKLY = _Rhythm("weekly", 7, slack=2, min_payments=4)
_TWO_WEEKLY = _Rhythm("two_weekly", 14, slack=3, min_payments=3)
_FOUR_WEEKLY = _Rhythm("four_weekly", 28, slack=1, min_payments=3)
_MONTHLY = _Rhythm("monthly", None, slack=4, min_payments=3)


def expected_income(
    session: Session,
    today: date,
    until: date,
    is_dismissed: Callable[[str, date], bool] = lambda source, on: False,
) -> list[ExpectedIncome]:
    """Payments still to come from today up to and including `until`, in date order."""
    result = []
    for payer, payments in _income_by_payer(session, today).items():
        source = f"income:{payer}"
        by_day: dict[date, int] = defaultdict(int)
        for payment in payments:
            by_day[payment.booked_on] += payment.amount_cents
        days = sorted(by_day)[-RECENT_PAYMENTS:]
        rhythm = _rhythm(days)
        if rhythm is None:
            continue
        # The middle amount, so one bonus or short week does not count for every payday.
        amount = median_low(by_day[day] for day in days)
        latest = payments[-1]
        based_on = tuple(p for p in reversed(payments) if p.booked_on in days)
        for on in _next_dates(days, rhythm):
            if on > until:
                break
            if is_dismissed(source, on):
                continue
            if on < today - timedelta(days=rhythm.slack + 1):
                break  # a payday was missed, so this income seems to have stopped
            result.append(
                ExpectedIncome(
                    latest.counterparty_name,
                    max(on, today),
                    amount,
                    planned_on=on,
                    source=source,
                    account_id=latest.account_id,
                    category_id=latest.category_id,
                    rhythm=rhythm.name,
                    based_on=based_on,
                )
            )
    return sorted(result, key=lambda e: (e.on, e.name))


def weeks_between_paydays(session: Session, until: date) -> dict[str, int]:
    """Per payer who pays every one, two or four weeks: how many. By normalized name."""
    result = {}
    for payer, payments in _income_by_payer(session, until).items():
        rhythm = _rhythm(sorted({p.booked_on for p in payments})[-RECENT_PAYMENTS:])
        if rhythm and rhythm.days:
            result[payer] = rhythm.days // 7
    return result


def _income_by_payer(session: Session, today: date) -> dict[str, list[Transaction]]:
    transactions = session.scalars(
        select(Transaction)
        .join(Transaction.account)
        .outerjoin(Transaction.category)
        .outerjoin(Category.group)
        .where(
            Transaction.amount_cents > 0,
            Transaction.is_internal_transfer.is_(False),
            Transaction.booked_on.between(today - LOOK_BACK, today),
            Account.account_type != AccountType.SAVINGS,
            or_(Transaction.category_id.is_(None), CategoryGroup.kind == GroupKind.INCOME),
        )
        .order_by(Transaction.booked_on, Transaction.id)
    )
    payers = defaultdict(list)
    for t in transactions:
        if payer := normalize_counterparty(t.counterparty_name):
            payers[payer].append(t)
    return payers


def _rhythm(days: list[date]) -> _Rhythm | None:
    intervals = [(b - a).days for a, b in zip(days, days[1:], strict=False)]
    if not intervals:
        return None
    typical = median(intervals)
    if 6 <= typical <= 8:
        rhythm = _WEEKLY
    elif 13 <= typical <= 15:
        rhythm = _TWO_WEEKLY
    elif all(abs(days - 28) <= 1 for days in intervals):
        rhythm = _FOUR_WEEKLY
    elif 27 <= typical <= 34:
        rhythm = _MONTHLY
    else:
        return None
    fitting = sum(abs(i - (rhythm.days or 30)) <= rhythm.slack for i in intervals)
    if len(days) < rhythm.min_payments or fitting < MIN_FITTING * len(intervals):
        return None
    return rhythm


def _next_dates(days: list[date], rhythm: _Rhythm) -> Iterator[date]:
    """Endless. Follows the usual weekday or day of the month, not a moved last payday."""
    last = days[-1]
    if rhythm.days:
        weekday = Counter(day.weekday() for day in days).most_common(1)[0][0]
        shift = (weekday - last.weekday() + 3) % 7 - 3
        on = last + timedelta(days=shift)
        while True:
            on += timedelta(days=rhythm.days)
            yield on

    at_month_end = all(day.day == _month_length(day.year, day.month) for day in days)
    usual_day = 31 if at_month_end else median_low(day.day for day in days)
    index = last.year * 12 + last.month - 1
    while True:
        index += 1
        year, month = index // 12, index % 12 + 1
        yield date(year, month, min(usual_day, _month_length(year, month)))


def _month_length(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]
