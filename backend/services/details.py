"""What is behind the numbers of the budget page: the payments that make up each number,
and what the numbers are by the week."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import BudgetScope, Cadence, Essentiality, GroupKind
from backend.models import Account, Category, CategoryGroup, Transaction
from backend.services.forecast import Prediction, active_subscriptions
from backend.services.income import weeks_between_paydays
from backend.services.insights import month_range, saved_moves, transactions_between
from backend.services.outlook import accounts_in, still_coming, usual_history, usual_rest
from backend.services.subscription_detector import normalize_counterparty
from backend.services.weeks import left_this_week

Part = Literal[
    "income_expected",
    "charges_expected",
    "spent",
    "usual",
    "saved",
    "essential",
    "flexible",
    "discretionary",
    "unknown",
]
LARGEST = 5
MOST_ONE_OFFS = 8


def details(
    session: Session, part: Part, period: str, today: date, scope: BudgetScope | None = None
) -> dict[str, Any]:
    result: dict[str, Any] = {"total_cents": 0, "items": [], "categories": [], "usual": None}
    start, end = month_range(period)
    if part in ("income_expected", "charges_expected", "usual"):
        if start != today.replace(day=1):
            return result  # only this month still has something to come
        accounts = accounts_in(session, scope)
        if part == "usual":
            return result | _usual(session, accounts, today, scope)
        kind = "income" if part == "income_expected" else "charge"
        coming = [p for p in still_coming(session, accounts, today, scope) if p.kind == kind]
        return result | {
            "total_cents": abs(sum(p.amount_cents for p in coming)),
            "items": [_expected(p) for p in coming],
        }
    if part == "saved":
        return result | _saved(session, start, end, scope)

    spending = _spending(session, start, end, scope)
    if part != "spent":
        spending = [t for t in spending if t.essentiality == Essentiality(part)]
    largest = sorted((t for t in spending if t.amount_cents < 0), key=lambda t: t.amount_cents)
    return result | {
        "total_cents": -sum(t.amount_cents for t in spending),
        "items": [_paid(t) for t in largest[:LARGEST]],
        "categories": _by_category(spending),
    }


def _is_income(t: Transaction) -> bool:
    return t.category.group.kind == GroupKind.INCOME if t.category else t.amount_cents > 0


def _spending(
    session: Session, start: date, end: date, scope: BudgetScope | None
) -> list[Transaction]:
    """A refund is in here too, and lowers its category."""
    return [t for t in transactions_between(session, start, end, scope) if not _is_income(t)]


def _by_category(transactions: Iterable[Transaction]) -> list[dict[str, Any]]:
    found: dict[int | None, list[Transaction]] = defaultdict(list)
    for t in transactions:
        found[t.category_id].append(t)
    lines = [
        {
            "category_id": category_id,
            "key": rows[0].category.key if rows[0].category else None,
            "custom_name": rows[0].category.custom_name if rows[0].category else None,
            "cents": -sum(t.amount_cents for t in rows),
            "count": len(rows),
        }
        for category_id, rows in found.items()
    ]
    return sorted(lines, key=lambda line: -line["cents"])


def _paid(t: Transaction) -> dict[str, Any]:
    return {
        "name": t.counterparty_name or t.description,
        "date": t.booked_on,
        "amount_cents": -t.amount_cents,
        "rhythm": None,
        "is_late": False,
    }


def _expected(p: Prediction) -> dict[str, Any]:
    return {
        "name": p.name,
        "date": p.on,
        "amount_cents": abs(p.amount_cents),
        "rhythm": p.rhythm,
        "is_late": p.is_late,
    }


def _saved(session: Session, start: date, end: date, scope: BudgetScope | None) -> dict[str, Any]:
    moves = saved_moves(session, start, end, accounts_in(session, scope))
    items = [_paid(t) | {"name": name} for t, name in moves]
    return {"total_cents": sum(i["amount_cents"] for i in items), "items": items}


def _usual(
    session: Session, accounts: dict[int, Account], today: date, scope: BudgetScope | None
) -> dict[str, Any]:
    history = usual_history(session, accounts, today.replace(day=1))
    coming = still_coming(session, accounts, today, scope)
    rest = usual_rest(session, accounts, today, coming, history)
    one_offs = rest.habits.one_offs
    return {
        "total_cents": rest.cents,
        "items": [_paid(t) for t in one_offs[:MOST_ONE_OFFS]],
        "usual": {
            "months": len(history),
            "days": rest.days,
            "days_left": rest.bank_days_left,
            "card_days_left": rest.card_days_left,
            "has_card": any(line.habit.card_share > 0 for line in rest.lines),
            "one_offs_monthly_cents": round(
                -sum(t.amount_cents for t in one_offs) / max(len(history), 1)
            ),
            "habits": [
                {
                    "category_id": line.habit.category_id,
                    "key": line.habit.category.key if line.habit.category else None,
                    "custom_name": line.habit.category.custom_name if line.habit.category else None,
                    "monthly_cents": round(line.habit.cents),
                    "cents": line.cents,
                    "is_capped": line.is_capped,
                }
                for line in rest.lines
            ],
        },
    }


# --- By the week ------------------------------------------------------------


def in_weeks(
    session: Session, period: str, today: date, scope: BudgetScope | None = None
) -> dict[str, Any]:
    """Most numbers of a month are simply 12/52 of it by the week. These are known better:
    wages that come every few weeks, weekly budgets, and what was spent this week."""
    start, end = month_range(period)
    is_current = start <= today <= end
    coming = []
    if is_current:
        accounts = accounts_in(session, scope)
        coming = [p for p in still_coming(session, accounts, today, scope) if p.kind == "income"]
    income = [t for t in transactions_between(session, start, end, scope) if _is_income(t)]
    weeks = weeks_between_paydays(session, min(today, end))
    paydays: dict[str, set[date]] = defaultdict(set)
    for t in income:
        if t.amount_cents > 0:
            paydays[normalize_counterparty(t.counterparty_name)].add(t.booked_on)
    for p in coming:
        paydays[normalize_counterparty(p.name)].add(p.on)

    def by_week(name: str, cents: int) -> float:
        payer = normalize_counterparty(name)
        if payer in weeks and paydays[payer]:
            # A month has four or five weekly paydays, so share them out over the weeks.
            return cents / weeks[payer] / len(paydays[payer])
        return cents * 12 / 52

    by_category: dict[int, float] = defaultdict(float)
    for t in income:
        if t.category_id is not None:
            by_category[t.category_id] += by_week(t.counterparty_name, t.amount_cents)
    budgets = {
        c.id: c.weekly_budget_cents
        for c in session.scalars(
            select(Category)
            .join(Category.group)
            .where(
                Category.weekly_budget_cents.is_not(None), CategoryGroup.kind != GroupKind.INCOME
            )
        )
        if scope in (None, c.budget_scope)
    }
    return {
        "income_cents": round(sum(by_week(t.counterparty_name, t.amount_cents) for t in income)),
        "expected_income_cents": round(sum(by_week(p.name, p.amount_cents) for p in coming)),
        "income_by_category": {i: round(cents) for i, cents in by_category.items()},
        "budget_by_category": budgets,
        "this_week": _this_week(session, today, scope, budgets) if is_current else None,
    }


def _this_week(
    session: Session, today: date, scope: BudgetScope | None, budgets: dict[int, int]
) -> dict[str, Any]:
    monday = today - timedelta(days=today.weekday())
    spent: dict[int | None, int] = defaultdict(int)
    for t in _spending(session, monday, today, scope):
        spent[t.category_id] -= t.amount_cents
    # A yearly bill is paid from its reserve, not from the budget of a week.
    reserved = {s.id for s in active_subscriptions(session) if s.cadence != Cadence.MONTHLY}
    in_month: dict[int | None, int] = defaultdict(int)
    for t in _spending(session, today.replace(day=1), today, scope):
        if t.subscription_id not in reserved:
            in_month[t.category_id] -= t.amount_cents
    return {
        "from": monday,
        "spent_cents": sum(spent.values()),
        "by_category": {i: cents for i, cents in spent.items() if i is not None},
        "left_by_category": {
            i: left_this_week(weekly, in_month[i], today)["left_cents"]
            for i, weekly in budgets.items()
        },
    }
