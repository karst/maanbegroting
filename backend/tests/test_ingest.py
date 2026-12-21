from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import (
    AccountType,
    Essentiality,
    RuleField,
    RuleMatch,
    TrackingMode,
)
from backend.models import CategorizationRule, Category, Transaction
from backend.services.ingest import IncomingTransaction, Source, ingest
from backend.tests.factories import account, tx


def row(day="2026-03-05", cents=-1000, name="Shop", reference=None, **kwargs):
    return IncomingTransaction(date.fromisoformat(day), cents, name, reference=reference, **kwargs)


def rows(session):
    return session.scalars(select(Transaction).order_by(Transaction.id)).all()


@pytest.fixture
def acc(session):
    return account(session)


@pytest.mark.parametrize("source", list(Source))
def test_importing_the_same_rows_again_adds_nothing(session, acc, source):
    batch = [row(), row(name="Other")]
    assert ingest(session, acc, batch, source).added == 2
    again = ingest(session, acc, batch, source)
    assert (again.added, again.skipped) == (0, 2)


def test_two_identical_purchases_on_one_day_are_both_kept(session, acc):
    ingest(session, acc, [row(), row()], Source.CSV)
    assert ingest(session, acc, [row(), row(), row()], Source.CSV).added == 1


def test_bank_and_csv_versions_of_one_transaction_are_recognised(session, acc):
    ingest(session, acc, [row(description="csv wording")], Source.CSV)
    result = ingest(
        session,
        acc,
        [row(name="SHOP BV", reference="r1"), row("2026-03-06", reference="r2")],
        Source.BANK,
    )
    assert (result.added, result.skipped) == (1, 1)
    # and in later imports from either side
    assert ingest(session, acc, [row(description="csv wording")], Source.CSV).added == 0
    assert ingest(session, acc, [row(name="SHOP BV", reference="r1")], Source.BANK).added == 0


def test_same_amount_to_different_ibans_is_not_the_same_transaction(session, acc):
    ingest(session, acc, [row(counterparty_iban="NL00AAAA0000000001")], Source.CSV)
    other = row(reference="r1", counterparty_iban="NL00BBBB0000000001")
    assert ingest(session, acc, [other], Source.BANK).added == 1


def test_bank_that_repeats_a_reference_does_not_lose_transactions(session, acc):
    batch = [row(reference="x"), row(cents=-2000, reference="x"), row(reference="x")]
    assert ingest(session, acc, batch, Source.BANK).added == 3
    assert ingest(session, acc, batch, Source.BANK).added == 0


# --- Automatic categories ---


def rule(session, category_key, **kwargs):
    category = session.scalar(select(Category).where(Category.key == category_key))
    session.add(
        CategorizationRule(
            **{
                "match_field": RuleField.COUNTERPARTY,
                "match_type": RuleMatch.EQUALS,
                "pattern": "shop",
                "category_id": category.id,
                **kwargs,
            }
        )
    )
    session.flush()


def test_first_matching_rule_wins_and_brings_the_default_essentiality(seeded):
    rule(seeded, "gifts", priority=200)
    rule(seeded, "clothing", priority=10)
    ingest(seeded, account(seeded), [row(name="Shop B.V.")], Source.CSV)
    (saved,) = rows(seeded)
    assert saved.category.key == "clothing"
    assert saved.essentiality == Essentiality.FLEXIBLE


@pytest.mark.parametrize(
    ("kwargs", "incoming"),
    [
        (dict(match_type=RuleMatch.CONTAINS, pattern="HO"), dict(name="Shop")),
        (dict(match_type=RuleMatch.REGEX, pattern=r"^sh.p$"), dict(name="Shop")),
        (
            dict(match_field=RuleField.COUNTERPARTY_IBAN, pattern="NL00 AAAA 0000 0000 01"),
            dict(name="?", counterparty_iban="NL00AAAA0000000001"),
        ),
        (
            dict(match_field=RuleField.DESCRIPTION, match_type=RuleMatch.CONTAINS, pattern="gift"),
            dict(name="?", description="A Gift"),
        ),
    ],
)
def test_rule_kinds(seeded, kwargs, incoming):
    rule(seeded, "gifts", **kwargs)
    ingest(seeded, account(seeded), [row(**incoming)], Source.CSV)
    assert rows(seeded)[0].category.key == "gifts"


def test_well_known_shops_are_recognised_without_rules_but_only_for_spending(seeded):
    acc = account(seeded)
    ingest(
        seeded,
        acc,
        [row(name="ALBERT HEIJN 1234 GRONINGEN"), row(cents=500, name="Albert Heijn")],
        Source.CSV,
    )
    assert [r.category.key if r.category else None for r in rows(seeded)] == ["groceries", None]


def test_import_links_transfers_for_the_shadow_ledger(session):
    savings = account(
        session, AccountType.SAVINGS, tracking_mode=TrackingMode.SHADOW_LEDGER, match_aliases=["H1"]
    )
    ingest(session, account(session), [row(description="Naar H1")], Source.CSV)
    assert rows(session)[0].transfer_account_id == savings.id


def test_existing_user_choices_survive_a_new_import(seeded):
    acc = account(seeded)
    mine = tx(seeded, acc, "2026-01-01", -100, "Albert Heijn", user_note="party")
    ingest(seeded, acc, [row(name="Albert Heijn")], Source.CSV)
    assert mine.category is None and mine.user_note == "party"
