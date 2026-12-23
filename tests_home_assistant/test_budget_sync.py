"""The integration inside a real Home Assistant, with a pretend app."""

from datetime import timedelta
from ipaddress import ip_address
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockUser,
    async_fire_time_changed,
)

from custom_components.budget_sync.const import DOMAIN
from custom_components.budget_sync.coordinator import async_measured
from custom_components.budget_sync.energy import find_meters

URL = "https://budget.test"
SUMMARY = {
    "left_to_spend_cents": 12345,
    "per_day_cents": 1000,
    "month_end_cents": None,
    "emergency_percent": 40.5,
    "energy_status": "buffer",
}


@pytest.fixture(autouse=True)
def _setup(recorder_mock, enable_custom_integrations):
    """Every test needs the recorder and permission for custom integrations."""


@pytest.fixture
def app(aioclient_mock):
    aioclient_mock.post(f"{URL}/api/ha/connect", status=201, json={"secret": "s3cret"})
    aioclient_mock.put(f"{URL}/api/ha/link", json={"ok": True})
    aioclient_mock.delete(f"{URL}/api/ha/link", json={"ok": True})
    aioclient_mock.put(f"{URL}/api/ha/energy", json={"days": 0})
    aioclient_mock.get(f"{URL}/api/ha/summary", json=SUMMARY)
    aioclient_mock.post(f"{URL}/api/ha/session", json={"token": "t0ken", "expires_in": 900})
    return aioclient_mock


@pytest.fixture
async def entry(hass, app, hass_admin_user):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Maanbegroting",
        data={"url": URL, "secret": "s3cret"},
        options={"users": [hass_admin_user.id]},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def sent(app, method, path):
    return [
        body for m, url, body, _ in app.mock_calls if (m, url.path) == (method, f"/api/ha/{path}")
    ]


async def found(hass, url=URL):
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=ZeroconfServiceInfo(
            ip_address=ip_address("10.0.0.5"),
            ip_addresses=[ip_address("10.0.0.5")],
            port=443,
            hostname="maanbegroting.local.",
            type="_maanbegroting._tcp.local.",
            name="Maanbegroting._maanbegroting._tcp.local.",
            properties={"url": url},
        ),
    )


async def test_connect_by_hand(hass, app, hass_admin_user):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    configure = hass.config_entries.flow.async_configure
    flow = await configure(flow["flow_id"], {"url": "http://budget.test", "code": "A"})
    assert flow["errors"] == {"url": "invalid_url"}
    flow = await configure(flow["flow_id"], {"url": "budget.test/x", "code": "AAAA-BBBB-CCCC"})
    assert flow["step_id"] == "access"
    assert not sent(app, "POST", "connect")
    flow = await configure(flow["flow_id"], {"users": []})
    assert flow["errors"] == {"users": "nobody"}
    flow = await configure(
        flow["flow_id"], {"users": [hass_admin_user.id], "gas": ["sensor.gas_meter"]}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert flow["data"] == {"url": URL, "secret": "s3cret"}
    assert flow["options"]["gas"] == ["sensor.gas_meter"]
    (body,) = sent(app, "POST", "connect")
    assert body["code"] == "AAAA-BBBB-CCCC"
    assert body["users"] == [{"id": hass_admin_user.id, "name": hass_admin_user.name}]


async def test_found_on_the_network_only_needs_the_code(hass, app, hass_admin_user):
    flow = await found(hass)
    assert flow["step_id"] == "discovered"
    assert flow["description_placeholders"] == {"url": URL}
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "A"})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"users": [hass_admin_user.id]}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY


async def test_a_strange_announcement_is_ignored(hass):
    assert (await found(hass, "http://10.0.0.9"))["type"] is FlowResultType.ABORT


async def test_found_again_when_already_connected(hass, entry):
    assert (await found(hass))["type"] is FlowResultType.ABORT


async def test_a_wrong_code_can_be_typed_again(hass, app, hass_admin_user):
    app.clear_requests()
    app.post(f"{URL}/api/ha/connect", status=403, json={"detail": "wrong_code"})
    flow = await found(hass)
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "A"})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"users": [hass_admin_user.id]}
    )
    assert (flow["step_id"], flow["errors"]) == ("discovered", {"code": "wrong_code"})


