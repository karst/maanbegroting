from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import AccountType, LinkRole, LinkStatus, TransferKind
from backend.models import Account, CardStatement, Category, Transaction, TransferLink
from backend.services.credit_card import (
    StatementError,
    add_statement,
    card_month,
    charge_after,
    parse_statement,
)
from backend.services.ingest import IncomingTransaction, Source, ingest
from backend.services.insights import safe_to_spend
from backend.tests.card_statement import CURRENT, FEE, FINAL
from backend.tests.factories import account, tx
from backend.tests.test_doc_parser import make_pdf

TODAY = date(2026, 3, 10)
DEBIT = "Incasso ING creditcard Accountnr 900011112222 Periode februari 2026"


@pytest.fixture
def bank(seeded):
    return account(seeded)


def pay_card(session, bank, day="2026-03-05", cents=-107000):
    return tx(session, bank, day, cents, "Incasso ING creditcard", description=DEBIT)


def add(session, text, today=TODAY):
    return add_statement(session, parse_statement(text), today, "My card")


def card_rows(session):
    query = select(Transaction).join(Transaction.account)
    rows = session.scalars(query.where(Account.account_type == AccountType.CREDIT_CARD))
    return sorted((t.booked_on.isoformat(), t.counterparty_name, t.amount_cents) for t in rows)


PURCHASES = [
    ("2026-02-07", "DEMOSHOP PARIS", 500),
    ("2026-02-08", "KAARTBIJDRAGE", -3000),
    ("2026-02-15", "DEMO TOOLS", -4500),
    ("2026-02-20", "VOORBEELD FIETSEN UTRECHT", -100000),
]
REPAID = ("2026-03-03", "AFLOSSING", 107000)


# --- Reading ---


def test_reads_the_period_the_charge_and_each_purchase():
    s = parse_statement(FINAL)
    assert (s.agreement, s.period_start, s.period_end) == (
        "900011112222",
        date(2026, 2, 4),
        date(2026, 3, 3),
    )
    assert (s.charged_on, s.charged_cents, s.is_final) == (date(2026, 3, 5), 107000, True)
    assert sorted((e.booked_on.isoformat(), e.name, e.amount_cents) for e in s.entries) == [
        *PURCHASES,
        REPAID,
    ]
    assert [e.is_repayment for e in s.entries].count(True) == 1


def test_details_stay_in_the_description_without_the_card_number():
    abroad = next(e for e in parse_statement(FINAL).entries if e.name == "DEMO TOOLS")
    assert "PAYPAL *DEMO TOOLS" in abroad.description
    assert "50,00 USD" in abroad.description and "14-02-2026" in abroad.description
    assert "1111" not in abroad.description


def test_a_running_overview_is_not_final():
    s = parse_statement(CURRENT)
    assert (s.is_final, s.charged_on, len(s.entries)) == (False, None, 3)


def test_refuses_another_document_and_a_statement_with_a_missing_line():
    with pytest.raises(StatementError, match="not_a_card_statement"):
        parse_statement("Brood 2,50\nTotaal 2,50")
    with pytest.raises(StatementError, match="statement_incomplete"):
        parse_statement(FINAL.replace(FEE, ""))


# --- Adding ---


def test_purchases_replace_the_charge_in_the_budget(seeded, bank):
    debit = pay_card(seeded, bank)
    assert safe_to_spend(seeded, TODAY)["spent_cents"] == 107000
    result = add(seeded, FINAL)
    assert result.settlement is debit
    assert card_rows(seeded) == [*PURCHASES, REPAID]
    assert debit.is_internal_transfer
    march = safe_to_spend(seeded, TODAY)
    assert (march["spent_cents"], march["received_cents"]) == (0, 0)
    (link,) = seeded.scalars(select(TransferLink)).all()
    assert (link.kind, link.status) == (TransferKind.CREDIT_CARD, LinkStatus.CONFIRMED)
    roles = [m.role for m in link.members]
    assert (roles.count(LinkRole.COVERED), roles.count(LinkRole.INCOMING)) == (4, 1)


