"""First-run setup, login with 2FA, and the destructive reset."""

import io
import json
import threading
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import pyotp
import segno
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from backend.api.deps import (
    SESSION_COOKIE,
    AppSettings,
    AppVault,
    CurrentUser,
    Db,
    current_session,
)
from backend.config import Settings
from backend.enums import Locale
from backend.models import AppState, AuthSession, LoginAttempt, RecoveryCode, User
from backend.security import (
    Vault,
    hash_password,
    hash_token,
    matching_totp_step,
    new_recovery_codes,
    new_token,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

SETUP_MAX_AGE_SECONDS = 15 * 60
MAX_FAILURES = 5
LOCKOUT = timedelta(minutes=15)
# One process serves the app, so this makes "count failures, then try" one step.
_login_lock = threading.Lock()


class SetupStart(BaseModel):
    password: str = Field(min_length=12, max_length=256)
    locale: Locale = Locale.NL


class SetupStarted(BaseModel):
    setup_token: str
    totp_secret: str
    otpauth_uri: str
    qr_svg: str


class SetupConfirm(BaseModel):
    setup_token: str
    code: str = Field(pattern=r"^\d{6}$")


class SetupDone(BaseModel):
    recovery_codes: list[str]


class Login(BaseModel):
    password: str = Field(max_length=256)
    code: str | None = Field(default=None, pattern=r"^\d{6}$")
    recovery_code: str | None = Field(default=None, max_length=64)


class Me(BaseModel):
    locale: Locale
    is_admin: bool


class MeUpdate(BaseModel):
    locale: Locale


class Reset(BaseModel):
    confirmation: Literal["RESET"]
    acknowledged: Literal[True]


def _is_initialized(db: Session) -> bool:
    return db.get_one(AppState, 1).is_initialized


@router.get("/status")
def status(
    db: Db,
    settings: AppSettings,
    session: Annotated[AuthSession | None, Depends(current_session)],
) -> dict[str, bool]:
    return {
        "is_initialized": _is_initialized(db),
        "is_authenticated": session is not None,
        "reset_allowed": settings.allow_reset,
    }


@router.post("/setup")
def start_setup(body: SetupStart, db: Db, vault: AppVault) -> SetupStarted:
    """Nothing is stored yet: the encrypted token carries the state to the confirm step."""
    if _is_initialized(db):
        raise HTTPException(409, "already_initialized")
    secret = pyotp.random_base32()
    uri = pyotp.TOTP(secret).provisioning_uri(name="admin", issuer_name="Maanbegroting")
    state = {
        "password_hash": hash_password(body.password),
        "totp_secret": secret,
        "locale": body.locale,
    }
    return SetupStarted(
        setup_token=vault.encrypt(json.dumps(state)).decode(),
        totp_secret=secret,
        otpauth_uri=uri,
        qr_svg=_qr_svg(uri),
    )


def _qr_svg(text: str) -> str:
    image = io.BytesIO()
    segno.make(text).save(image, kind="svg", xmldecl=False, scale=5, border=4, light="white")
    return image.getvalue().decode()


@router.post("/setup/confirm")
def confirm_setup(
    body: SetupConfirm, response: Response, db: Db, vault: AppVault, settings: AppSettings
) -> SetupDone:
    if _is_initialized(db):
        raise HTTPException(409, "already_initialized")
    try:
        state = json.loads(vault.decrypt(body.setup_token.encode(), SETUP_MAX_AGE_SECONDS))
    except ValueError:
        raise HTTPException(400, "setup_expired") from None
    step = matching_totp_step(state["totp_secret"], body.code)
    if step is None:
        raise HTTPException(400, "invalid_code")

    # Only one of two simultaneous setups can flip the switch.
    claimed = db.execute(
        update(AppState)
        .where(AppState.id == 1, AppState.is_initialized.is_(False))
        .values(is_initialized=True, initialized_at=datetime.now(UTC))
    )
    if claimed.rowcount != 1:
        raise HTTPException(409, "already_initialized")

    user = User(
        password_hash=state["password_hash"],
        totp_secret_encrypted=vault.encrypt(state["totp_secret"]),
        totp_confirmed_at=datetime.now(UTC),
        totp_last_step=step,
        locale=Locale(state["locale"]),
    )
    db.add(user)
    db.flush()
    codes = new_recovery_codes()
    db.add_all(
        RecoveryCode(user_id=user.id, code_hash=vault.hash_recovery_code(code)) for code in codes
    )
    _open_session(db, response, user, settings)
    db.commit()
    return SetupDone(recovery_codes=codes)


@router.post("/login")
def login(
    body: Login,
    request: Request,
    response: Response,
    db: Db,
    vault: AppVault,
    settings: AppSettings,
) -> Me:
    client_ip = request.client.host if request.client else "unknown"
    with _login_lock:
        _check_lockout(db, client_ip)
        attempt = LoginAttempt(client_ip=client_ip, succeeded=False)
        db.add(attempt)
        db.commit()

    user = db.scalar(select(User))
    # One message for every kind of failure, so it does not reveal which part was right.
    if (
        user is None
        or not verify_password(user.password_hash, body.password)
        or not _use_second_factor(db, vault, user, body)
    ):
        db.rollback()
        raise HTTPException(401, "invalid_credentials")
    attempt.succeeded = True
    _open_session(db, response, user, settings)
    db.commit()
    return Me(locale=user.locale, is_admin=user.is_admin)


@router.post("/logout")
def logout(
    response: Response, db: Db, session: Annotated[AuthSession | None, Depends(current_session)]
) -> dict[str, bool]:
    if session:
        session.revoked_at = datetime.now(UTC)
        db.commit()
    response.delete_cookie(SESSION_COOKIE, secure=True, httponly=True, samesite="strict")
    return {"ok": True}


@router.get("/me")
def me(user: CurrentUser) -> Me:
    return Me(locale=user.locale, is_admin=user.is_admin)


@router.patch("/me")
def update_me(body: MeUpdate, user: CurrentUser, db: Db) -> Me:
    user.locale = body.locale
    db.commit()
    return Me(locale=user.locale, is_admin=user.is_admin)


@router.post("/reset")
def reset(body: Reset, request: Request, response: Response, settings: AppSettings) -> dict:
    """For a lost password or 2FA device, so it deliberately works without logging in."""
    if not settings.allow_reset:
        raise HTTPException(403, "reset_disabled")
    request.app.state.wipe()
    response.delete_cookie(SESSION_COOKIE, secure=True, httponly=True, samesite="strict")
    return {"ok": True}


def _check_lockout(db: Session, client_ip: str) -> None:
    since = datetime.now(UTC) - LOCKOUT
    db.execute(delete(LoginAttempt).where(LoginAttempt.attempted_at < since - LOCKOUT))
    failures, latest = db.execute(
        select(func.count(), func.max(LoginAttempt.attempted_at)).where(
            LoginAttempt.client_ip == client_ip,
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.attempted_at > since,
        )
    ).one()
    if failures >= MAX_FAILURES:
        wait = max(1, int((latest - since).total_seconds()))
        raise HTTPException(429, "too_many_attempts", headers={"Retry-After": str(wait)})


def _use_second_factor(db: Session, vault: Vault, user: User, body: Login) -> bool:
    """Checks and uses up the code in one statement, so it cannot be used twice."""
    if body.code:
        step = matching_totp_step(vault.decrypt(user.totp_secret_encrypted), body.code)
        if step is None:
            return False
        used = db.execute(
            update(User)
            .where(User.id == user.id, func.coalesce(User.totp_last_step, 0) < step)
            .values(totp_last_step=step)
        )
        return used.rowcount == 1
    if body.recovery_code:
        used = db.execute(
            update(RecoveryCode)
            .where(
                RecoveryCode.user_id == user.id,
                RecoveryCode.code_hash == vault.hash_recovery_code(body.recovery_code),
                RecoveryCode.used_at.is_(None),
            )
            .values(used_at=datetime.now(UTC))
        )
        return used.rowcount == 1
    return False


def _open_session(db: Session, response: Response, user: User, settings: Settings) -> None:
    now = datetime.now(UTC)
    lifetime = timedelta(hours=settings.session_hours)
    token = new_token()
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now))
    db.add(AuthSession(user_id=user.id, token_hash=hash_token(token), expires_at=now + lifetime))
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(lifetime.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )
