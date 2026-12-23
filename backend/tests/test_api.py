"""The API as the frontend uses it: logged in, over HTTP, against a real database."""

import io
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from backend.enums import AccountType, LinkStatus, TransferKind
from backend.models import Category, Transaction, TransferLink
from backend.services.matcher import link_manually, run_matcher
from backend.tests.factories import account, tx
from backend.tests.test_csv_import import ING
from backend.tests.test_doc_parser import PAYSLIP, RECEIPT, make_pdf


@pytest.fixture
def acc(db):
    row = account(db, iban="NL00TEST0000000001")
    db.commit()
    return row


@pytest.fixture
def groceries(db, acc):
    row = tx(db, acc, "2026-03-14", -1154, "Buurtsuper")
    db.commit()
    return row


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json() if response.content else None


# --- Accounts ---


def test_account_lifecycle(client):
    body = {
        "name": "Samen",
        "account_type": "joint",
        "budget_scope": "shared",
        "tracking_mode": "csv_only",
        "iban": "nl00 test 0000 0000 07",
        "opening_balance_cents": 1000,
    }
    created = ok(client.post("/api/accounts", json=body), 201)
    assert (created["iban"], created["balance_cents"]) == ("NL00TEST0000000007", 1000)
    url = f"/api/accounts/{created['id']}"
    ok(client.patch(url, json={"name": "Huis", "match_aliases": ["H 1"]}))
    (listed,) = ok(client.get("/api/accounts"))
    assert (listed["name"], listed["match_aliases"], listed["account_type"]) == (
        "Huis",
        ["H 1"],
        "joint",
    )
    assert client.post("/api/accounts", json=body).status_code == 409
    ok(client.delete(url))
    assert ok(client.get("/api/accounts")) == []


def test_reconcile_updates_the_balance(client, db):
    savings = account(db, AccountType.SAVINGS, tracking_mode="shadow_ledger")
    db.commit()
    url = f"/api/accounts/{savings.id}/reconciliations"
    body = {"actual_balance_cents": 5010, "reconciled_at": "2026-03-01", "diff_kind": "interest"}
    assert ok(client.post(url, json=body), 201)["diff_cents"] == 5010
    assert ok(client.get("/api/accounts"))[0]["balance_cents"] == 5010
    assert len(ok(client.get(url))) == 1
    assert client.post(url, json={**body, "reconciled_at": "2026-02-01"}).status_code == 409


# --- Import ---


def upload(client, acc, data, **form):
    return client.post(
        f"/api/accounts/{acc.id}/import", files={"file": ("export.csv", data)}, data=form
    )


def test_csv_upload_twice(client, acc):
    assert ok(upload(client, acc, ING.encode())) == {"added": 2, "skipped": 0, "ignored": 0}
    assert ok(upload(client, acc, ING.encode()))["added"] == 0


def test_csv_with_unknown_columns_returns_them_for_mapping(client, acc):
    data = b"When,Sum\n2026-03-05,-1.50\n"
    response = upload(client, acc, data)
    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "mapping_needed", "columns": ["When", "Sum"]}
    mapping = '{"date": "When", "amount": "Sum"}'
    assert ok(upload(client, acc, data, mapping=mapping))["added"] == 1


def test_oversized_upload_is_refused(client, acc):
    assert upload(client, acc, b"x" * (10 * 1024 * 1024 + 1)).status_code == 413


# --- Transactions ---


def test_transaction_filters_and_paging(client, db, acc):
    joint = account(db, AccountType.JOINT, budget_scope="shared")
    tx(db, acc, "2026-03-01", -100, "Bakker")
    tx(db, acc, "2026-04-01", -200, "Slager", description="100% vlees")
    tx(db, joint, "2026-03-15", -300, "Bakker")
    db.commit()

    def amounts(query):
        return [t["amount_cents"] for t in ok(client.get(f"/api/transactions?{query}"))["items"]]

    assert amounts("") == [-200, -300, -100]
    assert amounts("period=2026-03") == [-300, -100]
    assert amounts("account_type=joint") == [-300]
    assert amounts("search=bakk") == [-300, -100]
    assert amounts("search=100%25") == [-200]
    assert amounts("amount_cents=-300") == [-300]
    page = ok(client.get("/api/transactions?limit=2&offset=2"))
    assert (page["total"], len(page["items"])) == (3, 1)


