import shutil

import pytest
from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont

from backend.enums import DocType, ParseStatus, ReceiptSubCategory
from backend.services.doc_parser import (
    DocumentParser,
    create_parser,
    parse_payslip_text,
    parse_receipt_text,
    reconcile_receipt,
)

RECEIPT = """VOORBEELDMARKT
Dorpsstraat 1
14-03-2026 17:02
AANTAL OMSCHRIJVING PRIJS BEDRAG
1 HALFVOLLE MELK 1,29
2 BANANEN 1,50 3,00
0,512 KG KIPFILET 9,98 5,11
AFWASMIDDEL 2,49
STATIEGELD 0,15
SUBTOTAAL 12,04
BONUS BANANEN -0,50
TOTAAL 11,54
PINNEN 11,54
BTW 9% 0,95
"""

# The layout of a supermarket that counts the articles and adds up the discounts.
WITH_SUMMARY = """AANTAL OMSCHRIJVING PRIJS BEDRAG
SPAARKAART xx0001
1 XX LIMONADE 4,00
+STATIEGELD 0,25
1 VERSE PASTA 3,00
1 XX KROKETTEN 5,00 B
2 VERSE PASTA 3,00 6,00 B
7 SUBTOTAAL 18,25
BONUS QXVERSEPASTAA -1,50
BONUS XXKROKETTEN -0,75
BONUS ZOUT&ZOET& -0,60
100 MIJN XX PUNTEN -1,00
UW VOORDEEL 3,85
Waarvan
BONUS BOX EXTRA 0,60
TOTAAL 14,40
PINNEN 14,40
BTW OVER EUR
TOTAAL 13,21 1,19
"""

PAYSLIP = """Voorbeeld Werkgever
Loonstrook maart 2026
Omschrijving Periode Cumulatief
Gewerkte uren 160,00 480,00
Bruto loon 3.200,00 9.600,00
Loonheffing -612,50 -1.837,50
Reiskostenvergoeding 88,00 264,00
Thuiswerkvergoeding 20,00 60,00
Reservering vakantiegeld 256,00 768,00
Netto uit te betalen 2.695,50 8.086,50
"""


def item(receipt, name):
    return next(i for i in receipt.items if name in i.item_name)


def test_receipt_lines_quantities_and_total():
    receipt = parse_receipt_text(RECEIPT)
    assert [(i.item_name, i.quantity, i.line_total_cents) for i in receipt.items] == [
        ("HALFVOLLE MELK", 1, 129),
        ("BANANEN", 2, 300),
        ("KIPFILET", 0.512, 511),
        ("AFWASMIDDEL", 1, 249),
        ("STATIEGELD", 1, 15),
    ]
    assert receipt.total_cents == 1154


def test_receipt_discount_goes_to_the_item_it_names():
    receipt = parse_receipt_text(RECEIPT)
    assert item(receipt, "BANANEN").discount_cents == 50
    assert item(receipt, "MELK").discount_cents == 0


def test_discount_that_names_no_item_is_kept_as_its_own_line():
    receipt = parse_receipt_text("BROOD 2,00\nKORTING ACTIE -0,25\nTOTAAL 1,75")
    assert reconcile_receipt(receipt.items, -175) == 0


def test_subtotal_and_summary_of_discounts_are_not_lines():
    receipt = parse_receipt_text(WITH_SUMMARY)
    assert [i.item_name for i in receipt.items] == [
        "XX LIMONADE",
        "+STATIEGELD",
        "VERSE PASTA",
        "XX KROKETTEN",
        "VERSE PASTA",
        "BONUS ZOUT&ZOET&",
        "MIJN XX PUNTEN",
    ]
    assert receipt.total_cents == 1440
    assert reconcile_receipt(receipt.items, -1440) == 0


def test_a_discount_in_one_word_finds_its_item_with_a_bonus_mark_first():
    items = parse_receipt_text(WITH_SUMMARY).items
    assert [i.discount_cents for i in items] == [0, 0, 0, 75, 150, 60, 100]


def test_total_discount_is_not_the_total():
    receipt = parse_receipt_text(
        "BROOD 2,00\nKORTING BROOD -0,25\nTOTAAL KORTING 0,25\nTOTAAL 1,75"
    )
    assert receipt.total_cents == 175
    assert reconcile_receipt(receipt.items, -175) == 0


