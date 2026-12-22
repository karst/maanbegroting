import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from backend.enums import AccountType, LinkStatus, TransferKind
from backend.models import (
    Account,
    AttachmentItem,
    Category,
    CategoryGroup,
    Subscription,
    Transaction,
    TransactionAttachment,
    TransferLink,
)
from backend.seed import STRUCTURE, seed_structure
from backend.seed_demo import seed_demo
from backend.services.matcher import run_matcher
from backend.services.subscription_detector import run_detector
from backend.tests.factories import account

LOCALES = Path(__file__).parents[2] / "frontend/src/locales"


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_default_seed_holds_structure_only(session):
    seed_structure(session)
    assert count(session, Category) > 0
    assert session.scalar(select(func.sum(Category.monthly_budget_cents))) == 0
    for model in (Account, Transaction, Subscription):
        assert count(session, model) == 0


def test_seeding_again_keeps_the_users_budget(session):
    seed_structure(session)
    before = count(session, Category)
    groceries = session.scalar(select(Category).where(Category.key == "groceries"))
    groceries.monthly_budget_cents = 45000
    seed_structure(session)
    assert count(session, Category) == before
    assert groceries.monthly_budget_cents == 45000


@pytest.mark.parametrize("locale", ["nl", "en"])
def test_every_seeded_key_has_a_translation(session, locale):
    seed_structure(session)
    texts = json.loads((LOCALES / f"{locale}.json").read_text("utf-8"))
    assert set(session.scalars(select(CategoryGroup.key))) == set(texts["category_groups"])
    assert set(session.scalars(select(Category.key))) == set(texts["categories"])


def test_demo_refuses_to_mix_with_real_accounts(session):
    account(session)
    with pytest.raises(RuntimeError, match="accounts"):
        seed_demo(session)


def test_demo_data_exercises_matching_detection_and_receipts(session):
    seed_structure(session)
    seed_demo(session)
    run_matcher(session)
    run_detector(session)
    kinds = set(
        session.scalars(
            select(TransferLink.kind).where(TransferLink.status == LinkStatus.CONFIRMED)
        )
    )
    assert kinds == set(TransferKind)
    assert set(session.scalars(select(Account.account_type))) == set(AccountType)
    found = set(session.scalars(select(Subscription.name)))
    assert {"Filmflits via Mollie", "Deuntjes Muziek"} <= found
    assert "Buurtsuper Demo" not in found
    receipt = session.scalar(select(TransactionAttachment).join(AttachmentItem).distinct())
    paid = sum(i.line_total_cents - i.discount_cents for i in receipt.items)
    assert paid == -receipt.transaction.amount_cents


def test_an_update_adds_new_categories_in_their_place(session):
    seed_structure(session)
    parking = session.scalar(select(Category).where(Category.key == "parking"))
    group = parking.group
    session.delete(parking)
    session.add(Category(group=group, custom_name="Mine", sort_order=0))
    session.flush()
    seed_structure(session)
    session.expire_all()
    keys = [c.key or c.custom_name for c in group.categories]
    assert keys == [*STRUCTURE["transport"][1], "Mine"]
