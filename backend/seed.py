"""Default seed: the budget structure only. No amounts, names or subscriptions.

Keys are translated in frontend/src/locales. Run by hand with `python -m backend.seed`.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import Essentiality, GroupKind
from backend.models import AppState, Category, CategoryGroup

ESSENTIAL = Essentiality.ESSENTIAL
FLEXIBLE = Essentiality.FLEXIBLE
DISCRETIONARY = Essentiality.DISCRETIONARY
UNKNOWN = Essentiality.UNKNOWN

STRUCTURE: dict[str, tuple[GroupKind, dict[str, Essentiality]]] = {
    "income": (
        GroupKind.INCOME,
        {
            "salary": UNKNOWN,
            "tips": UNKNOWN,
            "holiday_pay": UNKNOWN,
            "allowances": UNKNOWN,
            "tax_refund": UNKNOWN,
            "contributions": UNKNOWN,
            "refunds": UNKNOWN,
            "sales": UNKNOWN,
            "gifts_received": UNKNOWN,
            "interest": UNKNOWN,
            "other_income": UNKNOWN,
        },
    ),
    "fixed_costs": (
        GroupKind.EXPENSE,
        {
            "mortgage": ESSENTIAL,
            "rent": ESSENTIAL,
            "housing": ESSENTIAL,
            "owners_association": ESSENTIAL,
            "energy": ESSENTIAL,
            "water": ESSENTIAL,
            "internet_phone": ESSENTIAL,
            "health_insurance": ESSENTIAL,
            "other_insurance": ESSENTIAL,
            "municipal_taxes": ESSENTIAL,
            "other_taxes": ESSENTIAL,
            "childcare": ESSENTIAL,
            "education": ESSENTIAL,
            "bank_costs": ESSENTIAL,
            "loans": ESSENTIAL,
        },
    ),
    "subscriptions": (
        GroupKind.EXPENSE,
        {
            "streaming": DISCRETIONARY,
            "music": DISCRETIONARY,
            "gaming_subscriptions": DISCRETIONARY,
            "software": FLEXIBLE,
            "news_magazines": DISCRETIONARY,
            "sports_memberships": FLEXIBLE,
            "charity": FLEXIBLE,
            "other_subscriptions": UNKNOWN,
        },
    ),
    "household": (
        GroupKind.EXPENSE,
        {
            "groceries": ESSENTIAL,
            "drugstore": ESSENTIAL,
            "personal_care": FLEXIBLE,
            "healthcare": ESSENTIAL,
            "home_supplies": FLEXIBLE,
            "furniture": FLEXIBLE,
            "diy_garden": FLEXIBLE,
            "electronics": FLEXIBLE,
            "pets": ESSENTIAL,
            "children": ESSENTIAL,
        },
    ),
    "transport": (
        GroupKind.EXPENSE,
        {
            "fuel": FLEXIBLE,
            "charging": FLEXIBLE,
            "parking": FLEXIBLE,
            "public_transport": FLEXIBLE,
            "taxi_sharing": FLEXIBLE,
            "bicycle": FLEXIBLE,
            "vehicle_insurance": ESSENTIAL,
            "vehicle_tax": ESSENTIAL,
            "vehicle_maintenance": ESSENTIAL,
            "vehicle_costs": ESSENTIAL,
            "fines": UNKNOWN,
        },
    ),
    "leisure": (
        GroupKind.EXPENSE,
        {
            "eating_out": DISCRETIONARY,
            "takeaway": DISCRETIONARY,
            "bars_coffee": DISCRETIONARY,
            "movies_events": DISCRETIONARY,
            "gaming": DISCRETIONARY,
            "hobbies": DISCRETIONARY,
            "books_media": DISCRETIONARY,
            "sports": FLEXIBLE,
            "travel": DISCRETIONARY,
            "clothing": FLEXIBLE,
            "gifts": DISCRETIONARY,
            "cash": UNKNOWN,
            "other_spending": UNKNOWN,
        },
    ),
    "reserves": (
        GroupKind.SAVING,
        {
            "emergency_fund": ESSENTIAL,
            "yearly_costs": ESSENTIAL,
            "maintenance": FLEXIBLE,
            "holidays": DISCRETIONARY,
            "big_purchases": FLEXIBLE,
            "investments": FLEXIBLE,
        },
    ),
}


def seed_structure(session: Session) -> None:
    """Add what is missing, also after an update. Budgets and names are never touched."""
    if session.get(AppState, 1) is None:
        session.add(AppState())
    groups = {group.key: group for group in session.scalars(select(CategoryGroup))}
    existing = {c.key: c for c in session.scalars(select(Category)) if c.key}

    for group_order, (group_key, (kind, categories)) in enumerate(STRUCTURE.items()):
        group = groups.get(group_key)
        if group is None:
            group = CategoryGroup(key=group_key, kind=kind, sort_order=group_order)
            session.add(group)
        for order, (key, essentiality) in enumerate(categories.items()):
            if key in existing:
                existing[key].sort_order = order  # new ones may have come in between
            else:
                session.add(
                    Category(
                        group=group, key=key, default_essentiality=essentiality, sort_order=order
                    )
                )
    session.flush()


if __name__ == "__main__":
    from backend.config import Settings
    from backend.main import prepare_database

    prepare_database(Settings(seed_demo_data=False)).dispose()
