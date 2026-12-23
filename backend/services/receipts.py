"""Reads stored receipts again, because an update may understand them better."""

from dataclasses import asdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import DocType, ParseStatus
from backend.models import AttachmentItem, TransactionAttachment
from backend.services.doc_parser import parse_receipt_text, reconcile_receipt


def read_again(session: Session) -> None:
    """Only replaces lines that do not add up to the payment by lines that do, and never
    lines that were changed by hand."""
    for document in session.scalars(
        select(TransactionAttachment).where(
            TransactionAttachment.doc_type == DocType.RECEIPT,
            TransactionAttachment.raw_extracted_text.is_not(None),
            TransactionAttachment.reconciled_diff_cents != 0,
        )
    ).all():
        text = document.raw_extracted_text or ""
        receipt = parse_receipt_text(text)
        amount = document.transaction.amount_cents
        by_hand = any(item.item_name not in text for item in document.items)
        if by_hand or not receipt.items or reconcile_receipt(receipt.items, amount) != 0:
            continue
        kinds = {i.item_name: i.sub_category for i in document.items if i.sub_category}
        for item in receipt.items:
            item.sub_category = kinds.get(item.item_name, item.sub_category)
        document.items = [AttachmentItem(**asdict(item)) for item in receipt.items]
        document.parsed_json = {"total_cents": receipt.total_cents}
        document.reconciled_diff_cents = 0
        document.parse_status = ParseStatus.NEEDS_REVIEW
    session.flush()
