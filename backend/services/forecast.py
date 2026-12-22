"""Everything still expected, this month and later: regular income and subscription charges.

One list for the overview, the calendar and the transactions page, so that removing a
prediction changes all of them.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import SubscriptionReview, SubscriptionTag
from backend.models import DismissedPrediction, Subscription, Transaction
from backend.services.credit_card import seen_until, upcoming_charges
from backend.services.income import expected_income
from backend.services.subscription_detector import RULES, add_months

# A predicted date can shift a little when new payments come in.
SAME_PAYMENT = timedelta(days=3)
# A charge not seen for this long after its date seems to have stopped.
STOPPED_AFTER = timedelta(days=7)
MONTHS_AHEAD = 12
HISTORY_SIZE = 12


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
    rhythm: str = ""
    based_on: tuple[Transaction, ...] = ()  # the payments behind it, newest first
    # Pays for purchases that already count themselves, so it is no extra spending.
    is_internal: bool = False
    # Should have happened, but on a credit card that is not known up to that day yet.
    awaits_statement: bool = False


def active_subscriptions(session: Session) -> list[Subscription]:
    return [
        s
        for s in session.scalars(select(Subscription).order_by(Subscription.id))
        if s.review_status != SubscriptionReview.DISMISSED and s.tag != SubscriptionTag.PAUSED
    ]


def predictions(
    session: Session, today: date, until: date, since: date | None = None
) -> list[Prediction]:
    """What is still to come from the start of this month up to and including `until`.

    With an earlier `since` also what a credit card statement has yet to confirm."""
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
            category_id=e.category_id,
            rhythm=e.rhythm,
            based_on=e.based_on,
        )
        for e in expected_income(session, today, until, skipped.contains)
    ]
    result += _subscription_charges(session, today, since or today.replace(day=1), until, skipped)
    result += _card_charges(session, today, until, skipped)
    return sorted(result, key=lambda p: (p.on, p.name))


def _subscription_charges(
    session: Session, today: date, since: date, until: date, skipped: "Dismissals"
) -> list[Prediction]:
    result = []
    month = today.replace(day=1)
    charges, known = charges_by_subscription(session), known_until(session, today)
    for subscription in active_subscriptions(session):
        history = charges.get(subscription.id, [])
        last_known = known(history)
        # A bank account is always up to date; only a card can still reveal the past.
        start = since if last_known < today else max(since, month)
        for index, on in enumerate(_occurrences(subscription, skipped)):
            gone = min(last_known.replace(day=1), last_known - STOPPED_AFTER)
            if index == 0 and on < gone or on > until:
                break
            if on < start:
                continue
            result.append(
                Prediction(
                    "charge",
                    subscription_source(subscription),
                    subscription.name,
                    on,
                    -subscription.amount_cents,
                    is_late=on < last_known,
                    account_id=history[-1].account_id if history else None,
                    subscription_id=subscription.id,
                    category_id=_category(subscription, charges),
                    rhythm=subscription.cadence.value,
                    based_on=tuple(reversed(history[-HISTORY_SIZE:])),
                    awaits_statement=last_known <= on < today,
                )
            )
    return result


def known_until(session: Session, today: date) -> Callable[[list[Transaction]], date]:
    """Until which day the account of these payments is known: today, or for a credit card
    the end of its last statement."""
    cards = seen_until(session)
    return lambda history: (
        min(today, cards.get(history[-1].account_id, today)) if history else today
    )


def _card_charges(
    session: Session, today: date, until: date, skipped: "Dismissals"
) -> list[Prediction]:
    result = []
    for charge in upcoming_charges(session, today):
        amount = charge.amount_cents
        if charge.basis == "card_so_far":
            amount -= sum(
                p.amount_cents
                for p in _subscription_charges(
                    session, today, charge.seen_until, charge.period_end, skipped
                )
                if p.account_id == charge.card_id and p.on > charge.seen_until
            )
        if amount <= 0 or charge.on > until or skipped.contains(charge.source, charge.on):
            continue
        result.append(
            Prediction(
                "charge",
                charge.source,
                charge.name,
                charge.on,
                -amount,
                is_late=charge.on < today,
                account_id=charge.account_id,
                rhythm=charge.basis,
                based_on=charge.based_on,
                is_internal=charge.basis != "card_estimate",
            )
        )
    return result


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
    charges = charges_by_subscription(session)
    return {s.id: _category(s, charges) for s in session.scalars(select(Subscription))}


def _category(subscription: Subscription, charges: dict[int, list[Transaction]]) -> int | None:
    if subscription.category_id is None and subscription.id in charges:
        return charges[subscription.id][-1].category_id
    return subscription.category_id


def charges_by_subscription(session: Session) -> dict[int, list[Transaction]]:
    """The payments of each recurring cost, oldest first."""
    result: dict[int, list[Transaction]] = {}
    for charge in session.scalars(
        select(Transaction)
        .where(Transaction.subscription_id.is_not(None))
        .order_by(Transaction.booked_on, Transaction.id)
    ):
        result.setdefault(charge.subscription_id, []).append(charge)
    return result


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
