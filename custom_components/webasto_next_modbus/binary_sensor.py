"""Binary sensor platform for the Webasto Next Modbus integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import WebastoConfigEntry
from .const import MODEL_UNITE, rest_host
from .coordinator import WebastoDataCoordinator
from .entity import WebastoRestEntity, add_rest_entities_when_reported, build_device_info
from .rest_client import RestData
from .rest_coordinator import WebastoRestCoordinator

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class RestBinarySensorDefinition:
    """An on/off setting of the Unite, shown read-only."""

    key: str
    value_fn: Callable[[RestData], bool | None]
    enabled_default: bool = True
    # The RestData field, when it differs from the key; the entity is added
    # once the wallbox reports it.
    field: str | None = None


# On/off settings of the Unite (from /api/configuration-fields/), shown
# read-only. Only off-peak charging starts enabled: it explains why a session
# does not start. The others, the Wi-Fi hotspot included, start disabled.
UNITE_REST_BINARY_SENSORS: list[RestBinarySensorDefinition] = [
    RestBinarySensorDefinition("off_peak_charging", lambda d: d.off_peak_charging),
    RestBinarySensorDefinition(
        "off_peak_weekends", lambda d: d.off_peak_weekends, enabled_default=False
    ),
    RestBinarySensorDefinition(
        "unbalanced_load_detection", lambda d: d.unbalanced_load_detection, enabled_default=False
    ),
    RestBinarySensorDefinition(
        "wifi_hotspot",
        lambda d: d.wifi_hotspot_enabled,
        enabled_default=False,
        field="wifi_hotspot_enabled",
    ),
    RestBinarySensorDefinition(
        "continue_charging_after_power_loss",
        lambda d: d.continue_charging_after_power_loss,
        enabled_default=False,
    ),
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WebastoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the connectivity and charging binary sensors."""

    runtime = entry.runtime_data
    # Only used for the device page link to the web interface.
    host = rest_host(entry.data, entry.options)
    entities: list[BinarySensorEntity] = [
        WebastoConnectivitySensor(runtime.coordinator, host, runtime.device_name),
        WebastoChargingSensor(runtime.coordinator, host, runtime.device_name),
    ]
    async_add_entities(entities)

    # The Unite's settings: each binary sensor once the wallbox reports its field.
    if (rest := runtime.rest_coordinator) is not None and runtime.model == MODEL_UNITE:
        model_name = runtime.coordinator.device_model_name

        def _factory(definition: RestBinarySensorDefinition) -> Callable[[], Entity]:
            return lambda: WebastoRestBinarySensor(
                rest, host, definition, runtime.device_name, model_name
            )

        add_rest_entities_when_reported(
            entry,
            rest,
            async_add_entities,
            [
                (definition.field or definition.key, _factory(definition))
                for definition in UNITE_REST_BINARY_SENSORS
            ],
        )


class WebastoConnectivitySensor(CoordinatorEntity[WebastoDataCoordinator], BinarySensorEntity):
    """Reports whether the integration is currently reaching the wallbox."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "connected"

    def __init__(
        self,
        coordinator: WebastoDataCoordinator,
        host: str,
        device_name: str,
    ) -> None:
        super().__init__(coordinator)
        prefix = coordinator.device_slug
        self._unique_prefix = prefix
        self._device_name = device_name
        self._attr_unique_id = f"{prefix}-connected"
        self._attr_device_info = build_device_info(
            prefix, device_name, coordinator.device_model_name, host
        )

    @property
    def available(self) -> bool:
        # Deliberately always available: the point of this entity is to report
        # "on/off" even while the wallbox is unreachable. A plain
        # CoordinatorEntity would go "unavailable" instead, which is useless.
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success


class WebastoChargingSensor(CoordinatorEntity[WebastoDataCoordinator], BinarySensorEntity):
    """On while the wallbox is actively charging a vehicle."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING
    _attr_translation_key = "charging"

    def __init__(
        self,
        coordinator: WebastoDataCoordinator,
        host: str,
        device_name: str,
    ) -> None:
        super().__init__(coordinator)
        prefix = coordinator.device_slug
        self._unique_prefix = prefix
        self._device_name = device_name
        self._attr_unique_id = f"{prefix}-charging"
        self._attr_device_info = build_device_info(
            prefix, device_name, coordinator.device_model_name, host
        )

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        if not isinstance(data, dict):
            return None
        value = data.get("charging_state")
        if value is None:
            return None
        try:
            return int(value) == 1
        except TypeError, ValueError:
            return None


class WebastoRestBinarySensor(WebastoRestEntity, BinarySensorEntity):
    """An on/off setting of the Unite from the REST API (read-only)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        definition: RestBinarySensorDefinition,
        device_name: str,
        model_name: str,
    ) -> None:
        super().__init__(coordinator, host, definition.key, device_name, model_name)
        self._definition = definition
        self._attr_entity_registry_enabled_default = definition.enabled_default

    @property
    def is_on(self) -> bool | None:
        """Return the setting; None (unknown) when the wallbox did not report it."""

        rest_data = self.rest_data
        return None if rest_data is None else self._definition.value_fn(rest_data)
