"""What endpoints share: the database, the logged-in user and the app's services."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Annotated, TypeVar
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Path, Query, Request, UploadFile
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.enums import SessionKind
from backend.models import AuthSession, User
from backend.security import Vault, hash_token

SESSION_COOKIE = "__Host-session"

T = TypeVar("T")

# SQLite cannot store larger numbers; without a limit those would be a server error.
RowId = Annotated[int, Path(ge=1, le=2**63 - 1)]
MoneyCents = Annotated[int, Field(ge=-(10**12), le=10**12)]
PositiveCents = Annotated[int, Field(ge=0, le=10**12)]
Period = Annotated[str, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]


def get_db(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_vault(request: Request) -> Vault:
    return request.app.state.vault


def get_today(request: Request) -> date:
    return datetime.now(ZoneInfo(request.app.state.settings.timezone)).date()


Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]
AppVault = Annotated[Vault, Depends(get_vault)]
Today = Annotated[date, Depends(get_today)]


def bearer_token(request: Request) -> str | None:
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if kind.lower() == "bearer" else None


def current_session(request: Request, db: Db) -> AuthSession | None:
    """A login by cookie, or the panel in Home Assistant by token. A token is never backed
    up by a cookie: once the link is gone, the panel has to stop working."""
    token, kind = bearer_token(request), SessionKind.HA_IFRAME
    if token is None:
        token, kind = request.cookies.get(SESSION_COOKIE), SessionKind.WEB
    if not token:
        return None
    return db.scalar(
        select(AuthSession).where(
            AuthSession.token_hash == hash_token(token),
            AuthSession.kind == kind,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(UTC),
        )
    )


def require_user(db: Db, session: Annotated[AuthSession | None, Depends(current_session)]) -> User:
    if session is None:
        raise HTTPException(401, "unauthorized")
    return db.get_one(User, session.user_id)


def require_web_login(session: Annotated[AuthSession | None, Depends(current_session)]) -> None:
    """For what decides who has access: that needs the password and 2FA."""
    if session is None:
        raise HTTPException(401, "unauthorized")
    if session.kind != SessionKind.WEB:
        raise HTTPException(403, "only_in_the_app")


CurrentUser = Annotated[User, Depends(require_user)]


def found(db: Session, model: type[T], row_id: int) -> T:
    row = db.get(model, row_id)
    if row is None:
        raise HTTPException(404, "not_found")
    return row


def read_upload(upload: UploadFile, max_bytes: int) -> bytes:
    data = upload.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(413, "file_too_large")
    return data
