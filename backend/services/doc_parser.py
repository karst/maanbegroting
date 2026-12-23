"""Reads receipts and payslips on this machine. Nothing is sent anywhere by default.

The result is always a proposal: its status is `needs_review` until the user confirms.
"""

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import pytesseract
from PIL import Image, ImageOps
from pypdf import PdfReader

from backend.enums import DocType, ParseStatus, ReceiptSubCategory
from backend.money import parse_cents

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


# --- Results ----------------------------------------------------------------


@dataclass
class ReceiptItem:
    item_name: str
    line_total_cents: int
    quantity: float = 1
    discount_cents: int = 0
    sub_category: ReceiptSubCategory | None = None


@dataclass
class ReceiptData:
    items: list[ReceiptItem] = field(default_factory=list)
    total_cents: int | None = None


@dataclass
class PayslipData:
    gross_cents: int | None = None
    net_cents: int | None = None
    period_month: str | None = None  # YYYY-MM
    hours_worked: float | None = None
    holiday_pay_accrued_cents: int | None = None
    reimbursements_cents: int | None = None


@dataclass
class ParsedDocument:
    doc_type: DocType
    status: ParseStatus
    raw_text: str = ""
    fields: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


class LlmAdapter(Protocol):
    """Optional replacement for the regex rules, only used when passed in explicitly."""

    def extract(self, text: str, doc_type: DocType) -> dict[str, Any]: ...


# --- Parser -----------------------------------------------------------------


def create_parser(
    enable_llm: bool, ocr_languages: str = "nld+eng", adapter: LlmAdapter | None = None
) -> "DocumentParser":
    """Apply ENABLE_LLM_DOC_PARSER. With the flag off an adapter is never used."""
    if enable_llm and adapter is None:
        raise RuntimeError("ENABLE_LLM_DOC_PARSER is on, but no LLM adapter is configured")
    return DocumentParser(ocr_languages, adapter if enable_llm else None)


