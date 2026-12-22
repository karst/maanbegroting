"""The monthly plan and the savings goals."""

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.api.deps import Db, PositiveCents, RowId, Today, found
from backend.enums import AccountType
from backend.models import Account, SavingsGoal
from backend.services.plan import make_plan, start_plan

router = APIRouter(prefix="/api", tags=["plan"])

Share = Field(default=0, ge=0, le=100)
OptionalId = Field(default=None, ge=1, le=2**63 - 1)


class PlanPatch(BaseModel):
    income_cents: PositiveCents | None = None
    bills_account_id: int | None = OptionalId
    emergency_account_id: int | None = OptionalId
    emergency_target_cents: PositiveCents | None = None
    emergency_share: int = Share
    goals_share: int = Share
    leisure_share: int = Share


class GoalIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    target_cents: PositiveCents
    target_on: date | None = None
    account_id: int | None = OptionalId
    saved_cents: PositiveCents = 0


class GoalPatch(BaseModel):
    name: str = Field(default="", min_length=1, max_length=120)
    target_cents: PositiveCents = 0
    target_on: date | None = None
    account_id: int | None = OptionalId
    saved_cents: PositiveCents = 0


def _check_savings(db: Db, account_id: int | None) -> None:
    account = db.get(Account, account_id) if account_id else None
    if account_id and (account is None or account.account_type != AccountType.SAVINGS):
        raise HTTPException(422, "not_a_savings_account")


@router.get("/plan")
def get_plan(db: Db, today: Today) -> dict[str, Any]:
    return make_plan(db, today)


@router.patch("/plan")
def update_plan(body: PlanPatch, db: Db, today: Today) -> dict[str, Any]:
    _check_savings(db, body.bills_account_id)
    _check_savings(db, body.emergency_account_id)
    plan = start_plan(db)
    for name, value in body.model_dump(exclude_unset=True).items():
        setattr(plan, name, value)
    if plan.emergency_share + plan.goals_share + plan.leisure_share != 100:
        db.rollback()
        raise HTTPException(422, "shares_not_100")
    db.commit()
    return make_plan(db, today)


@router.post("/goals", status_code=201)
def create_goal(body: GoalIn, db: Db) -> dict[str, int]:
    _check_savings(db, body.account_id)
    start_plan(db)
    goal = SavingsGoal(**body.model_dump())
    db.add(goal)
    db.commit()
    return {"id": goal.id}


@router.patch("/goals/{goal_id}")
def update_goal(goal_id: RowId, body: GoalPatch, db: Db) -> dict[str, bool]:
    goal = found(db, SavingsGoal, goal_id)
    _check_savings(db, body.account_id)
    for name, value in body.model_dump(exclude_unset=True).items():
        setattr(goal, name, value)
    db.commit()
    return {"ok": True}


@router.delete("/goals/{goal_id}")
def delete_goal(goal_id: RowId, db: Db) -> dict[str, bool]:
    db.delete(found(db, SavingsGoal, goal_id))
    db.commit()
    return {"ok": True}
