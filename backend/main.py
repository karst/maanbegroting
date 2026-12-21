"""App shell. For now it prepares the database and keeps every /api route locked."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.database import create_db_engine
from backend.models import Account, Base
from backend.seed import seed_structure
from backend.seed_demo import seed_demo
from backend.services.matcher import run_matcher
from backend.services.subscription_detector import run_detector


def prepare_database(settings: Settings) -> Engine:
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(settings.database_url)
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        seed_structure(session)
        if settings.seed_demo_data and session.scalar(select(Account.id).limit(1)) is None:
            seed_demo(session)
            run_matcher(session)
            run_detector(session)
    return engine


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = prepare_database(settings)
        yield
        app.state.engine.dispose()

    app = FastAPI(
        title="Maanbegroting", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # Real routers are registered above this line, each behind the session check.
    @app.api_route("/api", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def locked(path: str = "") -> None:
        raise HTTPException(status_code=401, detail="unauthorized")

    return app
