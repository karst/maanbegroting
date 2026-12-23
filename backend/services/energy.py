"""What energy and water will cost this contract year, from the days that were measured.

Days that are still to come, or were not measured, follow last year when that is known.
Otherwise they follow how use is usually spread over a Dutch year: a rough estimate, which
gets better with every month.
"""

from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from statistics import median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import Utility
from backend.models import Category, EnergyContract, EnergyUsage, Transaction
from backend.services.forecast import active_subscriptions, subscription_categories
from backend.services.subscription_detector import RULES, add_months

# Parts of a year per month, in thousandths. Gas is mostly heating.
SEASONS = {
    Utility.ELECTRICITY: (95, 85, 87, 78, 76, 73, 73, 73, 77, 86, 95, 102),
    Utility.GAS: (170, 150, 130, 80, 40, 20, 20, 20, 30, 70, 120, 150),
    Utility.SOLAR_EXPORT: (20, 45, 85, 125, 150, 150, 145, 120, 85, 45, 20, 10),
    Utility.WATER: (83, 83, 83, 83, 84, 84, 84, 84, 83, 83, 83, 83),
}
KINDS = {
    "energy": (Utility.ELECTRICITY, Utility.SOLAR_EXPORT, Utility.GAS),
    "water": (Utility.WATER,),
}
UNITS = {
    Utility.ELECTRICITY: "kWh",
    Utility.SOLAR_EXPORT: "kWh",
    Utility.GAS: "m³",
    Utility.WATER: "m³",
}
TARIFFS = {
    Utility.ELECTRICITY: "electricity_microeur",
    Utility.SOLAR_EXPORT: "return_microeur",
    Utility.GAS: "gas_microeur",
    Utility.WATER: "water_microeur",
}
# From this day power sent back is no longer netted against what was used (Dutch law).
NETTING_ENDS = date(2027, 1, 1)
YEAR_AGO = timedelta(days=364)  # the same day of the week
TREND_DAYS = 60
TREND_MIN_DAYS = 30
TREND_LIMITS = (0.7, 1.3)
FACTOR_LIMITS = (0.5, 2.0)
# Fewer measured days than this say little about a year.
EARLY_DAYS = 90
SMALLEST_SHARE = 0.004  # some days in summer say nothing about gas in winter
STATEMENT_COVERAGE = 0.8
MONTH_COVERAGE = 0.9
ACTUAL_MIN_MONTHS = 3
MARGIN = 0.05
# More in one day than a connection for a house can deliver.
IMPOSSIBLE = {
    Utility.ELECTRICITY: 1400,
    Utility.SOLAR_EXPORT: 1400,
    Utility.GAS: 240,
    Utility.WATER: 60,
}
# Below this a day is always believed: a cold day after a mild week, or a car that charged.
ORDINARY = {
    Utility.ELECTRICITY: 100,
    Utility.SOLAR_EXPORT: 100,
    Utility.GAS: 25,
    Utility.WATER: 5,
}
# Above it a day must not be this many times what is usual around it.
TIMES_USUAL = 5
DAYS_AROUND = 30
MIN_DAYS_AROUND = 14
ROUNDING = -0.01
ROUND_TO_CENTS = 500

Days = dict[date, float]


def energy_report(session: Session, today: date) -> dict[str, Any]:
    measured: dict[Utility, Days] = defaultdict(dict)
    for row in session.scalars(select(EnergyUsage).where(EnergyUsage.day < today)):
        measured[row.utility][row.day] = row.amount
    skipped = {u: _impossible(u, days) for u, days in measured.items()}
    believed: dict[Utility, Days] = {
        u: {d: max(v, 0.0) for d, v in days.items() if d not in skipped[u]}
        for u, days in measured.items()
    }
    return {
        "meters": [u.value for u in Utility if u in measured],
        "contracts": [_report(session, kind, believed, skipped, today) for kind in KINDS],
    }


def _impossible(utility: Utility, measured: Days) -> Days:
    """Days on which the meter or Home Assistant made a mistake. When a meter falls away for
    a moment, its whole reading can come back as the use of one day."""
    found: Days = {}
    for day, amount in measured.items():
        if ROUNDING <= amount <= ORDINARY[utility]:
            continue
        if amount < ROUNDING or amount > IMPOSSIBLE[utility]:
            found[day] = amount
            continue
        around = [
            measured[other]
            for other in _span(day - timedelta(days=DAYS_AROUND), day + timedelta(days=DAYS_AROUND))
            if other != day and other in measured
        ]
        if len(around) >= MIN_DAYS_AROUND and amount > TIMES_USUAL * median(around):
            found[day] = amount
    return found


