import time
from datetime import UTC, datetime, timedelta
from xml.etree import ElementTree

import pyotp
import pytest
from sqlalchemy import select, text

from backend.models import Account, AuthSession, LoginAttempt, RecoveryCode, User
from backend.tests.conftest import PASSWORD
from backend.tests.factories import account


def login(client, **body):
    return client.post("/api/auth/login", json={"password": PASSWORD, **body})


def fresh_code(totp):
    """The setup used the current code, so take the next one (within the allowed drift)."""
    return totp.at(time.time() + 30)


@pytest.fixture
def logged_out(client):
    client.post("/api/auth/logout")
    return client


# --- First run ---


def test_status_tells_the_frontend_which_screen_to_show(anonymous):
    assert anonymous.get("/api/auth/status").json() == {
        "is_initialized": False,
        "is_authenticated": False,
        "reset_allowed": True,
    }


def test_setup_is_not_finished_until_the_2fa_code_is_right(anonymous):
    started = anonymous.post("/api/auth/setup", json={"password": PASSWORD}).json()
    assert started["totp_secret"] in started["otpauth_uri"]
    # As a stand-alone image; browsers refuse an SVG without its namespace.
    assert ElementTree.fromstring(started["qr_svg"]).tag == "{http://www.w3.org/2000/svg}svg"
    wrong = "000000" if pyotp.TOTP(started["totp_secret"]).now() != "000000" else "111111"
    response = anonymous.post(
        "/api/auth/setup/confirm", json={"setup_token": started["setup_token"], "code": wrong}
    )
    assert response.status_code == 400
    assert anonymous.get("/api/auth/status").json()["is_initialized"] is False


def test_short_password_is_refused(anonymous):
    assert anonymous.post("/api/auth/setup", json={"password": "short"}).status_code == 422


def test_setup_logs_in_and_closes_itself(anonymous):
    first, second = (
        anonymous.post("/api/auth/setup", json={"password": PASSWORD}).json() for _ in range(2)
    )

    def confirm(started):
        code = pyotp.TOTP(started["totp_secret"]).now()
        return anonymous.post(
            "/api/auth/setup/confirm", json={"setup_token": started["setup_token"], "code": code}
        )

    assert len(set(confirm(first).json()["recovery_codes"])) == 10
    assert anonymous.get("/api/auth/me").json()["locale"] == "nl"
    # A second setup, even one that was already started, must not take over the app.
    assert confirm(second).status_code == 409
    assert anonymous.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 409


def test_secrets_are_not_stored_readable(db, totp):
    user = db.scalar(select(User))
    assert totp.secret.encode() not in user.totp_secret_encrypted
    assert PASSWORD not in user.password_hash
    stored = set(db.scalars(select(RecoveryCode.code_hash)))
    assert not stored & set(totp.recovery_codes)


# --- Login ---


def test_login_needs_password_and_code(logged_out, totp):
    assert login(logged_out, code=fresh_code(totp)).status_code == 200
    assert logged_out.get("/api/auth/me").status_code == 200


def test_session_cookie_is_locked_down(logged_out, totp):
    cookie = login(logged_out, code=fresh_code(totp)).headers["set-cookie"]
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert flag in cookie


@pytest.mark.parametrize(
    "body",
    [{}, {"code": "000000"}, {"recovery_code": "aaaa-aaaa-aaaa-aaaa"}],
)
def test_password_alone_or_with_a_wrong_second_factor_is_not_enough(logged_out, body):
    assert login(logged_out, **body).status_code == 401
    assert logged_out.get("/api/auth/me").status_code == 401


def test_wrong_password_with_right_code_fails_with_the_same_message(logged_out, totp):
    bad_password = logged_out.post(
        "/api/auth/login", json={"password": "wrong password!", "code": fresh_code(totp)}
    )
    bad_code = login(logged_out, code="000000")
    assert bad_password.status_code == bad_code.status_code == 401
    assert bad_password.json() == bad_code.json()


