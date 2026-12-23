"""The monthly plan: fixed costs, yearly bills, jars, and what is left to divide."""

from datetime import date

import pytest
from sqlalchemy import select

from backend.enums import AccountType, Cadence, Origin, SubscriptionReview, TrackingMode
from backend.models import BudgetPlan, Category, SavingsGoal, Subscription
from backend.services.plan import make_plan
from backend.services.weeks import to_month, to_week
from backend.tests.factories import account, tx

TODAY = date(2026, 6, 17)  # a Wednesday
MONTHS = ("2026-03", "2026-04", "2026-05")


@pytest.fixture
def acc(seeded):
    return account(seeded)


def category(session, key):
    return session.scalar(select(Category).where(Category.key == key))


def cost(session, name, cents, cadence=Cadence.MONTHLY, key=None, due=None):
    row = Subscription(
        name=name,
        normalized_counterparty=name.casefold(),
        amount_cents=cents,
        cadence=cadence,
        review_status=SubscriptionReview.ACCEPTED,
        origin=Origin.MANUAL,
        category_id=category(session, key).id if key else None,
        next_expected_on=date.fromisoformat(due) if due else None,
    )
    session.add(row)
    session.flush()
    return row


def past(session, acc, cents, name="Shop", key=None, **kwargs):
    for month in MONTHS:
        tx(
            session,
            acc,
            f"{month}-02",
            cents,
            name,
            category=category(session, key) if key else None,
            **kwargs,
        )


def settings(session, **values):
    row = BudgetPlan(id=1, **values)
    session.add(row)
    session.flush()
    return row


def pot(session, cents, **kwargs):
    return account(
        session,
        AccountType.SAVINGS,
        tracking_mode=TrackingMode.SHADOW_LEDGER,
        opening_balance_cents=cents,
        **kwargs,
    )


def jar(plan, key):
    return next(j for j in plan["jars"] if j["key"] == key)


# --- Week and month ---


def test_a_week_and_a_month_are_converted_with_52_weeks_in_12_months():
    assert to_month(10000) == 43333
    assert to_week(43333) == 10000
    assert to_week(0) == to_month(0) == 0


# --- What comes in and what is fixed ---


def test_adds_up_from_income_to_what_is_left(seeded, acc):
    past(seeded, acc, 300000, "Employer", "salary")
    past(seeded, acc, -40100, "Market", "groceries")
    cost(seeded, "Landlord", 90000, key="rent")
    cost(seeded, "Road tax", 12000, Cadence.QUARTERLY, "vehicle_tax", "2026-09-01")
    plan = make_plan(seeded, TODAY)
    assert plan["income"] == {"cents": 300000, "usual_cents": 300000, "is_own": False}
    assert [(f["name"], f["cents"]) for f in plan["fixed"]["lines"]] == [("Landlord", 90000)]
    assert plan["bills"]["monthly_cents"] == 4000
    assert jar(plan, "groceries")["suggested_cents"] == 40500
    assert plan["left_cents"] == 300000 - 90000 - 4000 - 40500


def test_the_middle_month_counts_as_income_unless_set_by_hand(seeded, acc):
    for month, cents in zip(MONTHS, (200000, 210300, 900000), strict=True):
        tx(seeded, acc, f"{month}-02", cents, "Employer", category=category(seeded, "salary"))
    assert make_plan(seeded, TODAY)["income"]["cents"] == 210000
    settings(seeded, income_cents=250000)
    assert make_plan(seeded, TODAY)["income"] == {
        "cents": 250000,
        "usual_cents": 210000,
        "is_own": True,
    }


def test_fixed_costs_that_are_not_recognised_as_recurring_count_too(seeded, acc):
    energy = cost(seeded, "Power", 10000, key="energy")
    past(seeded, acc, -9900, "Power", "energy", subscription_id=energy.id)
    past(seeded, acc, -3000, "Heat", "energy")
    past(seeded, acc, -2000, "Unknown")
    plan = make_plan(seeded, TODAY)
    lines = [(f["name"], f["key"], f["cents"]) for f in plan["fixed"]["lines"]]
    assert lines == [("Power", "energy", 10000), (None, "energy", 3000)]
    assert plan["uncategorized_cents"] == 2000


