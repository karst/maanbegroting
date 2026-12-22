"""Everything the dashboard shows. Returns keys and cents; the frontend makes the text.

Internal transfers never count as income or spending. A refund lowers its category.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from statistics import median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import (
    AccountType,
    BudgetScope,
    Cadence,
    DocType,
    Essentiality,
    GroupKind,
    ParseStatus,
)
from backend.models import (
    Account,
    Category,
    CategoryGroup,
    Subscription,
    Transaction,
    TransactionAttachment,
)
from backend.services.forecast import (
    Dismissals,
    active_subscriptions,
    charges_by_subscription,
    dismissed,
    known_until,
    predictions,
    subscription_categories,
    subscription_source,
)
from backend.services.subscription_detector import RULES, normalize_counterparty

FIXED_GROUPS = {"fixed_costs", "subscriptions"}
INBOX_SIZE = 5
INBOX_DAYS = 45
OVERDUE_GRACE = timedelta(days=7)
ROUND_TO_CENTS = 500


# --- Months -----------------------------------------------------------------


def parse_period(period: str) -> date:
    """First day of a YYYY-MM month."""
    year, month = period.split("-")
    return date(int(year), int(month), 1)


def _shift(month: date, by: int) -> date:
    index = month.year * 12 + month.month - 1 + by
    return date(index // 12, index % 12 + 1, 1)


def _last_day(month: date) -> date:
    return _shift(month, 1) - timedelta(days=1)


def month_range(period: str) -> tuple[date, date]:
    start = parse_period(period)
    return start, _last_day(start)


def _transactions(
    session: Session, start: date, end: date, scope: BudgetScope | None = None
) -> list[Transaction]:
    query = select(Transaction).where(
        Transaction.booked_on.between(start, end), Transaction.is_internal_transfer.is_(False)
    )
    if scope:
        query = query.join(Transaction.account).where(Account.budget_scope == scope)
    return list(session.scalars(query))


class _Totals:
    """Sums of one period, split the way every insight needs them."""

    def __init__(self, transactions: Iterable[Transaction], kinds: dict[int, GroupKind]):
        self.by_category: dict[int | None, int] = defaultdict(int)
        self.by_essentiality: dict[Essentiality, int] = defaultdict(int)
        self.income = self.expense = 0
        for t in transactions:
            self.by_category[t.category_id] += t.amount_cents
            kind = kinds.get(t.category_id)
            is_income = kind == GroupKind.INCOME if kind else t.amount_cents > 0
            if is_income:
                self.income += t.amount_cents
            else:
                self.expense -= t.amount_cents
                self.by_essentiality[t.essentiality] -= t.amount_cents


def _kinds(session: Session) -> dict[int, GroupKind]:
    rows = session.execute(select(Category.id, CategoryGroup.kind).join(Category.group))
    return {category_id: kind for category_id, kind in rows}


def _saved(session: Session, start: date, end: date) -> int:
    """Net amount moved from other own accounts to savings accounts."""
    moved = session.scalars(
        select(Transaction.amount_cents)
        .join(Account, Account.id == Transaction.transfer_account_id)
        .where(
            Transaction.booked_on.between(start, end),
            Transaction.is_internal_transfer.is_(True),
            Account.account_type == AccountType.SAVINGS,
        )
    )
    return -sum(moved)


def _percent(part: int, whole: int) -> float:
    return round(part / whole * 100, 1) if whole else 0.0


# --- Briefing ---------------------------------------------------------------


def briefing(
    session: Session, period: str, today: date, scope: BudgetScope | None = None
) -> dict[str, Any]:
    start = parse_period(period)
    end, days = _last_day(start), _last_day(start).day
    kinds = _kinds(session)
    totals = _Totals(_transactions(session, start, end, scope), kinds)
    before = _Totals(
        _transactions(session, _shift(start, -3), start - timedelta(days=1), scope), kinds
    )
    elapsed = min(max((today - start).days + 1, 0), days)

    groups = []
    for group in session.scalars(select(CategoryGroup).order_by(CategoryGroup.sort_order)):
        sign = 1 if group.kind == GroupKind.INCOME else -1
        lines = [
            {
                "category_id": category.id,
                "key": category.key,
                "custom_name": category.custom_name,
                "budget_cents": (budget := _budget_in(category, scope)),
                "actual_cents": sign * totals.by_category.get(category.id, 0),
                "average_cents": round(sign * before.by_category.get(category.id, 0) / 3),
                "pace_cents": budget * elapsed // days,
            }
            for category in group.categories
            if not category.is_archived or category.id in totals.by_category
        ]
        groups.append(
            {
                "key": group.key,
                "kind": group.kind,
                "budget_cents": sum(line["budget_cents"] for line in lines),
                "actual_cents": sum(line["actual_cents"] for line in lines),
                "average_cents": sum(line["average_cents"] for line in lines),
                "categories": lines,
            }
        )

    result = totals.income - totals.expense
    return {
        "period": period,
        "groups": groups,
        "uncategorized_cents": totals.by_category.get(None, 0),
        "net": {
            "income_cents": totals.income,
            "expense_cents": totals.expense,
            "result_cents": result,
            "result_percent": _percent(result, totals.income) if totals.income > 0 else None,
        },
        "saved_cents": _saved(session, start, end),
        "essentiality": {
            level.value: {
                "cents": totals.by_essentiality[level],
                "percent": _percent(totals.by_essentiality[level], totals.expense),
            }
            for level in Essentiality
        },
        "payslip": _payslip_check(session, period),
    }


def _budget_in(category: Category, scope: BudgetScope | None) -> int:
    return category.monthly_budget_cents if scope in (None, category.budget_scope) else 0


def _budget_total(session: Session, kind: GroupKind) -> int:
    return sum(
        session.scalars(
            select(Category.monthly_budget_cents)
            .join(Category.group)
            .where(CategoryGroup.kind == kind, Category.is_archived.is_(False))
        )
    )


def _payslip_check(session: Session, period: str) -> dict[str, int] | None:
    slips = [
        slip
        for slip in session.scalars(
            select(TransactionAttachment).where(
                TransactionAttachment.doc_type == DocType.PAYSLIP,
                TransactionAttachment.parse_status == ParseStatus.CONFIRMED,
            )
        )
        if (slip.parsed_json or {}).get("period_month") == period
        and (slip.parsed_json or {}).get("net_cents") is not None
    ]
    if not slips:
        return None
    net = sum(slip.parsed_json["net_cents"] for slip in slips)
    received = sum(slip.transaction.amount_cents for slip in slips)
    return {
        "net_cents": net,
        "received_cents": received,
        "difference_cents": received - net,
        "budgeted_income_cents": _budget_total(session, GroupKind.INCOME),
    }


# --- Safe to spend ----------------------------------------------------------


def safe_to_spend(session: Session, today: date) -> dict[str, Any]:
    start = today.replace(day=1)
    end = _last_day(start)
    totals = _Totals(_transactions(session, start, end), _kinds(session))
    coming = predictions(session, today, end)
    incoming = [p for p in coming if p.kind == "income"]
    income = max(
        _budget_total(session, GroupKind.INCOME),
        totals.income + sum(e.amount_cents for e in incoming),
    )

    expected: dict[int | None, int] = defaultdict(int)
    for p in coming:
        if p.kind == "charge" and not p.is_internal:
            expected[p.category_id] -= p.amount_cents
    # What the user has removed does not need to be reserved from the budget either.
    removed: dict[int | None, int] = defaultdict(int)
    categories = subscription_categories(session)
    category_of = {subscription_source(s): categories[s.id] for s in active_subscriptions(session)}
    for row in dismissed(session, start, end):
        if row.source in category_of:
            removed[category_of[row.source]] -= row.amount_cents

    # A fixed cost not paid yet is reserved in full, whether or not it was detected.
    upcoming = 0
    fixed = session.scalars(
        select(Category).join(Category.group).where(CategoryGroup.key.in_(FIXED_GROUPS))
    )
    for category in fixed:
        spent = -totals.by_category.get(category.id, 0)
        upcoming += max(
            category.monthly_budget_cents - removed[category.id] - spent,
            expected.pop(category.id, 0),
            0,
        )
    upcoming += sum(expected.values())

    still_to_save = max(_budget_total(session, GroupKind.SAVING) - _saved(session, start, end), 0)
    free = income - totals.expense - upcoming - still_to_save
    days_left = (end - today).days + 1
    return {
        "income_cents": income,
        "received_cents": totals.income,
        "expected_income": [
            {"name": e.name, "date": e.on, "amount_cents": e.amount_cents} for e in incoming
        ],
        "spent_cents": totals.expense,
        "upcoming_cents": upcoming,
        "still_to_save_cents": still_to_save,
        "free_cents": free,
        "days_left": days_left,
        "per_day_cents": max(free, 0) // days_left,
    }


def month_calendar(session: Session, today: date) -> list[dict[str, Any]]:
    """Every day of this month: what was spent, and what is still expected to go out and come in."""
    start = today.replace(day=1)
    end = _last_day(start)
    spent: dict[date, int] = defaultdict(int)
    for t in _transactions(session, start, end):
        if t.amount_cents < 0:
            spent[t.booked_on] -= t.amount_cents
    expected: dict[date, list[dict[str, Any]]] = defaultdict(list)
    income: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for p in predictions(session, today, end):
        item = {"name": p.name, "amount_cents": abs(p.amount_cents)}
        if p.kind == "income":
            income[max(p.on, today)].append(item)
        else:
            expected[p.on].append(item)
    days = (start + timedelta(days=n) for n in range(end.day))
    return [
        {
            "date": d,
            "spent_cents": spent[d],
            "expected": expected[d],
            "expected_income": income[d],
        }
        for d in days
    ]


def trend(session: Session, period: str, months: int = 6) -> list[dict[str, Any]]:
    last = parse_period(period)
    kinds = _kinds(session)
    result = []
    for offset in range(1 - months, 1):
        month = _shift(last, offset)
        totals = _Totals(_transactions(session, month, _last_day(month)), kinds)
        result.append(
            {
                "period": f"{month:%Y-%m}",
                "income_cents": totals.income,
                "expense_cents": totals.expense,
            }
        )
    return result


# --- Subscription radar -----------------------------------------------------


def subscription_radar(session: Session, today: date) -> dict[str, list[dict[str, Any]]]:
    """Price increases, charges that stopped coming, and what to set aside monthly."""
    active = active_subscriptions(session)
    skipped = Dismissals(session)
    known, charges = known_until(session, today), charges_by_subscription(session)
    return {
        "price_increases": [
            {
                "subscription_id": s.id,
                "name": s.name,
                "previous_amount_cents": s.previous_amount_cents,
                "amount_cents": s.amount_cents,
            }
            for s in active
            if s.previous_amount_cents is not None and s.amount_cents > s.previous_amount_cents
        ],
        "overdue": [
            {"subscription_id": s.id, "name": s.name, "expected_on": s.next_expected_on}
            for s in active
            if s.next_expected_on
            and s.next_expected_on + OVERDUE_GRACE < known(charges.get(s.id, []))
            and not skipped.contains(subscription_source(s), s.next_expected_on)
        ],
        "sinking_funds": [
            {
                "subscription_id": s.id,
                "name": s.name,
                "amount_cents": s.amount_cents,
                "next_expected_on": s.next_expected_on,
                "monthly_cents": _monthly(s),
            }
            for s in active
            if s.cadence != Cadence.MONTHLY
        ],
    }


def _monthly(subscription: Subscription) -> int:
    months = RULES[subscription.cadence].months
    return -(-subscription.amount_cents // months)  # rounded up


# --- Check inbox ------------------------------------------------------------


def check_inbox(session: Session, today: date) -> list[dict[str, Any]]:
    """The few recent expenses most worth a look, largest first."""
    history: dict[str, list[int]] = defaultdict(list)
    since = today - timedelta(days=INBOX_DAYS)
    items = []
    for t in session.scalars(
        select(Transaction)
        .where(Transaction.amount_cents < 0, Transaction.is_internal_transfer.is_(False))
        .order_by(Transaction.booked_on, Transaction.id)
    ):
        earlier = history[normalize_counterparty(t.counterparty_name)]
        reason = None
        if len(earlier) >= 3 and t.amount_cents < 2 * median(earlier):
            reason = "unusual_amount"
        elif t.essentiality == Essentiality.UNKNOWN:
            reason = "unlabelled" if earlier else "new_counterparty"
        earlier.append(t.amount_cents)
        if reason and not t.is_checked and t.booked_on >= since:
            items.append({"reason": reason, "transaction": t})
    items.sort(key=lambda item: item["transaction"].amount_cents)
    return items[:INBOX_SIZE]


# --- Budget proposal --------------------------------------------------------


def propose_budget(session: Session, today: date, max_months: int = 6) -> dict[str, Any]:
    """Average of the last full months. Yearly and quarterly charges are spread evenly
    instead, because an average over a few months would miss or exaggerate them."""
    this_month = today.replace(day=1)
    first = session.scalar(select(Transaction.booked_on).order_by(Transaction.booked_on).limit(1))
    months = 0
    if first:
        first_full = first.replace(day=1) if first.day <= 3 else _shift(first, 1)
        available = (this_month.year - first_full.year) * 12 + this_month.month - first_full.month
        months = min(max(available, 0), max_months)
    if not months:
        return {"months_used": 0, "categories": []}

    spread = {s.id: s for s in active_subscriptions(session) if s.cadence != Cadence.MONTHLY}
    totals: dict[int | None, int] = defaultdict(int)
    for t in _transactions(session, _shift(this_month, -months), this_month - timedelta(days=1)):
        if t.subscription_id not in spread:
            totals[t.category_id] += t.amount_cents
    reserve: dict[int | None, int] = defaultdict(int)
    categories = subscription_categories(session)
    for subscription in spread.values():
        reserve[categories[subscription.id]] += _monthly(subscription)

    proposal = []
    for category in session.scalars(
        select(Category)
        .join(Category.group)
        .order_by(CategoryGroup.sort_order, Category.sort_order)
    ):
        total = totals.get(category.id, 0)
        if category.group.kind == GroupKind.INCOME:
            steps = total // (months * ROUND_TO_CENTS)
        else:
            steps = -((total - reserve[category.id] * months) // (months * ROUND_TO_CENTS))
        if steps > 0:
            proposal.append(
                {
                    "category_id": category.id,
                    "key": category.key,
                    "proposed_cents": steps * ROUND_TO_CENTS,
                }
            )
    return {"months_used": months, "categories": proposal}
