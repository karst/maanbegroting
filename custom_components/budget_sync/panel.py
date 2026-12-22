"""The panel in the sidebar, only for administrators."""

from pathlib import Path
from typing import Any

import probatio
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from .api import AppError, LinkRevoked, Refused
from .const import DOMAIN, PANEL_ELEMENT, PANEL_URL, STATIC_URL

SHOWN: HassKey[bool] = HassKey(f"{DOMAIN}_panel")


async def async_prepare(hass: HomeAssistant) -> None:
    """Do once per start: serve the files, and answer the panel."""
    folder = Path(__file__).parent
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(folder / "www"), cache_headers=False)]
    )
    websocket_api.async_register_command(hass, ws_session)
    websocket_api.async_register_command(hass, ws_reconnect)


async def async_show_panel(hass: HomeAssistant) -> None:
    """Add it to the sidebar. It stays there while the entry starts again."""
    if hass.data.get(SHOWN):
        return
    hass.data[SHOWN] = True
    version = (await async_get_integration(hass, DOMAIN)).version
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name=PANEL_ELEMENT,
        sidebar_title="Budget",
        sidebar_icon="mdi:wallet-outline",
        # Another address for each version, or browsers keep the old one.
        module_url=f"{STATIC_URL}/panel.js?v={version}",
        require_admin=True,
    )


@callback
def async_hide_panel(hass: HomeAssistant) -> None:
    """Take it out of the sidebar."""
    hass.data.pop(SHOWN, None)
    frontend.async_remove_panel(hass, PANEL_URL, warn_if_unknown=False)


def _entry(hass: HomeAssistant) -> Any:
    return next(iter(hass.config_entries.async_entries(DOMAIN)), None)


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/session",
        probatio.Required("origin"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_session(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Give the panel a short session, or say why not."""
    entry = _entry(hass)
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        # Not loaded: disconnected in the app, or the app is not reachable.
        waits = entry and any(entry.async_get_active_flows(hass, {"reauth"}))
        connection.send_result(msg["id"], {"status": "revoked" if waits else "offline"})
        return
    app = coordinator.app
    try:
        session = await app.open_session(
            connection.user.id, connection.user.is_admin, msg["origin"]
        )
    except LinkRevoked:
        entry.async_start_reauth(hass)
        result = {"status": "revoked"}
    except Refused as error:
        result = {"status": "no_access" if error.reason == "no_access" else "offline"}
    except AppError:
        result = {"status": "offline"}
    else:
        result = {"status": "ok", "url": app.url, "token": session["token"]}
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({probatio.Required("type"): f"{DOMAIN}/reconnect"})
@websocket_api.require_admin
@callback
def ws_reconnect(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Ask for a new code; Home Assistant shows that under its integrations."""
    if entry := _entry(hass):
        entry.async_start_reauth(hass)
    connection.send_result(msg["id"], {"path": f"/config/integrations/integration/{DOMAIN}"})
