import pytest

from backend.money import parse_cents


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("12,34", 1234),
        ("1.234,56", 123456),
        ("1,234.56", 123456),
        ("€ 0,05", 5),
        ("-3,50", -350),
        ("3,50-", -350),
        ("1.234", 123400),
        ("12", 1200),
        ("12,5", 1250),
        ("1.234.567,89", 123456789),
    ],
)
def test_parses_dutch_and_english_amounts_exactly(text, want):
    assert parse_cents(text) == want


@pytest.mark.parametrize("text", ["", "abc", "1,2,3", "12,345,6", "--5"])
def test_rejects_text_that_is_not_an_amount(text):
    with pytest.raises(ValueError):
        parse_cents(text)