def test_a_code_works_only_once(logged_out, totp):
    code = fresh_code(totp)
    assert login(logged_out, code=code).status_code == 200
    logged_out.post("/api/auth/logout")
    assert login(logged_out, code=code).status_code == 401


def test_a_recovery_code_works_only_once(logged_out, totp):
    code = totp.recovery_codes[0].upper()
    assert login(logged_out, recovery_code=code).status_code == 200
    logged_out.post("/api/auth/logout")
    assert login(logged_out, recovery_code=code).status_code == 401


def test_five_failures_block_even_the_right_login_for_a_while(logged_out, totp, db):
    for _ in range(5):
        login(logged_out, code="000000")
    blocked = login(logged_out, code=fresh_code(totp))
    assert blocked.status_code == 429
    assert 0 < int(blocked.headers["retry-after"]) <= 900
    for attempt in db.scalars(select(LoginAttempt)):
        attempt.attempted_at -= timedelta(minutes=16)
    db.commit()
    assert login(logged_out, code=fresh_code(totp)).status_code == 200


def test_logout_ends_the_session_on_the_server(client):
    cookie = dict(client.cookies)
    client.post("/api/auth/logout")
    client.cookies.update(cookie)
    assert client.get("/api/auth/me").status_code == 401


def test_expired_session_is_refused(client, db):
    db.scalar(select(AuthSession)).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert client.get("/api/auth/me").status_code == 401


def test_language_choice_is_saved(client):
    assert client.patch("/api/auth/me", json={"locale": "en"}).status_code == 200
    assert client.get("/api/auth/me").json()["locale"] == "en"


# --- Cross-site requests ---


@pytest.mark.parametrize(
    "headers", [{"Origin": "https://evil.test"}, {"Sec-Fetch-Site": "cross-site"}]
)
def test_other_websites_cannot_trigger_changes(client, headers):
    body = {"confirmation": "RESET", "acknowledged": True}
    assert client.post("/api/auth/reset", json=body, headers=headers).status_code == 403


def test_own_origin_is_accepted(client):
    response = client.patch(
        "/api/auth/me", json={"locale": "en"}, headers={"Origin": "https://budget.test"}
    )
    assert response.status_code == 200


# --- Reset ---


@pytest.mark.parametrize(
    "body",
    [
        {"confirmation": "reset", "acknowledged": True},
        {"confirmation": "RESET", "acknowledged": False},
        {"confirmation": "RESET"},
    ],
)
def test_reset_needs_both_confirmations(client, body):
    assert client.post("/api/auth/reset", json=body).status_code == 422
    assert client.get("/api/auth/me").status_code == 200


def test_reset_wipes_everything_and_reopens_setup(logged_out, db, app, settings):
    account(db, name="Very private account")
    db.commit()
    (settings.uploads_dir / "payslip.pdf").write_bytes(b"x")
    db.close()
    response = logged_out.post(
        "/api/auth/reset", json={"confirmation": "RESET", "acknowledged": True}
    )
    assert response.status_code == 200
    assert logged_out.get("/api/auth/status").json()["is_initialized"] is False
    assert list(settings.uploads_dir.iterdir()) == []
    assert db.scalars(select(Account)).all() == db.scalars(select(User)).all() == []
    assert db.scalar(text("SELECT count(*) FROM categories")) > 0
    left_on_disk = b"".join(p.read_bytes() for p in settings.data_dir.glob("maanbegroting.db*"))
    assert b"Very private account" not in left_on_disk


def test_reset_can_be_switched_off(settings):
    from fastapi.testclient import TestClient

    from backend.main import create_app

    settings.allow_reset = False
    with TestClient(create_app(settings), base_url="https://budget.test") as client:
        body = {"confirmation": "RESET", "acknowledged": True}
        assert client.post("/api/auth/reset", json=body).status_code == 403
        assert client.get("/api/auth/status").json()["reset_allowed"] is False
