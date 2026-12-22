"""The totals of the app as sensors."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import CONF_URL, CURRENCY_EURO, PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BudgetConfigEntry, BudgetCoordinator

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class BudgetSensorDescription(SensorEntityDescription):
    """A sensor, and where its value comes from."""

    value: Callable[[dict[str, Any]], Any]


def _euros(key: str) -> BudgetSensorDescription:
    def value(data: dict[str, Any]) -> float | None:
        cents = data.get(f"{key}_cents")
        return None if cents is None else cents / 100

    return BudgetSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        suggested_display_precision=2,
        value=value,
    )


SENSORS = (
    _euros("left_to_spend"),
    _euros("per_day"),
    _euros("spent"),
    _euros("received"),
    _euros("upcoming"),
    _euros("set_aside"),
    _euros("still_to_save"),
    _euros("month_end"),
    _euros("emergency_saved"),
    BudgetSensorDescription(
        key="emergency_percent",
        translation_key="emergency_percent",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0,
        value=lambda data: data.get("emergency_percent"),
    ),
    BudgetSensorDescription(
        key="energy_status",
        translation_key="energy_status",
        device_class=SensorDeviceClass.ENUM,
        options=["buffer", "on_track", "risk"],
        value=lambda data: data.get("energy_status"),
    ),
    _euros("energy_difference"),
    _euros("energy_year"),
    _euros("water_year"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BudgetConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    async_add_entities(BudgetSensor(entry.runtime_data, description) for description in SENSORS)


class BudgetSensor(CoordinatorEntity[BudgetCoordinator], SensorEntity):
    """One total."""

    _attr_has_entity_name = True
    entity_description: BudgetSensorDescription

    def __init__(
        self, coordinator: BudgetCoordinator, description: BudgetSensorDescription
    ) -> None:
        """Set up."""
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Maanbegroting",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=entry.data[CONF_URL],
        )

    @property
    def native_value(self) -> Any:
        """The value, or unknown when the app has none yet."""
        return self.entity_description.value(self.coordinator.data)
