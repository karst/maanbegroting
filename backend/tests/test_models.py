from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, StatementError

from backend.enums import AccountType, BudgetScope, DocType, TrackingMode
from backend.models import (
    Account,
    AppState,
    AttachmentItem,
    Transaction,
    TransactionAttachment,
    User,
)


def make_account(**kwargs):
    defaults = dict(
        name="Test",
        account_type=AccountType.PERSONAL,
        budget_scope=BudgetScope.SOLO,
        tracking_mode=TrackingMode.CSV_ONLY,
    )
    return Account(**{**defaults, **kwargs})


def make_tx(account, **kwargs):
    defaults = dict(booked_on=date(2026, 1, 5), amount_cents=-1000, description="x")
    return Transaction(account=account, **{**defaults, **kwargs})


def test_fractional_cents_are_refused(session):
    session.add(make_tx(make_account(), amount_cents=12.5))
    with pytest.raises(StatementError, match="cents"):
        session.flush()


def test_transaction_defaults_to_unknown_essentiality_and_not_internal(session):
    tx = make_tx(make_account())
    session.add(tx)
    session.commit()
    row = session.execute(text("SELECT essentiality, is_internal_transfer FROM transactions")).one()
    assert tuple(row) == ("unknown", 0)


def test_database_refuses_an_unknown_essentiality(session):
    session.add(make_tx(make_account()))
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(text("UPDATE transactions SET essentiality = 'luxury'"))


def test_same_import_hash_cannot_be_stored_twice_for_one_account(session):
    account = make_account()
    session.add_all([make_tx(account, import_hash="h1"), make_tx(account, import_hash="h1")])
    with pytest.raises(IntegrityError):
        session.flush()


def test_same_import_hash_is_allowed_on_different_accounts(session):
    session.add_all(
        [make_tx(make_account(), import_hash="h1"), make_tx(make_account(), import_hash="h1")]
    )
    session.flush()


def test_raw_delete_of_transaction_removes_its_attachments_and_items(session):
    tx = make_tx(make_account())
    attachment = TransactionAttachment(transaction=tx, doc_type=DocType.RECEIPT, file_path="a.pdf")
    attachment.items.append(AttachmentItem(item_name="Melk", line_total_cents=129))
    session.add(attachment)
    session.commit()
    session.execute(text("DELETE FROM transactions"))
    counts = session.execute(
        text(
            "SELECT (SELECT count(*) FROM transaction_attachments),"
            " (SELECT count(*) FROM attachment_items)"
        )
    ).one()
    assert tuple(counts) == (0, 0)


def test_only_one_app_state_row_can_exist(session):
    session.add(AppState())
    session.commit()
    assert session.get(AppState, 1).is_initialized is False
    session.add(AppState(id=2))
    with pytest.raises(IntegrityError):
        session.flush()


def test_timestamps_come_back_as_utc(session):
    local = datetime(2026, 7, 1, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    user = User(password_hash="x", totp_secret_encrypted=b"x", totp_confirmed_at=local)
    session.add(user)
    session.commit()
    session.expire_all()
    assert session.get(User, user.id).totp_confirmed_at == datetime(2026, 7, 1, 12, 0, tzinfo=UTC)


def test_naive_timestamps_are_refused(session):
    session.add(
        User(
            password_hash="x",
            totp_secret_encrypted=b"x",
            totp_confirmed_at=datetime(2026, 7, 1),
        )
    )
    with pytest.raises(StatementError, match="timezone"):
        session.flush()
