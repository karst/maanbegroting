"""Sniffs out subscriptions: the same party, about the same amount, at a fixed interval."""

import calendar
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import Cadence, Origin, SubscriptionReview
from backend.models import Subscription, Transaction

AMOUNT_MARGIN = 0.05


@dataclass(frozen=True)
class CadenceRule:
    min_days: int
    max_days: int
    min_charges: int
    months: int


RULES = {
    Cadence.MONTHLY: CadenceRule(28, 32, min_charges=3, months=1),
    Cadence.QUARTERLY: CadenceRule(88, 95, min_charges=3, months=3),
    Cadence.YEARLY: CadenceRule(360, 370, min_charges=2, months=12),
}
# Weekends and holidays shift single bookings. The typical interval must be within the
# rule; each separate interval may be this many days outside it.
GRACE_DAYS = 3
# How far a single charge may be from the expected date to count as that charge.
FOLLOW_DAYS = 5

_PAYMENT_PROVIDER = re.compile(
    r"^(?:paypal|ccv|bck|sumup|zettle|adyen|mollie|stripe)\s*\*\s*"
    r"|\s+(?:via|by|door)\s+(?:mollie|adyen|stripe|buckaroo|multisafepay|pay\.nl|paypal)\b.*$"
)
_LEGAL_FORM = re.compile(
    r"\b(?:b\.?\s?v|n\.?\s?v|v\.?o\.?f|gmbh|ltd|inc|llc|a\.?b|s\.?a\.?r\.?l)\b\.?"
)


def normalize_counterparty(name: str) -> str:
    text = unicodedata.normalize("NFKD", name.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c)).strip()
    text = _PAYMENT_PROVIDER.sub("", text)
    text = _LEGAL_FORM.sub(" ", text)
    text = re.sub(r"\.(?:com|nl|eu|net|org|io|be|de)\b", " ", text)
    text = re.sub(r"\b\w*\d{4,}\w*\b", " ", text)  # references and card numbers
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


@dataclass
class Detected:
    normalized: str
    cadence: Cadence
    charges: list[Transaction]
    previous_amount_cents: int | None = None

    @property
    def last(self) -> Transaction:
        return self.charges[-1]

    @property
    def amount_cents(self) -> int:
        return -self.last.amount_cents

    @property
    def next_expected_on(self) -> date:
        # Count from the latest day of the month seen, so 31 Jan, 28 Feb leads to 31 Mar.
        anchor = self.last.booked_on
        month_end = calendar.monthrange(anchor.year, anchor.month)[1]
        day = anchor.day
        if day == month_end:
            day = max(charge.booked_on.day for charge in self.charges)
        return add_months(anchor, RULES[self.cadence].months, day)


def add_months(start: date, months: int, day: int | None = None) -> date:
    """The same day of a later month, or its last day when the month is shorter."""
    index = start.year * 12 + start.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day or start.day, calendar.monthrange(year, month)[1]))


def detect(transactions: Iterable[Transaction]) -> list[Detected]:
    by_party: dict[str, list[Transaction]] = defaultdict(list)
    for t in sorted(transactions, key=lambda t: (t.booked_on, t.id)):
        party = normalize_counterparty(t.counterparty_name)
        if party and t.amount_cents < 0 and not t.is_internal_transfer:
            by_party[party].append(t)

    found = []
    for party, charges in by_party.items():
        clusters = _cluster_by_amount(charges)
        # At a shop visited often, similar amounts at a monthly distance are chance.
        # There, only an identical price every time counts.
        often_visited = max(map(len, clusters)) * 2 < len(charges)
        if often_visited:
            clusters = _cluster_by_amount(charges, margin=0)
        while clusters:
            cluster, cadence = _regular_part(clusters.pop(0))
            if not cadence:
                continue
            detected = Detected(party, cadence, cluster)
            while not often_visited and (successor := _price_change(detected, clusters)):
                clusters.remove(successor)
                detected.previous_amount_cents = detected.amount_cents
                detected.charges = detected.charges + successor
            found.append(detected)
    return found


def run_detector(session: Session) -> list[Subscription]:
    """Refresh known subscriptions and put new ones in the inbox. Returns the new ones."""
    known = list(session.scalars(select(Subscription)))
    transactions = session.scalars(
        select(Transaction).where(
            Transaction.amount_cents < 0, Transaction.is_internal_transfer.is_(False)
        )
    )
    transactions = list(transactions)
    new, refreshed = [], set()
    for found in detect(transactions):
        subscription = _find_known(found, known)
        if subscription is None:
            subscription = Subscription(
                name=found.last.counterparty_name,
                normalized_counterparty=found.normalized,
                amount_cents=found.amount_cents,
                previous_amount_cents=found.previous_amount_cents,
                cadence=found.cadence,
                review_status=SubscriptionReview.DISCOVERED,
                origin=Origin.DETECTED,
                category_id=found.last.category_id,
                first_seen_on=found.charges[0].booked_on,
            )
            session.add(subscription)
            known.append(subscription)
            new.append(subscription)
        elif found.amount_cents != subscription.amount_cents:
            subscription.previous_amount_cents = subscription.amount_cents
            subscription.amount_cents = found.amount_cents
        subscription.first_seen_on = subscription.first_seen_on or found.charges[0].booked_on
        subscription.last_seen_on = found.last.booked_on
        subscription.next_expected_on = found.next_expected_on
        session.flush()
        for charge in found.charges:
            charge.subscription_id = subscription.id
        refreshed.add(subscription.id)
    for subscription in known:
        if subscription.id not in refreshed:
            _follow(subscription, transactions)
    session.flush()
    return new


