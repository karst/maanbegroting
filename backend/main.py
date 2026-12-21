"""Builds the app: prepares the database, locks /api, and adds the routers."""

import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from backend.api import auth
from backend.api.deps import require_user
from backend.config import Settings
from backend.database import create_db_engine, migrate, wipe
from backend.models import Account
from backend.security import Vault
from backend.seed import seed_structure
from backend.seed_demo import seed_demo
from backend.services.matcher import run_matcher
from backend.services.subscription_detector import run_detector

MIN_SECRET_LENGTH = 32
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
            run_matcher(session)
            run_detector(session)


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
        yield
        app.state.engine.dispose()

    app = FastAPI(
        title="Maanbegroting", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    app.state.vault = Vault(secret)

    def wipe_everything() -> None:
        wipe(app.state.engine)
        shutil.rmtree(settings.uploads_dir, ignore_errors=True)
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)
        _fill_database(app.state.engine, settings)

    app.state.wipe = wipe_everything

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in ("GET", "HEAD") and _is_cross_site(request, settings):
            response = JSONResponse({"detail": "cross_site_request"}, status_code=403)
        else:
            response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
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

    # Last, so it only sees unknown paths. Logged out they look like any other route.
    @app.api_route(
        "/api/{path:path}",
        methods=ALL_METHODS,
        dependencies=[Depends(require_user)],
        include_in_schema=False,
    )
    def unknown(path: str) -> None:
        raise HTTPException(404, "not_found")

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