def _report(
    session: Session,
    kind: str,
    measured: dict[Utility, Days],
    skipped: dict[Utility, Days],
    today: date,
) -> dict[str, Any]:
    contract = session.get(EnergyContract, kind)
    utilities = [u for u in KINDS[kind] if u in measured]
    usual = _usual_advance(session, kind)
    start, end = _contract_year(contract.starts_on if contract else today.replace(day=1), today)
    year = {u: _whole_year(u, measured[u], start, end) for u in utilities}
    result = {
        "kind": kind,
        "is_set": contract is not None,
        "settings": _settings(contract),
        "year_from": start,
        "year_to": end,
        "usage": [
            {
                "utility": u.value,
                "unit": UNITS[u],
                "measured": sum(v for d, v in measured[u].items() if start <= d <= end),
                "expected": sum(year[u].values()),
                "days_measured": sum(start <= d <= end for d in measured[u]),
            }
            for u in utilities
            if year[u]
        ],
        "skipped": sorted(
            (
                {"utility": u.value, "unit": UNITS[u], "day": day, "amount": amount}
                for u in utilities
                for day, amount in skipped[u].items()
                if start <= day <= end
            ),
            key=lambda s: s["day"],
            reverse=True,
        ),
        "missing": [],
        "is_early": False,
        "factor": None,
        "factor_from": None,
        "usual_advance_cents": usual,
        "advance_monthly_cents": None,
        "advance_year_cents": None,
        "expected_cents": None,
        "difference_cents": None,
        "advised_monthly_cents": None,
        "status": None,
    }
    if contract is None:
        return result
    advance = contract.advance_monthly_cents
    advance = usual if advance is None else advance
    # Without a price for power sent back it simply counts for nothing.
    needed = [u for u in utilities if u != Utility.SOLAR_EXPORT]
    result["missing"] = [u.value for u in needed if getattr(contract, TARIFFS[u]) is None]
    if not contract.pays_actual:
        result["advance_monthly_cents"] = advance
        result["advance_year_cents"] = advance * 12 if advance else None
    if not needed or result["missing"] or not all(year[u] for u in needed):
        return result

    factor, source = _correction(session, contract, measured, today)
    expected = round(_cost(contract, year, start, end) * (factor or 1))
    result |= {
        "factor": factor,
        "factor_from": source,
        "expected_cents": expected,
        "advised_monthly_cents": -(-max(expected, 0) // (12 * ROUND_TO_CENTS)) * ROUND_TO_CENTS,
        "is_early": min(len(measured[u]) for u in needed) < EARLY_DAYS,
    }
    if result["advance_year_cents"]:
        difference = result["advance_year_cents"] - expected
        margin = MARGIN * result["advance_year_cents"]
        result["difference_cents"] = difference
        result["status"] = (
            "buffer" if difference > margin else "risk" if difference < -margin else "on_track"
        )
    return result


def _settings(contract: EnergyContract | None) -> dict[str, Any] | None:
    if contract is None:
        return None
    return {c.key: getattr(contract, c.key) for c in EnergyContract.__table__.columns}


def _contract_year(starts_on: date, today: date) -> tuple[date, date]:
    months = (today.year - starts_on.year) * 12 + today.month - starts_on.month
    start = add_months(starts_on, months // 12 * 12)
    if start > today:
        start = add_months(starts_on, (months // 12 - 1) * 12)
    return start, add_months(start, 12) - timedelta(days=1)


# --- Use --------------------------------------------------------------------


def _share(utility: Utility, day: date) -> float:
    return SEASONS[utility][day.month - 1] / 1000 / monthrange(day.year, day.month)[1]


def _span(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _whole_year(utility: Utility, measured: Days, start: date, end: date) -> Days:
    """Every day of the contract year: measured, or else estimated."""
    if not measured:
        return {}
    newest = max(measured)
    recent = [d for d in measured if newest - timedelta(days=364) <= d]
    share = sum(_share(utility, d) for d in recent)
    a_year = sum(measured[d] for d in recent) / share if share >= SMALLEST_SHARE else None
    trend = _trend(measured, newest)
    result: Days = {}
    for day in _span(start, end):
        if day in measured:
            result[day] = measured[day]
        elif trend is not None and day - YEAR_AGO in measured:
            result[day] = measured[day - YEAR_AGO] * trend
        elif a_year is not None:
            result[day] = a_year * _share(utility, day)
        else:
            return {}
    return result


def _trend(measured: Days, newest: date) -> float | None:
    """How recent use compares with the same days a year earlier."""
    pairs = [
        (measured[day], measured[day - YEAR_AGO])
        for day in _span(newest - timedelta(days=TREND_DAYS - 1), newest)
        if day in measured and day - YEAR_AGO in measured
    ]
    before = sum(old for _, old in pairs)
    if len(pairs) < TREND_MIN_DAYS or before <= 0:
        return None
    low, high = TREND_LIMITS
    return min(max(sum(new for new, _ in pairs) / before, low), high)


# --- Money ------------------------------------------------------------------


def _cost(contract: EnergyContract, use: dict[Utility, Days], start: date, end: date) -> float:
    """In cents, with the fixed costs."""

    def total(utility: Utility, first: date, last: date) -> float:
        return sum(v for d, v in use.get(utility, {}).items() if first <= d <= last)

    def price(utility: Utility) -> float:
        return (getattr(contract, TARIFFS[utility]) or 0) / 10_000

    cost = contract.fixed_monthly_cents * 12 / 365 * len(_span(start, end))
    for utility in (Utility.GAS, Utility.WATER):
        cost += total(utility, start, end) * price(utility)
    before = (start, min(end, NETTING_ENDS - timedelta(days=1)))
    after = (max(start, NETTING_ENDS), end)
    for (first, last), is_netted in ((before, True), (after, False)):
        used = total(Utility.ELECTRICITY, first, last)
        sent = total(Utility.SOLAR_EXPORT, first, last)
        netted = min(used, sent) if is_netted else 0
        cost += (used - netted) * price(Utility.ELECTRICITY)
        cost -= (sent - netted) * price(Utility.SOLAR_EXPORT)
    return cost


def _correction(
    session: Session, contract: EnergyContract, measured: dict[Utility, Days], today: date
) -> tuple[float | None, str | None]:
    """What was really paid, as part of what this calculates for the same period."""
    if contract.pays_actual:
        paid, calculated = _paid_by_month(session, contract, measured, today)
        source = "bank"
    elif contract.statement_from and contract.statement_to and contract.statement_cents:
        start, end = contract.statement_from, contract.statement_to
        use = _nearly_whole(contract, measured, start, end, STATEMENT_COVERAGE)
        if use is None:
            return None, None
        paid, calculated = contract.statement_cents, _cost(contract, use, start, end)
        source = "statement"
    else:
        return None, None
    if paid <= 0 or calculated <= 0:
        return None, None
    low, high = FACTOR_LIMITS
    return round(min(max(paid / calculated, low), high), 3), source


def _nearly_whole(
    contract: EnergyContract,
    measured: dict[Utility, Days],
    start: date,
    end: date,
    coverage: float,
) -> dict[Utility, Days] | None:
    """Use in a past period, where a few missing days count as an average one. None when too
    much is missing."""
    days = _span(start, end)
    result = {}
    for utility in KINDS[contract.kind]:
        if utility not in measured:
            continue
        known = {d: measured[utility][d] for d in days if d in measured[utility]}
        if len(known) < coverage * len(days):
            return None
        average = sum(known.values()) / len(known)
        result[utility] = {d: known.get(d, average) for d in days}
    return result


def _paid_by_month(
    session: Session, contract: EnergyContract, measured: dict[Utility, Days], today: date
) -> tuple[int, float]:
    """Past months that were measured, with the payment that came the month after."""
    paid, calculated, found = 0, 0.0, 0
    this_month = today.replace(day=1)
    for ago in range(2, 14):
        month = add_months(this_month, -ago)
        end = add_months(month, 1) - timedelta(days=1)
        use = _nearly_whole(contract, measured, month, end, MONTH_COVERAGE)
        if use is None:
            continue
        payment = _payments(session, contract.kind, add_months(month, 1))
        if payment > 0:
            found += 1
            paid += payment
            calculated += _cost(contract, use, month, end)
    return (paid, calculated) if found >= ACTUAL_MIN_MONTHS else (0, 0)


def _payments(session: Session, kind: str, month: date) -> int:
    return -sum(
        session.scalars(
            select(Transaction.amount_cents)
            .join(Transaction.category)
            .where(
                Category.key == kind,
                Transaction.is_internal_transfer.is_(False),
                Transaction.booked_on >= month,
                Transaction.booked_on < add_months(month, 1),
            )
        )
    )


def _usual_advance(session: Session, kind: str) -> int | None:
    """The recurring payment in the category of the same name, per month."""
    category = session.scalar(select(Category.id).where(Category.key == kind))
    categories = subscription_categories(session)
    total = sum(
        round(s.amount_cents / RULES[s.cadence].months)
        for s in active_subscriptions(session)
        if category and categories[s.id] == category
    )
    return total or None