def test_a_card_account_is_made_once(seeded, bank):
    add(seeded, CURRENT)
    add(seeded, FINAL)
    (card,) = seeded.scalars(
        select(Account).where(Account.account_type == AccountType.CREDIT_CARD)
    ).all()
    assert (card.name, card.match_aliases) == ("My card", ["900011112222"])


def test_an_existing_card_account_is_used(seeded, bank):
    card = account(seeded, AccountType.CREDIT_CARD, name="Own name")
    assert add(seeded, FINAL).card is card
    assert card.match_aliases == ["900011112222"]


def test_the_same_statement_twice_adds_nothing(seeded, bank):
    pay_card(seeded, bank)
    add(seeded, FINAL)
    assert add(seeded, FINAL).added == 0
    assert card_rows(seeded) == [*PURCHASES, REPAID]
    assert len(seeded.scalars(select(TransferLink)).all()) == 1


def test_the_final_statement_corrects_a_running_overview_and_keeps_choices(seeded, bank):
    # Reserved on the 14th in the overview, booked on the 15th; another was cancelled.
    early = CURRENT.replace("15-02-2026 PAYPAL", "14-02-2026 PAYPAL")
    early = early.replace("75,00", "95,00") + "16-02-2026 CANCELLED LTD Betaling -20,00\n"
    add(seeded, early)
    tools = seeded.scalar(select(Transaction).where(Transaction.counterparty_name == "DEMO TOOLS"))
    tools.category_id = seeded.scalar(select(Category.id).where(Category.key == "gaming"))
    tools.user_note = "For work"
    result = add(seeded, FINAL)
    assert (result.added, result.removed) == (2, 1)
    assert card_rows(seeded) == [*PURCHASES, REPAID]
    assert tools.booked_on == date(2026, 2, 15)
    assert (tools.user_note, tools.category_id is not None) == ("For work", True)


def test_equal_purchases_on_one_day_are_all_kept(seeded, bank):
    add(seeded, CURRENT.replace("75,00", "105,00").replace(FEE, FEE + FEE))
    assert sum(name == "KAARTBIJDRAGE" for _, name, _ in card_rows(seeded)) == 2


def test_a_charge_that_comes_later_is_linked_when_it_arrives(seeded, bank):
    assert add(seeded, FINAL, date(2026, 3, 4)).settlement is None
    row = IncomingTransaction(
        date(2026, 3, 5), -107000, "Incasso ING creditcard", description=DEBIT
    )
    ingest(seeded, bank, [row], Source.BANK)
    debit = seeded.scalar(select(Transaction).where(Transaction.account_id == bank.id))
    assert debit.is_internal_transfer


def test_the_charge_of_another_month_is_not_linked(seeded, bank):
    other = pay_card(seeded, bank, "2026-04-07", -20000)
    assert add(seeded, FINAL).settlement is None
    assert not other.is_internal_transfer


def test_unlinking_does_not_turn_the_repayment_into_income(seeded, bank):
    from backend.services.matcher import unlink

    pay_card(seeded, bank)
    add(seeded, FINAL)
    unlink(seeded, seeded.scalar(select(TransferLink)))
    march = safe_to_spend(seeded, TODAY)
    assert (march["received_cents"], march["spent_cents"]) == (0, 107000)


# --- Asking for it ---


def test_every_charge_without_its_statement_is_asked_for(seeded, bank):
    debit = pay_card(seeded, bank)
    month = card_month(seeded, "2026-03", TODAY)
    (ask,) = month.settlements
    assert (ask.transaction, ask.has_statement) == (debit, False)
    assert (ask.period_start, ask.period_end) == (date(2026, 2, 4), date(2026, 3, 3))
    add(seeded, CURRENT)  # not enough: the final one is still needed
    assert not card_month(seeded, "2026-03", TODAY).settlements[0].has_statement
    add(seeded, FINAL)
    assert card_month(seeded, "2026-03", TODAY).settlements[0].has_statement
    assert card_month(seeded, "2026-02", TODAY).settlements == []


