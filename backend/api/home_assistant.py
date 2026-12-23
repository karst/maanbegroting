"""Connects one Home Assistant, which then shows the app in a panel, publishes a few totals
and sends what the meters measured. Home Assistant always makes the contact."""

import base64
import re
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from backend.api.deps import Db, Today, bearer_token, require_web_login
from backend.enums import HaLinkStatus, SessionKind, Utility
from backend.models import AuthSession, EnergyUsage, HaLink, User
from backend.security import hash_token, new_token
from backend.services.summary import home_summary

# For the user, in the app.
router = APIRouter(
    prefix="/api/integrations/ha",
    tags=["home assistant"],
    dependencies=[Depends(require_web_login)],
)
# For Home Assistant itself, with the secret it got when it was connected.
device_router = APIRouter(prefix="/api/ha", tags=["home assistant"])

PAIRING_TIME = timedelta(minutes=10)
SESSION_TIME = timedelta(minutes=15)
MAX_ORIGINS = 6
_HOST = re.compile(r"[a-z0-9.\-]+(:\d{1,5})?|\[[0-9a-f:]+\](:\d{1,5})?", re.I)


class HomeUser(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(max_length=120)


class LinkIn(BaseModel):
    origins: list[str] = Field(max_length=20)
    users: list[HomeUser] = Field(min_length=1, max_length=50)


class ConnectIn(LinkIn):
    code: str = Field(max_length=40)


class SessionIn(BaseModel):
    user_id: str = Field(max_length=64)
    is_admin: bool
    origin: str = Field(max_length=255)


class UsageDay(BaseModel):
    utility: Utility
    day: date
    # Meters make mistakes. The forecast leaves out what cannot be right.
    amount: float = Field(allow_inf_nan=False)


class EnergyIn(BaseModel):
    days: list[UsageDay] = Field(max_length=5000)


class LinkOut(BaseModel):
    status: str
    users: list[str] = []
    origins: list[str] = []
    last_seen_at: datetime | None = None


# --- Which addresses may show the app ---------------------------------------


def load_origins(app: FastAPI) -> None:
    with Session(app.state.engine) as db:
        link = _active_link(db)
        app.state.ha_origins = list(link.origins) if link else []


def _clean_origins(addresses: list[str]) -> list[str]:
    """Only scheme and host, as these end up in a security header."""
    result: list[str] = []
    for address in addresses:
        try:
            parts = urlsplit(address.strip())
        except ValueError:
            continue
        if parts.scheme in ("http", "https") and _HOST.fullmatch(parts.netloc):
            origin = f"{parts.scheme}://{parts.netloc.lower()}"
            if origin not in result:
                result.append(origin)
    return result[:MAX_ORIGINS]


def _active_link(db: Session) -> HaLink | None:
    return db.scalar(select(HaLink).where(HaLink.status == HaLinkStatus.ACTIVE))


# --- In the app -------------------------------------------------------------


@router.get("")
def status(db: Db) -> LinkOut:
    link = db.scalar(select(HaLink))
    if link is None:
        return LinkOut(status="none")
    if link.status == HaLinkStatus.REVOKED:
        return LinkOut(status="revoked")
    return LinkOut(
        status="active",
        users=sorted(link.allowed_users.values()),
        origins=link.origins,
        last_seen_at=link.last_seen_at,
    )


@router.post("/pair")
def pair(request: Request) -> dict[str, Any]:
    """A code to type in Home Assistant. It works once, and only the newest one."""
    text = base64.b32encode(secrets.token_bytes(8)).decode()[:12]
    expires = datetime.now(UTC) + PAIRING_TIME
    request.app.state.ha_pairing = (hash_token(text), expires)
    code = "-".join(text[i : i + 4] for i in range(0, 12, 4))
    return {"code": code, "expires_at": expires}


@router.post("/unlink")
def unlink(db: Db, request: Request) -> LinkOut:
    if link := _active_link(db):
        _revoke(db, link)
        load_origins(request.app)
    return status(db)


def _revoke(db: Session, link: HaLink) -> None:
    link.status = HaLinkStatus.REVOKED
    link.origins = []
    link.link_secret_hash = ""
    db.execute(delete(AuthSession).where(AuthSession.kind == SessionKind.HA_IFRAME))
    db.commit()


# --- For Home Assistant -----------------------------------------------------


def _require_link(request: Request, db: Db) -> HaLink:
    secret = bearer_token(request)
    link = (
        db.scalar(
            select(HaLink).where(
                HaLink.link_secret_hash == hash_token(secret),
                HaLink.status == HaLinkStatus.ACTIVE,
            )
        )
        if secret
        else None
    )
    if link is None:
        raise HTTPException(401, "link_revoked")
    return link


Link = Annotated[HaLink, Depends(_require_link)]


@device_router.post("/connect", status_code=201)
def connect(body: ConnectIn, db: Db, request: Request) -> dict[str, str]:
    code = re.sub(r"[^A-Z2-7]", "", body.code.upper())
    waiting = request.app.state.ha_pairing
    if (
        waiting is None
        or waiting[1] < datetime.now(UTC)
        or not secrets.compare_digest(waiting[0], hash_token(code))
    ):
        raise HTTPException(403, "wrong_code")
    origins = _clean_origins(body.origins)
    request.app.state.ha_pairing = None

    secret = new_token()
    db.execute(delete(HaLink))  # one home; its panels lose access with the old secret
    db.add(
        HaLink(
            user_id=db.scalars(select(User.id)).one(),
            ha_base_url=origins[0] if origins else "",
            ha_user_id=body.users[0].id,
            ha_is_admin=True,
            allowed_users={user.id: user.name for user in body.users},
            origins=origins,
            link_secret_hash=hash_token(secret),
            last_seen_at=datetime.now(UTC),
        )
    )
    db.commit()
    load_origins(request.app)
    return {"secret": secret}


@device_router.put("/link")
def update_link(body: LinkIn, link: Link, db: Db, request: Request) -> dict[str, bool]:
    """After a change in Home Assistant of who may open the panel."""
    link.allowed_users = {user.id: user.name for user in body.users}
    link.ha_user_id = body.users[0].id
    # Addresses the panel was opened at before stay known.
    link.origins = _clean_origins([*body.origins, *link.origins])
    # Whoever was taken off the list is out at once; the others get a new session unnoticed.
    db.execute(delete(AuthSession).where(AuthSession.kind == SessionKind.HA_IFRAME))
    db.commit()
    load_origins(request.app)
    return {"ok": True}


@device_router.delete("/link")
def remove_link(link: Link, db: Db, request: Request) -> dict[str, bool]:
    _revoke(db, link)
    load_origins(request.app)
    return {"ok": True}


@device_router.post("/session")
def open_session(body: SessionIn, link: Link, db: Db, request: Request) -> dict[str, Any]:
    """A short session for the panel, for one of the picked administrators."""
    if not body.is_admin or body.user_id not in link.allowed_users:
        raise HTTPException(403, "no_access")
    origins = _clean_origins([*link.origins, body.origin])
    if origins != link.origins:
        link.origins = origins
    now, token = datetime.now(UTC), new_token()
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now))
    db.add(
        AuthSession(
            user_id=link.user_id,
            ha_link_id=link.id,
            kind=SessionKind.HA_IFRAME,
            token_hash=hash_token(token),
            expires_at=now + SESSION_TIME,
        )
    )
    db.commit()
    load_origins(request.app)
    return {"token": token, "expires_in": int(SESSION_TIME.total_seconds())}


@device_router.get("/summary")
def summary(link: Link, db: Db, today: Today) -> dict[str, Any]:
    link.last_seen_at = datetime.now(UTC)
    db.commit()
    return home_summary(db, today)


@device_router.put("/energy")
def receive_energy(body: EnergyIn, link: Link, db: Db) -> dict[str, int]:
    """What was measured per day. A day that comes again replaces the earlier value."""
    rows = [day.model_dump() for day in body.days]
    if rows:
        query = insert(EnergyUsage)
        query = query.on_conflict_do_update(
            index_elements=["utility", "day"], set_={"amount": query.excluded.amount}
        )
        db.execute(query, rows)
        db.commit()
    return {"days": len(rows)}
