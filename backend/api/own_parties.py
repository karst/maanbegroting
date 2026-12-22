"""Which parties are the user's own accounts outside the app."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from backend.api.deps import Db, RowId, Today, found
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


@router.delete("/{party_id}")
def forget(party_id: RowId, db: Db) -> dict[str, bool]:
    own_parties.forget(db, found(db, OwnParty, party_id))
    db.commit()
    return {"ok": True}
