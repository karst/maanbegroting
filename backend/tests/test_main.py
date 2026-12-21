import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.main import create_app
from backend.models import Account, Category


def settings(tmp_path, **kwargs):
    return Settings(_env_file=None, data_dir=tmp_path, **kwargs)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        yield client


@pytest.mark.parametrize("path", ["/api", "/api/transactions", "/api/briefing?period=2026-01"])
@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_api_is_locked_until_login_exists(client, method, path):
    assert client.request(method, path).status_code == 401


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_documentation_is_not_public(client, path):
    assert client.get(path).status_code == 404


def test_health_check_answers_without_login(client):
    assert client.get("/healthz").status_code == 200


@pytest.mark.parametrize(("flag", "has_accounts"), [(False, False), (True, True)])
def test_startup_loads_demo_data_only_behind_the_flag(tmp_path, flag, has_accounts):
    app = create_app(settings(tmp_path, seed_demo_data=flag))
    for _ in range(2):  # a restart must not fail or duplicate
        with TestClient(app):
            pass
    with TestClient(app), Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(Category)) > 0
        assert (session.scalar(select(func.count()).select_from(Account)) == 5) is has_accounts