async def test_sensors(hass, entry):
    states = {s.entity_id.removeprefix("sensor.maanbegroting_"): s for s in hass.states.async_all()}
    assert states["left_to_spend"].state == "123.45"
    assert states["left_to_spend"].attributes["unit_of_measurement"] == "€"
    assert states["expected_at_the_end_of_the_month"].state == "unknown"
    assert states["energy_forecast"].state == "buffer"


async def ask(hass, client, **message):
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def test_the_panel_gets_a_session(hass, entry, app, hass_ws_client, hass_admin_user):
    panel = hass.data["frontend_panels"]["maanbegroting"]
    assert panel.require_admin
    client = await hass_ws_client(hass)
    answer = await ask(hass, client, type="budget_sync/session", origin="https://home.test")
    assert answer["result"] == {"status": "ok", "url": URL, "token": "t0ken"}
    assert sent(app, "POST", "session")[0]["origin"] == "https://home.test"


async def test_the_panel_is_only_for_administrators(
    hass, entry, hass_ws_client, hass_read_only_access_token
):
    client = await hass_ws_client(hass, hass_read_only_access_token)
    answer = await ask(hass, client, type="budget_sync/session", origin="https://home.test")
    assert answer["error"]["code"] == "unauthorized"


@pytest.mark.parametrize(
    ("status", "detail", "shown"),
    [(401, "link_revoked", "revoked"), (403, "no_access", "no_access"), (502, None, "offline")],
)
async def test_the_panel_says_what_is_wrong(
    hass, entry, app, hass_ws_client, status, detail, shown
):
    app.clear_requests()
    app.post(f"{URL}/api/ha/session", status=status, json={"detail": detail})
    client = await hass_ws_client(hass)
    answer = await ask(hass, client, type="budget_sync/session", origin="https://home.test")
    assert answer["result"] == {"status": shown}
    waiting = [f["context"]["source"] for f in hass.config_entries.flow.async_progress()]
    assert waiting == ([SOURCE_REAUTH] if shown == "revoked" else [])


async def test_disconnected_in_the_app_and_connected_again(hass, entry, app, hass_ws_client):
    app.clear_requests()
    app.get(f"{URL}/api/ha/summary", status=401, json={"detail": "link_revoked"})
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=16))
    await hass.async_block_till_done(wait_background_tasks=True)
    (flow,) = hass.config_entries.flow.async_progress()
    app.clear_requests()
    app.post(f"{URL}/api/ha/connect", status=201, json={"secret": "new"})
    app.put(f"{URL}/api/ha/link", json={})
    app.get(f"{URL}/api/ha/summary", json=SUMMARY)
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "B"})
    assert done["reason"] == "reauth_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.data["secret"] == "new"
    assert hass.states.get("sensor.maanbegroting_left_to_spend").state == "123.45"


async def test_a_proxy_error_does_not_end_the_connection(hass, entry, app):
    app.clear_requests()
    app.get(f"{URL}/api/ha/summary", status=401, text="<html>login</html>")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=16))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.config_entries.flow.async_progress() == []
    assert hass.states.get("sensor.maanbegroting_left_to_spend").state == "unavailable"


async def test_a_problem_with_the_meters_does_not_stop_the_totals(hass, app, hass_admin_user):
    app.clear_requests()
    app.put(f"{URL}/api/ha/energy", status=422, json={"detail": []})
    app.put(f"{URL}/api/ha/link", json={})
    app.get(f"{URL}/api/ha/summary", json=SUMMARY)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"url": URL, "secret": "s"},
        options={"users": [hass_admin_user.id], "gas": ["sensor.gas"]},
    )
    entry.add_to_hass(hass)
    rows = {"sensor.gas": [{"start": dt_util.utcnow().timestamp() - 90000, "change": 1.0}]}
    with patch(
        "custom_components.budget_sync.coordinator.statistics_during_period", return_value=rows
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert len(sent(app, "PUT", "energy")) == 1
    assert hass.states.get("sensor.maanbegroting_left_to_spend").state == "123.45"


async def test_the_panel_explains_when_the_app_is_away_at_startup(
    hass, app, hass_ws_client, hass_admin_user
):
    app.clear_requests()
    app.get(f"{URL}/api/ha/summary", status=502)
    entry = MockConfigEntry(domain=DOMAIN, data={"url": URL, "secret": "s"}, options={})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_ws_client(hass)
    answer = await ask(hass, client, type="budget_sync/session", origin="https://home.test")
    assert answer["result"] == {"status": "offline"}


async def test_changing_who_has_access_reaches_the_app(hass, entry, app):
    second = MockUser(name="Second", is_owner=True).add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    done = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"users": [second.id]}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sent(app, "PUT", "link")[-1]["users"] == [{"id": second.id, "name": "Second"}]


