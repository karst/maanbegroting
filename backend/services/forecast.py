"""Everything still expected this month: regular income and subscription charges.

One list for the overview, the calendar and the transactions page, so that removing a
prediction changes all of them.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import SubscriptionReview, SubscriptionTag
from backend.models import DismissedPrediction, Subscription, Transaction
from backend.services.income import expected_income
from backend.services.subscription_detector import RULES, add_months

# A predicted date can shift a little when new payments come in.
SAME_PAYMENT = timedelta(days=3)


@dataclass(frozen=True)
class Prediction:
    kind: Literal["income", "charge"]
    source: str
    name: str
    on: date
    amount_cents: int  # negative for a charge
    is_late: bool
    account_id: int | None = None
    subscription_id: int | None = None
    category_id: int | None = None


def active_subscriptions(session: Session) -> list[Subscription]:
    return [
        s
        for s in session.scalars(select(Subscription).order_by(Subscription.id))
        if s.review_status != SubscriptionReview.DISMISSED and s.tag != SubscriptionTag.PAUSED
    ]


def predictions(session: Session, today: date, until: date) -> list[Prediction]:
    """What is still to come from the start of this month up to and including `until`."""
    skipped = Dismissals(session)
    result = [
        Prediction(
            "income",
            e.source,
            e.name,
            e.planned_on,
            e.amount_cents,
            is_late=e.planned_on < today,
            account_id=e.account_id,
        )
        for e in expected_income(session, today, until, skipped.contains)
    ]
    latest = _latest_charges(session)
    for subscription in active_subscriptions(session):
        on = next(_occurrences(subscription, skipped), None)
        if on is None or not today.replace(day=1) <= on <= until:
            continue
        result.append(
            Prediction(
                "charge",
                subscription_source(subscription),
                subscription.name,
                on,
                -subscription.amount_cents,
                is_late=on < today,
                account_id=latest[subscription.id].account_id
                if subscription.id in latest
                else None,
                subscription_id=subscription.id,
                category_id=_category(subscription, latest),
            )
        )
    return sorted(result, key=lambda p: (p.on, p.name))


def subscription_source(subscription: Subscription) -> str:
    return f"subscription:{subscription.id}"


class Dismissals:
    def __init__(self, session: Session):
        self._dates: dict[str, list[date]] = {}
        for row in session.scalars(select(DismissedPrediction)):
            self._dates.setdefault(row.source, []).append(row.expected_on)

    def contains(self, source: str, on: date) -> bool:
        return any(abs(on - day) <= SAME_PAYMENT for day in self._dates.get(source, []))


def _occurrences(subscription: Subscription, skipped: Dismissals) -> Iterator[date]:
    """Endless, from the next expected charge on, without the removed ones."""
    first = subscription.next_expected_on
    if first is None:
        return
    step = 0
    while True:
        on = add_months(first, step * RULES[subscription.cadence].months)
        if not skipped.contains(subscription_source(subscription), on):
            yield on
        step += 1


def subscription_categories(session: Session) -> dict[int, int | None]:
    """The category of each recurring cost: its own, or else that of its newest charge."""
    latest = _latest_charges(session)
    return {s.id: _category(s, latest) for s in session.scalars(select(Subscription))}


def _category(subscription: Subscription, latest: dict[int, Transaction]) -> int | None:
    if subscription.category_id is None and subscription.id in latest:
        return latest[subscription.id].category_id
    return subscription.category_id


def _latest_charges(session: Session) -> dict[int, Transaction]:
    charges = session.scalars(
        select(Transaction)
        .where(Transaction.subscription_id.is_not(None))
        .order_by(Transaction.booked_on, Transaction.id)
    )
    return {charge.subscription_id: charge for charge in charges}  # the last one wins


# --- Removing predictions ---


def dismiss(session: Session, prediction: Prediction) -> DismissedPrediction:
    row = DismissedPrediction(
        source=prediction.source,
        expected_on=prediction.on,
        name=prediction.name,
        amount_cents=prediction.amount_cents,
    )
    session.add(row)
    session.flush()
    return row


def dismissed(session: Session, start: date, end: date) -> list[DismissedPrediction]:
    return list(
        session.scalars(
            select(DismissedPrediction)
            .where(DismissedPrediction.expected_on.between(start, end))
            .order_by(DismissedPrediction.expected_on, DismissedPrediction.id)
        )
    )


def restore(session: Session, row: DismissedPrediction) -> None:
    session.delete(row)
    session.flush()