def _follow(subscription: Subscription, transactions: list[Transaction]) -> None:
    """Keep up with a known subscription whose rhythm alone no longer proves it: after a
    skipped month, or entered by hand. A charge has to come around an expected date."""
    if subscription.next_expected_on is None:
        return
    months = RULES[subscription.cadence].months
    tokens = set(subscription.normalized_counterparty.split())
    for charge in sorted(transactions, key=lambda t: (t.booked_on, t.id)):
        party = set(normalize_counterparty(charge.counterparty_name).split())
        if (
            not party
            or not (tokens <= party or party <= tokens)
            or not _within_margin(-charge.amount_cents, subscription.amount_cents)
            or charge.booked_on <= (subscription.last_seen_on or date.min)
        ):
            continue
        expected = subscription.next_expected_on
        while expected + timedelta(days=FOLLOW_DAYS) < charge.booked_on:
            expected = add_months(expected, months)
        if abs((charge.booked_on - expected).days) <= FOLLOW_DAYS:
            charge.subscription_id = subscription.id
            subscription.last_seen_on = charge.booked_on
            subscription.next_expected_on = add_months(expected, months)


def _within_margin(amount: int, reference: int, margin: float = AMOUNT_MARGIN) -> bool:
    return abs(amount - reference) <= abs(reference) * margin


def _cluster_by_amount(
    charges: list[Transaction], margin: float = AMOUNT_MARGIN
) -> list[list[Transaction]]:
    """Compare with the latest charge of a cluster, so slow price creep stays together."""
    clusters: list[list[Transaction]] = []
    for charge in charges:
        fitting = [
            c for c in clusters if _within_margin(charge.amount_cents, c[-1].amount_cents, margin)
        ]
        if fitting:
            closest = min(fitting, key=lambda c: abs(c[-1].amount_cents - charge.amount_cents))
            closest.append(charge)
        else:
            clusters.append([charge])
    return clusters


def _intervals(charges: list[Transaction]) -> list[int]:
    return [(b.booked_on - a.booked_on).days for a, b in zip(charges, charges[1:], strict=False)]


def _fits(days: int, rule: CadenceRule) -> bool:
    return rule.min_days - GRACE_DAYS <= days <= rule.max_days + GRACE_DAYS


def _cadence(charges: list[Transaction]) -> Cadence | None:
    intervals = _intervals(charges)
    for cadence, rule in RULES.items():
        if (
            len(charges) >= rule.min_charges
            and rule.min_days <= median(intervals) <= rule.max_days
            and all(_fits(days, rule) for days in intervals)
        ):
            return cadence
    return None


def _regular_part(
    charges: list[Transaction],
) -> tuple[list[Transaction], Cadence | None]:
    """The charges from where they became regular. One odd charge long ago should not hide
    a mortgage; but after ignoring some, one more regular charge is needed as proof."""
    for start in range(len(charges)):
        part = charges[start:]
        cadence = _cadence(part)
        if cadence and (start == 0 or len(part) > RULES[cadence].min_charges):
            return part, cadence
    return charges, None


def _price_change(
    detected: Detected, clusters: list[list[Transaction]]
) -> list[Transaction] | None:
    """A cluster that carries on in the same rhythm at another price."""
    rule = RULES[detected.cadence]
    for cluster in clusters:
        gap = (cluster[0].booked_on - detected.last.booked_on).days
        ratio = cluster[0].amount_cents / detected.last.amount_cents
        if (
            _fits(gap, rule)
            and 0.5 <= ratio <= 2
            and all(_fits(days, rule) for days in _intervals(cluster))
        ):
            return cluster
    return None


def _find_known(found: Detected, known: list[Subscription]) -> Subscription | None:
    tokens = set(found.normalized.split())
    prices = [-charge.amount_cents for charge in found.charges]
    for subscription in known:
        other = set(subscription.normalized_counterparty.split())
        same_party = bool(other) and (tokens <= other or other <= tokens)
        if (
            same_party
            and subscription.cadence == found.cadence
            and any(_within_margin(price, subscription.amount_cents) for price in prices)
        ):
            return subscription
    return None
