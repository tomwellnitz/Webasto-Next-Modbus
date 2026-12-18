"""Switch platform for Webasto Next Modbus integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import WebastoConfigEntry
from .const import (
    DOMAIN,
    MODEL_UNITE,
    SIGNAL_REGISTER_WRITTEN,
    RegisterDefinition,
    get_switch_registers,
    rest_host,
)
from .coordinator import WebastoDataCoordinator
from .entity import (
    WebastoRegisterEntity,
    WebastoRestEntity,
    add_rest_entities_when_reported,
    build_device_info,
    pending_expired,
    pending_started,
)
from .hub import CURRENT_LIMIT_KEY, ModbusBridge, WebastoModbusError
from .rest_client import RestClientError, RestData
from .rest_coordinator import WebastoRestCoordinator

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class UniteSettingSwitchDefinition:
    """An on/off Unite setting that Home Assistant may change over REST."""

    key: str
    # The RestData field; the switch is added once the wallbox reports it.
    field: str
    field_key: str
    value_fn: Callable[[RestData], bool | None]
    # The values the wallbox itself reports for on and off.
    on_value: str
    off_value: str
    enabled_default: bool = True


UNITE_SETTING_SWITCHES: tuple[UniteSettingSwitchDefinition, ...] = (
    # Enabled: it explains why a session does not start.
    UniteSettingSwitchDefinition(
        "off_peak_charging",
        "off_peak_charging",
        "generalSettings.ecoCharge",
        lambda d: d.off_peak_charging,
        "1",
        "0",
    ),
    UniteSettingSwitchDefinition(
        "continue_charging_after_power_loss",
        "continue_charging_after_power_loss",
        "ocppConfigurations.continueChargingAfterPowerLoss",
        lambda d: d.continue_charging_after_power_loss,
        "True",
        "False",
        enabled_default=False,
    ),
    # Disabled, so nobody opens an access point by accident.
    UniteSettingSwitchDefinition(
        "wifi_hotspot",
        "wifi_hotspot_enabled",
        "wifiHotspotSettings.enable",
        lambda d: d.wifi_hotspot_enabled,
        "true",
        "false",
        enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WebastoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Webasto switch entities."""
    runtime = entry.runtime_data

    # Only used for the device page link to the web interface.
    host = rest_host(entry.data, entry.options)

    entities: list[SwitchEntity] = [
        WebastoPhaseSwitch(
            runtime.coordinator,
            runtime.bridge,
            host,
            register,
            runtime.device_name,
        )
        for register in get_switch_registers(runtime.model)
    ]

    # The Unite has no start/stop-session register (5006): charging is
    # stopped and started through the current limit (5004) instead.
    if runtime.charging_control:
        entities.append(
            WebastoChargingEnabledSwitch(
                runtime.coordinator,
                runtime.bridge,
                host,
                runtime.device_name,
                runtime.max_current,
            )
        )

    # Free charging is a REST setting (Next and Unite).
    rest = runtime.rest_coordinator
    if rest is not None:
        entities.append(
            WebastoFreeChargingSwitch(
                rest,
                host,
                runtime.device_name,
                runtime.coordinator.device_model_name,
            )
        )

    async_add_entities(entities)

    # Cable locking is a Unite setting. The REST data arrives after setup, so
    # the switch is added once the wallbox reports the field.
    if rest is not None and runtime.model == MODEL_UNITE:
        added = False

        @callback
        def _add_cable_locking_when_reported() -> None:
            nonlocal added
            if added or rest.data is None or rest.data.lockable_cable is None:
                return
            added = True
            async_add_entities(
                [
                    WebastoCableLockingSwitch(
                        rest,
                        host,
                        runtime.device_name,
                        runtime.coordinator.device_model_name,
                    )
                ]
            )

        entry.async_on_unload(rest.async_add_listener(_add_cable_locking_when_reported))
        _add_cable_locking_when_reported()

        # The other Unite settings: each switch once the wallbox reports its field.
        model_name = runtime.coordinator.device_model_name

        def _factory(definition: UniteSettingSwitchDefinition) -> Callable[[], Entity]:
            return lambda: WebastoUniteSettingSwitch(
                rest, host, definition, runtime.device_name, model_name
            )

        add_rest_entities_when_reported(
            entry,
            rest,
            async_add_entities,
            [(definition.field, _factory(definition)) for definition in UNITE_SETTING_SWITCHES],
        )


