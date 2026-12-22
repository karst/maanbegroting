"""The monthly plan: what comes in, what is fixed, the jars, and how to divide the rest.

Fixed costs follow from what is recurring and cannot be chosen. Everything else can: the
app suggests an amount per jar, and the user may take it over or set another. What is left
goes to the emergency fund, savings goals and leisure, in shares the user sets.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.enums import Cadence, Essentiality, GroupKind, SubscriptionReview
from backend.models import (
    Account,
    BudgetPlan,
    Category,
    CategoryGroup,
    SavingsGoal,
    Subscription,
    Transaction,
)
from backend.services.forecast import active_subscriptions, subscription_categories
from backend.services.insights import FIXED_GROUPS
from backend.services.ledger import balance
from backend.services.outlook import full_months, transactions_in
from backend.services.subscription_detector import RULES, add_months

ROUND_TO_CENTS = 500
# A jar is never suggested below this part of what is usually spent on it.
LOWEST_PART = 0.5
MONTHS_AHEAD = 12
EMERGENCY_MONTHS = 3


def to_month(weekly_cents: int) -> int:
    return round(weekly_cents * 52 / 12)


def to_week(monthly_cents: int) -> int:
    return round(monthly_cents * 12 / 52)


def _up(cents: float, step: int = ROUND_TO_CENTS) -> int:
    return -int(-cents // step) * step


def _down(cents: float, step: int = ROUND_TO_CENTS) -> int:
    return int(cents // step) * step


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month


def get_plan(session: Session) -> BudgetPlan | None:
    return session.get(BudgetPlan, 1)


def start_plan(session: Session) -> BudgetPlan:
    """The settings, made on the first choice of the user."""
    plan = get_plan(session)
    if plan is None:
        plan = BudgetPlan(id=1)
        session.add(plan)
        session.flush()
    return plan


def make_plan(session: Session, today: date) -> dict[str, Any]:
    chosen = get_plan(session)
    settings = chosen or BudgetPlan(
        id=1, emergency_share=50, goals_share=30, leisure_share=20
    )  # not stored
    start = today.replace(day=1)
    past = _Past(session, start)
    this_month = transactions_in(session, start)
    subscriptions = active_subscriptions(session)
    category_of = subscription_categories(session)
    monthly = [s for s in subscriptions if s.cadence == Cadence.MONTHLY]
    yearly = [s for s in subscriptions if s.cadence != Cadence.MONTHLY]
    pots = _Pots(session, start)

    usual_income = past.income()
    income = usual_income if settings.income_cents is None else settings.income_cents
    # A yearly bill is paid from its reserve, not from a jar.
    from_reserve = {s.id for s in yearly}
    from_jars = [t for t in this_month if t.subscription_id not in from_reserve]
    fixed, jars = _fixed_and_jars(session, past, from_jars, monthly, category_of, today)
    goal_accounts = set(session.scalars(select(SavingsGoal.account_id)))
    is_shared = settings.bills_account_id in goal_accounts | {settings.emergency_account_id}
    bills = _bills(
        yearly, category_of, this_month, start, pots.get(settings.bills_account_id), is_shared
    )
    uncategorized = past.average(None)
    committed = sum(line["cents"] for line in fixed) + bills["monthly_cents"] + uncategorized
    _suggest(jars, income - committed if income else None)
    left = income - committed - sum(jar["cents"] for jar in jars)

    essential = sum(j["cents"] for j in jars if j["essentiality"] == Essentiality.ESSENTIAL)
    emergency = _emergency(settings, pots)
    emergency["suggested_cents"] = _up(EMERGENCY_MONTHS * (committed + essential), 10000)
    goals = _goals(session, pots, start)
    leisure = _divide(max(left, 0), settings, emergency, goals, start)
    return {
        "is_started": chosen is not None,
        "months_used": past.count,
        "income": {
            "cents": income,
            "usual_cents": usual_income,
            "is_own": settings.income_cents is not None,
        },
        "fixed": {"cents": sum(line["cents"] for line in fixed), "lines": fixed},
        "uncategorized_cents": uncategorized,
        "bills": bills,
        "jars": jars,
        "left_cents": left,
        "shares": {
            "emergency": settings.emergency_share,
            "goals": settings.goals_share,
            "leisure": settings.leisure_share,
        },
        "emergency": emergency,
        "goals": goals,
        "leisure_cents": leisure,
        "set_aside_cents": bills["monthly_cents"]
        + emergency["monthly_cents"]
        + sum(goal["monthly_cents"] for goal in goals),
        "moves": _moves(pots, bills, emergency, goals),
    }


def planned_saving(session: Session, today: date) -> tuple[int, int] | None:
    """What to set aside this month, and what comes back from savings to pay bills. None
    while the user has no plan."""
    if get_plan(session) is None:
        return None
    plan = make_plan(session, today)
    return plan["set_aside_cents"], plan["bills"]["back_cents"]


# --- The months before ------------------------------------------------------


class _Past:
    """The full months of bank history, for averages per category."""

    def __init__(self, session: Session, this_month: date):
        # Recurring costs count for what they cost now, unless the user said they are not.
        recurring = set(
            session.scalars(
                select(Subscription.id).where(
                    Subscription.review_status != SubscriptionReview.DISMISSED
                )
            )
        )
        self._income: list[int] = []
        self._spent: dict[int | None, int] = defaultdict(int)
        months = full_months(session, this_month)
        self.count = len(months)
        for month in months:
            income = 0
            for t in transactions_in(session, month):
                kind = t.category.group.kind if t.category else None
                if kind == GroupKind.INCOME or (kind is None and t.amount_cents > 0):
                    income += t.amount_cents
                elif t.subscription_id not in recurring:
                    self._spent[t.category_id] -= t.amount_cents
            self._income.append(income)

    def income(self) -> int:
        """The middle month, so that one tax refund does not raise every month."""
        return max(_down(median(self._income)), 0) if self._income else 0

    def average(self, category_id: int | None) -> int:
        """Usual spending besides recurring costs."""
        return max(round(self._spent[category_id] / self.count), 0) if self.count else 0


# --- Fixed costs and jars ---------------------------------------------------


def _fixed_and_jars(
    session: Session,
    past: _Past,
    this_month: list[Transaction],
    monthly: list[Subscription],
    category_of: dict[int, int | None],
    today: date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    recurring: dict[int | None, list[Subscription]] = defaultdict(list)
    for s in monthly:
        recurring[category_of[s.id]].append(s)
    fixed, others, jars = [], [], []
    fixed += [_fixed_line(s, None) for s in recurring.pop(None, [])]
    for category in session.scalars(
        select(Category)
        .join(Category.group)
        .where(CategoryGroup.kind == GroupKind.EXPENSE)
        .order_by(CategoryGroup.sort_order, Category.sort_order, Category.id)
    ):
        costs = recurring.get(category.id, [])
        average = past.average(category.id)
        spent = [t for t in this_month if t.category_id == category.id]
        is_group_fixed = category.group.key in FIXED_GROUPS
        if is_group_fixed or (costs and not average and not category.has_budget):
            fixed += [_fixed_line(s, category) for s in costs]
            if is_group_fixed and average >= ROUND_TO_CENTS / 5:
                others.append(_fixed_line(None, category) | {"cents": average})
        elif not category.is_archived:
            jars.append(_jar(category, sum(s.amount_cents for s in costs), average, spent, today))
    fixed.sort(key=lambda line: -line["cents"])
    return fixed + others, jars


def _fixed_line(subscription: Subscription | None, category: Category | None) -> dict[str, Any]:
    return {
        "subscription_id": subscription.id if subscription else None,
        "name": subscription.name if subscription else None,
        "category_id": category.id if category else None,
        "key": category.key if category else None,
        "custom_name": category.custom_name if category else None,
        "cents": subscription.amount_cents if subscription else 0,
    }


def _jar(
    category: Category, fixed: int, average: int, spent: list[Transaction], today: date
) -> dict[str, Any]:
    used = -sum(t.amount_cents for t in spent)
    budget = max(category.monthly_budget_cents, fixed) if category.has_budget else 0
    return {
        "category_id": category.id,
        "key": category.key,
        "custom_name": category.custom_name,
        "group_key": category.group.key,
        "essentiality": category.default_essentiality,
        "is_chosen": category.has_budget,
        "cents": budget,
        "weekly_cents": category.weekly_budget_cents,
        "fixed_cents": fixed,
        "average_cents": average + fixed,
        "suggested_cents": 0,
        "is_lowered": False,
        "spent_cents": used,
        "left_cents": budget - used,
        "week": _this_week(category.weekly_budget_cents, used, today),
    }


def _this_week(weekly: int | None, spent: int, today: date) -> dict[str, Any] | None:
    """What may still be spent until Sunday. What was not spent in earlier weeks of the
    month is added, what was spent too much is taken off."""
    if weekly is None:
        return None
    last = add_months(today.replace(day=1), 1) - timedelta(days=1)
    until = min(today + timedelta(days=6 - today.weekday()), last)
    return {"left_cents": round(weekly * until.day / 7) - spent, "until": until}


def _suggest(jars: list[dict[str, Any]], available: int | None) -> None:
    """Suggest what is usually spent, or less for what can be missed when it does not fit."""
    needed = 0
    can_give = []
    for jar in jars:
        jar["suggested_cents"] = _up(jar["average_cents"])
        if jar["is_chosen"]:
            needed += jar["cents"]
        elif jar["essentiality"] == Essentiality.ESSENTIAL:
            needed += jar["suggested_cents"]
        else:
            can_give.append(jar)
    wanted = sum(jar["suggested_cents"] for jar in can_give)
    room = wanted if available is None else max(available - needed, 0)
    if wanted > room:
        part = max(room / wanted, LOWEST_PART)
        for jar in can_give:
            lower = max(_down(jar["suggested_cents"] * part), jar["fixed_cents"])
            jar["is_lowered"] = lower < jar["suggested_cents"]
            jar["suggested_cents"] = lower
    for jar in jars:
        if not jar["is_chosen"]:
            jar["cents"] = jar["suggested_cents"]
            jar["left_cents"] = jar["cents"] - jar["spent_cents"]


# --- Money on savings accounts ----------------------------------------------


@dataclass
class _Pot:
    account: Account
    now: int
    at_start: int  # what is not yet spoken for of the balance at the start of this month
    moved: int  # to it this month, on balance

    def take(self, wanted: int | None) -> tuple[int, int]:
        """Reserve a part for one purpose: of the balance now, and at the start."""
        parts = []
        for balance_then in (self.now, self.at_start):
            part = max(balance_then, 0) if wanted is None else min(max(balance_then, 0), wanted)
            parts.append(part)
        self.now -= parts[0]
        self.at_start -= parts[1]
        return parts[0], parts[1]


class _Pots:
    """One savings account can hold money for several purposes: first the bills, then the
    emergency fund, then the goals."""

    def __init__(self, session: Session, start: date):
        self._session, self._start = session, start
        self._pots: dict[int, _Pot] = {}

    def get(self, account_id: int | None) -> _Pot | None:
        if account_id is None:
            return None
        if account_id not in self._pots:
            account = self._session.get(Account, account_id)
            if account is None:
                return None
            moved = -(
                self._session.scalar(
                    select(func.sum(Transaction.amount_cents)).where(
                        Transaction.transfer_account_id == account_id,
                        Transaction.is_internal_transfer.is_(True),
                        Transaction.booked_on >= self._start,
                    )
                )
                or 0
            )
            now = balance(self._session, account)
            self._pots[account_id] = _Pot(account, now, now - moved, moved)
        return self._pots[account_id]


# --- Yearly and quarterly bills ---------------------------------------------


def _bills(
    subscriptions: list[Subscription],
    category_of: dict[int, int | None],
    this_month: list[Transaction],
    start: date,
    pot: _Pot | None,
    is_shared: bool,
) -> dict[str, Any]:
    lines = []
    due: dict[int, int] = defaultdict(int)  # months from now -> what must be paid
    names: dict[int, list[str]] = defaultdict(list)
    steady = expected = 0
    for s in subscriptions:
        step = RULES[s.cadence].months
        part = -(-s.amount_cents // step)
        steady += part
        paid = -sum(t.amount_cents for t in this_month if t.subscription_id == s.id)
        on = s.next_expected_on
        while on and (on < start or (paid > 0 and _months_between(start, on) == 0)):
            on = add_months(on, step)
        if paid > 0:
            due[0] += paid
            names[0].append(s.name)
            expected += paid
        elif on:
            expected += max(s.amount_cents - part * _months_between(start, on), 0)
        coming = on
        while coming and _months_between(start, coming) <= MONTHS_AHEAD:
            ahead = _months_between(start, coming)
            due[ahead] += s.amount_cents
            names[ahead].append(s.name)
            coming = add_months(coming, step)
        lines.append(
            {
                "subscription_id": s.id,
                "name": s.name,
                "category_id": category_of[s.id],
                "cadence": s.cadence,
                "amount_cents": s.amount_cents,
                "monthly_cents": part,
                "next_on": on,
                "is_paid": paid > 0,
            }
        )
    lines.sort(key=lambda line: (line["next_on"] or date.max, line["name"]))

    monthly, reason, saved, reserve = steady, None, 0, 0
    if pot:
        saved, reserve = pot.take(expected if is_shared else None)
        total = 0
        for ahead in sorted(due):
            total += due[ahead]
            needed = -(-(total - reserve) // max(ahead, 1))
            if needed > monthly:
                monthly, reason = needed, names[ahead][0]
    return {
        "account_id": pot.account.id if pot else None,
        "lines": lines,
        "steady_cents": steady,
        "monthly_cents": monthly,
        "catch_up_name": reason,
        "saved_cents": saved,
        "due_cents": due[0],
        "back_cents": min(due[0], reserve + monthly) if pot else 0,
    }


# --- Dividing what is left --------------------------------------------------


def _emergency(settings: BudgetPlan, pots: _Pots) -> dict[str, Any]:
    target = settings.emergency_target_cents or 0
    pot = pots.get(settings.emergency_account_id)
    saved, at_start = pot.take(target) if pot else (0, 0)
    return {
        "account_id": settings.emergency_account_id,
        "target_cents": settings.emergency_target_cents,
        "saved_cents": saved,
        "open_cents": max(target - at_start, 0),
        "monthly_cents": 0,
        "ready_on": None,
    }


def _goals(session: Session, pots: _Pots, start: date) -> list[dict[str, Any]]:
    result = []
    rows = session.scalars(select(SavingsGoal))
    for goal in sorted(rows, key=lambda g: (g.target_on or date.max, g.id)):
        pot = pots.get(goal.account_id)
        saved, at_start = pot.take(goal.target_cents) if pot else (goal.saved_cents,) * 2
        result.append(
            {
                "id": goal.id,
                "name": goal.name,
                "target_cents": goal.target_cents,
                "target_on": goal.target_on,
                "account_id": goal.account_id,
                "saved_cents": saved,
                "open_cents": max(goal.target_cents - at_start, 0),
                "monthly_cents": 0,
                "short_cents": 0,
                "ready_on": None,
            }
        )
    return result


def _divide(
    left: int,
    settings: BudgetPlan,
    emergency: dict[str, Any],
    goals: list[dict[str, Any]],
    start: date,
) -> int:
    """Fill in the monthly amounts, and return what stays for leisure. A purpose that is
    reached leaves its share to the others."""
    wanted = sum(goal["open_cents"] for goal in goals)
    shares = {
        "emergency": settings.emergency_share if emergency["open_cents"] else 0,
        "goals": settings.goals_share if wanted else 0,
        "leisure": settings.leisure_share,
    }
    total = sum(shares.values())
    if total and shares["emergency"]:
        part = _down(left * shares["emergency"] / total, 100)
        emergency["monthly_cents"] = min(part, emergency["open_cents"])
        emergency["ready_on"] = _ready_on(emergency, start)
    left -= emergency["monthly_cents"]
    total = shares["goals"] + shares["leisure"]
    if shares["goals"]:
        pool = min(_down(left * shares["goals"] / total, 100), wanted)
        left -= pool
        left += _fill_goals(goals, pool, start)
    return left


def _fill_goals(goals: list[dict[str, Any]], pool: int, start: date) -> int:
    """Those with a date first, then the rest in equal parts. Returns what is not needed."""
    for goal in goals:
        if goal["target_on"]:
            months = max(_months_between(start, goal["target_on"]), 1)
            needed = -(-goal["open_cents"] // months)
            goal["monthly_cents"] = min(needed, pool)
            goal["short_cents"] = needed - goal["monthly_cents"]
            pool -= goal["monthly_cents"]
    for only_undated in (True, False):
        waiting = [
            g
            for g in goals
            if g["open_cents"] > g["monthly_cents"] and not (only_undated and g["target_on"])
        ]
        waiting.sort(key=lambda g: g["open_cents"] - g["monthly_cents"])
        for index, goal in enumerate(waiting):
            extra = min(pool // (len(waiting) - index), goal["open_cents"] - goal["monthly_cents"])
            goal["monthly_cents"] += extra
            pool -= extra
    for goal in goals:
        goal["ready_on"] = _ready_on(goal, start)
    return pool


def _ready_on(purpose: dict[str, Any], start: date) -> date | None:
    """The month in which it is reached at this pace, when that is within sight."""
    if not purpose["monthly_cents"]:
        return None
    months = -(-purpose["open_cents"] // purpose["monthly_cents"])
    return add_months(start, months - 1) if months <= 600 else None


def _moves(
    pots: _Pots, bills: dict[str, Any], emergency: dict[str, Any], goals: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Per savings account: what should go there this month, and what already did."""
    planned: dict[int | None, int] = defaultdict(int)
    for purpose in (bills, emergency, *goals):
        planned[purpose["account_id"]] += purpose["monthly_cents"]
    result = []
    for account_id, cents in planned.items():
        back = bills["back_cents"] if account_id == bills["account_id"] else 0
        pot = pots.get(account_id)
        if cents or back:
            moved = pot.moved if pot else 0
            result.append(
                {
                    "account_id": account_id,
                    "account_name": pot.account.name if pot else None,
                    "planned_cents": cents,
                    "back_cents": back,
                    "moved_cents": moved,
                    "left_cents": cents - back - moved,
                }
            )
    return result
