"""The bank connection against a fake Enable Banking server that follows their docs."""

import json
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from backend.enums import AccountType, TrackingMode
from backend.models import Account, BankConnection, Transaction
from backend.providers.base import BankError
from backend.providers.enable_banking import EnableBanking
from backend.services.bank_sync import sync_due_connections
from backend.tests.factories import account

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
IBAN = "NL00INGB0000000001"


def bank_tx(reference, amount="12.34", indicator="DBIT", **kwargs):
    return {
        "entry_reference": reference,
        "transaction_id": None,
        "transaction_amount": {"currency": "EUR", "amount": amount},
        "credit_debit_indicator": indicator,
        "status": "BOOK",
        "booking_date": "2026-03-05",
        "value_date": "2026-03-05",
        "creditor": {"name": "Buurtsuper"},
        "creditor_account": {"iban": "NL00SHOP0000000001"},
        "debtor": {"name": "Me"},
        "debtor_account": {"iban": IBAN},
        "remittance_information": ["Line one", "Line two"],
        **kwargs,
    }


class FakeBank:
    def __init__(self):
        self.requests = []
        self.pages = [{"transactions": [bank_tx("r1")], "continuation_key": None}]
        self.error = None
        self.refuses_key = False
        self.names = ["ING"]
        self.accounts = [
            {
                "uid": "uid-1",
                "identification_hash": "hash-1",
                "account_id": {"iban": IBAN},
                "cash_account_type": "CACC",
                "name": "A. Holder",
                "product": "Oranje Pakket",
                "currency": "EUR",
            }
        ]

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if self.refuses_key:
            return httpx.Response(401, json={"code": 401, "error": "UNAUTHORIZED"})
        if path == "/aspsps":
            shared = {"country": "NL", "psu_types": ["personal"]}
            shared["maximum_consent_validity"] = 90 * 86400
            banks = [{"name": name, **shared} for name in self.names]
            return httpx.Response(200, json={"aspsps": banks})
        if path == "/auth":
            return httpx.Response(200, json={"url": "https://bank.test/login"})
        if path == "/sessions":
            valid_until = (datetime.now(UTC) + timedelta(days=90)).isoformat()
            session = {"session_id": "s-1", "accounts": self.accounts}
            return httpx.Response(200, json={**session, "access": {"valid_until": valid_until}})
        if self.error and path.startswith("/accounts"):
            status, code = self.error
            return httpx.Response(status, json={"code": status, "message": "x", "error": code})
        if path.endswith("/balances"):
            amounts = {"XPCD": "90.00", "CLBD": "100.50"}
            balances = [
                {"balance_type": k, "balance_amount": {"currency": "EUR", "amount": v}}
                for k, v in amounts.items()
            ]
            return httpx.Response(200, json={"balances": balances})
        if path.endswith("/transactions"):
            index = int(request.url.params.get("continuation_key", 0))
            return httpx.Response(200, json=self.pages[index])
        return httpx.Response(200, json={"message": "OK"})

    def sent(self, path):
        return [r for r in self.requests if r.url.path == path]


@pytest.fixture
def bank():
    return FakeBank()


@pytest.fixture
def provider(bank):
    return EnableBanking("app-id", PEM, transport=httpx.MockTransport(bank), sleep=lambda _: None)


@pytest.fixture
def online(client, app, provider):
    app.state.bank_provider = provider
    return client


def connect(client, bank, code="code-1"):
    started = client.post("/api/bank/connections", json={"bank_name": "ING", "country": "NL"})
    assert started.status_code == 201, started.text
    state = json.loads(bank.sent("/auth")[-1].content)["state"]
    return client.get(
        "/api/bank/callback", params={"code": code, "state": state}, follow_redirects=False
    )


# --- Provider ---


def test_requests_are_signed_the_way_enable_banking_checks(provider, bank):
    provider.banks("NL")
    token = bank.requests[0].headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(
        token, KEY.public_key(), algorithms=["RS256"], audience="api.enablebanking.com"
    )
    assert claims["iss"] == "enablebanking.com"
    assert claims["exp"] - claims["iat"] <= 86400
    assert jwt.get_unverified_header(token)["kid"] == "app-id"


