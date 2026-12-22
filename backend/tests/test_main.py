import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.database import create_db_engine
from backend.main import create_app
from backend.models import Account, Base, Category

PUBLIC = {
    "/healthz",
    "/api/auth/status",
    "/api/auth/setup",
    "/api/auth/setup/confirm",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/reset",
    "/api/bank/callback",
    "/api/ha/connect",  # needs a code from the app
}


def api_routes(app):
    from fastapi.openapi.utils import get_openapi

    paths = get_openapi(title="x", version="x", routes=app.routes)["paths"]
    return [(method.upper(), path) for path, methods in paths.items() for method in methods]


def test_every_route_outside_the_login_answers_401(app, anonymous):
    routes = api_routes(app)
    assert ("GET", "/api/auth/me") in routes
    for method, path in routes:
        if path not in PUBLIC:
            url = path.replace("{path}", "x")
            url = url.replace("{doc_type}", "receipt")
            url = "/".join("1" if part.startswith("{") else part for part in url.split("/"))
            assert anonymous.request(method, url).status_code == 401, f"{method} {path}"


def test_unknown_api_paths_do_not_reveal_that_they_are_unknown(anonymous):
    assert anonymous.get("/api/nothing/here").status_code == 401


def test_unknown_api_path_is_a_404_after_login(client):
    assert client.get("/api/nothing/here").status_code == 404


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_documentation_is_not_public(anonymous, path):
    assert anonymous.get(path).status_code == 404


def test_responses_cannot_be_framed_or_cached(anonymous):
    headers = anonymous.get("/api/auth/status").headers
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store"


def test_app_refuses_to_start_without_a_real_secret_key(settings):
    settings.app_secret_key = None
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        create_app(settings)


@pytest.mark.parametrize(("flag", "accounts"), [(False, 0), (True, 5)])
def test_startup_loads_demo_data_only_behind_the_flag(settings, flag, accounts):
    settings.seed_demo_data = flag
    app = create_app(settings)
    for _ in range(2):  # a restart must not fail or duplicate
        with TestClient(app):
            pass
    with TestClient(app), Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(Category)) > 0
        assert session.scalar(select(func.count()).select_from(Account)) == accounts


def test_migrations_and_models_describe_the_same_database(app, anonymous):
    with app.state.engine.connect() as connection:
        context = MigrationContext.configure(connection)
        differences = compare_metadata(context, Base.metadata)
        assert [d for d in differences if d[0] not in ("add_fk", "remove_fk")] == []
        # Alembic cannot read a foreign key that came with ADD COLUMN; SQLite can.
        for table in Base.metadata.sorted_tables:
            rows = connection.execute(text(f"PRAGMA foreign_key_list({table.name})")).mappings()
            assert {(r["from"], r["table"], r["to"], r["on_delete"]) for r in rows} == {
                (k.parent.name, k.column.table.name, k.column.name, k.ondelete or "NO ACTION")
                for k in table.foreign_keys
            }
        assert connection.scalar(text("SELECT count(*) FROM alembic_version")) == 1


def test_database_from_before_migrations_is_refused_not_damaged(settings):
    settings.data_dir.mkdir(parents=True)
    engine = create_db_engine(settings.database_url)
    Base.metadata.create_all(engine)
    engine.dispose()
    with pytest.raises(RuntimeError, match="older version"), TestClient(create_app(settings)):
        pass


def test_large_or_unmeasured_bodies_are_refused_before_login(anonymous):
    url = "/api/accounts/1/import"
    assert anonymous.post(url, content=b"x" * (16 * 1024 * 1024 + 1)).status_code == 413
    assert anonymous.post(url, content=iter([b"x"])).status_code == 411


def test_bank_key_that_cannot_be_read_is_a_clear_error(settings, tmp_path):
    settings.enable_banking_app_id = "x"
    settings.enable_banking_key_file = tmp_path / "missing.pem"
    with pytest.raises(RuntimeError, match="ENABLE_BANKING_APP_ID"):
        create_app(settings)


@pytest.fixture
def website(settings, tmp_path):
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<title>app</title>")
    (folder / "assets" / "app-123.js").write_text("js")
    (tmp_path / "secret.txt").write_text("secret")
    settings.frontend_dir = folder
    with TestClient(create_app(settings), base_url="https://budget.test") as client:
        yield client


@pytest.mark.parametrize("path", ["/", "/transactions", "/?bank=connected"])
def test_pages_of_the_app_all_load_the_same_document(website, path):
    response = website.get(path)
    assert "<title>app</title>" in response.text
    assert response.headers["cache-control"] == "no-cache"


def test_built_files_are_cached_for_long_and_missing_ones_are_404(website):
    found = website.get("/assets/app-123.js")
    assert (found.text, "immutable" in found.headers["cache-control"]) == ("js", True)
    assert website.get("/assets/old.js").status_code == 404


@pytest.mark.parametrize(
    "path", ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt"]
)
def test_files_outside_the_website_are_not_served(website, path):
    assert "secret" not in website.get(path).text


def test_website_does_not_swallow_api_errors(website):
    assert website.get("/api/nothing").status_code == 401
    assert website.get("/healthz").json() == {"status": "ok"}


def test_updating_from_the_first_version_keeps_the_data(settings):
    from alembic import command
    from alembic.config import Config

    from backend import migrations

    settings.data_dir.mkdir(parents=True)
    engine = create_db_engine(settings.database_url)
    config = Config()
    config.set_main_option("script_location", migrations.__path__[0])
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        for statement in (
            "INSERT INTO login_attempts (client_ip, attempted_at, succeeded)"
            " VALUES ('keep me', '2026-01-01 00:00:00', 1)",
            "INSERT INTO accounts (id, name, account_type, budget_scope, tracking_mode,"
            " match_aliases, currency, opening_balance_cents, is_archived, created_at)"
            " VALUES (1, 'Daily', 'personal', 'solo', 'csv_only', '[]', 'EUR', 0, 0,"
            " '2026-01-01 00:00:00')",
            "INSERT INTO transactions (account_id, booked_on, amount_cents, counterparty_name,"
            " description, essentiality, is_checked, is_internal_transfer, created_at)"
            " VALUES (1, '2026-01-02', -100, 'Shop', '', 'unknown', 0, 0, '2026-01-02 00:00:00')",
        ):
            connection.execute(text(statement))
    engine.dispose()
    app = create_app(settings)
    with TestClient(app), app.state.engine.connect() as connection:
        assert connection.scalar(text("SELECT client_ip FROM login_attempts")) == "keep me"
        assert connection.scalar(text("SELECT count(*) FROM accounts")) == 1
        assert connection.scalar(text("SELECT count(*) FROM transactions")) == 1
        assert connection.scalar(text("PRAGMA foreign_keys")) == 1


def test_an_update_looks_at_existing_transactions_again(settings):
    from backend.models import Subscription
    from backend.tests.factories import account, tx

    app = create_app(settings)
    with TestClient(app), Session(app.state.engine) as session:
        acc = account(session)
        for month in (1, 2, 3):
            tx(session, acc, f"2026-{month:02}-01", -1000, "StreamFlix")
        session.commit()
    with TestClient(app), Session(app.state.engine) as session:
        assert session.scalar(select(Subscription.name)) == "StreamFlix"
