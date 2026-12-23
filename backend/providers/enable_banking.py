"""Enable Banking (https://enablebanking.com/docs/api/reference/)."""

import json
import logging
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx2 as httpx
import jwt
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from backend.enums import AccountType
from backend.providers.base import Bank, BankAccount, BankError, BankSession
from backend.services.currency import Entry, in_euros
from backend.services.ingest import IncomingTransaction

log = logging.getLogger(__name__)

_BASE_URL = "https://api.enablebanking.com"
_CONSENT_ENDED = {
    "EXPIRED_SESSION",
    "CLOSED_SESSION",
    "REVOKED_SESSION",
    "SESSION_DOES_NOT_EXIST",
}
_ACCOUNT_TYPES = {"SVGS": AccountType.SAVINGS, "CARD": AccountType.CREDIT_CARD}
# Booked balances first: those match the booked transactions.
_BALANCE_ORDER = ["CLBD", "ITBD", "XPCD", "CLAV", "ITAV"]
_MAX_PAGES = 500
_TOKEN_SECONDS = 600


class EnableBanking:
    name = "enable_banking"

    def __init__(
        self,
        app_id: str,
        private_key_pem: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._app_id = app_id
        self._key = load_pem_private_key(private_key_pem.encode(), password=None)
        self._sleep = sleep
        self._http = httpx.Client(base_url=_BASE_URL, timeout=60, transport=transport)

    # --- BankProvider ---

    def banks(self, country: str) -> list[Bank]:
        found = self._call("GET", "/aspsps", params={"country": country, "psu_type": "personal"})
        return [
            Bank(
                name=bank["name"],
                country=bank["country"],
                max_consent=timedelta(seconds=bank["maximum_consent_validity"]),
            )
            for bank in found["aspsps"]
        ]

    def start_consent(
        self, bank: Bank, expires_at: datetime, state: str, redirect_url: str, language: str
    ) -> str:
        body = {
            "access": {"valid_until": expires_at.isoformat()},
            "aspsp": {"name": bank.name, "country": bank.country},
            "state": state,
            "redirect_url": redirect_url,
            "psu_type": "personal",
            "language": language,
        }
        return self._call("POST", "/auth", json=body)["url"]

    def finish_consent(self, code: str) -> BankSession:
        session = self._call("POST", "/sessions", json={"code": code})
        return BankSession(
            session_id=session["session_id"],
            expires_at=datetime.fromisoformat(session["access"]["valid_until"]),
            accounts=[_account(a) for a in session["accounts"] if a.get("uid")],
        )

    def close_consent(self, session_id: str) -> None:
        self._call("DELETE", f"/sessions/{session_id}")

    def balance_cents(self, uid: str, psu: Mapping[str, str] | None = None) -> int | None:
        balances = {
            b["balance_type"]: b["balance_amount"]
            for b in self._call("GET", f"/accounts/{uid}/balances", psu=psu)["balances"]
            if b["balance_amount"]["currency"] == "EUR"
        }
        amount = next((balances[kind] for kind in _BALANCE_ORDER if kind in balances), None)
        return _cents(amount["amount"]) if amount else None

    def transactions(
        self, uid: str, since: date | None, psu: Mapping[str, str] | None = None
    ) -> list[IncomingTransaction]:
        params = {"date_from": since.isoformat()} if since else {"strategy": "longest"}
        result: list[Entry] = []
        for _ in range(_MAX_PAGES):
            page = self._call("GET", f"/accounts/{uid}/transactions", params=params, psu=psu)
            result += [
                Entry(_transaction(t), t["transaction_amount"]["currency"])
                for t in page["transactions"]
                if t["status"] == "BOOK"  # pending ones still change
            ]
            if not page.get("continuation_key"):
                rows, left_out = in_euros(result)
                if left_out:
                    log.warning("%s transactions had no amount in euros", left_out)
                return rows
            if not page["transactions"]:
                self._sleep(1)  # an empty page with a key means: not ready yet
            params = {**params, "continuation_key": page["continuation_key"]}
        raise BankError("too_many_pages")

    # --- HTTP ---

    def _call(
        self, method: str, path: str, psu: Mapping[str, str] | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token()}", **(psu or {})}
        try:
            response = self._http.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as error:
            raise BankError("unreachable") from error
        try:
            data = response.json()
        except json.JSONDecodeError:
            raise BankError(f"http_{response.status_code}") from None
        if response.is_success:
            return data
        code = data.get("error") or f"http_{response.status_code}"
        if psu and code == "PSU_HEADER_NOT_PROVIDED":
            # This bank wants headers we do not have. None at all is allowed too.
            return self._call(method, path, **kwargs)
        raise BankError(str(code), consent_ended=code in _CONSENT_ENDED)

    def _token(self) -> str:
        now = int(time.time())
        claims = {
            "iss": "enablebanking.com",
            "aud": "api.enablebanking.com",
            "iat": now,
            "exp": now + _TOKEN_SECONDS,
        }
        return jwt.encode(claims, self._key, algorithm="RS256", headers={"kid": self._app_id})


def _cents(amount: str) -> int:
    cents = Decimal(amount) * 100
    if cents != cents.to_integral_value():
        raise BankError("fractional_cents")
    return int(cents)


def _account(data: dict[str, Any]) -> BankAccount:
    iban = (data.get("account_id") or {}).get("iban")
    return BankAccount(
        uid=data["uid"],
        stable_id=data["identification_hash"],
        iban=iban,
        account_type=_ACCOUNT_TYPES.get(data["cash_account_type"], AccountType.PERSONAL),
        # Not `name`: that is the holder's own name.
        label=" ".join(
            filter(None, (data.get("product") or data.get("details"), iban and iban[-4:]))
        ),
    )


def _transaction(data: dict[str, Any]) -> IncomingTransaction:
    incoming = data["credit_debit_indicator"] == "CRDT"
    side = "debtor" if incoming else "creditor"
    paid = data["transaction_amount"]
    # Other currencies can have three decimals; those amounts are only shown, not counted.
    cents = (
        _cents(paid["amount"])
        if paid["currency"] == "EUR"
        else round(Decimal(paid["amount"]) * 100)
    )
    amount = abs(cents)
    lines = [line for line in data.get("remittance_information") or [] if line]
    booked_on = data.get("booking_date") or data.get("value_date") or data.get("transaction_date")
    if not booked_on:
        raise BankError("transaction_without_date")
    return IncomingTransaction(
        booked_on=date.fromisoformat(booked_on),
        amount_cents=amount if incoming else -amount,
        counterparty_name=(data.get(side) or {}).get("name") or (lines[0] if lines else ""),
        counterparty_iban=(data.get(f"{side}_account") or {}).get("iban"),
        description=" ".join(lines),
        reference=data.get("entry_reference"),
    )
