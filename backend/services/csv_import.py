"""Reads bank exports: ING (current and savings accounts), PayPal, or any mapped CSV."""

import csv
import io
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime

from backend.enums import AccountType
from backend.models import Account
from backend.money import parse_cents
from backend.services.currency import Entry, in_euros
from backend.services.ingest import IncomingTransaction
from backend.services.matcher import account_number

# Our field -> column names it is known by, in order of preference.
_KNOWN_COLUMNS = {
    "date": ["datum", "date", "boekdatum"],
    "amount": ["bedrag (eur)", "net", "netto", "bruto", "gross", "bedrag", "amount"],
    "direction": ["af bij", "debit/credit"],
    "name": ["naam / omschrijving", "naam", "name", "tegenpartij"],
    "iban": ["tegenrekening", "counterparty"],
    "description": ["mededelingen", "notifications", "omschrijving", "description"],
    "type": ["mutatiesoort", "transaction type", "type"],
    "own_account": ["rekening", "account"],
    "status": ["status"],
    "currency": ["valuta", "currency"],
    "number": ["transactiereferentie", "transaction id"],
    "parent": ["reference txn id", "referentie transactiereferentie"],
}
MAPPABLE = ("date", "amount", "direction", "name", "iban", "description")
_DATE_FORMATS = ("%Y%m%d", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y")
_OUTGOING, _INCOMING = {"af", "debit", "d"}, {"bij", "credit", "c"}
_COMPLETED = {"voltooid", "completed"}
# Money that PayPal only reserves. The purchase itself is a line of its own.
_RESERVED = re.compile(r"autorisatie|authori[sz]ation|account hold", re.I)


class CsvError(ValueError):
    def __init__(self, code: str, columns: list[str] | None = None):
        super().__init__(code)
        self.columns = columns


@dataclass
class CsvResult:
    rows: list[IncomingTransaction] = field(default_factory=list)
    ignored: int = 0  # pending, no amount in euros, or another account in the same file


def read_csv(data: bytes, account: Account, mapping: Mapping[str, str] | None = None) -> CsvResult:
    """All or nothing: one unreadable line stops the import, so no gaps go unnoticed."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    first_line = text.split("\n", 1)[0]
    delimiter = max(";,\t", key=first_line.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = [h for h in reader.fieldnames or [] if h]

    columns = _find_columns(headers, mapping)
    if "date" not in columns or "amount" not in columns:
        raise CsvError("mapping_needed", headers)

    result, other_accounts = CsvResult(), 0
    entries: list[Entry] = []
    for record in reader:

        def value(name: str, record=record) -> str:
            return (record.get(columns.get(name, "")) or "").strip()

        if not any(record.values()):
            continue
        if not _is_own_account(value("own_account"), account):
            other_accounts += 1
            continue
        status, currency = value("status").casefold(), value("currency").upper()
        reserved = account.account_type == AccountType.PAYPAL and _RESERVED.search(value("type"))
        if status and status not in _COMPLETED or reserved:
            result.ignored += 1
            continue
        try:
            row = IncomingTransaction(
                booked_on=_parse_date(value("date")),
                amount_cents=_signed(value("amount"), value("direction")),
                counterparty_name=value("name"),
                counterparty_iban=value("iban") or None,
                description=" ".join(filter(None, (value("type"), value("description")))),
            )
        except ValueError as error:
            raise CsvError(f"line {reader.line_num}: {error}") from None
        entries.append(Entry(row, currency or "EUR", value("number"), value("parent")))
    result.rows, foreign = in_euros(entries)
    result.ignored += foreign
    if other_accounts and not result.rows:
        raise CsvError("other_account")
    result.ignored += other_accounts
    return result


def _find_columns(headers: list[str], mapping: Mapping[str, str] | None) -> dict[str, str]:
    if mapping:
        return {name: header for name, header in mapping.items() if header in headers}
    by_name = {header.strip().casefold(): header for header in headers}
    columns = {}
    for name, candidates in _KNOWN_COLUMNS.items():
        if header := next((by_name[c] for c in candidates if c in by_name), None):
            columns[name] = header
    return columns


def _is_own_account(value: str, account: Account) -> bool:
    known = [account.iban, *account.match_aliases]
    identifiers = {account_number(k) for k in known if k}
    return not value or not identifiers or account_number(value) in identifiers


def _parse_date(text: str) -> date:
    for pattern in _DATE_FORMATS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    raise ValueError(f"not a date: {text!r}")


def _signed(amount: str, direction: str) -> int:
    cents, side = parse_cents(amount), direction.casefold()
    if side in _OUTGOING:
        return -abs(cents)
    if side in _INCOMING:
        return abs(cents)
    if side:
        raise ValueError(f"unknown direction: {direction!r}")
    return cents