def test_transactions_are_translated_across_pages(provider, bank):
    bank.pages = [
        {"transactions": [bank_tx("r1")], "continuation_key": "1"},
        {"transactions": [], "continuation_key": "2"},  # "not ready yet" per their docs
        {
            "transactions": [
                bank_tx("r2", "2650.00", "CRDT", debtor={"name": "Werkgever"}),
                bank_tx("p1", status="PDNG"),
                bank_tx("usd", transaction_amount={"currency": "USD", "amount": "1.00"}),
                bank_tx("cash", creditor=None, creditor_account=None),
            ],
            "continuation_key": None,
        },
    ]
    first, salary, cash = provider.transactions("uid-1", since=None)
    assert (first.amount_cents, first.counterparty_name) == (-1234, "Buurtsuper")
    assert (first.booked_on, first.counterparty_iban) == (date(2026, 3, 5), "NL00SHOP0000000001")
    assert first.description == "Line one Line two"
    assert (salary.amount_cents, salary.counterparty_name) == (265000, "Werkgever")
    assert cash.counterparty_name == "Line one"


def test_first_fetch_asks_for_the_longest_history(provider, bank):
    provider.transactions("uid-1", since=None)
    provider.transactions("uid-1", since=date(2026, 3, 1))
    first, later = (r.url.params for r in bank.sent("/accounts/uid-1/transactions"))
    assert first["strategy"] == "longest"
    assert later["date_from"] == "2026-03-01" and "strategy" not in later


@pytest.mark.parametrize(
    ("status", "code", "expired"),
    [
        (401, "EXPIRED_SESSION", True),
        (401, "REVOKED_SESSION", True),
        (429, "ASPSP_RATE_LIMIT_EXCEEDED", False),
    ],
)
def test_errors_carry_their_code(provider, bank, status, code, expired):
    bank.error = (status, code)
    with pytest.raises(BankError) as error:
        provider.transactions("uid-1", since=None)
    assert (error.value.code, error.value.consent_ended) == (code, expired)


def test_a_connection_failure_is_a_bank_error():
    def broken(request):
        raise httpx.ConnectError("down")

    provider = EnableBanking("app-id", PEM, transport=httpx.MockTransport(broken))
    with pytest.raises(BankError, match="unreachable"):
        provider.banks("NL")


# --- Connecting ---


def test_status_without_keys(client):
    status = client.get("/api/bank").json()
    assert (status["is_configured"], status["connections"]) == (False, [])
    assert status["redirect_url"] == "https://budget.test/api/bank/callback"
    assert client.get("/api/bank/banks").status_code == 409


def test_connecting_creates_the_account_and_imports(online, bank, db):
    response = connect(online, bank)
    assert response.status_code == 303
    assert response.headers["location"] == "https://budget.test/?bank=connected"
    request = json.loads(bank.sent("/auth")[0].content)
    assert request["redirect_url"] == "https://budget.test/api/bank/callback"
    assert request["psu_type"] == "personal"
    until = datetime.fromisoformat(request["access"]["valid_until"])
    assert timedelta(days=89) < until - datetime.now(UTC) <= timedelta(days=90)

    (acc,) = db.scalars(select(Account))
    assert (acc.iban, acc.account_type, acc.tracking_mode) == (
        IBAN,
        AccountType.PERSONAL,
        TrackingMode.PSD2,
    )
    assert acc.name == "Oranje Pakket 0001"
    assert acc.bank_balance_cents == 10050
    assert db.scalar(select(Transaction)).amount_cents == -1234
    (connection,) = online.get("/api/bank").json()["connections"]
    assert connection["status"] == "active" and connection["days_left"] in (89, 90)


def test_callback_works_without_the_login_cookie(online, bank, db):
    """The strict cookie is not sent when the bank redirects back."""
    online.post("/api/bank/connections", json={"bank_name": "ING", "country": "NL"})
    state = json.loads(bank.sent("/auth")[0].content)["state"]
    online.cookies.clear()
    url = f"/api/bank/callback?code=c&state={state}"
    assert "connected" in online.get(url, follow_redirects=False).headers["location"]
    # but only once
    assert "failed" in online.get(url, follow_redirects=False).headers["location"]
    assert len(bank.sent("/sessions")) == 1


