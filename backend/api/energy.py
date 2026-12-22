"""Energy and water: the contracts, and the forecast made with them."""

from datetime import date
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter
from pydantic import BaseModel, Field, model_validator

from backend.api.deps import Db, MoneyCents, PositiveCents, Today
from backend.models import EnergyContract
from backend.services.energy import energy_report

router = APIRouter(prefix="/api/energy", tags=["energy"])

# Up to 1000 euros per unit. Sending power back can also cost money.
Tariff = Annotated[int, Field(ge=0, le=10**9)]


class ContractIn(BaseModel):
    starts_on: date
    electricity_microeur: Tariff | None = None
    return_microeur: Annotated[int, Field(ge=-(10**9), le=10**9)] | None = None
    gas_microeur: Tariff | None = None
    water_microeur: Tariff | None = None
    fixed_monthly_cents: MoneyCents = 0
    advance_monthly_cents: PositiveCents | None = None
    pays_actual: bool = False
    statement_from: date | None = None
    statement_to: date | None = None
    statement_cents: PositiveCents | None = None

    @model_validator(mode="after")
    def _whole_statement(self) -> Self:
        parts = (self.statement_from, self.statement_to, self.statement_cents)
        if any(p is not None for p in parts) and None in parts:
            raise ValueError("a yearly bill needs both dates and its amount")
        if self.statement_from and not 0 < (self.statement_to - self.statement_from).days < 800:
            raise ValueError("the dates of the yearly bill are not right")
        return self


@router.get("")
def get_energy(db: Db, today: Today) -> dict[str, Any]:
    return energy_report(db, today)


@router.put("/{kind}")
def save_contract(
    kind: Literal["energy", "water"], body: ContractIn, db: Db, today: Today
) -> dict[str, Any]:
    contract = db.get(EnergyContract, kind) or EnergyContract(kind=kind)
    for name, value in body.model_dump().items():
        setattr(contract, name, value)
    db.add(contract)
    db.commit()
    return energy_report(db, today)
