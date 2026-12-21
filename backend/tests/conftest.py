import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.database import create_db_engine
from backend.main import create_app
from backend.models import Base
from backend.seed import seed_structure

PASSWORD = "correct horse battery"


@pytest.fixture
def engine(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine):
    with Session(engine) as session:
        yield session


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        frontend_dir=tmp_path / "no-website",
        app_secret_key="test-only-secret-key-of-enough-length",
        public_base_url="https://budget.test",
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def anonymous(app):
    # HTTPS, because the session cookie is Secure.
    with TestClient(app, base_url="https://budget.test") as client:
        yield client


@pytest.fixture
def totp(anonymous):
    """Completes the first-run setup and leaves `anonymous` logged in."""
    started = anonymous.post("/api/auth/setup", json={"password": PASSWORD, "locale": "nl"}).json()
    totp = pyotp.TOTP(started["totp_secret"])
    done = anonymous.post(
        "/api/auth/setup/confirm",
        json={"setup_token": started["setup_token"], "code": totp.now()},
    )
    assert done.status_code == 200, done.text
    totp.recovery_codes = done.json()["recovery_codes"]
    return totp


@pytest.fixture
def client(anonymous, totp):
    return anonymous


@pytest.fixture
def db(app, client):
    """Direct access to the running app's database."""
    with Session(app.state.engine) as session:
        yield session


@pytest.fixture
def seeded(session):
    seed_structure(session)
    return session
