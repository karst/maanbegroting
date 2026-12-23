"""Transactions, their labels, the rules made from them, and links between them."""

import re
from datetime import date

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from backend.api.deps import Db, Period, RowId, found
from backend.enums import (
    AccountType,
    BudgetScope,
    DocType,
    Essentiality,
    LinkRole,
    LinkStatus,
    Origin,
    RuleField,
    RuleMatch,
    TransferKind,
)
from backend.models import (
    Account,
    CategorizationRule,
    Category,
    Transaction,
    TransferLink,
    TransferLinkMember,
)
from backend.services.categorizer import categorize
from backend.services.credit_card import is_settlement
from backend.services.insights import month_range
from backend.services.matcher import confirm_link, link_manually, run_matcher, unlink
from backend.services.subscription_detector import normalize_counterparty

router = APIRouter(prefix="/api", tags=["transactions"])

LEARNED_RULE_PRIORITY = 50


class TransactionOut(BaseModel):
    id: int
    account_id: int
    booked_on: date
    amount_cents: int
    counterparty_name: str
    counterparty_iban: str | None
    description: str
    category_id: int | None
    category_key: str | None
    category_name: str | None
    subscription_id: int | None
    essentiality: Essentiality
    user_note: str | None
    is_internal_transfer: bool
    transfer_account_id: int | None
    documents: list[DocType]
    # The monthly charge of a credit card, whose statement the app can read.
    is_card_charge: bool


class TransactionPage(BaseModel):
    total: int
    items: list[TransactionOut]


class TransactionPatch(BaseModel):
    category_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    essentiality: Essentiality = Essentiality.UNKNOWN
    user_note: str | None = Field(default=None, max_length=5000)
    is_checked: bool = True
    # Also give this category to other transactions of this party, now and later.
    apply_to_similar: bool = False


class RuleIn(BaseModel):
    match_field: RuleField
    match_type: RuleMatch
    pattern: str = Field(min_length=1, max_length=255)
    category_id: int = Field(ge=1, le=2**63 - 1)
    account_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    essentiality: Essentiality | None = None
    priority: int = Field(default=100, ge=0, le=10000)
    is_enabled: bool = True

    @model_validator(mode="after")
    def regex_must_compile(self):
        if self.match_type == RuleMatch.REGEX:
            try:
                re.compile(self.pattern)
            except re.error as error:
                raise ValueError(f"invalid regex: {error}") from None
        return self


class RuleOut(RuleIn):
    model_config = ConfigDict(from_attributes=True)

    id: int


class LinkIn(BaseModel):
    kind: TransferKind
    roles: dict[int, LinkRole] = Field(min_length=1, max_length=500)


class LinkMemberOut(BaseModel):
    role: LinkRole
    transaction: TransactionOut


class LinkOut(BaseModel):
    id: int
    kind: TransferKind
    status: LinkStatus
    origin: Origin
    members: list[LinkMemberOut]


def transaction_out(t: Transaction) -> TransactionOut:
    return TransactionOut(
        id=t.id,
        account_id=t.account_id,
        booked_on=t.booked_on,
        amount_cents=t.amount_cents,
        counterparty_name=t.counterparty_name,
        counterparty_iban=t.counterparty_iban,
        description=t.description,
        category_id=t.category_id,
        category_key=t.category.key if t.category else None,
        category_name=t.category.custom_name if t.category else None,
        subscription_id=t.subscription_id,
        essentiality=t.essentiality,
        user_note=t.user_note,
        is_internal_transfer=t.is_internal_transfer,
        transfer_account_id=t.transfer_account_id,
        documents=[a.doc_type for a in t.attachments],
        is_card_charge=is_settlement(t),
    )


# --- Transactions ---