def test_labelling_similar_transactions_makes_a_rule(client, db, acc, groceries):
    other = tx(db, acc, "2026-03-20", -900, "BUURTSUPER B.V.")
    unrelated = tx(db, acc, "2026-03-20", -900, "Kapper")
    category = db.scalar(select(Category).where(Category.key == "groceries"))
    db.commit()
    body = {"category_id": category.id, "user_note": "weekend", "apply_to_similar": True}
    changed = ok(client.patch(f"/api/transactions/{groceries.id}", json=body))
    assert (changed["category_key"], changed["essentiality"]) == ("groceries", "essential")
    assert changed["user_note"] == "weekend"
    db.expire_all()
    assert other.category_id == category.id
    assert unrelated.category_id is None
    (rule,) = ok(client.get("/api/rules"))
    assert rule["pattern"] == "buurtsuper"
    ok(client.delete(f"/api/rules/{rule['id']}"))
    assert ok(client.get("/api/rules")) == []


def test_essentiality_label_removes_it_from_the_inbox(client, db, acc):
    row = tx(db, acc, date.today().isoformat(), -900, "Kapper")
    db.commit()
    assert len(ok(client.get("/api/inbox"))["transactions"]) == 1
    ok(client.patch(f"/api/transactions/{row.id}", json={"essentiality": "flexible"}))
    assert ok(client.get("/api/inbox"))["transactions"] == []


def test_unknown_category_and_transaction(client, groceries):
    url = f"/api/transactions/{groceries.id}"
    assert client.patch(url, json={"category_id": 9999}).status_code == 404
    assert client.patch("/api/transactions/9999", json={}).status_code == 404


def test_broken_regex_rule_is_refused(client, db):
    category = db.scalar(select(Category))
    body = {
        "match_field": "counterparty",
        "match_type": "regex",
        "pattern": "(",
        "category_id": category.id,
    }
    assert client.post("/api/rules", json=body).status_code == 422


# --- Receipts and payslips ---


def pdf_bytes(tmp_path, text):
    make_pdf(tmp_path / "x.pdf", text)
    return (tmp_path / "x.pdf").read_bytes()


def test_receipt_upload_review_and_confirm(client, groceries, tmp_path, settings):
    url = f"/api/transactions/{groceries.id}/receipt"
    data = pdf_bytes(tmp_path, RECEIPT)
    parsed = ok(client.post(url, files={"file": ("bon.pdf", data)}), 201)
    assert parsed["parse_status"] == "needs_review"
    assert (len(parsed["items"]), parsed["difference_cents"]) == (5, 0)

    items = parsed["items"][:-1]
    confirmed = ok(client.put(url, json={"items": items}))
    assert (confirmed["parse_status"], confirmed["difference_cents"]) == ("confirmed", -15)
    assert ok(client.get(url)) == confirmed
    assert client.get(f"{url}/file").content == data

    # A new upload replaces the old file; deleting removes it from disk.
    ok(client.post(url, files={"file": ("bon.pdf", data)}), 201)
    assert len(list(settings.uploads_dir.iterdir())) == 1
    ok(client.delete(url))
    assert client.get(url).status_code == 404
    assert list(settings.uploads_dir.iterdir()) == []


def test_receipt_can_be_typed_in_without_a_file(client, groceries):
    url = f"/api/transactions/{groceries.id}/receipt"
    items = [{"item_name": "Brood", "line_total_cents": 1200, "discount_cents": 46}]
    assert ok(client.put(url, json={"items": items}))["difference_cents"] == 0
    assert client.get(f"{url}/file").status_code == 404


def test_unreadable_photo_is_kept_so_the_lines_can_be_typed_in(client, groceries):
    url = f"/api/transactions/{groceries.id}/receipt"
    saved = ok(client.post(url, files={"file": ("bon.jpg", b"broken")}), 201)
    assert (saved["parse_status"], saved["items"]) == ("failed", [])


