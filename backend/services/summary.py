"""The totals Home Assistant may show. Only sums: no names, account numbers or payments."""

from datetime import date

from sqlalchemy.orm import Session

from backend.services.energy import energy_report
from backend.services.insights import safe_to_spend
from backend.services.outlook import outlook
from backend.services.plan import make_plan, planned_saving


def home_summary(session: Session, today: date) -> dict[str, int | float | str | None]:
    safe = safe_to_spend(session, today, planned_saving(session, today))
    month_end = outlook(session, f"{today:%Y-%m}", today)["month_end"]
    plan = make_plan(session, today)
    target = plan["emergency"]["target_cents"]
    saved = plan["emergency"]["saved_cents"] if target else None
    energy, water = energy_report(session, today)["contracts"]
    return {
        "left_to_spend_cents": safe["free_cents"],
        "per_day_cents": safe["per_day_cents"],
        "spent_cents": safe["spent_cents"],
        "received_cents": safe["received_cents"],
        "upcoming_cents": safe["upcoming_cents"],
        "set_aside_cents": safe["saved_cents"],
        "still_to_save_cents": max(safe["still_to_save_cents"], 0),
        "month_end_cents": month_end["result_cents"] if month_end["months_used"] else None,
        "emergency_saved_cents": saved,
        "emergency_percent": round(saved / target * 100, 1) if target else None,
        "energy_status": energy["status"],
        "energy_difference_cents": energy["difference_cents"],
        "energy_year_cents": energy["expected_cents"],
        "water_year_cents": water["expected_cents"],
    }
