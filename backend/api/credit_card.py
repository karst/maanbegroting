"""Credit card statements: what a month still needs, reading a file, and adding it."""

import tempfile
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel

from backend.api.deps import AppSettings, CurrentUser, Db, Period, Today, read_upload
from backend.api.transactions import TransactionOut, transaction_out
from backend.config import Settings
from backend.enums import Locale
from backend.services.credit_card import (
    Statement,
    StatementError,
    add_statement,
    card_month,
    compare,
    find_settlement,
    parse_statement,
)
from backend.services.doc_parser import IMAGE_SUFFIXES, DocumentParser
from backend.services.ingest import process_new

router = APIRouter(prefix="/api/card", tags=["credit card"])

MAX_STATEMENT_BYTES = 15 * 1024 * 1024
CARD_NAMES = {Locale.NL: "Creditcard", Locale.EN: "Credit card"}


class SettlementOut(BaseModel):
    transaction: TransactionOut
    period_start: date
    period_end: date
    has_statement: bool


class RunningOut(BaseModel):
    period_start: date
    period_end: date
    charge_on: date
    seen_until: date | None
    spent_cents: int
    purchases: int


class CardMonthOut(BaseModel):
    settlements: list[SettlementOut]
    current: RunningOut | None


class EntryOut(BaseModel):
    date: date
    name: str
    amount_cents: int


class StatementOut(BaseModel):
    period_start: date
    period_end: date
    is_final: bool
    charged_on: date | None
    spent_cents: int
    purchases: list[EntryOut]
    # With an earlier statement of the same period: "new", "same" or "different".
    compared: str
    only_in_file: list[EntryOut]
    only_in_app: list[EntryOut]
    # The charge on the bank account this statement explains, if it is there.
    settlement: TransactionOut | None


class AddedOut(BaseModel):
    added: int
    removed: int
    linked: bool


@router.get("")
def get_card_month(db: Db, today: Today, period: Period) -> CardMonthOut:
    month = card_month(db, period, today)
    return CardMonthOut(
        settlements=[
            SettlementOut(
                transaction=transaction_out(s.transaction),
                period_start=s.period_start,
                period_end=s.period_end,
                has_statement=s.has_statement,
            )
            for s in month.settlements
        ],
        current=RunningOut(**vars(month.current)) if month.current else None,
    )


@router.post("/statements/read")
def read_statement(file: UploadFile, db: Db, settings: AppSettings) -> StatementOut:
    """Shows what is in a statement. Nothing is stored."""
    statement = _read(file, settings)
    settlement = find_settlement(db, statement)
    comparison = compare(db, statement)
    return StatementOut(
        period_start=statement.period_start,
        period_end=statement.period_end,
        is_final=statement.is_final,
        charged_on=statement.charged_on,
        spent_cents=statement.spent_cents,
        purchases=[
            EntryOut(date=e.booked_on, name=e.name, amount_cents=e.amount_cents)
            for e in statement.entries
            if not e.is_repayment
        ],
        compared=comparison.status,
        only_in_file=[
            EntryOut(date=e.booked_on, name=e.name, amount_cents=e.amount_cents)
            for e in comparison.only_in_file
        ],
        only_in_app=[
            EntryOut(date=t.booked_on, name=t.counterparty_name, amount_cents=t.amount_cents)
            for t in comparison.only_in_app
        ],
        settlement=transaction_out(settlement) if settlement else None,
    )


@router.post("/statements", status_code=201)
def save_statement(
    file: UploadFile,
    db: Db,
    settings: AppSettings,
    today: Today,
    user: CurrentUser,
    replace: bool = False,
) -> AddedOut:
    """Adds the purchases. The file itself is not kept. A statement that differs from the one
    already there only replaces it with `replace`."""
    statement = _read(file, settings)
    status = compare(db, statement).status
    if status == "same":
        return AddedOut(added=0, removed=0, linked=False)
    if status == "different" and not replace:
        raise HTTPException(409, "statement_differs")
    result = add_statement(db, statement, today, CARD_NAMES[user.locale])
    process_new(db, result.new)
    db.commit()
    return AddedOut(
        added=result.added, removed=result.removed, linked=result.settlement is not None
    )


def _read(file: UploadFile, settings: Settings) -> Statement:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in IMAGE_SUFFIXES | {".pdf"}:
        raise HTTPException(415, "unsupported_file_type")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"statement{suffix}"
        path.write_bytes(read_upload(file, MAX_STATEMENT_BYTES))
        try:
            text = DocumentParser(settings.ocr_languages).extract_text(path)
        except Exception:  # pypdf, Pillow and Tesseract each raise their own
            raise HTTPException(422, "unreadable_file") from None
    try:
        return parse_statement(text)
    except StatementError as error:
        raise HTTPException(422, str(error)) from None
