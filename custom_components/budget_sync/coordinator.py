"""Gets the totals from the app, and sends it what the meters measured."""

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import App, AppError, LinkRevoked
from .const import (
    DOMAIN,
    HISTORY_DAYS,
    LOGGER,
    RECENT_DAYS,
    SEND_ENERGY_EVERY,
    UPDATE_EVERY,
    UTILITIES,
)

type BudgetConfigEntry = ConfigEntry[BudgetCoordinator]


class BudgetCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keeps the totals up to date."""

    config_entry: BudgetConfigEntry

    def __init__(self, hass: HomeAssistant, entry: BudgetConfigEntry, app: App) -> None:
        """Set up."""
        super().__init__(
            hass, LOGGER, config_entry=entry, name=DOMAIN, update_interval=UPDATE_EVERY
        )
        self.app = app
        self._energy_sent: datetime | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            await self._send_energy()
            return await self.app.summary()
        except LinkRevoked as error:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="revoked"
            ) from error
        except AppError as error:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="unreachable",
                translation_placeholders={"error": str(error)},
            ) from error

    async def _send_energy(self) -> None:
        now = dt_util.utcnow()
        if self._energy_sent and now - self._energy_sent < SEND_ENERGY_EVERY:
            return
        meters = {u: self.config_entry.options.get(u) or [] for u in UTILITIES}
        days = RECENT_DAYS if self._energy_sent else HISTORY_DAYS
        measured = await async_measured(self.hass, meters, days)
        if measured:
            try:
                await self.app.send_energy(measured)
            except LinkRevoked:
                raise
            except AppError as error:
                # The totals do not need it. The next round tries again.
                LOGGER.warning("Could not send the meter readings: %s", error)
                return
        self._energy_sent = now


async def async_measured(
    hass: HomeAssistant, meters: dict[str, list[str]], days: int
) -> list[dict[str, Any]]:
    """Per utility and day the change of its meters together. Today is not complete yet."""
    wanted = {statistic for ids in meters.values() for statistic in ids}
    if not wanted:
        return []
    today = dt_util.start_of_local_day()
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        today - timedelta(days=days),
        today - timedelta(seconds=1),  # the whole day of the end counts
        wanted,
        "day",
        {"energy": "kWh", "volume": "m³"},
        {"change"},
    )
    result = []
    for utility, ids in meters.items():
        totals: dict[str, float] = {}
        for statistic in ids:
            for row in rows.get(statistic, []):
                if (change := row.get("change")) is None:
                    continue
                day = dt_util.as_local(dt_util.utc_from_timestamp(row["start"])).date()
                totals[day.isoformat()] = totals.get(day.isoformat(), 0.0) + change
        # As it is, also when it cannot be right: the app leaves such days out, and says so.
        result += [
            {"utility": utility, "day": day, "amount": round(amount, 4)}
            for day, amount in sorted(totals.items())
        ]
    return result