@pytest.mark.parametrize("query", ["code=c&state=guess", "code=c", "error=access_denied"])
def test_callback_with_a_wrong_state_does_nothing(online, bank, query):
    location = online.get(f"/api/bank/callback?{query}", follow_redirects=False).headers["location"]
    assert parse_qs(urlsplit(location).query)["bank"] == ["failed"]
    assert bank.sent("/sessions") == []


def test_expired_state_is_refused(online, bank, db):
    online.post("/api/bank/connections", json={"bank_name": "ING", "country": "NL"})
    state = json.loads(bank.sent("/auth")[0].content)["state"]
    db.scalar(select(BankConnection)).state_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    url = f"/api/bank/callback?code=c&state={state}"
    assert "failed" in online.get(url, follow_redirects=False).headers["location"]


def test_existing_csv_account_is_reused(online, bank, db):
    mine = account(db, name="My name", iban=IBAN, account_type=AccountType.JOINT)
    db.commit()
    connect(online, bank)
    db.expire_all()
    assert [a.id for a in db.scalars(select(Account))] == [mine.id]
    assert (mine.name, mine.account_type) == ("My name", AccountType.JOINT)
    assert mine.tracking_mode == TrackingMode.PSD2


def test_renewing_consent_keeps_the_account_and_drops_the_old_connection(online, bank, db):
    connect(online, bank)
    bank.accounts[0]["uid"] = "uid-2"
    connect(online, bank)
    (acc,) = db.scalars(select(Account))
    assert acc.provider_uid == "uid-2"
    assert len(db.scalars(select(BankConnection)).all()) == 1
    assert len(db.scalars(select(Transaction)).all()) == 1


def test_bank_name_must_exist(online):
    body = {"bank_name": "Nope", "country": "NL"}
    assert online.post("/api/bank/connections", json=body).status_code == 404


# --- Syncing ---


def test_expired_consent_is_shown_and_not_retried(online, bank, db, app):
    connect(online, bank)
    bank.error = (401, "EXPIRED_SESSION")
    online.post("/api/bank/sync")
    assert online.get("/api/bank").json()["connections"][0]["status"] == "expired"
    count = len(bank.requests)
    online.post("/api/bank/sync")
    assert len(bank.requests) == count


def test_rate_limit_keeps_the_connection_and_reports_it(online, bank):
    connect(online, bank)
    bank.error = (429, "ASPSP_RATE_LIMIT_EXCEEDED")
    online.post("/api/bank/sync")
    (connection,) = online.get("/api/bank").json()["connections"]
    assert connection["status"] == "active"
    assert connection["last_error"] == "ASPSP_RATE_LIMIT_EXCEEDED"


def test_failed_first_fetch_still_asks_for_full_history_next_time(online, bank):
    bank.error = (429, "ASPSP_RATE_LIMIT_EXCEEDED")
    connect(online, bank)
    bank.error = None
    online.post("/api/bank/sync")
    assert bank.sent("/accounts/uid-1/transactions")[-1].url.params["strategy"] == "longest"


def test_scheduled_sync_waits_its_turn(online, bank, db, provider):
    connect(online, bank)
    before = len(bank.requests)
    now = datetime.now(UTC)
    sync_due_connections(db, provider, now + timedelta(hours=7), every_hours=8)
    assert len(bank.requests) == before
    sync_due_connections(db, provider, now + timedelta(hours=9), every_hours=8)
    assert len(bank.requests) > before
    recent = bank.sent("/accounts/uid-1/transactions")[-1].url.params
    assert date.fromisoformat(recent["date_from"]) <= date.today() - timedelta(days=7)


def test_disconnecting_closes_the_consent_but_keeps_the_data(online, bank, db):
    connect(online, bank)
    connection = db.scalar(select(BankConnection))
    assert online.delete(f"/api/bank/connections/{connection.id}").status_code == 200
    assert [r.method for r in bank.sent("/sessions/s-1")] == ["DELETE"]
    db.expire_all()
    acc = db.scalar(select(Account))
    assert acc.bank_connection_id is None and acc.tracking_mode == TrackingMode.CSV_ONLY
    assert db.scalar(select(Transaction)) is not None
    assert online.get("/api/accounts").json()[0]["balance_cents"] == 10050


