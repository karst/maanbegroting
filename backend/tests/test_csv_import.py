from datetime import date

import pytest

from backend.enums import AccountType
from backend.services.csv_import import CsvError, read_csv
from backend.tests.factories import account

ING = """"Datum";"Naam / Omschrijving";"Rekening";"Tegenrekening";"Code";"Af Bij";"Bedrag (EUR)";"Mutatiesoort";"Mededelingen";"Saldo na mutatie";"Tag"
"20260305";"Buurtsuper";"NL00TEST0000000001";"";"BA";"Af";"12,34";"Betaalautomaat";"Pasvolgnr: 001";"100,00";""
"20260324";"Werkgever";"NL00TEST0000000001";"NL00WERK0000000001";"OV";"Bij";"2.650,00";"Overschrijving";"Salaris maart";"2750,00";""
"""

ING_SAVINGS = """"Datum";"Omschrijving";"Rekening";"Rekening naam";"Tegenrekening";"Af Bij";"Bedrag";"Valuta";"Mutatiesoort";"Mededelingen";"Saldo na mutatie"
"2026-03-25";"Van betaalrekening";"H 123-45678";"Sparen";"NL00TEST0000000001";"Bij";"200,00";"EUR";"Inleg";"";"3700,00"
"""

PAYPAL = """"Datum","Tijd","Tijdzone","Naam","Type","Status","Valuta","Bruto","Kosten","Net","Transactiereferentie"
"02/03/2026","10:00:00","CET","Webshop","Express Checkout-betaling","Voltooid","EUR","-12,99","0,00","-12,99","A1"
"02/03/2026","10:00:00","CET","","Bankstorting naar PayPal-rekening","Voltooid","EUR","12,99","0,00","12,99","A2"
"03/03/2026","10:00:00","CET","Webshop","Autorisatie","In behandeling","EUR","-5,00","0,00","-5,00","A3"
"04/03/2026","10:00:00","CET","US shop","Betaling","Voltooid","USD","-7,00","0,00","-7,00","A4"
"""


@pytest.fixture
def checking(session):
    return account(session, iban="NL00TEST0000000001")


def test_reads_an_ing_export(checking):
    groceries, salary = read_csv(ING.encode("utf-8-sig"), checking).rows
    assert (groceries.booked_on, groceries.amount_cents) == (date(2026, 3, 5), -1234)
    assert (salary.amount_cents, salary.counterparty_iban) == (265000, "NL00WERK0000000001")
    assert "Salaris maart" in salary.description
    assert groceries.counterparty_name == "Buurtsuper"


def test_reads_the_older_comma_separated_ing_export(checking):
    assert len(read_csv(ING.replace('";"', '","').encode(), checking).rows) == 2


@pytest.mark.parametrize("alias", ["H 123-45678", "H12345678"])
def test_reads_an_ing_savings_export(session, alias):
    savings = account(
        session, AccountType.SAVINGS, iban="NL00TEST0000000009", match_aliases=[alias]
    )
    (row,) = read_csv(ING_SAVINGS.encode(), savings).rows
    assert row.amount_cents == 20000


def test_paypal_keeps_only_completed_euro_rows_and_reports_the_rest(session):
    result = read_csv(PAYPAL.encode(), account(session, AccountType.PAYPAL))
    assert [r.amount_cents for r in result.rows] == [-1299, 1299]
    assert "Bankstorting" in result.rows[1].description
    assert result.ignored == 2


def test_export_of_another_account_is_refused(session):
    with pytest.raises(CsvError, match="other_account"):
        read_csv(ING.encode(), account(session, iban="NL00TEST0000000099"))


def test_unknown_columns_ask_for_a_mapping_and_then_work(checking):
    data = b"When,Who,Sum\n2026-03-05,Shop,-1.50\n"
    with pytest.raises(CsvError, match="mapping_needed") as error:
        read_csv(data, checking)
    assert error.value.columns == ["When", "Who", "Sum"]
    (row,) = read_csv(data, checking, {"date": "When", "name": "Who", "amount": "Sum"}).rows
    assert (row.amount_cents, row.counterparty_name) == (-150, "Shop")


@pytest.mark.parametrize("bad", ["20261399", "12,3x"])
def test_a_broken_line_stops_the_import_and_is_named(checking, bad):
    text = ING.replace("20260324", bad) if bad.startswith("2") else ING.replace("2.650,00", bad)
    with pytest.raises(CsvError, match="line 3"):
        read_csv(text.encode(), checking)
