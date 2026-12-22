from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.api.deps import AppSettings, Db, MoneyCents, RowId, found, read_upload
from backend.api.documents import remove_files
from backend.enums import AccountType, BudgetScope, DiffKind, TrackingMode
from backend.models import Account, AccountReconciliation, Transaction, TransactionAttachment
from backend.services.credit_card import statement_cycle
from backend.services.csv_import import MAPPABLE, CsvError, read_csv
from backend.services.ingest import Source, ingest
from backend.services.ledger import balance, reconcile, usual_main_accounts
from backend.services.matcher import BANK_TYPES, clean_iban, forget_account, run_matcher

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

MAX_CSV_BYTES = 10 * 1024 * 1024
DayOfMonth = Annotated[int, Field(ge=1, le=31)]


class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    account_type: AccountType
    budget_scope: BudgetScope
    tracking_mode: TrackingMode
    iban: str | None = Field(default=None, max_length=42)
    match_aliases: list[str] = Field(default=[], max_length=20)
    opening_balance_cents: MoneyCents = 0
    parent_account_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    stands_alone: bool = False


class AccountPatch(BaseModel):
    name: str = Field(default="", min_length=1, max_length=120)
    account_type: AccountType = AccountType.PERSONAL
    budget_scope: BudgetScope = BudgetScope.SOLO
    tracking_mode: TrackingMode = TrackingMode.CSV_ONLY
    iban: str | None = Field(default=None, max_length=42)
    match_aliases: list[str] = Field(default=[], max_length=20)
    opening_balance_cents: MoneyCents = 0
    is_archived: bool = False
    parent_account_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    stands_alone: bool = False
    card_period_end_day: DayOfMonth | None = None
    card_charge_day: DayOfMonth | None = None


class CardCycleOut(BaseModel):
    """What the statements say, and what was set by hand instead."""

    period_end_day: int
    charge_day: int
    has_statements: bool
    own_period_end_day: int | None
    own_charge_day: int | None


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    account_type: AccountType
    budget_scope: BudgetScope
    tracking_mode: TrackingMode
    iban: str | None
    match_aliases: list[str]
    opening_balance_cents: int
    last_reconciled_at: date | None
    bank_connection_id: int | None
    is_archived: bool
    balance_cents: int
    card_cycle: CardCycleOut | None
    # The account it is shown under, and the choices that led to it.
    parent_id: int | None
    auto_parent_id: int | None
    parent_account_id: int | None
    stands_alone: bool


class ReconciliationIn(BaseModel):
    actual_balance_cents: MoneyCents
    reconciled_at: date
    diff_kind: DiffKind | None = None
    note: str | None = Field(default=None, max_length=2000)


class ReconciliationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reconciled_at: date
    expected_balance_cents: int
    actual_balance_cents: int
    diff_cents: int
    diff_kind: DiffKind | None
    note: str | None


class ImportOut(BaseModel):
    added: int
    skipped: int
    ignored: int


def _out(db: Session, account: Account) -> AccountOut:
    values = {c.key: getattr(account, c.key) for c in Account.__table__.columns}
    cycle = None
    if account.account_type == AccountType.CREDIT_CARD:
        cycle = CardCycleOut(
            **vars(statement_cycle(db, account)),
            own_period_end_day=account.card_period_end_day,
            own_charge_day=account.card_charge_day,
        )
    is_savings = account.account_type == AccountType.SAVINGS
    automatic = usual_main_accounts(db).get(account.id) if is_savings else None
    chosen = account.parent_account_id if is_savings else None
    return AccountOut(
        **values,
        balance_cents=balance(db, account),
        card_cycle=cycle,
        auto_parent_id=automatic,
        parent_id=None if account.stands_alone else chosen or automatic,
    )


def _check_parent(db: Session, parent_id: int | None) -> None:
    parent = db.get(Account, parent_id) if parent_id else None
    if parent_id and (parent is None or parent.account_type not in BANK_TYPES):
        raise HTTPException(422, "not_a_main_account")


def _save(db: Session, account: Account) -> AccountOut:
    account.iban = clean_iban(account.iban) or None
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "iban_already_in_use") from None
    run_matcher(db)  # a new IBAN or alias can explain older transactions
    db.commit()
    return _out(db, account)


@router.get("")
def list_accounts(db: Db) -> list[AccountOut]:
    return [_out(db, account) for account in db.scalars(select(Account).order_by(Account.id))]


@router.post("", status_code=201)
def create_account(body: AccountIn, db: Db) -> AccountOut:
    _check_parent(db, body.parent_account_id)
    account = Account(**body.model_dump())
    db.add(account)
    return _save(db, account)


@router.patch("/{account_id}")
def update_account(account_id: RowId, body: AccountPatch, db: Db) -> AccountOut:
    account = found(db, Account, account_id)
    _check_parent(db, body.parent_account_id)
    for name, value in body.model_dump(exclude_unset=True).items():
        setattr(account, name, value)
    return _save(db, account)


@router.delete("/{account_id}")
def delete_account(account_id: RowId, db: Db, settings: AppSettings) -> dict[str, bool]:
    """Deletes its transactions, receipts and files too."""
    account = found(db, Account, account_id)
    files = db.scalars(
        select(TransactionAttachment.file_path)
        .join(TransactionAttachment.transaction)
        .where(Transaction.account_id == account_id)
    ).all()
    forget_account(db, account)
    db.delete(account)
    db.flush()
    run_matcher(db)
    db.commit()
    remove_files(settings, files)
    return {"ok": True}


@router.get("/{account_id}/reconciliations")
def list_reconciliations(account_id: RowId, db: Db) -> list[ReconciliationOut]:
    found(db, Account, account_id)
    rows = db.scalars(
        select(AccountReconciliation)
        .where(AccountReconciliation.account_id == account_id)
        .order_by(AccountReconciliation.reconciled_at.desc(), AccountReconciliation.id.desc())
    )
    return [ReconciliationOut.model_validate(row) for row in rows]


@router.post("/{account_id}/reconciliations", status_code=201)
def add_reconciliation(account_id: RowId, body: ReconciliationIn, db: Db) -> ReconciliationOut:
    account = found(db, Account, account_id)
    try:
        row = reconcile(
            db,
            account,
            body.actual_balance_cents,
            body.reconciled_at,
            body.diff_kind,
            body.note,
        )
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    db.commit()
    return ReconciliationOut.model_validate(row)


@router.post("/{account_id}/import")
def import_csv(
    account_id: RowId, file: UploadFile, db: Db, mapping: str | None = Form(default=None)
) -> ImportOut:
    """`mapping` is a JSON object such as {"date": "When", "amount": "Sum"}."""
    account = found(db, Account, account_id)
    columns = None
    if mapping:
        try:
            columns = TypeAdapter(dict[str, str]).validate_json(mapping)
        except ValidationError:
            raise HTTPException(422, "invalid_mapping") from None
        if not set(columns) <= set(MAPPABLE):
            raise HTTPException(422, "invalid_mapping")
    try:
        parsed = read_csv(read_upload(file, MAX_CSV_BYTES), account, columns)
    except CsvError as error:
        raise HTTPException(422, {"code": str(error), "columns": error.columns}) from None
    result = ingest(db, account, parsed.rows, Source.CSV)
    db.commit()
    return ImportOut(added=result.added, skipped=result.skipped, ignored=parsed.ignored)