def test_a_paused_or_rejected_cost_is_not_fixed(seeded, acc):
    cost(seeded, "Gone", 1000).review_status = SubscriptionReview.DISMISSED
    cost(seeded, "Paused", 1000).tag = "paused"
    seeded.flush()
    assert make_plan(seeded, TODAY)["fixed"]["lines"] == []


# --- Jars ---


def test_a_jar_with_a_recurring_cost_cannot_go_below_it(seeded, acc):
    gym = cost(seeded, "Gym", 3000, key="sports")
    past(seeded, acc, -3000, "Gym", "sports", subscription_id=gym.id)
    # Nothing else is spent on it, so there is nothing to choose.
    assert [f["name"] for f in make_plan(seeded, TODAY)["fixed"]["lines"]] == ["Gym"]
    past(seeded, acc, -2000, "Pool", "sports")
    plan = make_plan(seeded, TODAY)
    assert plan["fixed"]["lines"] == []
    assert (jar(plan, "sports")["fixed_cents"], jar(plan, "sports")["suggested_cents"]) == (
        3000,
        5000,
    )
    category(seeded, "sports").has_budget = True
    category(seeded, "sports").monthly_budget_cents = 1000
    assert jar(make_plan(seeded, TODAY), "sports")["cents"] == 3000


def test_an_own_choice_replaces_the_suggestion_and_zero_is_a_choice(seeded, acc):
    past(seeded, acc, -40000, "Market", "groceries")
    groceries = category(seeded, "groceries")
    groceries.has_budget, groceries.monthly_budget_cents = True, 0
    line = jar(make_plan(seeded, TODAY), "groceries")
    assert (line["cents"], line["is_chosen"], line["suggested_cents"]) == (0, True, 40000)


def test_what_is_not_spent_in_a_week_moves_to_the_next(seeded, acc):
    groceries = category(seeded, "groceries")
    groceries.has_budget = True
    groceries.weekly_budget_cents, groceries.monthly_budget_cents = 7000, to_month(7000)
    # 1 June 2026 is a Monday, so on the 17th the third week is running.
    tx(seeded, acc, "2026-06-03", -5000, "Market", category=groceries)
    tx(seeded, acc, "2026-06-16", -4000, "Market", category=groceries)
    line = jar(make_plan(seeded, TODAY), "groceries")
    assert line["week"] == {"left_cents": 12000, "until": date(2026, 6, 21)}
    assert line["left_cents"] == to_month(7000) - 9000
    # The last days of the month are only part of a week.
    late = jar(make_plan(seeded, date(2026, 6, 30)), "groceries")["week"]
    assert late == {"left_cents": 30000 - 9000, "until": date(2026, 6, 30)}


def test_when_it_does_not_fit_only_jars_that_can_give_are_suggested_lower(seeded, acc):
    past(seeded, acc, 100000, "Employer", "salary")
    past(seeded, acc, -80000, "Market", "groceries")
    past(seeded, acc, -30000, "Diner", "eating_out")
    plan = make_plan(seeded, TODAY)
    assert (jar(plan, "groceries")["suggested_cents"], jar(plan, "groceries")["is_lowered"]) == (
        80000,
        False,
    )
    assert (jar(plan, "eating_out")["suggested_cents"], jar(plan, "eating_out")["is_lowered"]) == (
        20000,
        True,
    )
    assert plan["left_cents"] == 0


# --- Yearly and quarterly bills ---


def test_bills_that_come_too_soon_need_more_than_their_monthly_part(seeded, acc):
    savings = pot(seeded, 2000)
    settings(seeded, bills_account_id=savings.id)
    cost(seeded, "Insurance", 24000, Cadence.YEARLY, "other_insurance", "2026-08-10")
    bills = make_plan(seeded, TODAY)["bills"]
    # 240 is needed in August and 20 is there: two months to go.
    assert (bills["steady_cents"], bills["monthly_cents"]) == (2000, 11000)
    assert (bills["catch_up_name"], bills["saved_cents"]) == ("Insurance", 2000)