@pytest.mark.parametrize("name", ["bon.exe", "bon.html", "bon"])
def test_other_file_types_are_refused(client, groceries, settings, name):
    url = f"/api/transactions/{groceries.id}/receipt"
    assert client.post(url, files={"file": (name, b"x")}).status_code == 415
    assert list(settings.uploads_dir.iterdir()) == []


def test_payslip_fields_can_be_corrected(client, db, acc, tmp_path):
    salary = tx(db, acc, "2026-03-24", 269550, "Werkgever")
    db.commit()
    url = f"/api/transactions/{salary.id}/payslip"
    data = pdf_bytes(tmp_path, PAYSLIP)
    parsed = ok(client.post(url, files={"file": ("s.pdf", data)}), 201)
    assert (parsed["fields"]["net_cents"], parsed["difference_cents"]) == (269550, 0)
    fields = {**parsed["fields"], "net_cents": 269000}
    assert ok(client.put(url, json=fields))["difference_cents"] == -550
    report = ok(client.get("/api/briefing?period=2026-03"))
    assert report["payslip"]["difference_cents"] == 550


def test_deleting_an_account_removes_its_files(client, acc, groceries, settings):
    url = f"/api/transactions/{groceries.id}/receipt"
    ok(client.post(url, files={"file": ("bon.jpg", b"broken")}), 201)
    ok(client.delete(f"/api/accounts/{acc.id}"))
    assert list(settings.uploads_dir.iterdir()) == []


# --- Transfers ---


def test_suggestion_can_be_accepted_and_undone(client, db, acc):
    joint = account(db, AccountType.JOINT)
    out = tx(db, acc, "2026-03-01", -5000)
    back = tx(db, joint, "2026-03-01", 5000)
    db.commit()
    ok(client.post("/api/transfers/match"))
    (link,) = ok(client.get("/api/transfers?status=suggested"))
    assert {m["transaction"]["id"] for m in link["members"]} == {out.id, back.id}
    ok(client.post(f"/api/transfers/{link['id']}/confirm"))
    db.expire_all()
    assert out.is_internal_transfer and out.transfer_account_id == joint.id
    ok(client.delete(f"/api/transfers/{link['id']}"))
    db.expire_all()
    assert not out.is_internal_transfer
    assert db.get(TransferLink, link["id"]).status == LinkStatus.REJECTED


def test_manual_link(client, db, acc):
    out, back = tx(db, acc, "2026-03-01", -5000), tx(db, acc, "2026-03-20", 5000)
    db.commit()
    body = {"kind": TransferKind.OWN_ACCOUNTS, "roles": {out.id: "outgoing", back.id: "incoming"}}
    ok(client.post("/api/transfers", json=body), 201)
    assert client.post("/api/transfers", json=body).status_code == 409


# --- Subscriptions and budget ---


def test_subscription_inbox(client, db, acc):
    for month in (1, 2, 3):
        tx(db, acc, f"2026-{month:02}-01", -1000, "StreamFlix")
    db.commit()
    ok(client.post("/api/subscriptions/detect"))
    (found,) = ok(client.get("/api/subscriptions?review_status=discovered"))
    body = {"review_status": "accepted", "tag": "paused", "price_if_reenabled_cents": 1200}
    saved = ok(client.patch(f"/api/subscriptions/{found['id']}", json=body))
    assert (saved["tag"], saved["price_if_reenabled_cents"]) == ("paused", 1200)
    assert ok(client.get("/api/subscriptions?review_status=discovered")) == []


