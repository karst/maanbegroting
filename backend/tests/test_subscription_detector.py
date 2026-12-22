from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import Cadence, Origin, SubscriptionReview
from backend.models import Subscription
from backend.services.subscription_detector import normalize_counterparty, run_detector
from backend.tests.factories import account, tx


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("StreamFlix International B.V.", "streamflix international"),
        ("STREAMFLIX.COM", "streamflix"),
        ("Café Zürich 0012345678", "cafe zurich"),
        ("StreamFlix via Mollie", "streamflix"),
        ("PAYPAL *STREAMFLIX", "streamflix"),
        ("PayPal", "paypal"),
    ],
)
def test_normalizes_noise_out_of_counterparty_names(raw, want):
    assert normalize_counterparty(raw) == want


@pytest.fixture
def acc(session):
    return account(session)


def charge(session, acc, name, *charges, **kwargs):
    return [tx(session, acc, day, -cents, name, **kwargs) for day, cents in charges]


def subscriptions(session):
    return session.scalars(select(Subscription).order_by(Subscription.id)).all()


def test_monthly_charge_lands_in_the_discovered_inbox(session, acc):
    rows = charge(
        session, acc, "StreamFlix", ("2026-01-31", 1000), ("2026-02-28", 1000), ("2026-03-31", 1040)
    )
    run_detector(session)
    (sub,) = subscriptions(session)
    assert (sub.cadence, sub.review_status, sub.origin) == (
        Cadence.MONTHLY,
        SubscriptionReview.DISCOVERED,
        Origin.DETECTED,
    )
    assert sub.amount_cents == 1040
    assert (sub.first_seen_on, sub.last_seen_on) == (date(2026, 1, 31), date(2026, 3, 31))
    assert sub.next_expected_on == date(2026, 4, 30)
    assert {row.subscription_id for row in rows} == {sub.id}


@pytest.mark.parametrize(
    ("days", "cadence"),
    [
        (("2025-07-01", "2025-10-01", "2026-01-01"), Cadence.QUARTERLY),
        (("2025-01-10", "2026-01-10"), Cadence.YEARLY),
    ],
)
def test_recognises_longer_cadences(session, acc, days, cadence):
    charge(session, acc, "Insurer", *[(day, 5000) for day in days])
    run_detector(session)
    assert [sub.cadence for sub in subscriptions(session)] == [cadence]


@pytest.mark.parametrize(
    "charges",
    [
        [("2026-01-01", 1000), ("2026-02-01", 1000)],  # only two months
        [("2026-01-01", 1000), ("2026-01-08", 1000), ("2026-01-15", 1000)],  # weekly
        [("2026-01-01", 1000), ("2026-02-01", 1600), ("2026-03-01", 2600)],  # varying
        [("2026-01-01", 1000), ("2026-01-31", 1000), ("2026-04-20", 1000)],  # irregular
    ],
)
def test_other_patterns_are_not_subscriptions(session, acc, charges):
    charge(session, acc, "Shop", *charges)
    run_detector(session)
    assert subscriptions(session) == []


def test_income_and_internal_transfers_are_ignored(session, acc):
    for day in ("2026-01-01", "2026-02-01", "2026-03-01"):
        tx(session, acc, day, 250000, "Employer")
        tx(session, acc, day, -20000, "Savings", is_internal_transfer=True)
    run_detector(session)
    assert subscriptions(session) == []


def test_irregular_purchases_do_not_hide_a_subscription_at_the_same_shop(session, acc):
    charge(session, acc, "Shop", ("2026-01-01", 899), ("2026-02-01", 899), ("2026-03-01", 899))
    charge(session, acc, "Shop", ("2026-01-09", 4310), ("2026-02-22", 12345))
    run_detector(session)
    assert [sub.amount_cents for sub in subscriptions(session)] == [899]


def test_price_jump_is_one_subscription_with_its_old_price(session, acc):
    charge(
        session,
        acc,
        "StreamFlix",
        ("2026-01-01", 1000),
        ("2026-02-01", 1000),
        ("2026-03-01", 1000),
        ("2026-04-01", 1300),
    )
    run_detector(session)
    (sub,) = subscriptions(session)
    assert (sub.previous_amount_cents, sub.amount_cents) == (1000, 1300)
    assert sub.last_seen_on == date(2026, 4, 1)


def known(session, **kwargs):
    sub = Subscription(
        **{
            "name": "StreamFlix",
            "normalized_counterparty": "streamflix",
            "amount_cents": 1000,
            "cadence": Cadence.MONTHLY,
            "review_status": SubscriptionReview.ACCEPTED,
            "origin": Origin.IMPORT,
            **kwargs,
        }
    )
    session.add(sub)
    session.flush()
    return sub