def test_a_bill_paid_this_month_came_out_of_the_reserve(seeded, acc):
    savings = pot(seeded, 24000)
    settings(seeded, bills_account_id=savings.id)
    bill = cost(seeded, "Insurance", 24000, Cadence.YEARLY, "other_insurance", "2027-06-10")
    tx(seeded, acc, "2026-06-10", -24000, "Insurance", subscription_id=bill.id)
    plan = make_plan(seeded, TODAY)
    assert plan["bills"]["monthly_cents"] == 2000
    (move,) = plan["moves"]
    assert (move["planned_cents"], move["back_cents"], move["left_cents"]) == (2000, 24000, -22000)
    tx(
        seeded,
        acc,
        "2026-06-11",
        22000,
        "Pot",
        is_internal_transfer=True,
        transfer_account_id=savings.id,
    )
    (move,) = make_plan(seeded, TODAY)["moves"]
    assert move["left_cents"] == 0


# --- What is left ---


@pytest.fixture
def leftover(seeded, acc):
    """1000 euros a month to divide."""
    past(seeded, acc, 100000, "Employer", "salary")
    return seeded


def test_what_is_left_is_split_in_the_chosen_shares(leftover):
    savings = pot(leftover, 50000)
    settings(
        leftover,
        emergency_account_id=savings.id,
        emergency_target_cents=300000,
        emergency_share=50,
        goals_share=30,
        leisure_share=20,
    )
    leftover.add(SavingsGoal(name="Bike", target_cents=90000, saved_cents=0))
    leftover.flush()
    plan = make_plan(leftover, TODAY)
    assert plan["emergency"]["monthly_cents"] == 50000
    assert plan["emergency"]["saved_cents"] == 50000
    assert plan["emergency"]["ready_on"] == date(2026, 10, 1)
    assert [g["monthly_cents"] for g in plan["goals"]] == [30000]
    assert plan["leisure_cents"] == 20000
    assert plan["set_aside_cents"] == 80000


def test_a_full_fund_leaves_its_share_to_the_others(leftover):
    savings = pot(leftover, 290000)
    settings(
        leftover,
        emergency_account_id=savings.id,
        emergency_target_cents=300000,
        emergency_share=50,
        goals_share=25,
        leisure_share=25,
    )
    leftover.add(SavingsGoal(name="Bike", target_cents=900000, saved_cents=0))
    leftover.flush()
    plan = make_plan(leftover, TODAY)
    assert plan["emergency"]["monthly_cents"] == 10000
    assert (plan["goals"][0]["monthly_cents"], plan["leisure_cents"]) == (45000, 45000)


def test_without_goals_everything_that_is_left_is_free(leftover):
    plan = make_plan(leftover, TODAY)
    assert (plan["leisure_cents"], plan["set_aside_cents"]) == (100000, 0)


def test_a_goal_with_a_date_goes_first_and_says_when_it_falls_behind(leftover):
    settings(leftover, emergency_share=0, goals_share=50, leisure_share=50)
    soon = SavingsGoal(name="Trip", target_cents=80000, saved_cents=0, target_on=date(2026, 8, 1))
    later = SavingsGoal(name="Bike", target_cents=900000, saved_cents=0)
    leftover.add_all([later, soon])
    leftover.flush()
    trip, bike = make_plan(leftover, TODAY)["goals"]
    assert (trip["name"], trip["monthly_cents"], trip["short_cents"]) == ("Trip", 40000, 0)
    assert bike["monthly_cents"] == 10000
    soon.target_cents = 160000
    leftover.flush()
    trip, bike = make_plan(leftover, TODAY)["goals"]
    assert (trip["monthly_cents"], trip["short_cents"], bike["monthly_cents"]) == (50000, 30000, 0)