class DocumentParser:
    def __init__(self, ocr_languages: str = "nld+eng", llm: LlmAdapter | None = None):
        self._ocr_languages = ocr_languages
        self._llm = llm

    def parse(self, path: Path, doc_type: DocType) -> ParsedDocument:
        try:
            text = self.extract_text(path)
        except Exception as error:  # pypdf, Pillow and Tesseract each raise their own
            return ParsedDocument(doc_type, ParseStatus.FAILED, error=f"unreadable: {error}")

        if self._llm:
            fields = self._llm.extract(text, doc_type)
        elif doc_type == DocType.RECEIPT:
            receipt = parse_receipt_text(text)
            fields = asdict(receipt) if receipt.items or receipt.total_cents else {}
        elif doc_type == DocType.PAYSLIP:
            values = asdict(parse_payslip_text(text))
            fields = values if any(v is not None for v in values.values()) else {}
        else:
            return ParsedDocument(doc_type, ParseStatus.NEEDS_REVIEW, text)

        if not fields:
            return ParsedDocument(doc_type, ParseStatus.FAILED, text, error="nothing recognised")
        return ParsedDocument(doc_type, ParseStatus.NEEDS_REVIEW, text, fields)

    def extract_text(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            with Image.open(path) as image:
                return self._ocr(image)
        if suffix != ".pdf":
            raise ValueError(f"unsupported file type {suffix!r}")

        pages = []
        for page in PdfReader(path).pages:
            text = page.extract_text()
            if not text.strip():  # a scan: read the pictures on the page instead
                text = "\n".join(self._ocr(picture.image) for picture in page.images)
            pages.append(text)
        return "\n".join(pages)

    def _ocr(self, image: Image.Image) -> str:
        upright = ImageOps.exif_transpose(image).convert("L")
        # psm 6: one block of text, which keeps a name and its price on one line.
        return pytesseract.image_to_string(upright, lang=self._ocr_languages, config="--psm 6")


# --- Receipts ---------------------------------------------------------------

_AMOUNT = r"-?\d+(?:[.,]\d{3})*[.,]\d{2}-?"
_ITEM_LINE = re.compile(
    rf"""^\s*
    (?:(?P<weight>\d+[.,]\d{{1,3}})\s*kg\s+ | (?P<count>\d{{1,3}})\s*(?:x\s*)?\s+)?
    (?P<name>\S.*?)\s+
    (?:€?\s*{_AMOUNT}\s+)?           # unit price, not needed
    €?\s*(?P<amount>{_AMOUNT})
    (?:\s+(?P<mark>[A-Z%*]{{1,2}}))?\s*$  # VAT or bonus
    """,
    re.VERBOSE | re.IGNORECASE,
)
_TOTAL = re.compile(r"^\s*(?:totaal|total|te betalen|amount due)\b", re.I)
_NOT_AN_ITEM = re.compile(r"^\s*(?:sub\s?-?tota+l|btw|vat|pin|kaart|contant|wisselgeld)", re.I)
# The discounts added up, sometimes followed by how they are made up.
_ALL_DISCOUNTS = re.compile(
    r"^\s*(?:(?:uw|jouw|je|your|totaal|total|totale)\s+)(?:voordeel|korting|bonus|discount|savings)\b",
    re.I,
)
_DISCOUNT = re.compile(r"\b(?:bonus|korting|actie|discount|voordeel)\b", re.I)

_SUB_CATEGORY_WORDS = {
    ReceiptSubCategory.DEPOSIT: "statiegeld emballage deposit",
    ReceiptSubCategory.HOUSEHOLD: "afwas wasmiddel toilet papier schoonmaak zeep shampoo tandpasta",
    ReceiptSubCategory.DAIRY: "melk yoghurt kwark kaas boter vla milk cheese butter",
    ReceiptSubCategory.MEAT_VEG: "kip kipfilet gehakt vlees worst ham vis zalm tofu vega "
    "chicken beef burger hamburg garnalen",
    ReceiptSubCategory.FRESH_PRODUCE: "appel banan tomaat tomaten sla ijsbergsla avocado bonen "
    "komkommer paprika ui aardappel fruit groente apple potato",
    ReceiptSubCategory.DRINKS_SNACKS: "cola bier wijn sap smoothie chips koek chocola snoep "
    "koffie thee beer wine juice coffee",
}


def parse_receipt_text(text: str) -> ReceiptData:
    receipt = ReceiptData()
    has_bonus: set[int] = set()  # positions of the items that are marked for a discount
    in_summary = False
    for line in text.splitlines():
        match = _ITEM_LINE.match(line)
        if _ALL_DISCOUNTS.match(line):
            in_summary = True  # each of these has been a line of its own
            continue
        if _TOTAL.match(line):
            if match:
                receipt.total_cents = parse_cents(match["amount"])
                break  # what follows is payment and VAT
            continue
        if not match or in_summary:
            continue
        name, amount = match["name"].strip(), parse_cents(match["amount"])
        # Also by name, because a subtotal can start with the number of articles.
        if _NOT_AN_ITEM.match(line) or _NOT_AN_ITEM.match(name):
            continue
        if amount < 0 or _DISCOUNT.search(name):
            _add_discount(receipt.items, has_bonus, name, abs(amount))
            continue
        quantity = (match["weight"] or match["count"] or "1").replace(",", ".")
        if (match["mark"] or "").upper() == "B":
            has_bonus.add(len(receipt.items))
        receipt.items.append(
            ReceiptItem(name, amount, float(quantity), sub_category=_sub_category(name))
        )
    return receipt


def reconcile_receipt(items: list[ReceiptItem], transaction_amount_cents: int) -> int:
    """Receipt lines minus the bank payment. 0 is a perfect match."""
    lines = sum(item.line_total_cents - item.discount_cents for item in items)
    return lines + transaction_amount_cents


def _add_discount(items: list[ReceiptItem], has_bonus: set[int], name: str, cents: int) -> None:
    if not cents:
        return
    marked_first = sorted(range(len(items)), key=lambda i: i not in has_bonus)
    for i in marked_first:
        item = items[i]
        fits = item.discount_cents + cents <= item.line_total_cents
        if fits and _names_item(_DISCOUNT.sub(" ", name), item.item_name):
            item.discount_cents += cents
            return
    items.append(ReceiptItem(name, 0, discount_cents=cents))


def _names_item(discount: str, item: str) -> bool:
    """They share a word, or the discount has the whole name in it without spaces. Short
    words say too little: a shop puts its own initials before many names."""
    words = [set(re.findall(r"\w{3,}", text.casefold())) for text in (discount, item)]
    if words[0] & words[1]:
        return True
    joined = [re.sub(r"\W", "", text.casefold()) for text in (discount, item)]
    return len(joined[1]) >= 5 and joined[1] in joined[0]


def _sub_category(name: str) -> ReceiptSubCategory | None:
    """A first guess the user can correct. Short words must match a whole word."""
    lowered = name.casefold()
    words = set(re.findall(r"\w+", lowered))
    for category, hints in _SUB_CATEGORY_WORDS.items():
        if any(hint in words or len(hint) > 3 and hint in lowered for hint in hints.split()):
            return category
    return None


# --- Payslips ---------------------------------------------------------------

_NUMBER = r"-?\d+(?:[.,]\d{3})*(?:[.,]\d{1,2})?-?(?![\d.,])"
_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            "januari january",
            "februari february",
            "maart march",
            "april",
            "mei may",
            "juni june",
            "juli july",
            "augustus august",
            "september",
            "oktober october",
            "november",
            "december",
        ),
        start=1,
    )
    for name in names.split()
}