def test_nothing_is_asked_without_a_credit_card(seeded, bank):
    tx(seeded, bank, "2026-03-05", -5000, "Shop", description="paid by creditcard")
    month = card_month(seeded, "2026-03", TODAY)
    assert (month.settlements, month.current) == ([], None)


def test_the_running_period_shows_what_was_spent_so_far(seeded, bank):
    pay_card(seeded, bank, "2026-02-05", -1000)
    today = date(2026, 2, 17)
    before = card_month(seeded, "2026-02", today).current
    assert (before.period_start, before.period_end, before.seen_until, before.spent_cents) == (
        date(2026, 2, 4),
        date(2026, 3, 3),
        None,
        0,
    )
    add(seeded, CURRENT, today)
    now = card_month(seeded, "2026-02", today).current
    assert (now.seen_until, now.spent_cents, now.purchases) == (date(2026, 2, 16), 7000, 3)
    assert now.charge_on == date(2026, 3, 5)
    assert card_month(seeded, "2026-01", today).current is None
    # A new period starts empty.
    later = card_month(seeded, "2026-03", TODAY).current
    assert (later.period_start, later.seen_until, later.spent_cents) == (
        date(2026, 3, 4),
        None,
        0,
    )


@pytest.mark.parametrize(
    ("month", "expected"),
    [
        (date(2026, 11, 1), date(2026, 11, 5)),
        (date(2026, 12, 1), date(2026, 12, 7)),  # the 5th is a Saturday
        (date(2026, 4, 1), date(2026, 4, 7)),  # Easter Sunday, then Easter Monday
        (date(2027, 1, 1), date(2027, 1, 5)),
    ],
)
def test_the_charge_moves_past_weekends_and_bank_holidays(month, expected):
    assert charge_after(month, 5) == expected


def test_only_the_last_overview_is_remembered(seeded, bank):
    add(seeded, CURRENT)
    add(seeded, CURRENT)
    assert len(seeded.scalars(select(CardStatement)).all()) == 1
    add(seeded, FINAL)
    (row,) = seeded.scalars(select(CardStatement)).all()
    assert row.is_final


# --- Over HTTP ---


def upload(client, path, url="/api/card/statements"):
    with path.open("rb") as file:
        return client.post(url, files={"file": (path.name, file)})


def test_a_statement_is_shown_first_and_added_after_that(client, db, tmp_path):
    debit = pay_card(db, account(db))
    shop = tx(db, debit.account, "2026-03-06", -500, "Shop")
    db.commit()
    make_pdf(tmp_path / "statement.pdf", FINAL.replace("€", ""))
    (ask,) = client.get("/api/card?period=2026-03").json()["settlements"]
    assert (ask["has_statement"], ask["transaction"]["is_card_charge"]) == (False, True)

    shown = upload(client, tmp_path / "statement.pdf", "/api/card/statements/read").json()
    assert (shown["spent_cents"], len(shown["purchases"])) == (107000, 4)
    assert shown["settlement"]["id"] == debit.id
    assert client.get("/api/transactions").json()["total"] == 2

    added = upload(client, tmp_path / "statement.pdf")
    assert (added.status_code, added.json()) == (201, {"added": 5, "removed": 0, "linked": True})
    assert client.get("/api/card?period=2026-03").json()["settlements"][0]["has_statement"]
    fee = client.get("/api/transactions?search=KAARTBIJDRAGE").json()["items"][0]
    assert fee["category_key"] == "bank_costs"

    # The place for receipts sends people the right way, and keeps nothing.
    receipt = upload(client, tmp_path / "statement.pdf", f"/api/transactions/{shop.id}/receipt")
    assert (receipt.status_code, receipt.json()["detail"]) == (422, "is_card_statement")
    assert client.get(f"/api/transactions/{shop.id}/receipt").status_code == 404


