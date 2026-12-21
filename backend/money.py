"""Exact conversion of written amounts to integer cents. Never goes through float."""

import re

_AMOUNT = re.compile(
    r"""
    (?P<whole>\d{1,3}(?:(?P<sep>[.,])\d{3})(?:(?P=sep)\d{3})*|\d+)
    (?:(?P<dec>[.,])(?P<cents>\d{1,2}))?
    """,
    re.VERBOSE,
)


def parse_cents(text: str) -> int:
    """Parse Dutch (1.234,56) or English (1,234.56) notation into cents.

    A leading or trailing minus is accepted. Three digits after a single
    separator are read as thousands: "1.234" is 1234 euro.
    """
    value = re.sub(r"[€\s\u00a0]|EUR", "", text)
    negative = value.startswith("-") or value.endswith("-")
    if value.startswith("-"):
        value = value[1:]
    elif value.endswith("-"):
        value = value[:-1]

    match = _AMOUNT.fullmatch(value)
    if not match or (match["sep"] and match["sep"] == match["dec"]):
        raise ValueError(f"not an amount: {text!r}")

    whole = int(re.sub(r"[.,]", "", match["whole"]))
    cents = int((match["cents"] or "0").ljust(2, "0"))
    total = whole * 100 + cents
    return -total if negative else total