async def test_removing_it_ends_the_connection(hass, entry, app):
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert len(sent(app, "DELETE", "link")) == 1
    assert "maanbegroting" not in hass.data["frontend_panels"]


async def test_measured_days_are_added_up_per_utility(hass):
    today = dt_util.start_of_local_day()
    day = (today - timedelta(days=1)).timestamp()
    rows = {
        "sensor.low": [{"start": day, "change": 3.0}],
        "sensor.high": [{"start": day, "change": 2.5}],
        "sensor.gas": [{"start": day, "change": -1.0}, {"start": day - 86400, "change": None}],
    }
    with patch(
        "custom_components.budget_sync.coordinator.statistics_during_period", return_value=rows
    ):
        result = await async_measured(
            hass, {"electricity": ["sensor.low", "sensor.high"], "gas": ["sensor.gas"]}, 10
        )
    date = (today - timedelta(days=1)).date().isoformat()
    assert result == [
        {"utility": "electricity", "day": date, "amount": 5.5},
        {"utility": "gas", "day": date, "amount": -1.0},  # the app judges this
    ]


async def test_real_statistics_are_read(hass, recorder_mock):
    from homeassistant.components.recorder.models import StatisticMeanType
    from homeassistant.components.recorder.statistics import async_import_statistics
    from pytest_homeassistant_custom_component.components.recorder.common import (
        async_wait_recording_done,
    )

    today = dt_util.start_of_local_day()
    start = today - timedelta(days=3)
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.NONE,
            "has_sum": True,
            "name": None,
            "source": "recorder",
            "statistic_id": "sensor.power",
            "unit_class": "energy",
            "unit_of_measurement": "Wh",
        },
        [
            {"start": dt_util.as_utc(start + timedelta(hours=h)), "state": h * 100, "sum": h * 100}
            for h in range(73)
        ],
    )
    await async_wait_recording_done(hass)
    result = await async_measured(hass, {"electricity": ["sensor.power"]}, 10)
    assert [r["amount"] for r in result][-2:] == [2.4, 2.4]  # kWh
    assert result[-1]["day"] == (today - timedelta(days=1)).date().isoformat()


def test_reads_the_energy_dashboard_in_both_forms():
    new = [
        {"type": "grid", "stat_energy_from": "sensor.in", "stat_energy_to": "sensor.out"},
        {"type": "gas", "stat_energy_from": "sensor.gas"},
        {"type": "water", "stat_energy_from": "sensor.water"},
        {"type": "solar", "stat_energy_from": "sensor.roof"},
    ]
    old = [
        {
            "type": "grid",
            "flow_from": [{"stat_energy_from": "sensor.t1"}, {"stat_energy_from": "sensor.t2"}],
            "flow_to": [{"stat_energy_to": "sensor.out"}],
        }
    ]
    assert find_meters(new) == {
        "electricity": ["sensor.in"],
        "solar_export": ["sensor.out"],
        "gas": ["sensor.gas"],
        "water": ["sensor.water"],
    }
    assert find_meters(old)["electricity"] == ["sensor.t1", "sensor.t2"]


async def test_the_manifest_is_picked_up_for_discovery(hass):
    from homeassistant.loader import async_get_zeroconf

    types = await async_get_zeroconf(hass)
    assert types["_maanbegroting._tcp.local."] == [{"domain": DOMAIN}]
    assert await async_setup_component(hass, "http", {})
