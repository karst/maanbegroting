"""Finds the meters in the settings of the energy dashboard."""

from typing import Any

from homeassistant.components.energy.data import async_get_manager
from homeassistant.core import HomeAssistant

from .const import LOGGER, UTILITIES


async def async_dashboard_meters(hass: HomeAssistant) -> dict[str, list[str]]:
    """The meters per utility, or none when there is no energy dashboard."""
    if "energy" not in hass.config.components:
        return {utility: [] for utility in UTILITIES}
    try:
        settings = (await async_get_manager(hass)).data
    except Exception:  # only a suggestion, so never in the way of connecting
        LOGGER.exception("Could not read the energy dashboard")
        settings = None
    return find_meters((settings or {}).get("energy_sources", []))


def find_meters(sources: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Read the sources of the energy dashboard, in the old and the new form."""
    found: dict[str, list[str]] = {utility: [] for utility in UTILITIES}

    def add(utility: str, statistic: str | None) -> None:
        if statistic and statistic not in found[utility]:
            found[utility].append(statistic)

    for source in sources:
        kind = source.get("type")
        if kind == "grid":
            add("electricity", source.get("stat_energy_from"))
            add("solar_export", source.get("stat_energy_to"))
            for flow in source.get("flow_from", []):
                add("electricity", flow.get("stat_energy_from"))
            for flow in source.get("flow_to", []):
                add("solar_export", flow.get("stat_energy_to"))
        elif kind in ("gas", "water"):
            add(kind, source.get("stat_energy_from"))
    return found