def test_budget_edit_custom_category_and_suggestion(client, db, acc):
    groups = ok(client.get("/api/categories"))
    household = next(g for g in groups if g["key"] == "household")
    body = {"group_id": household["id"], "custom_name": "Tuin", "monthly_budget_cents": 2500}
    garden = ok(client.post("/api/categories", json=body), 201)
    last_month = (date.today().replace(day=1) - timedelta(days=1)).replace(day=1)
    tx(db, acc, last_month.isoformat(), -31000, category=db.get(Category, garden["id"]))
    db.commit()
    jars = {j["category_id"]: j for j in ok(client.get("/api/plan"))["jars"]}
    assert (jars[garden["id"]]["cents"], jars[garden["id"]]["is_chosen"]) == (2500, True)
    assert jars[garden["id"]]["suggested_cents"] == 31000
    body = {"budgets": [{"category_id": garden["id"], "monthly_budget_cents": 7000}]}
    ok(client.put("/api/budget", json=body))
    db.expire_all()
    assert db.get(Category, garden["id"]).monthly_budget_cents == 7000


def test_budget_is_changed_as_a_whole_or_not_at_all(client, db):
    category = db.scalar(select(Category))
    budgets = [
        {"category_id": category.id, "monthly_budget_cents": 7000},
        {"category_id": 9999, "monthly_budget_cents": 1},
    ]
    assert client.put("/api/budget", json={"budgets": budgets}).status_code == 404
    db.expire_all()
    assert category.monthly_budget_cents == 0


@pytest.mark.parametrize("period", ["2026-13", "2026-1", "x"])
def test_briefing_refuses_a_bad_period(client, period):
    assert client.get(f"/api/briefing?period={period}").status_code == 422


def test_dashboard_answers(client):
    result = ok(client.get("/api/dashboard"))
    assert {"safe_to_spend", "radar", "month"} <= set(result)
    assert len(ok(client.get("/api/trend?period=2026-03"))) == 6


def test_large_id_does_not_crash(client):
    assert client.get("/api/transactions/99999999999999999999/receipt").status_code in (404, 422)


def test_import_is_visible_in_transactions(client, db, acc):
    ok(
        client.post(
            f"/api/accounts/{acc.id}/import", files={"file": ("e.csv", io.BytesIO(ING.encode()))}
        )
    )
    assert len(db.scalars(select(Transaction)).all()) == 2


def test_spending_counts_again_when_the_account_it_was_linked_to_is_deleted(client, db, acc):
    paypal = account(db, AccountType.PAYPAL)
    debit = tx(db, acc, "2026-03-02", -999, "PAYPAL")
    tx(db, paypal, "2026-03-01", -999, "Webshop")
    db.commit()
    ok(client.post("/api/transfers/match"))
    db.expire_all()
    assert debit.is_internal_transfer
    ok(client.delete(f"/api/accounts/{paypal.id}"))
    db.expire_all()
    assert not debit.is_internal_transfer
    ok(client.post("/api/transfers/match"))
    db.expire_all()
    assert not debit.is_internal_transfer


def test_adding_an_alias_explains_older_transfers(client, db, acc):
    savings = account(db, AccountType.SAVINGS, tracking_mode="shadow_ledger")
    tx(db, acc, "2026-03-02", -5000, description="Naar H 123")
    db.commit()
    changed = ok(client.patch(f"/api/accounts/{savings.id}", json={"match_aliases": ["H 123"]}))
    assert changed["balance_cents"] == 5000


def test_archiving_only_changes_what_was_sent(client, db, acc):
    changed = ok(client.patch(f"/api/accounts/{acc.id}", json={"is_archived": True}))
    assert (changed["iban"], changed["name"]) == ("NL00TEST0000000001", acc.name)


def test_explicit_nulls_for_required_fields_are_refused(client, acc, groceries):
    assert client.patch(f"/api/accounts/{acc.id}", json={"name": None}).status_code == 422
    url = f"/api/transactions/{groceries.id}"
    assert client.patch(url, json={"essentiality": None}).status_code == 422


def test_transfers_are_found_by_the_name_of_the_other_account(client, db, acc):
    savings = account(db, AccountType.SAVINGS, name="Holiday jar")
    out = tx(db, acc, "2026-03-02", -5000, "Bank wording", transfer_account_id=savings.id)
    tx(db, acc, "2026-03-02", -100, "Bakker")
    db.commit()
    found = ok(client.get("/api/transactions?search=holiday"))
    assert [t["id"] for t in found["items"]] == [out.id]
    assert found["total"] == 1


