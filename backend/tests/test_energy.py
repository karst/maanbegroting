"""The yearly forecast for energy and water from meter readings."""

from datetime import date, timedelta

import pytest

from backend.enums import AccountType, Utility
from backend.models import EnergyContract, EnergyUsage
from backend.services.energy import energy_report
from backend.tests.factories import account, tx
from backend.tests.test_plan import category, cost

TODAY = date(2028, 7, 1)
EURO = 1_000_000  # tariffs are in millionths


def use(session, utility, start, end, per_day):
    day = date.fromisoformat(start)
    while day <= date.fromisoformat(end):
        amount = per_day(day) if callable(per_day) else per_day
        session.add(EnergyUsage(utility=utility, day=day, amount=amount))
        day += timedelta(days=1)
    session.flush()


def contract(session, kind="energy", **values):
    values = {"starts_on": date(2028, 1, 1), "fixed_monthly_cents": 0, **values}
    row = EnergyContract(kind=kind, **values)
    session.add(row)
    session.flush()
    return row


def report(session, kind="energy", today=TODAY):
    return next(c for c in energy_report(session, today)["contracts"] if c["kind"] == kind)


def test_last_year_fills_in_the_rest_of_this_year(seeded):
    # Ten a day in every earlier year and this year too: 366 days in 2028.
    use(seeded, Utility.ELECTRICITY, "2027-01-01", "2028-06-30", 10)
    contract(seeded, electricity_microeur=EURO // 4, advance_monthly_cents=8000)
    result = report(seeded)
    (line,) = result["usage"]
    assert (line["utility"], line["unit"], round(line["expected"])) == ("electricity", "kWh", 3660)
    assert round(line["measured"]) == 1820
    assert result["expected_cents"] == 91500
    assert (result["advance_year_cents"], result["difference_cents"]) == (96000, 4500)
    assert result["status"] == "on_track"
    assert result["advised_monthly_cents"] == 8000


def test_using_more_than_last_year_carries_on(seeded):
    use(seeded, Utility.ELECTRICITY, "2027-01-01", "2027-12-31", 10)
    use(seeded, Utility.ELECTRICITY, "2028-01-01", "2028-06-30", 12)
    contract(seeded, electricity_microeur=EURO // 4)
    assert report(seeded)["usage"][0]["expected"] == pytest.approx(366 * 12, rel=0.002)


def test_without_last_year_gas_follows_the_seasons(seeded):
    use(seeded, Utility.GAS, "2028-05-01", "2028-06-30", 1)
    contract(seeded, gas_microeur=EURO, advance_monthly_cents=1000)
    result = report(seeded)
    # May and June are 6 percent of a year; a flat line would say 366.
    assert 950 < result["usage"][0]["expected"] < 1080
    assert (result["status"], result["is_early"]) == ("risk", True)
    assert result["difference_cents"] == 12000 - result["expected_cents"]


def test_solar_power_is_netted_until_2027_and_paid_for_after(seeded):
    for year in ("2026", "2028"):
        use(seeded, Utility.ELECTRICITY, f"{year}-01-01", f"{year}-12-31", 10)
        use(seeded, Utility.SOLAR_EXPORT, f"{year}-01-01", f"{year}-12-31", 5)
    row = contract(
        seeded,
        starts_on=date(2026, 1, 1),
        electricity_microeur=300_000,
        return_microeur=50_000,
    )
    netted = report(seeded, today=date(2026, 12, 31))
    assert netted["expected_cents"] == pytest.approx(365 * 5 * 30, rel=0.01)
    row.starts_on = date(2028, 1, 1)
    paid = report(seeded, today=date(2028, 12, 31))
    assert paid["expected_cents"] == pytest.approx(366 * (10 * 30 - 5 * 5), rel=0.01)


def test_the_last_yearly_bill_corrects_the_calculation(seeded):
    use(seeded, Utility.GAS, "2027-01-01", "2028-06-30", 2)
    row = contract(seeded, gas_microeur=EURO, fixed_monthly_cents=0)
    before = report(seeded)
    assert before["factor"] is None
    row.statement_from, row.statement_to = date(2027, 1, 1), date(2027, 12, 31)
    row.statement_cents = 80300  # 730 was calculated
    after = report(seeded)
    assert after["factor"] == 1.1
    assert after["expected_cents"] == round(before["expected_cents"] * 1.1)
    row.statement_from = date(2026, 1, 1)  # hardly measured
    row.statement_to = date(2026, 12, 31)
    assert report(seeded)["factor"] is None


def test_paying_for_actual_use_is_compared_with_the_bank(seeded):
    use(seeded, Utility.GAS, "2028-01-01", "2028-06-30", 1)
    contract(seeded, gas_microeur=EURO, pays_actual=True)
    acc = account(seeded)
    for month, days in ((2, 31), (3, 29), (4, 31), (5, 30)):  # paid the month after
        tx(
            seeded,
            acc,
            f"2028-{month:02}-15",
            -days * 120,
            "Supplier",
            category=category(seeded, "energy"),
        )
    result = report(seeded)
    assert result["factor"] == 1.2
    assert (result["status"], result["difference_cents"]) == (None, None)


def test_the_advance_is_taken_from_the_recurring_costs(seeded):
    cost(seeded, "Supplier", 15000, key="energy")
    contract(seeded, electricity_microeur=EURO)
    result = report(seeded)
    assert (result["advance_monthly_cents"], result["usual_advance_cents"]) == (15000, 15000)
    # Nothing was measured, so there is nothing to forecast.
    assert (result["expected_cents"], result["status"]) == (None, None)


def test_says_which_tariffs_are_missing(seeded):
    use(seeded, Utility.ELECTRICITY, "2028-01-01", "2028-06-30", 10)
    use(seeded, Utility.GAS, "2028-01-01", "2028-06-30", 1)
    contract(seeded, electricity_microeur=EURO)
    result = report(seeded)
    assert (result["missing"], result["expected_cents"]) == (["gas"], None)


def test_the_contract_year_starts_on_its_own_date(seeded):
    use(seeded, Utility.WATER, "2027-01-01", "2028-06-30", 0.3)
    contract(seeded, "water", starts_on=date(2020, 9, 15), water_microeur=EURO)
    result = report(seeded, "water")
    assert (result["year_from"], result["year_to"]) == (date(2027, 9, 15), date(2028, 9, 14))


def test_without_a_contract_the_meters_are_still_shown(seeded):
    use(seeded, Utility.WATER, "2028-01-01", "2028-06-30", 0.3)
    found = energy_report(seeded, TODAY)
    assert found["meters"] == ["water"]
    assert [c["kind"] for c in found["contracts"]] == ["energy", "water"]
    assert found["contracts"][1]["is_set"] is False


# --- Over HTTP ---


def test_home_assistant_sends_days_and_the_app_forecasts(client, db):
    from backend.tests.test_home_assistant import connect

    ha = {"Authorization": f"Bearer {connect(client).json()['secret']}"}
    today = date.today()
    days = [
        {"utility": "gas", "day": (today - timedelta(days=n)).isoformat(), "amount": 1.5}
        for n in range(1, 200)
    ]
    assert client.put("/api/ha/energy", json={"days": days}, headers=ha).status_code == 200
    days[0]["amount"] = 2.5
    assert client.put("/api/ha/energy", json={"days": days[:1]}, headers=ha).status_code == 200
    db.expire_all()
    assert db.get(EnergyUsage, ("gas", today - timedelta(days=1))).amount == 2.5
    body = {
        "starts_on": (today - timedelta(days=100)).isoformat(),
        "gas_microeur": 1_400_000,
        "fixed_monthly_cents": -1500,
        "advance_monthly_cents": 10000,
    }
    assert client.put("/api/energy/energy", json=body).status_code == 200
    found = client.get("/api/energy").json()
    assert found["contracts"][0]["expected_cents"] > 0
    summary = client.get("/api/ha/summary", headers=ha).json()
    assert summary["energy_year_cents"] == found["contracts"][0]["expected_cents"]
    assert client.put("/api/energy/coal", json=body).status_code == 422
    assert client.put("/api/ha/energy", json={"days": days}).status_code == 401
    assert account(db, AccountType.PERSONAL)  # the rest of the app is untouched