def parse_payslip_text(text: str) -> PayslipData:
    reimbursements = _labelled_amounts(
        text, r"reiskosten|onkosten|thuiswerkvergoeding|travel allowance|reimbursement"
    )
    hours = _labelled_amounts(text, r"gewerkte uren|uren gewerkt|hours worked")
    return PayslipData(
        gross_cents=_first(
            _labelled_amounts(text, r"bruto\s?(?:loon|salaris)|gross (?:pay|salary)")
        ),
        net_cents=_first(
            _labelled_amounts(text, r"netto\s?(?:loon|salaris|uit te betalen)|net (?:pay|salary)")
        ),
        period_month=_period_month(text),
        hours_worked=hours[0] / 100 if hours else None,
        holiday_pay_accrued_cents=_first(
            _labelled_amounts(
                text,
                r"(?:reservering |opgebouwd |opbouw )vakantie(?:geld|toeslag)|holiday pay accr",
            )
        ),
        reimbursements_cents=sum(reimbursements) if reimbursements else None,
    )


def _labelled_amounts(text: str, label: str) -> list[int]:
    """First number after the label on each line; later columns are year totals."""
    pattern = re.compile(rf"^\s*(?:{label})[^\d\n-]*({_NUMBER})", re.I | re.M)
    return [parse_cents(match[1]) for match in pattern.finditer(text)]


def _first(values: list[int]) -> int | None:
    return values[0] if values else None


def _period_month(text: str) -> str | None:
    named = re.search(rf"\b({'|'.join(_MONTHS)})\s+(20\d\d)\b", text, re.I)
    if named:
        return f"{named[2]}-{_MONTHS[named[1].lower()]:02}"
    numeric = re.search(
        r"\bperiod[e]?\b\D{0,10}(?:(20\d\d)[-/](0[1-9]|1[0-2])|(0[1-9]|1[0-2])[-/](20\d\d))",
        text,
        re.I,
    )
    if numeric:
        return f"{numeric[1] or numeric[4]}-{numeric[2] or numeric[3]}"
    return None