def test_reset_also_closes_the_consent_at_the_bank(online, bank):
    connect(online, bank)
    online.post("/api/auth/reset", json={"confirmation": "RESET", "acknowledged": True})
    assert [r.method for r in bank.sent("/sessions/s-1")] == ["DELETE"]


def test_savings_without_any_bank_data_falls_back_to_the_shadow_ledger(online, bank, db):
    bank.accounts[0].update(cash_account_type="SVGS")
    bank.pages = [{"transactions": [], "continuation_key": None}]
    real = bank.__class__.__call__

    def without_balance(request):
        if request.url.path.endswith("/balances"):
            return httpx.Response(200, json={"balances": []})
        return real(bank, request)

    provider = EnableBanking("app-id", PEM, transport=httpx.MockTransport(without_balance))
    online.app.state.bank_provider = provider
    connect(online, bank)
    acc = db.scalar(select(Account))
    assert (acc.account_type, acc.tracking_mode) == (
        AccountType.SAVINGS,
        TrackingMode.SHADOW_LEDGER,
    )


def test_user_headers_are_dropped_when_the_bank_wants_more_of_them():
    seen = []

    def picky(request):
        seen.append("psu-ip-address" in request.headers)
        if seen[-1]:
            error = {"code": 422, "message": "x", "error": "PSU_HEADER_NOT_PROVIDED"}
            return httpx.Response(422, json=error)
        return httpx.Response(200, json={"balances": []})

    provider = EnableBanking("app-id", PEM, transport=httpx.MockTransport(picky))
    provider.balance_cents("uid-1", {"Psu-Ip-Address": "8.8.8.8"})
    assert seen == [True, False]


def test_two_accounts_in_one_consent_stay_apart_after_renewal(online, bank, db):
    second = {**bank.accounts[0], "uid": "uid-9", "identification_hash": "hash-9"}
    bank.accounts.append({**second, "account_id": {"iban": "NL00INGB0000000002"}})
    connect(online, bank)
    connect(online, bank)
    assert len(db.scalars(select(Account)).all()) == 2
    assert len(db.scalars(select(Transaction)).all()) == 2


# --- Setting up the connection in the app ---

APP_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


@pytest.fixture
def setup(app, client):
    """A new installation without anything in .env, and a fake Enable Banking."""
    server = FakeBank()
    app.state.make_bank_provider = lambda app_id, key: EnableBanking(
        app_id, key, transport=httpx.MockTransport(server)
    )

    def send(name=f"{APP_ID}.pem", content=PEM, **data):
        return client.put("/api/bank/app", files={"file": (name, content)}, data=data)

    return server, send


def test_the_key_file_is_all_that_is_needed(app, client, setup):
    server, send = setup
    assert client.get("/api/bank").json()["is_configured"] is False
    assert send().status_code == 200
    status = client.get("/api/bank").json()
    assert (status["is_configured"], status["can_reset"]) == (True, True)
    assert client.get("/api/bank/banks").json() == ["ING"]
    token = server.requests[-1].headers["authorization"].split()[1]
    assert jwt.get_unverified_header(token)["kid"] == APP_ID


def test_the_key_survives_a_restart_and_is_stored_encrypted(app, client, setup, settings):
    setup[1]()
    raw = (settings.data_dir / "maanbegroting.db").read_bytes()
    raw += (settings.data_dir / "maanbegroting.db-wal").read_bytes()
    assert b"PRIVATE KEY" not in raw and APP_ID.encode() in raw
    from fastapi.testclient import TestClient

    from backend.main import create_app

    with TestClient(create_app(settings), base_url="https://budget.test") as again:
        assert again.app.state.bank_provider is not None


def test_a_renamed_file_asks_for_the_application_id(client, setup):
    _, send = setup
    # Phones and browsers add things like this to a second download.
    assert send(name=f"{APP_ID} (1).pem").status_code == 200
    assert send(name="key.pem").json()["detail"] == "app_id_needed"
    assert send(name="key.pem", app_id=f" {APP_ID} ").status_code == 200
    assert send(name="key.pem", app_id="Maanbegroting").json()["detail"] == "app_id_needed"


