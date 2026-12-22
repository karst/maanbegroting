"""Pairing with Home Assistant, the panel in an iframe, and what it may see."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from backend.enums import SessionKind
from backend.models import AuthSession, HaLink
from backend.tests.factories import account, tx

HOME = "https://home.test"
ADMIN = {"id": "a1", "name": "Admin"}


def code_of(client):
    return client.post("/api/integrations/ha/pair").json()["code"]


def connect(client, code=None, **changes):
    body = {"code": code or code_of(client), "origins": [HOME], "users": [ADMIN]} | changes
    return client.post("/api/ha/connect", json=body)


@pytest.fixture
def ha(client, db):
    secret = connect(client).json()["secret"]
    return {"Authorization": f"Bearer {secret}"}


def open_panel(client, ha, **changes):
    body = {"user_id": "a1", "is_admin": True, "origin": HOME} | changes
    return client.post("/api/ha/session", json=body, headers=ha)


def ancestors(client):
    policy = client.get("/").headers["content-security-policy"]
    return policy.split("frame-ancestors ")[1]


def test_a_code_connects_once_and_only_for_a_short_time(client, app):
    code = code_of(client)
    assert connect(client, "WRNG-WRNG-WRNG").status_code == 403
    done = connect(client, code.lower().replace("-", " "))
    assert done.status_code == 201
    assert connect(client, code).status_code == 403
    late = code_of(client)
    hashed, _ = app.state.ha_pairing
    app.state.ha_pairing = (hashed, datetime.now(UTC) - timedelta(seconds=1))
    assert connect(client, late).status_code == 403


def test_a_code_needs_a_login(anonymous):
    assert anonymous.post("/api/integrations/ha/pair").status_code == 401
    assert connect(anonymous, "AAAA-AAAA-AAAA").status_code == 403


def test_only_the_connected_home_may_show_the_app(client, app):
    assert ancestors(client) == "'none'"
    connect(client, origins=[HOME, "http://10.0.0.5:8123/lovelace", "javascript:x", "https://a b"])
    assert ancestors(client) == f"{HOME} http://10.0.0.5:8123"
    client.post("/api/integrations/ha/unlink")
    assert ancestors(client) == "'none'"


def test_the_origins_are_still_known_after_a_restart(client, app, settings):
    from fastapi.testclient import TestClient

    from backend.main import create_app

    connect(client)
    with TestClient(create_app(settings), base_url="https://budget.test") as again:
        assert ancestors(again) == HOME


def test_the_panel_gets_a_short_session_without_a_cookie(client, ha, db):
    opened = open_panel(client, ha)
    assert opened.status_code == 200 and "set-cookie" not in opened.headers
    token = {"Authorization": f"Bearer {opened.json()['token']}"}
    client.cookies.clear()
    assert client.get("/api/accounts").status_code == 401
    assert client.get("/api/accounts", headers=token).status_code == 200
    assert client.get("/api/auth/status", headers=token).json()["is_authenticated"] is True
    row = db.scalar(select(AuthSession).where(AuthSession.kind == SessionKind.HA_IFRAME))
    assert row.expires_at < datetime.now(UTC) + timedelta(minutes=20)
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert client.get("/api/accounts", headers=token).status_code == 401


def test_only_chosen_administrators_get_in(client, ha):
    assert open_panel(client, ha, user_id="b2").json()["detail"] == "no_access"
    assert open_panel(client, ha, is_admin=False).status_code == 403
    users = [{"id": "b2", "name": "Second"}]
    client.put("/api/ha/link", json={"origins": [HOME], "users": users}, headers=ha)
    assert open_panel(client, ha).status_code == 403
    assert open_panel(client, ha, user_id="b2").status_code == 200


def test_opening_from_another_address_of_the_same_home_is_remembered(client, ha):
    open_panel(client, ha, origin="http://home.local:8123")
    assert ancestors(client) == f"{HOME} http://home.local:8123"


def test_a_wrong_token_never_falls_back_to_the_cookie(client):
    assert client.get("/api/accounts").status_code == 200
    wrong = {"Authorization": "Bearer nothing"}
    assert client.get("/api/accounts", headers=wrong).status_code == 401


def test_the_panel_cannot_change_who_has_access(client, ha):
    token = {"Authorization": f"Bearer {open_panel(client, ha).json()['token']}"}
    for method, path in (
        ("POST", "/api/integrations/ha/pair"),
        ("POST", "/api/integrations/ha/unlink"),
        ("PUT", "/api/bank/app"),
        ("DELETE", "/api/bank/app"),
        ("POST", "/api/bank/connections"),
        ("DELETE", "/api/bank/connections/1"),
    ):
        answer = client.request(method, path, headers=token)
        assert (answer.status_code, answer.json()["detail"]) == (403, "only_in_the_app"), path


@pytest.mark.parametrize("by_home_assistant", [False, True])
def test_unlinking_ends_everything_at_once(client, ha, by_home_assistant):
    token = {"Authorization": f"Bearer {open_panel(client, ha).json()['token']}"}
    if by_home_assistant:
        client.delete("/api/ha/link", headers=ha)
    else:
        client.post("/api/integrations/ha/unlink")
    assert client.get("/api/accounts", headers=token).status_code == 401
    assert open_panel(client, ha).status_code == 401
    assert client.get("/api/ha/summary", headers=ha).status_code == 401
    assert client.get("/api/integrations/ha").json()["status"] == "revoked"


def test_connecting_again_replaces_the_old_secret(client, ha, db):
    new = connect(client).json()["secret"]
    assert client.get("/api/ha/summary", headers=ha).status_code == 401
    answer = client.get("/api/ha/summary", headers={"Authorization": f"Bearer {new}"})
    assert answer.status_code == 200
    assert len(db.scalars(select(HaLink)).all()) == 1


def test_the_secret_opens_nothing_else(client, ha):
    client.cookies.clear()
    assert client.get("/api/accounts", headers=ha).status_code == 401
    assert client.get("/api/ha/summary").status_code == 401


def test_the_summary_has_totals_and_nothing_personal(client, ha, db):
    acc = account(db, iban="NL00TEST0000000011", name="Private name")
    today = datetime.now(UTC).date()
    tx(db, acc, today.isoformat(), -1234, "Secret shop")
    db.commit()
    answer = client.get("/api/ha/summary", headers=ha)
    summary = answer.json()
    assert summary["spent_cents"] == 1234
    assert set(summary) == {
        "left_to_spend_cents",
        "per_day_cents",
        "spent_cents",
        "received_cents",
        "upcoming_cents",
        "set_aside_cents",
        "still_to_save_cents",
        "month_end_cents",
        "emergency_saved_cents",
        "emergency_percent",
        "energy_status",
        "energy_difference_cents",
        "energy_year_cents",
        "water_year_cents",
    }
    for word in ("Secret", "Private", "NL00"):
        assert word not in answer.text


def test_shows_who_has_access(client, ha):
    shown = client.get("/api/integrations/ha").json()
    assert (shown["status"], shown["users"], shown["origins"]) == ("active", ["Admin"], [HOME])
