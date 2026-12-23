"""Categories, budget, subscriptions and the dashboard insights."""

from datetime import date
from datetime import date as date_type
from typing import Any, Self

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from backend.api.deps import Db, Period, PositiveCents, RowId, Today, found
from backend.api.transactions import TransactionOut, transaction_out
from backend.enums import (
    AccountType,
    BudgetScope,
    Cadence,
    Essentiality,
    GroupKind,
    LinkStatus,
    Origin,
    SubscriptionReview,
    SubscriptionTag,
)
from backend.models import (
    Category,
    CategoryGroup,
    DismissedPrediction,
    Subscription,
    Transaction,
    TransferLink,
)
from backend.services import forecast, insights
from backend.services.details import Part, details, in_weeks
from backend.services.outlook import outlook
from backend.services.plan import planned_saving
from backend.services.subscription_detector import (
    add_months,
    normalize_counterparty,
    run_detector,
)
from backend.services.weeks import to_month

router = APIRouter(prefix="/api", tags=["budget"])


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    group_id: int
    key: str | None
    custom_name: str | None
    weekly_budget_cents: int | None
    monthly_budget_cents: int
    has_budget: bool
    budget_scope: BudgetScope
    default_essentiality: Essentiality
    is_archived: bool


class GroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    key: str
    kind: GroupKind
    categories: list[CategoryOut]


class CategoryIn(BaseModel):
    group_id: int = Field(ge=1, le=2**63 - 1)
    custom_name: str = Field(min_length=1, max_length=120)
    monthly_budget_cents: PositiveCents = 0
    budget_scope: BudgetScope = BudgetScope.SOLO
    default_essentiality: Essentiality = Essentiality.UNKNOWN


class CategoryPatch(BaseModel):
    custom_name: str = Field(default="", min_length=1, max_length=120)
    budget_scope: BudgetScope = BudgetScope.SOLO
    default_essentiality: Essentiality = Essentiality.UNKNOWN
    is_archived: bool = False


class CategoryBudget(BaseModel):
    """By the week or by the month. With neither, the category has no budget anymore."""

    category_id: int = Field(ge=1, le=2**63 - 1)
    weekly_budget_cents: PositiveCents | None = None
    monthly_budget_cents: PositiveCents | None = None

    @model_validator(mode="after")
    def _one_of_both(self) -> Self:
        if self.weekly_budget_cents is not None and self.monthly_budget_cents is not None:
            raise ValueError("choose a week or a month")
        return self


class BudgetIn(BaseModel):
    budgets: list[CategoryBudget] = Field(max_length=500)


class SubscriptionIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    amount_cents: PositiveCents
    cadence: Cadence
    tag: SubscriptionTag | None = None
    category_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    price_if_reenabled_cents: PositiveCents | None = None
    next_expected_on: date | None = None


class SubscriptionPatch(BaseModel):
    name: str = Field(default="", min_length=1, max_length=255)
    amount_cents: PositiveCents = 0
    review_status: SubscriptionReview = SubscriptionReview.ACCEPTED
    tag: SubscriptionTag | None = None
    category_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    price_if_reenabled_cents: PositiveCents | None = None
    next_expected_on: date | None = None


class SubscriptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    amount_cents: int
    previous_amount_cents: int | None
    cadence: Cadence
    tag: SubscriptionTag | None
    review_status: SubscriptionReview
    origin: Origin
    price_if_reenabled_cents: int | None
    category_id: int | None
    first_seen_on: date | None
    last_seen_on: date | None
    next_expected_on: date | None
    via_paypal: bool = False


class PredictionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: str
    source: str
    name: str
    date: date_type = Field(validation_alias="on")
    amount_cents: int
    is_late: bool
    account_id: int | None
    subscription_id: int | None
    category_id: int | None
    rhythm: str
    is_internal: bool
    awaits_statement: bool


class DismissedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    date: date_type = Field(validation_alias="expected_on")
    amount_cents: int


class Predictions(BaseModel):
    items: list[PredictionOut]
    dismissed: list[DismissedOut]
    # The payments each source is based on, newest first.
    history: dict[str, list[TransactionOut]]


