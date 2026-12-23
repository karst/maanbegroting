"""Receipts that were read by an older version are read again after an update."""

import pytest

from backend.enums import DocType, ParseStatus, ReceiptSubCategory
from backend.models import AttachmentItem, TransactionAttachment
from backend.services.receipts import read_again
from backend.tests.factories import account, tx

TEXT = "1 LIMONADE 4,00\n1 BROOD 2,50\n2 SUBTOTAAL 6,50\nBONUS BROOD -0,50\nTOTAAL 6,00"


@pytest.fixture
def receipt(session):
    def make(status=ParseStatus.NEEDS_REVIEW, cents=-600, text=TEXT, name="LIMONADE"):
        document = TransactionAttachment(
            transaction=tx(session, account(session), "2026-03-02", cents, "Market"),
            doc_type=DocType.RECEIPT,
            raw_extracted_text=text,
            parse_status=status,
            reconciled_diff_cents=650,
            items=[
                AttachmentItem(
                    item_name=name,
                    line_total_cents=400,
                    sub_category=ReceiptSubCategory.HOUSEHOLD,
                ),
                AttachmentItem(item_name="BROOD", line_total_cents=250, discount_cents=50),
                AttachmentItem(item_name="SUBTOTAAL", line_total_cents=650),
            ],
        )
        session.add(document)
        session.flush()
        return document

    return make


@pytest.mark.parametrize("status", [ParseStatus.NEEDS_REVIEW, ParseStatus.CONFIRMED])
def test_a_receipt_that_now_adds_up_is_replaced(session, receipt, status):
    document = receipt(status)
    read_again(session)
    session.refresh(document)
    assert [i.item_name for i in document.items] == ["LIMONADE", "BROOD"]
    assert document.reconciled_diff_cents == 0
    assert document.parse_status == ParseStatus.NEEDS_REVIEW
    assert document.items[0].sub_category == ReceiptSubCategory.HOUSEHOLD  # as it was


@pytest.mark.parametrize(
    "case",
    [
        {"cents": -700},  # still does not add up
        {"name": "Lemonade for the party"},  # changed by hand
        {"text": None},  # typed in
    ],
)
def test_other_receipts_are_left_alone(session, receipt, case):
    document = receipt(ParseStatus.CONFIRMED, **case)
    read_again(session)
    session.refresh(document)
    assert len(document.items) == 3
    assert document.parse_status == ParseStatus.CONFIRMED
