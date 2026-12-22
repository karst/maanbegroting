"""Receipts and payslips: upload, review what was read, confirm."""

import uuid
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.deps import AppSettings, Db, PositiveCents, RowId, found, read_upload
from backend.config import Settings
from backend.enums import DocType, ParseStatus, ReceiptSubCategory
from backend.models import AttachmentItem, Transaction, TransactionAttachment
from backend.services.credit_card import looks_like_statement
from backend.services.doc_parser import (
    IMAGE_SUFFIXES,
    PayslipData,
    create_parser,
    reconcile_receipt,
)

router = APIRouter(prefix="/api/transactions/{transaction_id}", tags=["documents"])

MAX_DOCUMENT_BYTES = 15 * 1024 * 1024
Kind = Literal["receipt", "payslip"]


class Item(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    item_name: str = Field(min_length=1, max_length=255)
    quantity: float = Field(default=1, gt=0, le=100000)
    line_total_cents: PositiveCents
    discount_cents: PositiveCents = 0
    sub_category: ReceiptSubCategory | None = None


class ReceiptIn(BaseModel):
    items: list[Item] = Field(max_length=500)


class PayslipIn(BaseModel):
    gross_cents: PositiveCents | None = None
    net_cents: PositiveCents
    period_month: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    hours_worked: float | None = Field(default=None, ge=0, le=1000)
    holiday_pay_accrued_cents: PositiveCents | None = None
    reimbursements_cents: PositiveCents | None = None


class DocumentOut(BaseModel):
    id: int
    doc_type: DocType
    parse_status: ParseStatus
    has_file: bool
    fields: dict[str, Any]
    items: list[Item]
    # Receipt lines, or net pay, minus the amount on the bank statement.
    difference_cents: int | None


def _find(db: Session, transaction_id: int, kind: Kind) -> TransactionAttachment | None:
    return db.scalar(
        select(TransactionAttachment).where(
            TransactionAttachment.transaction_id == transaction_id,
            TransactionAttachment.doc_type == DocType(kind),
        )
    )


def _existing(db: Session, transaction_id: int, kind: Kind) -> TransactionAttachment:
    document = _find(db, transaction_id, kind)
    if document is None:
        raise HTTPException(404, "not_found")
    return document


def _out(document: TransactionAttachment) -> DocumentOut:
    return DocumentOut(
        id=document.id,
        doc_type=document.doc_type,
        parse_status=document.parse_status,
        has_file=document.file_path is not None,
        fields=document.parsed_json or {},
        items=[Item.model_validate(item) for item in document.items],
        difference_cents=document.reconciled_diff_cents,
    )


def _update_difference(document: TransactionAttachment) -> None:
    amount = document.transaction.amount_cents
    if document.doc_type == DocType.RECEIPT:
        difference = reconcile_receipt(document.items, amount) if document.items else None
    else:
        net = (document.parsed_json or {}).get("net_cents")
        difference = net - amount if net is not None else None
    document.reconciled_diff_cents = difference


@router.get("/{doc_type}")
def get_document(transaction_id: RowId, doc_type: Kind, db: Db) -> DocumentOut:
    return _out(_existing(db, transaction_id, doc_type))


@router.get("/{doc_type}/file")
def download(transaction_id: RowId, doc_type: Kind, db: Db, settings: AppSettings) -> FileResponse:
    document = _existing(db, transaction_id, doc_type)
    path = settings.uploads_dir / document.file_path if document.file_path else None
    if path is None or not path.is_file():
        raise HTTPException(404, "not_found")
    return FileResponse(path, filename=f"{doc_type}-{transaction_id}{path.suffix}")


@router.post("/{doc_type}", status_code=201)
def upload(
    transaction_id: RowId, doc_type: Kind, file: UploadFile, db: Db, settings: AppSettings
) -> DocumentOut:
    """Read a file and return the result for review. Replaces an earlier upload."""
    transaction = found(db, Transaction, transaction_id)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in IMAGE_SUFFIXES | {".pdf"}:
        raise HTTPException(415, "unsupported_file_type")
    data = read_upload(file, MAX_DOCUMENT_BYTES)

    path = settings.uploads_dir / f"{uuid.uuid4().hex}{suffix}"
    path.write_bytes(data)
    try:
        parser = create_parser(settings.enable_llm_doc_parser, settings.ocr_languages)
        parsed = parser.parse(path, DocType(doc_type))
        if doc_type == "receipt" and looks_like_statement(parsed.raw_text):
            raise HTTPException(422, "is_card_statement")
        fields = dict(parsed.fields)
        items = fields.pop("items", [])

        old = _find(db, transaction_id, doc_type)
        old_file = old.file_path if old else None
        if old:
            db.delete(old)
            db.flush()
        document = TransactionAttachment(
            transaction=transaction,
            doc_type=DocType(doc_type),
            file_path=path.name,
            raw_extracted_text=parsed.raw_text,
            parsed_json=fields,
            parse_status=parsed.status,
            items=[AttachmentItem(**item) for item in items],
        )
        db.add(document)
        _update_difference(document)
        db.commit()
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    remove_files(settings, [old_file])
    return _out(document)


def _document_to_confirm(db: Session, transaction_id: int, kind: Kind) -> TransactionAttachment:
    transaction = found(db, Transaction, transaction_id)
    document = _find(db, transaction_id, kind)
    if document is None:  # typed in by hand, without a file
        document = TransactionAttachment(transaction=transaction, doc_type=DocType(kind))
        db.add(document)
    document.parse_status = ParseStatus.CONFIRMED
    return document


@router.put("/receipt")
def confirm_receipt(transaction_id: RowId, body: ReceiptIn, db: Db) -> DocumentOut:
    document = _document_to_confirm(db, transaction_id, "receipt")
    document.items = [AttachmentItem(**item.model_dump()) for item in body.items]
    _update_difference(document)
    db.commit()
    return _out(document)


@router.put("/payslip")
def confirm_payslip(transaction_id: RowId, body: PayslipIn, db: Db) -> DocumentOut:
    document = _document_to_confirm(db, transaction_id, "payslip")
    document.parsed_json = asdict(PayslipData(**body.model_dump()))
    _update_difference(document)
    db.commit()
    return _out(document)


@router.delete("/{doc_type}")
def delete_document(
    transaction_id: RowId, doc_type: Kind, db: Db, settings: AppSettings
) -> dict[str, bool]:
    document = _existing(db, transaction_id, doc_type)
    file_path = document.file_path
    db.delete(document)
    db.commit()
    remove_files(settings, [file_path])
    return {"ok": True}


def remove_files(settings: Settings, names: Iterable[str | None]) -> None:
    for name in names:
        if name:
            (settings.uploads_dir / name).unlink(missing_ok=True)
