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
            "holiday_pay": UNKNOWN,
            "allowances": UNKNOWN,
            "other_income": UNKNOWN,
        },
    ),
    "fixed_costs": (
        GroupKind.EXPENSE,
        {
            "housing": ESSENTIAL,
            "energy": ESSENTIAL,
            "water": ESSENTIAL,
            "internet_phone": ESSENTIAL,
            "health_insurance": ESSENTIAL,
            "other_insurance": ESSENTIAL,
            "municipal_taxes": ESSENTIAL,
            "loans": ESSENTIAL,
        },
    ),
    "subscriptions": (
        GroupKind.EXPENSE,
        {
            "streaming": DISCRETIONARY,
            "software": FLEXIBLE,
            "sports_memberships": FLEXIBLE,
            "other_subscriptions": UNKNOWN,
        },
    ),
    "household": (
        GroupKind.EXPENSE,
        {
            "groceries": ESSENTIAL,
            "personal_care": FLEXIBLE,
            "home_supplies": FLEXIBLE,
            "pets": ESSENTIAL,
        },
    ),
    "transport": (
        GroupKind.EXPENSE,
        {
            "fuel": FLEXIBLE,
            "public_transport": FLEXIBLE,
            "vehicle_costs": ESSENTIAL,
        },
    ),
    "leisure": (
        GroupKind.EXPENSE,
        {
            "eating_out": DISCRETIONARY,
            "hobbies": DISCRETIONARY,
            "clothing": FLEXIBLE,
            "gifts": DISCRETIONARY,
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
        },
    ),
}


def seed_structure(session: Session) -> None:
    """Add what is missing. Never touches rows that already exist."""
    if session.get(AppState, 1) is None:
        session.add(AppState())
    groups = {group.key: group for group in session.scalars(select(CategoryGroup))}
    existing = set(session.scalars(select(Category.key)))

    for group_order, (group_key, (kind, categories)) in enumerate(STRUCTURE.items()):
        group = groups.get(group_key)
        if group is None:
            group = CategoryGroup(key=group_key, kind=kind, sort_order=group_order)
            session.add(group)
        for order, (key, essentiality) in enumerate(categories.items()):
            if key not in existing:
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
