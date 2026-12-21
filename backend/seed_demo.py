"""Invented example data for screenshots and tests. Only loaded with SEED_DEMO_DATA=true.

Every name, IBAN and amount is made up. The IBANs have invalid check digits on purpose,
so they can never belong to a real account.
"""

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import (
    AccountType,
    BudgetScope,
    DocType,
    Essentiality,
    ParseStatus,
    TrackingMode,
)
from backend.enums import ReceiptSubCategory as Sub
from backend.models import (
    Account,
    AttachmentItem,
    Category,
    Transaction,
    TransactionAttachment,
)

CHECKING_IBAN = "NL00DEMO0000000001"
JOINT_IBAN = "NL00DEMO0000000002"
MONTHS_BACK = 6

BUDGET = {
    "salary": 265000,
    "housing": 95000,
    "energy": 14000,
    "health_insurance": 14500,
    "streaming": 2500,
    "groceries": 45000,
    "eating_out": 8000,
    "hobbies": 6000,
    "emergency_fund": 20000,
}

RECEIPT_ITEMS = [
    # name, quantity, line total, discount, sub-category
    ("Halfvolle melk", 2, 258, 0, Sub.DAIRY),
    ("Bananen", 1, 189, 40, Sub.FRESH_PRODUCE),
    ("Kipfilet", 0.6, 645, 0, Sub.MEAT_VEG),
    ("Appelsap", 3, 447, 0, Sub.DRINKS_SNACKS),
    ("Afwasmiddel", 1, 249, 0, Sub.HOUSEHOLD),
    ("Statiegeld", 3, 45, 0, Sub.DEPOSIT),
]
RECEIPT_TOTAL = 1793


def seed_demo(session: Session, today: date | None = None) -> None:
    if session.scalar(select(Account.id).limit(1)) is not None:
        raise RuntimeError("demo data refused: this database already has accounts")
    today = today or date.today()

    categories = {c.key: c for c in session.scalars(select(Category))}
    for key, cents in BUDGET.items():
        if key in categories:
            categories[key].monthly_budget_cents = cents

    def account(name, account_type, scope, mode=TrackingMode.CSV_ONLY, **kwargs) -> Account:
        row = Account(
            name=name, account_type=account_type, budget_scope=scope, tracking_mode=mode, **kwargs
        )
        session.add(row)
        return row

    checking = account(
        "Demo betaalrekening", AccountType.PERSONAL, BudgetScope.SOLO, iban=CHECKING_IBAN
    )
    joint = account("Demo en/of-rekening", AccountType.JOINT, BudgetScope.SHARED, iban=JOINT_IBAN)
    account(
        "Demo spaarrekening",
        AccountType.SAVINGS,
        BudgetScope.SAVINGS,
        TrackingMode.SHADOW_LEDGER,
        match_aliases=["DEMO-SPAAR-1"],
        opening_balance_cents=350000,
    )
    card = account(
        "Demo creditcard",
        AccountType.CREDIT_CARD,
        BudgetScope.SOLO,
        match_aliases=["Voorbeeldkaart"],
    )
    paypal = account("Demo PayPal", AccountType.PAYPAL, BudgetScope.SOLO)

    def add(acc, day, cents, name, category=None, **kwargs) -> Transaction | None:
        if day > today:
            return None
        found = categories.get(category)
        row = Transaction(
            account=acc,
            booked_on=day,
            amount_cents=cents,
            counterparty_name=name,
            category=found,
            essentiality=found.default_essentiality if found else Essentiality.UNKNOWN,
            **kwargs,
        )
        session.add(row)
        return row

    salaries, groceries = [], []
    for index, first in enumerate(_month_starts(today, MONTHS_BACK)):

        def on(day: int, first=first) -> date:
            return first.replace(day=day)

        salaries.append(add(checking, on(24), 265000, "Fictief Werkgever BV", "salary"))
        add(checking, on(1), -95000, "Woonstichting Voorbeeld", "housing")
        add(checking, on(3), -13500, "Demo Energie NV", "energy")
        add(checking, on(4), -14250, "Zorgverzekeraar Verzonnen", "health_insurance")
        price = 1099 if index < MONTHS_BACK - 1 else 1299  # recent price increase
        add(checking, on(5), -price, "Filmflits via Mollie", "streaming")

        add(checking, on(2), -60000, "En/of-rekening", counterparty_iban=JOINT_IBAN)
        add(joint, on(2), 60000, "Betaalrekening", counterparty_iban=CHECKING_IBAN)
        add(checking, on(25), -20000, "Sparen", description="Naar spaarrekening DEMO-SPAAR-1")

        for week, day in enumerate((6, 13, 20, 27)):
            is_receipt = index == 0 and week == 0
            cents = RECEIPT_TOTAL if is_receipt else 5120 + 1370 * week + 410 * index
            groceries.append(add(joint, on(day), -cents, "Buurtsuper Demo", "groceries"))

        add(paypal, on(10), -899, "Deuntjes Muziek", "streaming")
        add(paypal, on(10), 899, "", description="Bankstorting naar PayPal-rekening")
        add(checking, on(12), -899, "PayPal Demo")

        dinner, hobby = 3450 + 275 * index, 2199 + 640 * index
        add(card, on(9), -dinner, "Eetcafe Fantasie", "eating_out")
        add(card, on(19), -hobby, "Hobbyhal Nergens", "hobbies")
        settled_on = (first + timedelta(days=32)).replace(day=3)
        add(checking, settled_on, -(dinner + hobby), "Voorbeeldkaart Incasso")
        add(card, settled_on, dinner + hobby, "Betaling ontvangen")

    if groceries[0]:
        groceries[0].attachments.append(
            TransactionAttachment(
                doc_type=DocType.RECEIPT,
                parse_status=ParseStatus.CONFIRMED,
                reconciled_diff_cents=0,
                items=[
                    AttachmentItem(
                        item_name=name,
                        quantity=quantity,
                        line_total_cents=total,
                        discount_cents=discount,
                        sub_category=sub_category,
                    )
                    for name, quantity, total, discount, sub_category in RECEIPT_ITEMS
                ],
            )
        )
    if salaries[0]:
        salaries[0].attachments.append(
            TransactionAttachment(
                doc_type=DocType.PAYSLIP,
                parse_status=ParseStatus.CONFIRMED,
                parsed_json={
                    "gross_cents": 345000,
                    "net_cents": 265000,
                    "period_month": f"{salaries[0].booked_on:%Y-%m}",
                    "hours_worked": 160,
                    "holiday_pay_accrued_cents": 27600,
                    "reimbursements_cents": 0,
                },
            )
        )
    session.flush()


def _month_starts(today: date, count: int) -> list[date]:
    last = today.year * 12 + today.month - 1
    return [date(i // 12, i % 12 + 1, 1) for i in range(last - count + 1, last + 1)]