def test_prediction_can_be_removed_and_restored(client, db):
    from backend.enums import Cadence, Origin, SubscriptionReview
    from backend.models import Subscription

    today = date.today()
    db.add(
        Subscription(
            name="Music",
            normalized_counterparty="music",
            amount_cents=1099,
            cadence=Cadence.MONTHLY,
            review_status=SubscriptionReview.ACCEPTED,
            origin=Origin.MANUAL,
            next_expected_on=today,
        )
    )
    db.commit()
    (item,) = ok(client.get("/api/predictions"))["items"]
    assert (item["name"], item["amount_cents"], item["kind"]) == ("Music", -1099, "charge")
    body = {"source": item["source"], "date": item["date"]}
    ok(client.post("/api/predictions/dismissed", json=body), 201)
    assert client.post("/api/predictions/dismissed", json=body).status_code == 404
    after = ok(client.get("/api/predictions"))
    assert after["items"] == []
    ok(client.delete(f"/api/predictions/dismissed/{after['dismissed'][0]['id']}"))
    assert len(ok(client.get("/api/predictions"))["items"]) == 1


def test_predictions_of_a_month_come_with_their_payments(client, db):
    from backend.enums import Cadence, Origin, SubscriptionReview
    from backend.models import Subscription
    from backend.services.subscription_detector import add_months

    today = date.today()
    acc = account(db)
    music = Subscription(
        name="Music",
        normalized_counterparty="music",
        amount_cents=1099,
        cadence=Cadence.MONTHLY,
        review_status=SubscriptionReview.ACCEPTED,
        origin=Origin.DETECTED,
        next_expected_on=today,
    )
    db.add(music)
    db.flush()
    earlier = add_months(today, -1)
    charge = tx(db, acc, earlier.isoformat(), -1099, "Music", subscription_id=music.id)
    db.commit()

    def month(by):
        return ok(client.get(f"/api/predictions?period={add_months(today, by):%Y-%m}"))

    following = month(1)
    (item,) = following["items"]
    assert item["date"] == add_months(today, 1).isoformat()
    assert (item["rhythm"], item["category_id"]) == ("monthly", None)
    assert [t["id"] for t in following["history"][item["source"]]] == [charge.id]

    assert month(-1)["items"] == []
    assert len(month(12)["items"]) == 1
    assert month(13)["items"] == []

    body = {"source": item["source"], "date": item["date"]}
    ok(client.post("/api/predictions/dismissed", json=body), 201)
    after = month(1)
    assert (after["items"], len(after["dismissed"])) == ([], 1)
    assert len(month(0)["items"]) == len(month(2)["items"]) == 1
    for far in (add_months(today, 14).isoformat(), "9999-12-31"):
        reply = client.post("/api/predictions/dismissed", json={**body, "date": far})
        assert reply.status_code == 404


def test_savings_hang_under_the_account_they_move_money_with(client, db):
    joint = account(db, AccountType.JOINT)
    own = account(db)
    card = account(db, AccountType.CREDIT_CARD)
    pot = account(db, AccountType.SAVINGS, match_aliases=["X12345678"])
    quiet = account(db, AccountType.SAVINGS)
    tx(db, own, "2026-05-01", -100, "To X12345678")
    tx(db, joint, "2026-05-02", -100, "To X12345678")
    tx(db, joint, "2026-05-03", 100, "From X12345678")
    run_matcher(db)
    db.commit()

    def parent(of):
        return {a["id"]: a["parent_id"] for a in client.get("/api/accounts").json()}[of.id]

    def patch(**body):
        return client.patch(f"/api/accounts/{pot.id}", json=body)

    assert [parent(a) for a in (joint, own, card, pot, quiet)] == [None, None, None, joint.id, None]
    assert patch(parent_account_id=own.id).json()["parent_id"] == own.id
    assert parent(pot) == own.id
    assert patch(parent_account_id=None, stands_alone=True).json()["parent_id"] is None
    assert patch(stands_alone=False).json()["parent_id"] == joint.id
    for wrong in (pot.id, quiet.id, card.id, 999):
        assert patch(parent_account_id=wrong).status_code == 422
    assert patch().json()["auto_parent_id"] == joint.id
    # Without its main account it falls back to where the money goes.
    patch(parent_account_id=joint.id)
    assert client.delete(f"/api/accounts/{joint.id}").status_code == 200
    assert parent(pot) == own.id
    body = {"name": "New", "account_type": "savings", "budget_scope": "savings"}
    body |= {"tracking_mode": "shadow_ledger", "parent_account_id": own.id}
    assert client.post("/api/accounts", json=body).json()["parent_id"] == own.id


