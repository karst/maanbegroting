"""Builds the app: prepares the database, locks /api, and adds the routers."""

import asyncio
import contextlib
import logging
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from backend.api import (
    accounts,
    auth,
    bank,
    budget,
    credit_card,
    documents,
    energy,
    home_assistant,
    own_parties,
    plan,
    transactions,
)
from backend.api.deps import require_user
from backend.api.website import add_website
from backend.config import Settings
from backend.database import create_db_engine, migrate, wipe
from backend.models import Account, BankApp, BankConnection
from backend.providers.enable_banking import EnableBanking
from backend.security import Vault
from backend.seed import seed_structure
from backend.seed_demo import seed_demo
from backend.services.bank_sync import close_consent, sync_due_connections, sync_lock
from backend.services.matcher import run_matcher
from backend.services.receipts import read_again
from backend.services.subscription_detector import run_detector

log = logging.getLogger(__name__)

MIN_SECRET_LENGTH = 32
MAX_BODY_BYTES = 16 * 1024 * 1024
SYNC_CHECK_SECONDS = 15 * 60
ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]


def prepare_database(settings: Settings) -> Engine:
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(settings.database_url)
    try:
        _fill_database(engine, settings)
    except BaseException:
        engine.dispose()
        raise
    return engine


def _fill_database(engine: Engine, settings: Settings) -> None:
    migrate(engine)
    with Session(engine) as session, session.begin():
        seed_structure(session)
        if settings.seed_demo_data and session.scalar(select(Account.id).limit(1)) is None:
            seed_demo(session)
        # An update may recognise more in the transactions that are already there.
        run_matcher(session)
        run_detector(session)
        if not settings.enable_llm_doc_parser:
            read_again(session)


def _bank_provider_from_env(settings: Settings) -> EnableBanking | None:
    if not settings.enable_banking_app_id:
        return None
    try:
        key = settings.enable_banking_key_file.read_text()
        return EnableBanking(settings.enable_banking_app_id, key)
    except (OSError, ValueError) as error:
        raise RuntimeError(
            f"ENABLE_BANKING_APP_ID is set, but its key cannot be used: {error}"
        ) from None


def _stored_bank_provider(app: FastAPI) -> EnableBanking | None:
    """The registration that was set up in the app itself."""
    with Session(app.state.engine) as session:
        stored = session.get(BankApp, 1)
        if stored is None:
            return None
        try:
            key = app.state.vault.decrypt(stored.private_key_encrypted)
        except ValueError:
            # APP_SECRET_KEY has changed. The app still works; the key has to be added again.
            log.error("the stored bank key cannot be read with this APP_SECRET_KEY")
            return None
        return app.state.make_bank_provider(stored.app_id, key)


async def _sync_forever(app: FastAPI) -> None:
    """Checks often, but each connection is only synced every `bank_sync_hours`."""

    def job() -> None:
        provider = app.state.bank_provider
        if provider is None:
            return
        with sync_lock, Session(app.state.engine) as session:
            hours = app.state.settings.bank_sync_hours
            sync_due_connections(session, provider, datetime.now(UTC), hours)

    while True:
        await asyncio.sleep(SYNC_CHECK_SECONDS)
        try:
            await run_in_threadpool(job)
        except Exception:  # one bad round must not end the schedule
            log.exception("scheduled bank sync failed")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    secret = settings.app_secret_key.get_secret_value() if settings.app_secret_key else ""
    if len(secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(
            f"APP_SECRET_KEY must have at least {MIN_SECRET_LENGTH} characters. "
            "Create one with: openssl rand -hex 32"
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = prepare_database(settings)
        if not app.state.bank_from_env:
            app.state.bank_provider = _stored_bank_provider(app)
        home_assistant.load_origins(app)
        schedule = asyncio.create_task(_sync_forever(app))
        yield
        schedule.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await schedule
        app.state.engine.dispose()

    app = FastAPI(
        title="Maanbegroting", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    app.state.vault = Vault(secret)
    app.state.make_bank_provider = EnableBanking
    app.state.bank_provider = _bank_provider_from_env(settings)
    app.state.bank_from_env = app.state.bank_provider is not None
    app.state.ha_pairing = None
    app.state.ha_origins = []

    def wipe_everything() -> None:
        with sync_lock:
            with Session(app.state.engine) as session:
                for connection in session.scalars(select(BankConnection)):
                    close_consent(app.state.bank_provider, connection)
            wipe(app.state.engine)
            shutil.rmtree(settings.uploads_dir, ignore_errors=True)
            settings.uploads_dir.mkdir(parents=True, exist_ok=True)
            _fill_database(app.state.engine, settings)
            if not app.state.bank_from_env:
                app.state.bank_provider = None
            app.state.ha_pairing = None
            home_assistant.load_origins(app)

    app.state.wipe = wipe_everything

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in ("GET", "HEAD") and _is_cross_site(request, settings):
            response = JSONResponse({"detail": "cross_site_request"}, status_code=403)
        elif error := _body_problem(request):
            response = JSONResponse({"detail": error[1]}, status_code=error[0])
        else:
            response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors "
            + (" ".join(app.state.ha_origins) or "'none'")
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(bank.public_router)
    app.include_router(bank.router)
    app.include_router(home_assistant.router)
    app.include_router(home_assistant.device_router)
    for module in (
        accounts,
        documents,
        transactions,
        budget,
        credit_card,
        energy,
        own_parties,
        plan,
    ):
        app.include_router(module.router, dependencies=[Depends(require_user)])

    # Last, so it only sees unknown paths. Logged out they look like any other route.
    @app.api_route(
        "/api/{path:path}",
        methods=ALL_METHODS,
        dependencies=[Depends(require_user)],
        include_in_schema=False,
    )
    def unknown(path: str) -> None:
        raise HTTPException(404, "not_found")

    add_website(app, settings.frontend_dir)
    return app


def _is_cross_site(request: Request, settings: Settings) -> bool:
    """The strict cookie already stops most of this; it also covers setup and reset."""
    site = request.headers.get("sec-fetch-site")
    if site and site not in ("same-origin", "none"):
        return True
    origin = request.headers.get("origin")
    if not origin:
        return False
    allowed = {request.headers.get("host", ""), urlsplit(settings.public_base_url).netloc}
    return urlsplit(origin).netloc not in allowed


def _body_problem(request: Request) -> tuple[int, str] | None:
    """Forms are read before the login check, so limit their size here."""
    if "chunked" in request.headers.get("transfer-encoding", "").lower():
        return 411, "length_required"
    length = request.headers.get("content-length", "0")
    if not length.isdigit() or int(length) > MAX_BODY_BYTES:
        return 413, "body_too_large"
    return None