class WebastoPhaseSwitch(WebastoRegisterEntity, SwitchEntity):
    """Switch the wallbox between single- and three-phase charging via Modbus.

    Writes the phase-switch holding register (1 = three-phase, 0 = single-phase)
    and reflects the active phase count read back from ``number_of_phases``. The
    register is undocumented and firmware-dependent, so the entity is treated as
    assumed-state.
    """

    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_assumed_state = True

    _THREE_PHASE = 1
    _SINGLE_PHASE = 0

    def __init__(
        self,
        coordinator: WebastoDataCoordinator,
        bridge: ModbusBridge,
        host: str,
        register: RegisterDefinition,
        device_name: str,
    ) -> None:
        super().__init__(coordinator, bridge, host, register, device_name)
        self._pending_state: bool | None = None
        self._pending_since = 0.0
        self._attr_is_on = self._readback_is_three_phase()

    def _readback_is_three_phase(self) -> bool | None:
        """Return the active phase mode from ``number_of_phases``, if available."""
        data = self.coordinator.data or {}
        raw = data.get("number_of_phases")
        if raw is None:
            return None
        return int(raw) == self._THREE_PHASE

    def _handle_coordinator_update(self) -> None:
        readback = self._readback_is_three_phase()
        # Drop the optimistic value once the wallbox reports the new mode.
        if self._pending_state is not None and (
            readback == self._pending_state or pending_expired(self._pending_since)
        ):
            self._pending_state = None
        if self._pending_state is not None:
            self._attr_is_on = self._pending_state
        elif readback is not None:
            self._attr_is_on = readback
        super()._handle_coordinator_update()

    async def async_turn_on(self, **kwargs: object) -> None:
        """Switch to three-phase charging."""
        await self._async_set_phase(three_phase=True)

    async def async_turn_off(self, **kwargs: object) -> None:
        """Switch to single-phase charging."""
        await self._async_set_phase(three_phase=False)

    async def _async_set_phase(self, three_phase: bool) -> None:
        previous_pending = self._pending_state
        previous_is_on = self._attr_is_on
        self._pending_state = three_phase
        self._pending_since = pending_started()
        self._attr_is_on = three_phase
        if self.hass is not None:
            self.async_write_ha_state()
        try:
            await self._async_write_register(
                self._THREE_PHASE if three_phase else self._SINGLE_PHASE
            )
        except HomeAssistantError:
            # The mode was never applied: drop the optimistic state again.
            self._pending_state = previous_pending
            self._attr_is_on = previous_is_on
            if self.hass is not None:
                self.async_write_ha_state()
            raise
        # The write itself can be slow: count the timeout from now,
        # so the refresh below can't drop a value it read stale.
        self._pending_since = pending_started()
        await self.coordinator.async_request_refresh()


