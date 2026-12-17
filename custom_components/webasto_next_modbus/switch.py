"""Switch platform for Webasto Next Modbus integration."""

from __future__ import annotations

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WebastoConfigEntry
from .const import DOMAIN, RegisterDefinition, get_switch_registers, rest_host
from .coordinator import WebastoDataCoordinator
from .entity import (
    WebastoRegisterEntity,
    WebastoRestEntity,
    pending_expired,
    pending_started,
)
from .hub import ModbusBridge
from .rest_client import RestClientError
from .rest_coordinator import WebastoRestCoordinator

PARALLEL_UPDATES = 0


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

    # Free charging is a REST setting (Next and Unite).
    if (rest := runtime.rest_coordinator) is not None:
        entities.append(
            WebastoFreeChargingSwitch(
                rest,
                host,
                runtime.device_name,
                runtime.coordinator.device_model_name,
            )
        )

    async_add_entities(entities)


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


class WebastoFreeChargingSwitch(WebastoRestEntity, SwitchEntity):
    """Switch entity for Free Charging mode via REST API."""

    _attr_has_entity_name = True
    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        device_name: str,
        model_name: str,
    ) -> None:
        """Initialize the Free Charging switch."""
        super().__init__(coordinator, host, "free_charging", device_name, model_name)
        self._pending_state: bool | None = None
        self._pending_since = 0.0
        self._attr_is_on: bool | None = None
        self._update_from_rest()

    def _update_from_rest(self) -> None:
        """Derive the state from the latest REST data."""
        rest_data = self.rest_data
        current = None if rest_data is None else rest_data.free_charging_enabled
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
        """Enable free charging."""
        await self._set_free_charging(enabled=True)

    async def async_turn_off(self, **kwargs: object) -> None:
        """Disable free charging."""
        await self._set_free_charging(enabled=False)

    async def _set_free_charging(self, enabled: bool) -> None:
        """Set free charging state via REST API."""

        self._pending_state = enabled
        self._pending_since = pending_started()
        self._attr_is_on = enabled
        self.async_write_ha_state()

        try:
            await self.rest_client.set_free_charging(enabled)
        except (RestClientError, ValueError) as err:
            self._pending_state = None
            self._update_from_rest()
            self.async_write_ha_state()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="set_free_charging_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        # The write itself can be slow: count the timeout from now,
        # so the refresh below can't drop a value it read stale.
        self._pending_since = pending_started()

        # Re-fetch the REST data now (regular polling is throttled) so the UI
        # shows the state the wallbox actually has.
        await self.coordinator.async_refresh_after_write()