def test_other_files_are_refused(client, tmp_path):
    make_pdf(tmp_path / "letter.pdf", "Dear reader")
    (tmp_path / "broken.pdf").write_bytes(b"no pdf")
    (tmp_path / "sheet.xlsx").write_bytes(b"x")
    results = {
        name: upload(client, tmp_path / name).json()["detail"]
        for name in ("letter.pdf", "broken.pdf", "sheet.xlsx")
    }
    assert results == {
        "letter.pdf": "not_a_card_statement",
        "broken.pdf": "unreadable_file",
        "sheet.xlsx": "unsupported_file_type",
    }


# --- A period that was already added ---


def test_a_statement_is_compared_with_the_one_already_there(seeded, bank):
    from backend.services.credit_card import compare

    final = parse_statement(FINAL)
    assert compare(seeded, final).status == "new"
    add(seeded, CURRENT)
    assert compare(seeded, final).status == "new"  # an overview is there to be replaced
    add(seeded, FINAL)
    assert compare(seeded, final).status == "same"
    assert compare(seeded, parse_statement(CURRENT)).status == "same"  # nothing to learn

    other = parse_statement(FINAL.replace("VOORBEELD FIETSEN", "ANDERE FIETSEN"))
    result = compare(seeded, other)
    assert result.status == "different"
    assert [e.name for e in result.only_in_file] == ["ANDERE FIETSEN UTRECHT"]
    assert [t.counterparty_name for t in result.only_in_app] == ["VOORBEELD FIETSEN UTRECHT"]


def test_a_different_statement_only_replaces_after_a_yes(client, db, tmp_path):
    make_pdf(tmp_path / "first.pdf", FINAL.replace("€", ""))
    changed = FINAL.replace("€", "").replace("VOORBEELD FIETSEN", "ANDERE FIETSEN")
    make_pdf(tmp_path / "second.pdf", changed)
    assert upload(client, tmp_path / "first.pdf").status_code == 201
    again = upload(client, tmp_path / "first.pdf")
    assert again.json() == {"added": 0, "removed": 0, "linked": False}

    shown = upload(client, tmp_path / "second.pdf", "/api/card/statements/read").json()
    assert shown["compared"] == "different"
    assert [e["name"] for e in shown["only_in_file"]] == ["ANDERE FIETSEN UTRECHT"]
    assert [e["name"] for e in shown["only_in_app"]] == ["VOORBEELD FIETSEN UTRECHT"]
    refused = upload(client, tmp_path / "second.pdf")
    assert (refused.status_code, refused.json()["detail"]) == (409, "statement_differs")
    replaced = upload(client, tmp_path / "second.pdf", "/api/card/statements?replace=true")
    assert replaced.json() == {"added": 1, "removed": 1, "linked": False}


def test_an_old_overview_does_not_touch_a_final_statement(client, db, tmp_path):
    make_pdf(tmp_path / "final.pdf", FINAL.replace("€", ""))
    make_pdf(tmp_path / "current.pdf", CURRENT)
    upload(client, tmp_path / "final.pdf")
    assert upload(client, tmp_path / "current.pdf").json()["added"] == 0
    assert [row.is_final for row in db.scalars(select(CardStatement))] == [True]


def test_statements_can_be_added_in_any_order(seeded, bank):
    january = (
        FINAL.replace("-02-2026", "-01-2026")
        .replace("-03-2026", "-02-2026")
        .replace("Op 05-02-2026", "Op 05-02-2026")
    )
    first, second = pay_card(seeded, bank, "2026-02-05"), pay_card(seeded, bank)
    add(seeded, FINAL)
    add(seeded, january)
    assert first.is_internal_transfer and second.is_internal_transfer
    assert len(card_rows(seeded)) == 10