class DismissIn(BaseModel):
    source: str = Field(max_length=300)
    date: date_type


class InboxItem(BaseModel):
    reason: str
    transaction: TransactionOut


class Inbox(BaseModel):
    transactions: list[InboxItem]
    discovered_subscriptions: int
    suggested_transfers: int


# --- Categories and budget ---


@router.get("/categories")
def list_categories(db: Db) -> list[GroupOut]:
    groups = db.scalars(select(CategoryGroup).order_by(CategoryGroup.sort_order))
    return [GroupOut.model_validate(group) for group in groups]


@router.post("/categories", status_code=201)
def create_category(body: CategoryIn, db: Db) -> CategoryOut:
    group = found(db, CategoryGroup, body.group_id)
    category = Category(
        **body.model_dump(),
        has_budget=body.monthly_budget_cents > 0,
        sort_order=len(group.categories),
    )
    db.add(category)
    db.commit()
    return CategoryOut.model_validate(category)


@router.patch("/categories/{category_id}")
def update_category(category_id: RowId, body: CategoryPatch, db: Db) -> CategoryOut:
    category = found(db, Category, category_id)
    for name, value in body.model_dump(exclude_unset=True).items():
        setattr(category, name, value)
    db.commit()
    return CategoryOut.model_validate(category)


@router.put("/budget")
def set_budget(body: BudgetIn, db: Db) -> dict[str, bool]:
    for item in body.budgets:
        category = found(db, Category, item.category_id)
        weekly, monthly = item.weekly_budget_cents, item.monthly_budget_cents
        category.weekly_budget_cents = weekly
        category.monthly_budget_cents = monthly or 0 if weekly is None else to_month(weekly)
        category.has_budget = weekly is not None or monthly is not None
    db.commit()
    return {"ok": True}


# --- Subscriptions ---


@router.get("/subscriptions")
def list_subscriptions(
    db: Db, review_status: SubscriptionReview | None = None
) -> list[SubscriptionOut]:
    query = select(Subscription).order_by(Subscription.name)
    if review_status:
        query = query.where(Subscription.review_status == review_status)
    through = _through_paypal(db)
    return [
        SubscriptionOut.model_validate(row).model_copy(update={"via_paypal": row.id in through})
        for row in db.scalars(query)
    ]


def _through_paypal(db: Db) -> set[int]:
    """Subscriptions of which the last charge ran through PayPal."""
    last = {
        t.subscription_id: t
        for t in db.scalars(
            select(Transaction)
            .where(Transaction.subscription_id.is_not(None))
            .order_by(Transaction.booked_on, Transaction.id)
        )
    }
    return {
        subscription_id
        for subscription_id, t in last.items()
        if t.account.account_type == AccountType.PAYPAL
        or "paypal" in f"{t.counterparty_name} {t.description}".casefold()
    }


@router.post("/subscriptions", status_code=201)
def create_subscription(body: SubscriptionIn, db: Db) -> SubscriptionOut:
    if body.category_id:
        found(db, Category, body.category_id)
    subscription = Subscription(
        **body.model_dump(),
        normalized_counterparty=normalize_counterparty(body.name),
        review_status=SubscriptionReview.ACCEPTED,
        origin=Origin.MANUAL,
    )
    db.add(subscription)
    db.commit()
    return SubscriptionOut.model_validate(subscription)


@router.post("/subscriptions/detect")
def detect_now(db: Db) -> dict[str, int]:
    new = run_detector(db)
    db.commit()
    return {"found": len(new)}


@router.patch("/subscriptions/{subscription_id}")
def update_subscription(subscription_id: RowId, body: SubscriptionPatch, db: Db) -> SubscriptionOut:
    subscription = found(db, Subscription, subscription_id)
    if body.category_id:
        found(db, Category, body.category_id)
    for name, value in body.model_dump(exclude_unset=True).items():
        setattr(subscription, name, value)
    db.commit()
    return SubscriptionOut.model_validate(subscription)


# --- Insights ---