@router.get("/transactions")
def list_transactions(
    db: Db,
    period: Period | None = None,
    account_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
    account_type: AccountType | None = None,
    scope: BudgetScope | None = None,
    category_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
    uncategorized: bool = False,
    is_internal_transfer: bool | None = None,
    amount_cents: int | None = Query(default=None, ge=-(10**12), le=10**12),
    search: str | None = Query(default=None, max_length=100),
    merge_transfers: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=10**9),
) -> TransactionPage:
    """With `merge_transfers` a transfer between own accounts is one item: the side that the
    money left. The other side is only given when that one is not in the result."""
    query = select(Transaction).join(Transaction.account)
    if period:
        query = query.where(Transaction.booked_on.between(*month_range(period)))
    if account_id:
        query = query.where(Transaction.account_id == account_id)
    if account_type:
        query = query.where(Account.account_type == account_type)
    if scope:
        query = query.where(Account.budget_scope == scope)
    if category_id:
        query = query.where(Transaction.category_id == category_id)
    if uncategorized:
        query = query.where(Transaction.category_id.is_(None))
    if is_internal_transfer is not None:
        query = query.where(Transaction.is_internal_transfer.is_(is_internal_transfer))
    if amount_cents is not None:
        query = query.where(Transaction.amount_cents == amount_cents)
    if search:
        # Own transfers are shown under the name of the other account, so find them by it.
        other = aliased(Account)
        query = query.outerjoin(other, other.id == Transaction.transfer_account_id)
        columns = (
            Transaction.counterparty_name,
            Transaction.description,
            Transaction.user_note,
            other.name,
        )
        query = query.where(or_(*(c.icontains(search, autoescape=True) for c in columns)))

    if merge_transfers:
        query = query.where(Transaction.id.not_in(_arrived_from(query)))

    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(
        query.options(selectinload(Transaction.category), selectinload(Transaction.attachments))
        .order_by(Transaction.booked_on.desc(), Transaction.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return TransactionPage(total=total or 0, items=[transaction_out(t) for t in rows])


def _arrived_from(listed: Select[tuple[Transaction]]) -> Select[tuple[int]]:
    """The incoming sides of transfers of which the outgoing side is in the list too."""
    outgoing, incoming = aliased(TransferLinkMember), aliased(TransferLinkMember)
    sides = (
        select(TransferLinkMember.link_id)
        .where(TransferLinkMember.role != LinkRole.COVERED)
        .group_by(TransferLinkMember.link_id)
        .having(func.count() == 2)
    )
    return (
        select(incoming.transaction_id)
        .join(outgoing, outgoing.link_id == incoming.link_id)
        .join(TransferLink, TransferLink.id == incoming.link_id)
        .where(
            TransferLink.status == LinkStatus.CONFIRMED,
            incoming.role == LinkRole.INCOMING,
            outgoing.role == LinkRole.OUTGOING,
            outgoing.link_id.in_(sides),
            outgoing.transaction_id.in_(listed.with_only_columns(Transaction.id)),
        )
    )


@router.patch("/transactions/{transaction_id}")
def update_transaction(transaction_id: RowId, body: TransactionPatch, db: Db) -> TransactionOut:
    transaction = found(db, Transaction, transaction_id)
    changes = body.model_fields_set
    if "category_id" in changes:
        category = found(db, Category, body.category_id) if body.category_id else None
        transaction.category = category
        if category and transaction.essentiality == Essentiality.UNKNOWN:
            transaction.essentiality = category.default_essentiality
        if category and body.apply_to_similar:
            _learn_rule(db, transaction, category)
    if "essentiality" in changes:
        transaction.essentiality = body.essentiality
    if "user_note" in changes:
        transaction.user_note = body.user_note
    transaction.is_checked = body.is_checked
    db.commit()
    return transaction_out(transaction)


def _learn_rule(db: Session, transaction: Transaction, category: Category) -> None:
    party = normalize_counterparty(transaction.counterparty_name)
    if not party:
        raise HTTPException(422, "no_counterparty")
    rule = db.scalar(
        select(CategorizationRule).where(
            CategorizationRule.match_field == RuleField.COUNTERPARTY,
            CategorizationRule.match_type == RuleMatch.EQUALS,
            CategorizationRule.pattern == party,
            CategorizationRule.account_id.is_(None),
        )
    )
    if rule is None:
        rule = CategorizationRule(
            match_field=RuleField.COUNTERPARTY,
            match_type=RuleMatch.EQUALS,
            pattern=party,
            priority=LEARNED_RULE_PRIORITY,
        )
        db.add(rule)
    rule.category_id = category.id
    db.flush()
    _apply_rules(db)


def _apply_rules(db: Session) -> None:
    query = select(Transaction).where(Transaction.category_id.is_(None))
    categorize(db, list(db.scalars(query)))


# --- Rules ---


@router.get("/rules")
def list_rules(db: Db) -> list[RuleOut]:
    rules = select(CategorizationRule).order_by(CategorizationRule.priority, CategorizationRule.id)
    return [RuleOut.model_validate(rule) for rule in db.scalars(rules)]


@router.post("/rules", status_code=201)
def create_rule(body: RuleIn, db: Db) -> RuleOut:
    """Also applied to existing transactions that have no category yet."""
    found(db, Category, body.category_id)
    if body.account_id:
        found(db, Account, body.account_id)
    rule = CategorizationRule(**body.model_dump())
    db.add(rule)
    db.flush()
    _apply_rules(db)
    db.commit()
    return RuleOut.model_validate(rule)


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: RowId, db: Db) -> dict[str, bool]:
    db.delete(found(db, CategorizationRule, rule_id))
    db.commit()
    return {"ok": True}


# --- Links between transactions ---


def _link_out(link: TransferLink) -> LinkOut:
    return LinkOut(
        id=link.id,
        kind=link.kind,
        status=link.status,
        origin=link.origin,
        members=[
            LinkMemberOut(role=m.role, transaction=transaction_out(m.transaction))
            for m in link.members
        ],
    )


@router.get("/transfers")
def list_links(
    db: Db,
    status: LinkStatus = LinkStatus.CONFIRMED,
    transaction_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
) -> list[LinkOut]:
    query = select(TransferLink).where(TransferLink.status == status)
    if transaction_id:
        query = query.where(
            TransferLink.members.any(TransferLinkMember.transaction_id == transaction_id)
        )
    return [_link_out(link) for link in db.scalars(query.order_by(TransferLink.id.desc()))]


@router.post("/transfers", status_code=201)
def create_link(body: LinkIn, db: Db) -> LinkOut:
    roles = {found(db, Transaction, i): role for i, role in body.roles.items()}
    try:
        link = link_manually(db, body.kind, roles)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    db.commit()
    return _link_out(link)


@router.post("/transfers/match")
def match_now(db: Db) -> dict[str, int]:
    links = run_matcher(db)
    db.commit()
    return {"found": len(links)}


@router.post("/transfers/{link_id}/confirm")
def accept_link(link_id: RowId, db: Db) -> LinkOut:
    link = found(db, TransferLink, link_id)
    try:
        confirm_link(db, link)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    db.commit()
    return _link_out(link)


@router.delete("/transfers/{link_id}")
def remove_link(link_id: RowId, db: Db) -> dict[str, bool]:
    """Unlink, or reject a suggestion."""
    unlink(db, found(db, TransferLink, link_id))
    db.commit()
    return {"ok": True}
