"""Connect a bank, renew the consent, and sync."""

import ipaddress
import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from backend.api.deps import AppSettings, CurrentUser, Db, RowId, found, require_user
from backend.config import Settings
from backend.enums import ConnectionStatus
from backend.models import BankConnection
from backend.providers.base import BankError, BankProvider
from backend.security import hash_token, new_token
from backend.services.bank_sync import (
    attach_session,
    disconnect,
    sync_connection,
    sync_lock,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/bank", tags=["bank"], dependencies=[Depends(require_user)])
# The bank sends the user back from another site, so the strict login cookie is missing.
# The one-time `state`, only ever given to a logged-in user, takes its place.
public_router = APIRouter(prefix="/api/bank", tags=["bank"])

CONSENT_TIME = timedelta(minutes=30)
MAX_CONSENT = timedelta(days=180)


class ConnectionOut(BaseModel):
    id: int
    bank_name: str
    status: ConnectionStatus
    days_left: int | None
    last_synced_at: datetime | None
    last_error: str | None
    account_ids: list[int]


class BankStatus(BaseModel):
    is_configured: bool
    redirect_url: str
    connections: list[ConnectionOut]


class ConnectIn(BaseModel):
    bank_name: str = Field(max_length=120)
    country: str = Field(default="NL", pattern=r"^[A-Z]{2}$")


def _redirect_url(settings: Settings) -> str:
    return f"{settings.public_base_url.rstrip('/')}/api/bank/callback"


def _provider(request: Request) -> BankProvider:
    if request.app.state.bank_provider is None:
        raise HTTPException(409, "bank_not_configured")
    return request.app.state.bank_provider


@router.get("")
def status(db: Db, request: Request, settings: AppSettings) -> BankStatus:
    now = datetime.now(UTC)
    connections = db.scalars(
        select(BankConnection)
        .where(BankConnection.status != ConnectionStatus.PENDING)
        .order_by(BankConnection.id)
    )
    return BankStatus(
        is_configured=request.app.state.bank_provider is not None,
        redirect_url=_redirect_url(settings),
        connections=[
            ConnectionOut(
                id=c.id,
                bank_name=c.bank_name,
                status=c.status,
                days_left=(
                    max((c.consent_expires_at - now).days, 0) if c.consent_expires_at else None
                ),
                last_synced_at=c.last_synced_at,
                last_error=c.last_error,
                account_ids=[a.id for a in c.accounts],
            )
            for c in connections
        ],
    )


@router.get("/banks")
def list_banks(request: Request, country: str = "NL") -> list[str]:
    try:
        return [bank.name for bank in _provider(request).banks(country)]
    except BankError as error:
        raise HTTPException(502, error.code) from None


@router.post("/connections", status_code=201)
def connect(
    body: ConnectIn, db: Db, request: Request, settings: AppSettings, user: CurrentUser
) -> dict[str, str]:
    """Also used to renew. Send the user to the returned address."""
    provider = _provider(request)
    now = datetime.now(UTC)
    state = new_token()
    try:
        banks = provider.banks(body.country)
        bank = next((b for b in banks if b.name == body.bank_name), None)
        if bank is None:
            raise HTTPException(404, "unknown_bank")
        url = provider.start_consent(
            bank,
            expires_at=now + min(bank.max_consent, MAX_CONSENT) - timedelta(minutes=5),
            state=state,
            redirect_url=_redirect_url(settings),
            language=user.locale,
        )
    except BankError as error:
        raise HTTPException(502, error.code) from None
    db.execute(
        delete(BankConnection).where(
            BankConnection.status == ConnectionStatus.PENDING,
            BankConnection.state_expires_at < now,
        )
    )
    db.add(
        BankConnection(
            provider=provider.name,
            bank_name=bank.name,
            bank_country=bank.country,
            state_hash=hash_token(state),
            state_expires_at=now + CONSENT_TIME,
        )
    )
    db.commit()
    return {"url": url}


@public_router.get("/callback")
def callback(
    db: Db,
    request: Request,
    settings: AppSettings,
    background: BackgroundTasks,
    code: str | None = None,
    state: str | None = None,
) -> RedirectResponse:
    def back(result: str) -> RedirectResponse:
        return RedirectResponse(
            f"{settings.public_base_url.rstrip('/')}/?bank={result}", status_code=303
        )

    connection = _claim(db, state) if state else None
    provider = request.app.state.bank_provider
    if connection is None or provider is None:
        return back("failed")
    if not code:
        db.delete(connection)
        db.commit()
        return back("failed")
    try:
        bank_session = provider.finish_consent(code)
    except BankError as error:
        log.warning("bank refused the consent: %s", error.code)
        db.delete(connection)
        db.commit()
        return back("failed")
    with sync_lock:
        attach_session(db, connection, bank_session)
        db.commit()
    # Right away: many banks only give the full history during the first hour.
    background.add_task(
        _sync_one, request.app.state.engine, provider, connection.id, _psu_headers(request)
    )
    return back("connected")


def _claim(db: Session, state: str) -> BankConnection | None:
    """Use up the one-time state in a single statement."""
    connection_id = db.scalar(
        update(BankConnection)
        .where(
            BankConnection.state_hash == hash_token(state),
            BankConnection.state_expires_at > datetime.now(UTC),
        )
        .values(state_hash=None, state_expires_at=None)
        .returning(BankConnection.id)
    )
    db.commit()
    return db.get(BankConnection, connection_id) if connection_id else None


def _sync_one(
    engine: Engine, provider: BankProvider, connection_id: int, psu: dict[str, str] | None
) -> None:
    with sync_lock, Session(engine) as db:
        connection = db.get(BankConnection, connection_id)
        if connection:
            sync_connection(db, provider, connection, datetime.now(UTC), psu)


@router.post("/sync")
def sync_now(db: Db, request: Request) -> dict[str, int]:
    provider = _provider(request)
    with sync_lock:
        added = sum(
            sync_connection(db, provider, connection, datetime.now(UTC), _psu_headers(request))
            for connection in db.scalars(select(BankConnection)).all()
        )
    return {"added": added}


@router.delete("/connections/{connection_id}")
def remove_connection(connection_id: RowId, db: Db, request: Request) -> dict[str, bool]:
    with sync_lock:
        disconnect(db, request.app.state.bank_provider, found(db, BankConnection, connection_id))
        db.commit()
    return {"ok": True}


def _psu_headers(request: Request) -> dict[str, str] | None:
    """Tell the bank a user is waiting. Useless with a home network address."""
    try:
        address = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return None
    if not address.is_global:
        return None
    return {
        "Psu-Ip-Address": str(address),
        "Psu-User-Agent": request.headers.get("user-agent", "unknown"),
    }