def test_one_savings_account_can_hold_everything(leftover):
    savings = pot(leftover, 100000)
    settings(
        leftover,
        bills_account_id=savings.id,
        emergency_account_id=savings.id,
        emergency_target_cents=50000,
    )
    # Due in six months, so half of it should be there: 120 euros.
    cost(leftover, "Insurance", 24000, Cadence.YEARLY, "other_insurance", "2026-12-10")
    leftover.add(SavingsGoal(name="Bike", target_cents=90000, account_id=savings.id))
    leftover.flush()
    plan = make_plan(leftover, TODAY)
    assert plan["bills"]["saved_cents"] == 12000
    assert plan["emergency"]["saved_cents"] == 50000
    assert plan["goals"][0]["saved_cents"] == 38000
    (move,) = plan["moves"]
    assert move["planned_cents"] == 2000 + plan["goals"][0]["monthly_cents"]


def test_when_short_nothing_is_divided_but_bills_still_are(seeded, acc):
    past(seeded, acc, 10000, "Employer", "salary")
    cost(seeded, "Landlord", 90000, key="rent")
    cost(seeded, "Tax", 12000, Cadence.YEARLY, "other_taxes", "2027-05-01")
    settings(seeded, emergency_target_cents=100000)
    plan = make_plan(seeded, TODAY)
    assert plan["left_cents"] < 0
    assert (plan["emergency"]["monthly_cents"], plan["leisure_cents"]) == (0, 0)
    assert plan["set_aside_cents"] == 1000


def test_an_empty_app_has_an_empty_plan(seeded):
    plan = make_plan(seeded, TODAY)
    assert (plan["months_used"], plan["left_cents"], plan["is_started"]) == (0, 0, False)


# --- Over HTTP ---


def test_plan_over_http(client, db):
    acc = account(db)
    savings = pot(db, 0)
    db.commit()
    url = "/api/plan"
    assert client.get(url).json()["is_started"] is False
    assert client.patch(url, json={"bills_account_id": acc.id}).status_code == 422
    assert client.patch(url, json={"emergency_share": 90}).status_code == 422
    shares = {"emergency_share": 70, "goals_share": 20, "leisure_share": 10}
    body = {**shares, "emergency_target_cents": 100000, "emergency_account_id": savings.id}
    plan = client.patch(url, json=body).json()
    assert (plan["is_started"], plan["shares"]) == (
        True,
        {"emergency": 70, "goals": 20, "leisure": 10},
    )
    assert plan["emergency"]["target_cents"] == 100000

    goal = {"name": "Bike", "target_cents": 50000, "account_id": savings.id}
    made = client.post("/api/goals", json=goal)
    assert made.status_code == 201
    one = f"/api/goals/{made.json()['id']}"
    assert client.patch(one, json={"target_on": "2027-01-01"}).status_code == 200
    assert client.patch(one, json={"account_id": acc.id}).status_code == 422
    assert client.get(url).json()["goals"][0]["target_on"] == "2027-01-01"
    assert client.delete(one).status_code == 200
    assert client.get(url).json()["goals"] == []
    # Its account can be deleted; the plan stays.
    assert client.delete(f"/api/accounts/{savings.id}").status_code == 200
    assert client.get(url).json()["emergency"]["account_id"] is None


def test_a_budget_is_set_by_week_or_by_month_and_can_be_taken_away(client, db):
    groceries = category(db, "groceries")

    def put(**body):
        body = {"budgets": [{"category_id": groceries.id, **body}]}
        return client.put("/api/budget", json=body).status_code

    def now():
        rows = [c for g in client.get("/api/categories").json() for c in g["categories"]]
        row = next(c for c in rows if c["id"] == groceries.id)
        return row["weekly_budget_cents"], row["monthly_budget_cents"], row["has_budget"]

    assert put(weekly_budget_cents=10000) == 200
    assert now() == (10000, 43333, True)
    assert put(monthly_budget_cents=40000) == 200
    assert now() == (None, 40000, True)
    assert put(weekly_budget_cents=1, monthly_budget_cents=1) == 422
    assert put() == 200
    assert now() == (None, 0, False)
