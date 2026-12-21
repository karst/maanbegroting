"""What endpoints share: the database, the logged-in user and the app's services."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated, TypeVar

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.enums import SessionKind
from backend.models import AuthSession, User
from backend.security import Vault, hash_token

SESSION_COOKIE = "__Host-session"

T = TypeVar("T")


def get_db(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_vault(request: Request) -> Vault:
    return request.app.state.vault


Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]
AppVault = Annotated[Vault, Depends(get_vault)]


def current_session(request: Request, db: Db) -> AuthSession | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    return db.scalar(
        select(AuthSession).where(
            AuthSession.token_hash == hash_token(token),
            AuthSession.kind == SessionKind.WEB,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(UTC),
        )
    )


def require_user(
    db: Db, session: Annotated[AuthSession | None, Depends(current_session)]
) -> User:
    if session is None:
        raise HTTPException(401, "unauthorized")
    return db.get_one(User, session.user_id)


CurrentUser = Annotated[User, Depends(require_user)]


def found(db: Session, model: type[T], row_id: int) -> T:
    row = db.get(model, row_id)
    if row is None:
        raise HTTPException(404, "not_found")
    return row
