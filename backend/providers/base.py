"""What the app needs from a bank aggregator. Swap vendors by implementing BankProvider."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from backend.enums import AccountType
from backend.services.ingest import IncomingTransaction


class BankError(Exception):
    def __init__(self, code: str, consent_ended: bool = False):
        super().__init__(code)
        self.code = code
        self.consent_ended = consent_ended


@dataclass(frozen=True)
class Bank:
    name: str
    country: str
    max_consent: timedelta


@dataclass(frozen=True)
class BankAccount:
    uid: str  # valid for this consent only
    stable_id: str  # the same after every renewal
    iban: str | None
    account_type: AccountType
    label: str


@dataclass(frozen=True)
class BankSession:
    session_id: str
    expires_at: datetime
    accounts: list[BankAccount]


class BankProvider(Protocol):
    name: str

    def banks(self, country: str) -> list[Bank]: ...

    def start_consent(
        self, bank: Bank, expires_at: datetime, state: str, redirect_url: str, language: str
    ) -> str:
        """Returns the address where the user gives consent."""

    def finish_consent(self, code: str) -> BankSession: ...

    def close_consent(self, session_id: str) -> None: ...

    def balance_cents(self, uid: str, psu: Mapping[str, str] | None = None) -> int | None: ...

    def transactions(
        self, uid: str, since: date | None, psu: Mapping[str, str] | None = None
    ) -> list[IncomingTransaction]:
        """Booked transactions; everything the bank has when `since` is None.

        `psu` identifies a user who is waiting for the result. Banks limit how often an
        app may fetch without one.
        """
