"""Which parties are the user's own accounts outside the app."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError

from backend.api.deps import Db, MoneyCents, RowId, Today, found
from backend.enums import AccountType
from backend.models import OwnParty, Transaction
from backend.services import own_parties

router = APIRouter(prefix="/api/own-parties", tags=["transfers"])


class OwnPartyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    iban: str | None


class SuggestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    in_cents: int
    out_cents: int
    transaction_id: int


class OwnParties(BaseModel):
    own: list[OwnPartyOut]
    suggested: list[SuggestionOut]


class AnswerIn(BaseModel):
    transaction_id: int = Field(ge=1, le=2**63 - 1)
    is_own: bool


class AddAccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    account_type: Literal[AccountType.SAVINGS, AccountType.PERSONAL, AccountType.JOINT]
    balance_cents: MoneyCents


@router.get("")
def get_own_parties(db: Db, today: Today) -> OwnParties:
    return OwnParties(
        own=[OwnPartyOut.model_validate(p) for p in own_parties.own_parties(db)],
        suggested=[SuggestionOut.model_validate(s) for s in own_parties.suggestions(db, today)],
    )


@router.post("")
def answer(body: AnswerIn, db: Db) -> dict[str, int]:
    count = own_parties.answer(db, found(db, Transaction, body.transaction_id), body.is_own)
    db.commit()
    return {"transactions": count}


@router.post("/{party_id}/account", status_code=201)
def add_account(party_id: RowId, body: AddAccountIn, db: Db, today: Today) -> dict[str, int]:
    """Turn it into an account in the app."""
    party = found(db, OwnParty, party_id)
    if not party.is_own or party.account_id:
        raise HTTPException(409, "already_in_app")
    try:
        account = own_parties.add_account(
            db, party, body.name, body.account_type, body.balance_cents, today
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "iban_already_in_use") from None
    db.commit()
    return {"id": account.id}


@router.delete("/{party_id}")
def forget(party_id: RowId, db: Db) -> dict[str, bool]:
    own_parties.forget(db, found(db, OwnParty, party_id))
    db.commit()
    return {"ok": True}
