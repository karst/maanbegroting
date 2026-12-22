"""Maanbegroting: the budget app as a panel, its totals as sensors, and meter readings."""

from homeassistant.const import CONF_URL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import App, AppError
from .const import CONF_SECRET, DOMAIN, LOGGER
from .coordinator import BudgetConfigEntry, BudgetCoordinator
from .link import async_link
from .panel import async_hide_panel, async_prepare, async_show_panel

PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Prepare what the panel needs."""
    await async_prepare(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BudgetConfigEntry) -> bool:
    """Set up a connected app."""
    # Also when the app is away or disconnected: the panel then explains what to do.
    await async_show_panel(hass)
    app = App(async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_SECRET])
    coordinator = BudgetCoordinator(hass, entry, app)
    await coordinator.async_config_entry_first_refresh()
    try:
        # The names of users and the addresses of this Home Assistant can have changed.
        await app.update_link(await async_link(hass, entry.options))
    except AppError as error:
        LOGGER.warning("Could not update who has access: %s", error)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BudgetConfigEntry) -> bool:
    """Stop, for example to start again with other settings."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BudgetConfigEntry) -> None:
    """End the connection in the app too."""
    async_hide_panel(hass)
    app = App(async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_SECRET])
    try:
        await app.remove_link()
    except AppError as error:
        LOGGER.warning("Disconnect Home Assistant in the app too: %s", error)