def test_subscriptions_say_whether_they_run_through_paypal(client, db):
    bank, wallet = account(db), account(db, AccountType.PAYPAL)
    for month in (1, 2, 3):
        tx(db, wallet, f"2026-0{month}-10", -999, "Streamflix")
        tx(db, bank, f"2026-0{month}-10", -2500, "Sportschool")
    db.commit()
    ok(client.post("/api/subscriptions/detect"))
    rows = ok(client.get("/api/subscriptions"))
    assert {r["name"]: r["via_paypal"] for r in rows} == {"Streamflix": True, "Sportschool": False}


def test_details_of_a_number(client, db):
    tx(db, account(db), "2026-03-02", -999, "Webshop")
    db.commit()
    body = ok(client.get("/api/briefing/details?period=2026-03&part=spent"))
    assert body["total_cents"] == 999
    assert client.get("/api/briefing/details?period=2026-03&part=x").status_code == 422
    assert "week" in ok(client.get("/api/briefing?period=2026-03"))


def _transfer(db, one, other, cents=15000, day="2026-03-02", arrives="2026-03-02"):
    out = tx(db, one, day, -cents, "To savings")
    into = tx(db, other, arrives, cents, "From daily")
    db.flush()
    link_manually(db, "own_accounts", {out: "outgoing", into: "incoming"})
    return out, into


def test_both_sides_of_a_transfer_are_one_row(client, db):
    daily, savings = account(db), account(db, AccountType.SAVINGS)
    out, _ = _transfer(db, daily, savings)
    shop = tx(db, daily, "2026-03-03", -999, "Webshop")
    db.commit()
    page = ok(client.get("/api/transactions?period=2026-03&merge_transfers=true"))
    assert (page["total"], [i["id"] for i in page["items"]]) == (2, [shop.id, out.id])
    assert ok(client.get("/api/transactions?period=2026-03"))["total"] == 3


def test_a_side_stays_when_the_other_one_is_not_in_the_list(client, db):
    daily, savings = account(db), account(db, AccountType.SAVINGS, name="Jar")
    out, into = _transfer(db, daily, savings, day="2026-03-31", arrives="2026-04-01")
    db.commit()
    for filters, expected in (
        ("period=2026-03", out),
        ("period=2026-04", into),
        ("account_type=savings", into),
        ("", out),
    ):
        page = ok(client.get(f"/api/transactions?merge_transfers=true&{filters}"))
        assert [i["id"] for i in page["items"]] == [expected.id], filters


def test_a_suggested_transfer_is_still_two_rows(client, db):
    daily, savings = account(db), account(db, AccountType.SAVINGS)
    _transfer(db, daily, savings)
    db.scalars(select(TransferLink)).one().status = LinkStatus.SUGGESTED
    db.commit()
    assert ok(client.get("/api/transactions?merge_transfers=true"))["total"] == 2


def test_a_paypal_purchase_stays_beside_the_money_that_paid_for_it(client, db):
    bank, wallet = account(db), account(db, AccountType.PAYPAL)
    tx(db, bank, "2026-03-03", -999, "PayPal")
    tx(db, wallet, "2026-03-02", 999, description="Bankstorting")
    tx(db, wallet, "2026-03-02", -999, "Webshop")
    run_matcher(db)
    db.commit()
    page = ok(client.get("/api/transactions?merge_transfers=true"))
    assert [i["counterparty_name"] for i in page["items"]] == ["PayPal", "Webshop"]