MONTHS = (("2026-01-01", 1000), ("2026-02-01", 1000), ("2026-03-01", 1000))


def test_known_subscription_is_refreshed_instead_of_rediscovered(session, acc):
    sub = known(session)
    charge(session, acc, "StreamFlix International B.V.", *MONTHS)
    run_detector(session)
    assert subscriptions(session) == [sub]
    assert sub.review_status == SubscriptionReview.ACCEPTED
    assert sub.last_seen_on == date(2026, 3, 1)


def test_dismissed_subscription_stays_dismissed(session, acc):
    known(session, review_status=SubscriptionReview.DISMISSED)
    charge(session, acc, "StreamFlix", *MONTHS)
    run_detector(session)
    assert [s.review_status for s in subscriptions(session)] == [SubscriptionReview.DISMISSED]


def test_second_plan_at_a_known_provider_is_a_new_find(session, acc):
    known(session, amount_cents=4500)
    charge(session, acc, "StreamFlix", *MONTHS)
    run_detector(session)
    assert [s.amount_cents for s in subscriptions(session)] == [4500, 1000]


def test_price_increase_on_a_known_subscription_is_recorded_once(session, acc):
    sub = known(session)
    charge(session, acc, "StreamFlix", *MONTHS, ("2026-04-01", 1200))
    run_detector(session)
    run_detector(session)
    assert subscriptions(session) == [sub]
    assert (sub.previous_amount_cents, sub.amount_cents) == (1000, 1200)


WEEKLY_GROCERIES = [
    (f"2026-{month:02}-{day:02}", 5000 + 1300 * week + 90 * month)
    for month in range(1, 5)
    for week, day in enumerate((6, 13, 20, 27))
]


def test_weekly_groceries_of_similar_amounts_are_not_subscriptions(session, acc):
    charge(session, acc, "Supermarket", *WEEKLY_GROCERIES)
    run_detector(session)
    assert subscriptions(session) == []


def test_fixed_price_plan_is_still_found_between_many_purchases(session, acc):
    charge(session, acc, "Supermarket", *WEEKLY_GROCERIES)
    charge(session, acc, "Supermarket", *[(f"2026-{m:02}-01", 499) for m in range(1, 5)])
    run_detector(session)
    assert [sub.amount_cents for sub in subscriptions(session)] == [499]


def test_known_subscription_continues_after_a_skipped_month(session, acc):
    charge(session, acc, "StreamFlix", *MONTHS)
    run_detector(session)
    (sub,) = subscriptions(session)
    (late,) = charge(session, acc, "StreamFlix", ("2026-05-02", 1000))  # none in April
    run_detector(session)
    assert subscriptions(session) == [sub]
    assert (sub.last_seen_on, sub.next_expected_on) == (date(2026, 5, 2), date(2026, 6, 1))
    assert late.subscription_id == sub.id


def test_a_charge_at_another_moment_is_not_taken_for_the_subscription(session, acc):
    charge(session, acc, "StreamFlix", *MONTHS)
    run_detector(session)
    charge(session, acc, "StreamFlix", ("2026-04-14", 1000))
    run_detector(session)
    assert subscriptions(session)[0].last_seen_on == date(2026, 3, 1)


def test_manual_subscription_follows_its_charges(session, acc):
    sub = known(session, origin=Origin.MANUAL, next_expected_on=date(2026, 4, 10))
    charge(session, acc, "StreamFlix", ("2026-04-11", 1000))
    run_detector(session)
    assert (sub.last_seen_on, sub.next_expected_on) == (date(2026, 4, 11), date(2026, 5, 10))


REGULAR = [
    ("2026-08-26", 41000),
    ("2026-09-27", 41000),
    ("2026-10-27", 41000),
    ("2026-11-25", 41000),
]


@pytest.mark.parametrize(
    "older",
    [
        [("2026-03-25", 41000), ("2026-05-27", 41000)],  # a month without a charge
        [("2026-07-08", 41000), ("2026-07-27", 41000)],  # an extra charge in between
    ],
)
def test_irregular_older_history_does_not_hide_a_regular_charge(session, acc, older):
    charge(session, acc, "Lender", *older, *REGULAR)
    run_detector(session)
    (sub,) = subscriptions(session)
    assert (sub.cadence, sub.next_expected_on) == (Cadence.MONTHLY, date(2026, 12, 25))


def test_three_regular_purchases_after_irregular_ones_are_not_enough(session, acc):
    charge(session, acc, "Shop", ("2026-05-02", 1000), ("2026-05-20", 1000), *REGULAR_SHOP)
    run_detector(session)
    assert subscriptions(session) == []


REGULAR_SHOP = [("2026-07-20", 1000), ("2026-08-20", 1000), ("2026-09-20", 1000)]