@router.get("/briefing")
def get_briefing(
    db: Db, today: Today, period: Period, scope: BudgetScope | None = None
) -> dict[str, Any]:
    report = insights.briefing(db, period, today, scope)
    is_current = period == f"{today:%Y-%m}" and scope is None
    saving = planned_saving(db, today) if is_current else None
    return {
        **report,
        "outlook": outlook(db, period, today, scope),
        "week": in_weeks(db, period, today, scope),
        "saving_target_cents": saving[0] - saving[1] if saving else None,
        "still_to_save_cents": (
            insights.left_to_save(*saving, report["saved_cents"]) if saving else None
        ),
    }


@router.get("/briefing/details")
def get_details(
    db: Db, today: Today, period: Period, part: Part, scope: BudgetScope | None = None
) -> dict[str, Any]:
    """The payments behind one number of the briefing."""
    return details(db, part, period, today, scope)


@router.get("/dashboard")
def get_dashboard(db: Db, today: Today) -> dict[str, Any]:
    month_end = outlook(db, f"{today:%Y-%m}", today)["month_end"]
    return {
        "today": today,
        "month_end_cents": month_end["result_cents"] if month_end["months_used"] else None,
        "safe_to_spend": insights.safe_to_spend(db, today, planned_saving(db, today)),
        "radar": insights.subscription_radar(db, today),
        "month": insights.month_calendar(db, today),
    }


@router.get("/trend")
def get_trend(db: Db, period: Period) -> list[dict[str, Any]]:
    """Income and spending of the six months up to and including `period`."""
    return insights.trend(db, period)


def _last_predicted_day(today: date) -> date:
    last_month = add_months(today.replace(day=1), forecast.MONTHS_AHEAD)
    return insights.month_range(f"{last_month:%Y-%m}")[1]


@router.get("/predictions")
def get_predictions(db: Db, today: Today, period: Period | None = None) -> Predictions:
    """Income and charges still expected in a month, up to a year ahead. In past months only
    what is not known yet: charges on a credit card without its statement."""
    start, end = insights.month_range(period or f"{today:%Y-%m}")
    if end > _last_predicted_day(today):
        return Predictions(items=[], dismissed=[], history={})
    items = [p for p in forecast.predictions(db, today, end, since=start) if p.on >= start]
    removed = forecast.dismissed(db, start, end) if end >= today else []
    return Predictions(
        items=[PredictionOut.model_validate(p) for p in items],
        dismissed=[DismissedOut.model_validate(row) for row in removed],
        history={
            source: [transaction_out(t) for t in based_on]
            for source, based_on in {p.source: p.based_on for p in items}.items()
        },
    )


@router.post("/predictions/dismissed", status_code=201)
def dismiss_prediction(body: DismissIn, db: Db, today: Today) -> DismissedOut:
    """For a payment that is certain not to happen. Only this one, not later ones."""
    end = min(body.date, _last_predicted_day(today))
    prediction = next(
        (
            p
            for p in forecast.predictions(db, today, end, since=body.date)
            if (p.source, p.on) == (body.source, body.date)
        ),
        None,
    )
    if prediction is None:
        raise HTTPException(404, "not_found")
    row = forecast.dismiss(db, prediction)
    db.commit()
    return DismissedOut.model_validate(row)


@router.delete("/predictions/dismissed/{dismissed_id}")
def restore_prediction(dismissed_id: RowId, db: Db) -> dict[str, bool]:
    forecast.restore(db, found(db, DismissedPrediction, dismissed_id))
    db.commit()
    return {"ok": True}


@router.get("/inbox")
def get_inbox(db: Db, today: Today) -> Inbox:
    discovered = select(func.count()).where(
        Subscription.review_status == SubscriptionReview.DISCOVERED
    )
    suggested = select(func.count()).where(TransferLink.status == LinkStatus.SUGGESTED)
    return Inbox(
        transactions=[
            InboxItem(reason=i["reason"], transaction=transaction_out(i["transaction"]))
            for i in insights.check_inbox(db, today)
        ],
        discovered_subscriptions=db.scalar(discovered) or 0,
        suggested_transfers=db.scalar(suggested) or 0,
    )
