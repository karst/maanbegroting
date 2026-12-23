"""How a month is expected to end, and how it compares with the months before it.

One month on its own says little: wages, tax refunds and repairs do not come evenly. So
this looks at the full months of bank history, and uses what was usual in them.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.enums import BudgetScope, GroupKind
from backend.models import Account, Transaction
from backend.services.credit_card import card_month, is_settlement, seen_until
from backend.services.forecast import Prediction, predictions
from backend.services.habits import Habit, Habits, find_habits
from backend.services.insights import saved_between
from backend.services.matcher import BANK_TYPES, party_key
from backend.services.subscription_detector import add_months, normalize_counterparty

MONTHS_BACK = 6
STARTS_WITH_MONTH = 3  # history from the 3rd still covers a month
NOTABLE_CENTS = 10000
NOTABLE_COUNT = 5


def outlook(
    session: Session, period: str, today: date, scope: BudgetScope | None = None
) -> dict[str, Any]:
    start = date.fromisoformat(f"{period}-01")
    this_month = today.replace(day=1)
    accounts = accounts_in(session, scope)
    known_from = _bank_history_start(session, accounts)
    months = _full_months(known_from, this_month)
    history = {m: _transactions(session, accounts, m) for m in months}
    is_current = start == this_month
    coming = still_coming(session, accounts, today, scope) if is_current else []
    by_category: dict[int, int] = defaultdict(int)
    for p in coming:
        if p.category_id is not None:
            by_category[p.category_id] += p.amount_cents
    is_covered = known_from is not None and start >= _first_full(known_from)
    return {
        "month_end": _month_end(session, accounts, today, coming, history) if is_current else None,
        "expected_by_category": dict(by_category),
        "together": _together(history),
        "income_from": _income_from(_transactions(session, accounts, start)),
        "different": _different(start, history),
        "bank_from": None if is_covered else known_from,
        "missing_statements": sum(
            not s.has_statement
            for month in (start, add_months(start, 1))
            for s in card_month(session, f"{month:%Y-%m}", today).settlements
            if s.transaction.account_id in accounts and s.period_start <= _end(start)
        ),
    }


def accounts_in(session: Session, scope: BudgetScope | None) -> dict[int, Account]:
    return {
        a.id: a
        for a in session.scalars(select(Account))
        if scope is None or a.budget_scope == scope
    }


def still_coming(
    session: Session, accounts: dict[int, Account], today: date, scope: BudgetScope | None
) -> list[Prediction]:
    """What is still expected this month, without charges for purchases that count already."""
    return [
        p
        for p in predictions(session, today, _end(today.replace(day=1)))
        if (scope is None or p.account_id in accounts) and not p.is_internal
    ]


def _end(month: date) -> date:
    return add_months(month, 1) - timedelta(days=1)


def _transactions(session: Session, accounts: dict[int, Account], month: date) -> list[Transaction]:
    return list(
        session.scalars(
            select(Transaction)
            .where(
                Transaction.booked_on.between(month, _end(month)),
                Transaction.is_internal_transfer.is_(False),
                Transaction.account_id.in_(accounts),
            )
            .order_by(Transaction.booked_on, Transaction.id)
        )
    )


def transactions_in(session: Session, month: date) -> list[Transaction]:
    """Of all accounts, without money that only moved between them."""
    return _transactions(session, {a.id: a for a in session.scalars(select(Account))}, month)


def full_months(session: Session, this_month: date) -> list[date]:
    accounts = {a.id: a for a in session.scalars(select(Account))}
    return _full_months(_bank_history_start(session, accounts), this_month)


# --- Which months can be trusted --------------------------------------------


def _bank_history_start(session: Session, accounts: dict[int, Account]) -> date | None:
    """Card statements can reach further back than the bank; without the income of those
    months they would only look expensive."""
    banks = [a.id for a in accounts.values() if a.account_type in BANK_TYPES]
    return session.scalar(
        select(func.min(Transaction.booked_on)).where(Transaction.account_id.in_(banks))
    )


def _first_full(known_from: date) -> date:
    month = known_from.replace(day=1)
    return month if known_from.day <= STARTS_WITH_MONTH else add_months(month, 1)


def _full_months(known_from: date | None, this_month: date) -> list[date]:
    months = [add_months(this_month, -n) for n in range(MONTHS_BACK, 0, -1)]
    return [m for m in months if known_from and m >= _first_full(known_from)]


# --- The end of this month --------------------------------------------------


def _month_end(
    session: Session,
    accounts: dict[int, Account],
    today: date,
    coming: list[Prediction],
    history: dict[date, list[Transaction]],
) -> dict[str, int]:
    start = today.replace(day=1)
    this_month = _transactions(session, accounts, start)
    income = sum(p.amount_cents for p in coming if p.kind == "income")
    charges = -sum(p.amount_cents for p in coming if p.kind == "charge")
    usual = usual_rest(session, accounts, today, coming, history).cents
    # What was put away cannot be spent any more, and what came back can.
    saved = saved_between(session, start, _end(start), accounts)
    so_far = sum(t.amount_cents for t in this_month)
    return {
        "expected_income_cents": income,
        "expected_charges_cents": charges,
        "usual_spending_cents": usual,
        "saved_cents": saved,
        "months_used": len(history),
        "result_cents": so_far + income - charges - usual - saved,
    }


@dataclass(frozen=True)
class RestOfHabit:
    habit: Habit
    cents: int  # still to come this month
    is_capped: bool  # by what is left in the jar


@dataclass(frozen=True)
class UsualRest:
    lines: list[RestOfHabit]
    habits: Habits
    days: int
    bank_days_left: int
    card_days_left: int

    @property
    def cents(self) -> int:
        return sum(line.cents for line in self.lines)


def usual_rest(
    session: Session,
    accounts: dict[int, Account],
    today: date,
    coming: list[Prediction],
    history: dict[date, list[Transaction]],
) -> UsualRest:
    """What the habits will still cost this month, besides the predicted charges. A credit
    card is known up to an earlier day than the bank, so more of it is still to come."""
    start = today.replace(day=1)
    end = _end(start)
    known = seen_until(session)
    last_known = max((known[i] for i in accounts if i in known), default=today)
    card_from = min(max(last_known, start - timedelta(days=1)), today)
    bank_left, card_left = (end - today).days, (end - card_from).days
    habits = find_habits(
        {
            month: [t for t in found if t.subscription_id is None and not is_settlement(t)]
            for month, found in history.items()
        }
    )
    used: dict[int, int] = defaultdict(int)
    for t in _transactions(session, accounts, start):
        if t.category_id is not None:
            used[t.category_id] -= t.amount_cents
    for p in coming:
        if p.category_id is not None and p.kind == "charge":
            used[p.category_id] -= p.amount_cents

    lines = []
    for habit in habits.habits:
        days = habit.card_share * card_left + (1 - habit.card_share) * bank_left
        cents, is_capped = round(habit.cents * days / end.day), False
        category = habit.category
        if category and category.has_budget:
            left = max(category.monthly_budget_cents - used[category.id], 0)
            cents, is_capped = min(cents, left), left < cents
        lines.append(RestOfHabit(habit, cents, is_capped))
    return UsualRest(lines, habits, end.day, bank_left, card_left)


def usual_history(
    session: Session, accounts: dict[int, Account], this_month: date
) -> dict[date, list[Transaction]]:
    months = _full_months(_bank_history_start(session, accounts), this_month)
    return {m: _transactions(session, accounts, m) for m in months}


# --- The months before ------------------------------------------------------


def _together(history: dict[date, list[Transaction]]) -> dict[str, Any] | None:
    if not history:
        return None
    result = sum(t.amount_cents for transactions in history.values() for t in transactions)
    return {
        "months": len(history),
        "first": f"{min(history):%Y-%m}",
        "last": f"{max(history):%Y-%m}",
        "result_cents": result,
        "average_cents": round(result / len(history)),
    }


def _income_from(transactions: list[Transaction]) -> list[dict[str, Any]]:
    """Who paid in this month, with a transaction to recognise each by."""
    parties: dict[str, list[Transaction]] = defaultdict(list)
    for t in transactions:
        is_income = t.category.group.kind == GroupKind.INCOME if t.category else True
        if t.amount_cents > 0 and is_income:
            parties[party_key(t)].append(t)
    result = [
        {
            "name": paid[-1].counterparty_name or paid[-1].description,
            "amount_cents": sum(t.amount_cents for t in paid),
            "transaction_id": paid[-1].id,
        }
        for paid in parties.values()
    ]
    return sorted(result, key=lambda r: -r["amount_cents"])


def _different(start: date, history: dict[date, list[Transaction]]) -> list[dict[str, Any]]:
    """The parties that paid or cost clearly more or less than in the other months."""
    if start not in history or len(history) < 3:
        return []
    names: dict[str, str] = {}
    totals: dict[str, dict[date, int]] = defaultdict(lambda: defaultdict(int))
    for month, transactions in history.items():
        for t in transactions:
            party = normalize_counterparty(t.counterparty_name) or t.description
            names[party] = t.counterparty_name or t.description
            totals[party][month] += t.amount_cents
    found = []
    for party, by_month in totals.items():
        usual = round(median(by_month.get(m, 0) for m in history if m != start))
        amount = by_month.get(start, 0)
        if abs(amount - usual) >= NOTABLE_CENTS:
            found.append({"name": names[party], "amount_cents": amount, "usual_cents": usual})
    found.sort(key=lambda d: -abs(d["amount_cents"] - d["usual_cents"]))
    return found[:NOTABLE_COUNT]
