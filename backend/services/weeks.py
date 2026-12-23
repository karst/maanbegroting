"""Months and weeks: a year has 12 of the one and 52 of the other."""

from datetime import date, timedelta
from typing import Any

from backend.services.subscription_detector import add_months


def to_month(weekly_cents: float) -> int:
    return round(weekly_cents * 52 / 12)


def to_week(monthly_cents: float) -> int:
    return round(monthly_cents * 12 / 52)


def left_this_week(weekly: int | None, spent: int, today: date) -> dict[str, Any] | None:
    """What may still be spent until Sunday. What was not spent in earlier weeks of the
    month is added, what was spent too much is taken off."""
    if weekly is None:
        return None
    last = add_months(today.replace(day=1), 1) - timedelta(days=1)
    until = min(today + timedelta(days=6 - today.weekday()), last)
    return {"left_cents": round(weekly * until.day / 7) - spent, "until": until}