def test_receipt_items_get_a_suggested_sub_category():
    receipt = parse_receipt_text(RECEIPT)
    assert [i.sub_category for i in receipt.items] == [
        ReceiptSubCategory.DAIRY,
        ReceiptSubCategory.FRESH_PRODUCE,
        ReceiptSubCategory.MEAT_VEG,
        ReceiptSubCategory.HOUSEHOLD,
        ReceiptSubCategory.DEPOSIT,
    ]


def test_reconcile_reports_how_far_the_lines_are_from_the_bank_amount():
    receipt = parse_receipt_text(RECEIPT)
    assert reconcile_receipt(receipt.items, -1154) == 0
    assert reconcile_receipt(receipt.items, -1200) == -46


def test_payslip_uses_the_period_column_not_the_cumulative_one():
    slip = parse_payslip_text(PAYSLIP)
    assert slip.gross_cents == 320000
    assert slip.net_cents == 269550
    assert slip.period_month == "2026-03"
    assert slip.hours_worked == 160
    assert slip.holiday_pay_accrued_cents == 25600
    assert slip.reimbursements_cents == 10800


@pytest.mark.parametrize(
    ("line", "want"),
    [("Period: 2026-11", "2026-11"), ("Periode 04-2026", "2026-04"), ("December 2025", "2025-12")],
)
def test_payslip_period_notations(line, want):
    assert parse_payslip_text(line).period_month == want


def test_missing_payslip_fields_stay_empty_instead_of_zero():
    slip = parse_payslip_text("Bruto loon 100,00")
    assert slip.net_cents is None
    assert slip.reimbursements_cents is None


def make_pdf(path, text):
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in text.splitlines():
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(path))


def test_pdf_payslip_is_read_and_waits_for_review(tmp_path):
    make_pdf(tmp_path / "slip.pdf", PAYSLIP)
    result = DocumentParser().parse(tmp_path / "slip.pdf", DocType.PAYSLIP)
    assert result.status == ParseStatus.NEEDS_REVIEW
    assert result.fields["net_cents"] == 269550
    assert "Bruto loon" in result.raw_text


def test_unreadable_pdf_fails_without_raising(tmp_path):
    (tmp_path / "broken.pdf").write_bytes(b"not a pdf")
    result = DocumentParser().parse(tmp_path / "broken.pdf", DocType.RECEIPT)
    assert result.status == ParseStatus.FAILED
    assert result.error


def test_document_without_recognised_content_fails(tmp_path):
    make_pdf(tmp_path / "letter.pdf", "Dear reader")
    result = DocumentParser().parse(tmp_path / "letter.pdf", DocType.RECEIPT)
    assert result.status == ParseStatus.FAILED


def draw_receipt():
    image = Image.new("RGB", (900, 260), "white")
    font = ImageFont.load_default(size=48)
    ImageDraw.Draw(image).multiline_text(
        (30, 20), "BROOD 2,49\nKAAS 5,10\nTOTAAL 7,59", fill="black", font=font, spacing=20
    )
    return image


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract not installed")
@pytest.mark.parametrize("name", ["photo.png", "scan.pdf"])
def test_photos_and_scanned_pdfs_go_through_local_ocr(tmp_path, name):
    draw_receipt().save(tmp_path / name)
    result = DocumentParser().parse(tmp_path / name, DocType.RECEIPT)
    assert result.fields["total_cents"] == 759
    assert [i["line_total_cents"] for i in result.fields["items"]] == [249, 510]


class RecordingLlm:
    def __init__(self):
        self.calls = []

    def extract(self, text, doc_type):
        self.calls.append((text, doc_type))
        return {"net_cents": 1}


def test_llm_adapter_replaces_the_fields_but_still_needs_review(tmp_path):
    make_pdf(tmp_path / "slip.pdf", PAYSLIP)
    result = DocumentParser(llm=RecordingLlm()).parse(tmp_path / "slip.pdf", DocType.PAYSLIP)
    assert result.fields == {"net_cents": 1}
    assert result.status == ParseStatus.NEEDS_REVIEW


def test_document_never_reaches_the_llm_while_the_flag_is_off(tmp_path):
    make_pdf(tmp_path / "slip.pdf", PAYSLIP)
    llm = RecordingLlm()
    create_parser(enable_llm=False, adapter=llm).parse(tmp_path / "slip.pdf", DocType.PAYSLIP)
    assert llm.calls == []


def test_llm_flag_without_an_adapter_is_a_clear_error():
    with pytest.raises(RuntimeError, match="adapter"):
        create_parser(enable_llm=True)
