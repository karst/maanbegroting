"""Gives new transactions a category: the user's own rules first, then well-known names."""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import Essentiality, RuleField, RuleMatch
from backend.models import CategorizationRule, Category, Transaction
from backend.services.matcher import clean_iban
from backend.services.subscription_detector import normalize_counterparty

# Large chains only; a first guess that any user rule overrides.
_WELL_KNOWN = {
    "groceries": "albert heijn|ah to go|jumbo|lidl|aldi|plus supermarkt|dirk van den broek|coop|"
    "spar|vomar|picnic",
    "fuel": "shell|esso|tango|tinq|texaco|totalenergies",
    "public_transport": "ns groep|ns reizigers|ov ?pay|gvb|ret|htm|qbuzz|arriva",
    "personal_care": "kruidvat|etos|trekpleister",
    "home_supplies": "ikea|gamma|praxis|karwei|hornbach|action|hema|blokker",
    "clothing": "zeeman|c&a|h&m|primark|zalando",
    "eating_out": "thuisbezorgd|uber eats|mcdonalds|mcdonald's|dominos|domino's",
    "internet_phone": "kpn|ziggo|odido|vodafone|simyo",
    "gaming": "steam games|steampowered|playstation|nintendo|xbox",
    "parking": "q-park|parkmobile|easypark|yellowbrick",
    "bank_costs": "kaartbijdrage",
    "streaming": "netflix|spotify|disney plus|videoland|hbo max",
}
_WELL_KNOWN_PATTERNS = {
    key: re.compile(rf"(?<!\w)(?:{names})(?!\w)", re.I) for key, names in _WELL_KNOWN.items()
}


def categorize(session: Session, transactions: list[Transaction]) -> None:
    """Fill in what is still empty; never changes a choice that was already made."""
    rules = session.scalars(
        select(CategorizationRule)
        .where(CategorizationRule.is_enabled.is_(True))
        .order_by(CategorizationRule.priority, CategorizationRule.id)
    ).all()
    by_id = {category.id: category for category in session.scalars(select(Category))}
    by_key = {category.key: category for category in by_id.values() if category.key}

    for transaction in transactions:
        if transaction.category_id is not None or transaction.is_internal_transfer:
            continue
        rule = next((r for r in rules if matches(r, transaction)), None)
        if rule:
            category = by_id[rule.category_id]
        else:
            category = by_key.get(_well_known_key(transaction) or "")
        if category is None:
            continue
        transaction.category_id = category.id
        if transaction.essentiality == Essentiality.UNKNOWN:
            transaction.essentiality = (
                rule.essentiality if rule else None
            ) or category.default_essentiality
    session.flush()


def matches(rule: CategorizationRule, transaction: Transaction) -> bool:
    if rule.account_id is not None and rule.account_id != transaction.account_id:
        return False
    if rule.match_field == RuleField.COUNTERPARTY_IBAN:
        value, pattern = clean_iban(transaction.counterparty_iban), clean_iban(rule.pattern)
    elif rule.match_field == RuleField.DESCRIPTION:
        value, pattern = transaction.description.casefold(), rule.pattern.casefold()
    else:
        value, pattern = transaction.counterparty_name.casefold(), rule.pattern.casefold()

    if rule.match_type == RuleMatch.REGEX:
        return re.search(rule.pattern, value, re.I) is not None
    if rule.match_type == RuleMatch.CONTAINS:
        return pattern in value
    if rule.match_field == RuleField.COUNTERPARTY:
        # So that "Shop", "SHOP B.V." and "Shop via Mollie" are one party.
        value, pattern = normalize_counterparty(value), normalize_counterparty(pattern)
    return bool(pattern) and value == pattern


def _well_known_key(transaction: Transaction) -> str | None:
    if transaction.amount_cents >= 0:
        return None
    name = transaction.counterparty_name
    return next((key for key, p in _WELL_KNOWN_PATTERNS.items() if p.search(name)), None)