def test_a_wrong_file_or_refused_key_changes_nothing(app, client, setup):
    server, send = setup
    assert send(content="hello").json()["detail"] == "not_a_key_file"
    public = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    assert send(content=public).json()["detail"] == "not_a_key_file"
    server.refuses_key = True
    assert send().json()["detail"] == "key_refused"
    assert client.get("/api/bank").json()["is_configured"] is False


def test_the_key_can_be_removed_until_a_bank_is_connected(app, client, db, setup):
    setup[1]()
    db.add(
        BankConnection(
            provider="enable_banking", bank_name="ING", bank_country="NL", status="active"
        )
    )
    db.commit()
    assert client.get("/api/bank").json()["can_reset"] is False
    assert client.delete("/api/bank/app").json()["detail"] == "bank_still_connected"
    db.query(BankConnection).delete()
    db.commit()
    assert client.delete("/api/bank/app").status_code == 200
    assert client.get("/api/bank").json()["is_configured"] is False


def test_settings_on_the_server_come_first(app, client, setup):
    app.state.bank_from_env = True
    assert setup[1]().json()["detail"] == "set_on_server"


# --- PayPal ---


@pytest.fixture
def wallet(bank):
    bank.names = ["ING", "PayPal"]
    bank.accounts = [
        {
            "uid": "uid-p",
            "identification_hash": "hash-p",
            "account_id": None,
            "cash_account_type": "CACC",
            "name": "A. Holder",
            "details": "holder@example.test",
            "currency": "EUR",
        }
    ]
    bank.pages = [
        {
            "transactions": [bank_tx("p1", creditor={"name": "Streamflix"}, creditor_account=None)],
            "continuation_key": None,
        }
    ]
    return bank


def connect_paypal(client, bank):
    url = "/api/bank/connections"
    assert client.post(url, json={"bank_name": "PayPal", "country": "NL"}).status_code == 201
    state = json.loads(bank.sent("/auth")[-1].content)["state"]
    return client.get(f"/api/bank/callback?code=c&state={state}", follow_redirects=False)


def test_paypal_becomes_a_paypal_account_without_showing_the_email_address(online, wallet, db):
    connect_paypal(online, wallet)
    (row,) = db.scalars(select(Account))
    assert (row.account_type, row.name) == (AccountType.PAYPAL, "PayPal")


def test_paypal_continues_the_account_that_was_filled_by_hand(online, wallet, db):
    account(db, AccountType.PAYPAL, name="My PayPal")
    db.commit()
    connect_paypal(online, wallet)
    db.expire_all()
    (row,) = db.scalars(select(Account))
    assert (row.name, row.provider_account_id) == ("My PayPal", "hash-p")


def test_paypal_beside_the_bank_leaves_the_bank_connected(online, bank, db):
    connect(online, bank)
    bank.names = ["ING", "PayPal"]
    bank.accounts = [
        {
            "uid": "uid-p",
            "identification_hash": "hash-p",
            "cash_account_type": "CACC",
            "currency": "EUR",
        }
    ]
    connect_paypal(online, bank)
    assert len(online.get("/api/bank").json()["connections"]) == 2
    assert {a.account_type for a in db.scalars(select(Account))} == {
        AccountType.PERSONAL,
        AccountType.PAYPAL,
    }


def test_a_foreign_purchase_takes_the_amount_of_its_conversion(provider, bank):
    dollars = {"currency": "USD", "amount": "10.00"}
    nobody = {"creditor": None, "remittance_information": ["General Currency Conversion"]}
    bank.pages = [
        {
            "transactions": [
                bank_tx("1", transaction_amount=dollars, creditor={"name": "Pixel Tools"}),
                bank_tx("2", indicator="CRDT", transaction_amount=dollars, **nobody),
                bank_tx("3", amount="9.30", **nobody),
            ],
            "continuation_key": None,
        }
    ]
    (row,) = provider.transactions("uid-1", None)
    assert (row.counterparty_name, row.amount_cents) == ("Pixel Tools", -930)