class WebastoChargingEnabledSwitch(CoordinatorEntity[WebastoDataCoordinator], SwitchEntity):
    """Start and stop charging on the Unite through the current limit (5004).

    Only with the charging control option. Off writes 0 A and keeps it
    there: the wallbox can change the limit (a car without a session, an
    OCPP restart, the fail-safe), so the coordinator writes 0 A again after
    each poll. On writes the last requested current back. Current-limit
    writes made while off (number entity, set_current action, blueprints)
    are kept for the resume and do not start charging.

    The state is the bridge's hold, which setup restores from the entry's
    store before the platforms, so it survives a restart (also while the
    wallbox is offline). stop_session holds too, until the car is unplugged;
    turning the switch off makes the hold stay.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "charging_enabled"
    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(
        self,
        coordinator: WebastoDataCoordinator,
        bridge: ModbusBridge,
        host: str,
        device_name: str,
        max_current: int,
    ) -> None:
        super().__init__(coordinator)
        self._bridge = bridge
        self._max_current = max_current
        self._unique_prefix = coordinator.device_slug
        self._attr_unique_id = f"{self._unique_prefix}-charging_enabled"
        self._attr_device_info = build_device_info(
            self._unique_prefix, device_name, coordinator.device_model_name, host
        )

    @property
    def is_on(self) -> bool:
        return not self._bridge.charging_paused

    async def async_turn_on(self, **kwargs: object) -> None:
        """Resume charging with the last requested current."""

        try:
            current = await self._bridge.async_resume_charging(self._max_current)
        except WebastoModbusError as err:
            raise _write_failed(err) from err
        if current is None:
            # Nothing was held: leave the limit as it is.
            return
        # Show the written limit on the current-limit number entity.
        async_dispatcher_send(
            self.hass, SIGNAL_REGISTER_WRITTEN, self._unique_prefix, CURRENT_LIMIT_KEY, current
        )
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: object) -> None:
        """Stop charging and hold the current limit at 0 A."""

        try:
            await self._bridge.async_pause_charging()
        except WebastoModbusError as err:
            raise _write_failed(err) from err
        await self.coordinator.async_request_refresh()


def _write_failed(err: WebastoModbusError) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="write_failed",
        translation_placeholders={"error": str(err)},
    )


class _WebastoRestSwitch(WebastoRestEntity, SwitchEntity):
    """Switch for a boolean REST setting, with an optimistic state until confirmed."""

    _attr_has_entity_name = True
    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_entity_category = EntityCategory.CONFIG
    _error_key: str

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        key: str,
        device_name: str,
        model_name: str,
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, host, key, device_name, model_name)
        self._pending_state: bool | None = None
        self._pending_since = 0.0
        self._attr_is_on: bool | None = None
        self._update_from_rest()

    def _rest_value(self, rest_data: RestData) -> bool | None:
        """Return the setting from the REST data."""
        raise NotImplementedError

    async def _async_write(self, enabled: bool) -> None:
        """Write the setting over the REST API."""
        raise NotImplementedError

    def _update_from_rest(self) -> None:
        """Derive the state from the latest REST data."""
        rest_data = self.rest_data
        current = None if rest_data is None else self._rest_value(rest_data)
        # Drop the optimistic value once the wallbox confirms it via REST.
        if self._pending_state is not None and (
            current == self._pending_state or pending_expired(self._pending_since)
        ):
            self._pending_state = None

        if self._pending_state is not None:
            self._attr_is_on = self._pending_state
        else:
            self._attr_is_on = current

    def _handle_coordinator_update(self) -> None:
        self._update_from_rest()
        super()._handle_coordinator_update()

    async def async_turn_on(self, **kwargs: object) -> None:
        """Turn the setting on."""
        await self._async_set(enabled=True)

    async def async_turn_off(self, **kwargs: object) -> None:
        """Turn the setting off."""
        await self._async_set(enabled=False)

    async def _async_set(self, enabled: bool) -> None:
        """Set the setting via the REST API."""

        self._pending_state = enabled
        self._pending_since = pending_started()
        self._attr_is_on = enabled
        self.async_write_ha_state()

        try:
            await self._async_write(enabled)
        except (RestClientError, ValueError) as err:
            self._pending_state = None
            self._update_from_rest()
            self.async_write_ha_state()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=self._error_key,
                translation_placeholders={"error": str(err)},
            ) from err

        # The write itself can be slow: count the timeout from now,
        # so the refresh below can't drop a value it read stale.
        self._pending_since = pending_started()

        # Re-fetch the REST data now (regular polling is throttled) so the UI
        # shows the state the wallbox actually has.
        await self.coordinator.async_refresh_after_write()


class WebastoFreeChargingSwitch(_WebastoRestSwitch):
    """Switch entity for Free Charging mode via REST API."""

    _error_key = "set_free_charging_failed"

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        device_name: str,
        model_name: str,
    ) -> None:
        """Initialize the Free Charging switch."""
        super().__init__(coordinator, host, "free_charging", device_name, model_name)

    def _rest_value(self, rest_data: RestData) -> bool | None:
        return rest_data.free_charging_enabled

    async def _async_write(self, enabled: bool) -> None:
        await self.rest_client.set_free_charging(enabled)


class WebastoCableLockingSwitch(_WebastoRestSwitch):
    """Switch for the Unite cable locking setting (installationSettings.lockableCable).

    An installer setting: disabled by default, so a tap or an automation does
    not change it by accident.
    """

    _attr_entity_registry_enabled_default = False
    _error_key = "set_lockable_cable_failed"

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        device_name: str,
        model_name: str,
    ) -> None:
        """Initialize the cable locking switch."""
        super().__init__(coordinator, host, "lockable_cable", device_name, model_name)

    def _rest_value(self, rest_data: RestData) -> bool | None:
        return rest_data.lockable_cable

    async def _async_write(self, enabled: bool) -> None:
        await self.rest_client.set_lockable_cable(enabled)


class WebastoUniteSettingSwitch(_WebastoRestSwitch):
    """An on/off setting of the Unite, changed over REST (allow-listed fields only)."""

    _error_key = "set_unite_setting_failed"

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        definition: UniteSettingSwitchDefinition,
        device_name: str,
        model_name: str,
    ) -> None:
        """Initialize the setting switch."""
        self._definition = definition
        self._attr_entity_registry_enabled_default = definition.enabled_default
        super().__init__(coordinator, host, definition.key, device_name, model_name)

    def _rest_value(self, rest_data: RestData) -> bool | None:
        return self._definition.value_fn(rest_data)

    async def _async_write(self, enabled: bool) -> None:
        definition = self._definition
        await self.rest_client.set_unite_setting(
            definition.field_key, definition.on_value if enabled else definition.off_value
        )
