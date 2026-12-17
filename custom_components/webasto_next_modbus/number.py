"""Number platform for Webasto Next Modbus integration."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberExtraStoredData,
    NumberMode,
    RestoreNumber,
)
from homeassistant.const import EntityCategory, UnitOfRatio, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WebastoConfigEntry
from .const import (
    DOMAIN,
    MIN_CHARGING_CURRENT,
    MODEL_NEXT,
    MODEL_UNITE,
    SIGNAL_REGISTER_WRITTEN,
    UNITE_RANDOMISED_DELAY_MAX,
    RegisterDefinition,
    get_number_registers,
    rest_host,
)
from .coordinator import WebastoDataCoordinator
from .entity import (
    WebastoRegisterEntity,
    WebastoRestEntity,
    pending_expired,
    pending_started,
)
from .hub import ModbusBridge, WebastoModbusError
from .rest_client import RestClientError
from .rest_coordinator import WebastoRestCoordinator

_LOGGER = logging.getLogger(__name__)


PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WebastoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Webasto number entities."""

    runtime = entry.runtime_data

    # Only used for the device page link to the web interface.
    host = rest_host(entry.data, entry.options)

    max_current = runtime.max_current
    entities: list[NumberEntity] = [
        WebastoNumber(
            runtime.coordinator,
            runtime.bridge,
            host,
            register,
            runtime.device_name,
            max_current,
        )
        for register in get_number_registers(runtime.model)
    ]

    # REST-backed number entities are model-specific: the Next exposes a 0-100
    # LED brightness; the Unite has no such field but exposes a randomised
    # start-delay (its LED control is an enum, handled by the select platform).
    if (rest := runtime.rest_coordinator) is not None:
        model_name = runtime.coordinator.device_model_name
        if runtime.model == MODEL_NEXT:
            entities.append(WebastoLedBrightness(rest, host, runtime.device_name, model_name))
        elif runtime.model == MODEL_UNITE:
            entities.append(WebastoRandomisedDelay(rest, host, runtime.device_name, model_name))

    async_add_entities(entities)


class WebastoNumber(WebastoRegisterEntity, RestoreNumber, NumberEntity):
    """Expose writable Modbus registers as number entities."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: WebastoDataCoordinator,
        bridge: ModbusBridge,
        host: str,
        register: RegisterDefinition,
        device_name: str,
        variant_max_current: int | None = None,
    ) -> None:
        super().__init__(coordinator, bridge, host, register, device_name)

        if register.min_value is not None:
            self._attr_native_min_value = register.min_value
        if register.max_value is not None:
            self._attr_native_max_value = register.max_value
        if register.step is not None:
            self._attr_native_step = register.step
        if register.unit:
            self._attr_native_unit_of_measurement = register.unit
        if register.device_class:
            with suppress(ValueError):
                self._attr_device_class = NumberDeviceClass(register.device_class)

        self._last_written_value: int | None = None
        self._write_only = register.write_only
        if self._write_only:
            self._attr_assumed_state = True

        if coordinator.data:
            initial = coordinator.data.get(register.key)
            if not self._write_only:
                self._attr_native_value = initial
            elif initial is not None:
                try:
                    self._last_written_value = int(initial)
                except TypeError, ValueError:
                    self._last_written_value = None

        self._variant_max_current = variant_max_current
        if (
            register.key in {"failsafe_current_a", "set_current_a"}
            and variant_max_current is not None
        ):
            current_max = self._attr_native_max_value
            if current_max is None:
                current_max = float(variant_max_current)
            self._attr_native_max_value = float(min(current_max, variant_max_current))

    def _clamp_to_bounds(self, value: int) -> int:
        """Clamp an integer value to the entity's native min/max."""

        if self._attr_native_min_value is not None:
            value = max(value, int(self._attr_native_min_value))
        if self._attr_native_max_value is not None:
            value = min(value, int(self._attr_native_max_value))
        return value

    async def async_set_native_value(self, value: float) -> None:
        """Write a value to the Modbus register."""

        int_value = self._clamp_to_bounds(round(value))
        if self.register.key == "set_current_a" and 0 < int_value < MIN_CHARGING_CURRENT:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="current_below_minimum",
                translation_placeholders={"minimum": str(MIN_CHARGING_CURRENT)},
            )
        await self._async_write_register(int_value)
        self._last_written_value = int_value
        self._attr_native_value = int_value
        if self.hass is not None:
            self.async_write_ha_state()
        await self.coordinator.async_request_refresh()

    def _handle_coordinator_update(self) -> None:
        """Update the native value from coordinator data."""

        if self._write_only:
            if self._last_written_value is not None:
                self._attr_native_value = self._last_written_value
            else:
                self._attr_native_value = None
        else:
            value = self.get_coordinator_value()
            self._attr_native_value = value

        super()._handle_coordinator_update()

    async def async_added_to_hass(self) -> None:
        """Restore the value and subscribe to dispatcher events."""

        await super().async_added_to_hass()
        if self._write_only:
            # Show the last value we know about immediately so the entity is
            # not blank, then refine it from the wallbox in the background. The
            # Modbus read can take several seconds while the box is booting and
            # must not block platform setup.
            last_number_data = await self.async_get_last_number_data()
            if last_number_data and last_number_data.native_value is not None:
                try:
                    restored = self._clamp_to_bounds(round(float(last_number_data.native_value)))
                    self._last_written_value = restored
                    self._attr_native_value = float(restored)
                except TypeError, ValueError:
                    _LOGGER.debug(
                        "Ignoring invalid restored value %s for %s",
                        last_number_data.native_value,
                        self.entity_id,
                    )
            if self.hass is not None and self.coordinator.config_entry is not None:
                self.coordinator.config_entry.async_create_background_task(
                    self.hass,
                    self._async_init_write_only_value(last_number_data),
                    name=f"webasto_next_modbus seed {self.entity_id}",
                )
        if self.hass is None:
            return
        remove = async_dispatcher_connect(
            self.hass,
            SIGNAL_REGISTER_WRITTEN,
            self._handle_register_written,
        )
        self.async_on_remove(remove)

    async def _async_init_write_only_value(
        self, last_number_data: NumberExtraStoredData | None
    ) -> None:
        """Seed the value from the wallbox, or re-assert the restored value."""

        if await self._async_seed_from_wallbox():
            return
        # The wallbox didn't give us the current value (e.g. it doesn't support
        # reading this register, or it's still booting): re-assert the last
        # value we set so the wallbox and the entity agree again.
        if not (last_number_data and last_number_data.native_value is not None):
            return
        try:
            restored_value = float(last_number_data.native_value)
        except TypeError, ValueError:
            return
        try:
            await self.async_set_native_value(restored_value)
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Failed to re-apply %s for %s: %s",
                restored_value,
                self.entity_id,
                err,
            )

    async def _async_seed_from_wallbox(self) -> bool:
        """Seed the value from the wallbox's current register value.

        Write-only registers (e.g. the charging-current limit) aren't polled,
        so the entity would otherwise start blank on a fresh install. Reading
        the register once at startup fills it in if the wallbox answers.
        Returns ``True`` if a value was obtained.
        """
        try:
            value = await asyncio.wait_for(
                self._bridge.async_read_register(self._register), timeout=15
            )
        except WebastoModbusError, TimeoutError:
            return False
        if not isinstance(value, (int, float)):
            return False
        int_value = self._clamp_to_bounds(round(value))
        self._last_written_value = int_value
        self._attr_native_value = float(int_value)
        if self.hass is not None:
            self.async_write_ha_state()
        return True

    @callback
    def _handle_register_written(
        self,
        device_slug: str,
        register_key: str,
        value: int | float | None,
    ) -> None:
        """Update entity state when a service writes to the backing register."""

        if device_slug != self._unique_prefix or register_key != self.register.key:
            return
        if value is None:
            int_value: int | None = None
        else:
            try:
                int_value = int(value)
            except TypeError, ValueError:
                return
        self._last_written_value = int_value
        self._attr_native_value = int_value
        if self.hass is not None:
            self.async_write_ha_state()


class WebastoLedBrightness(WebastoRestEntity, NumberEntity):
    """Number entity for LED brightness via REST API."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfRatio.PERCENTAGE
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        device_name: str,
        model_name: str,
    ) -> None:
        super().__init__(coordinator, host, "led_brightness", device_name, model_name)
        self._pending_value: int | None = None
        self._pending_since = 0.0
        self._update_from_rest()

    def _update_from_rest(self) -> None:
        """Derive the state from the latest REST data."""

        rest_data = self.rest_data
        current = (
            None
            if rest_data is None or rest_data.led_brightness is None
            else int(rest_data.led_brightness)
        )
        # Drop the optimistic value once the wallbox confirms it via REST,
        # so a stale cached value can't bounce the slider back.
        if self._pending_value is not None and (
            current == self._pending_value or pending_expired(self._pending_since)
        ):
            self._pending_value = None

        if self._pending_value is not None:
            self._attr_native_value = float(self._pending_value)
        else:
            self._attr_native_value = None if current is None else float(current)

    def _handle_coordinator_update(self) -> None:
        self._update_from_rest()
        super()._handle_coordinator_update()

    async def async_set_native_value(self, value: float) -> None:
        """Set LED brightness via REST API."""

        int_value = round(value)
        self._pending_value = int_value
        self._pending_since = pending_started()
        self._attr_native_value = float(int_value)
        if self.hass is not None:
            self.async_write_ha_state()

        try:
            await self.rest_client.set_led_brightness(int_value)
        except (RestClientError, ValueError) as err:
            self._pending_value = None
            self._update_from_rest()
            if self.hass is not None:
                self.async_write_ha_state()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="set_led_brightness_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        # The write itself can be slow: count the timeout from now,
        # so the refresh below can't drop a value it read stale.
        self._pending_since = pending_started()

        # Re-fetch the REST data now (regular polling is throttled) so the UI
        # shows the value the wallbox actually has.
        await self.coordinator.async_refresh_after_write()


class WebastoRandomisedDelay(WebastoRestEntity, NumberEntity):
    """Number entity for the Unite's randomised start delay via REST API.

    ``0`` disables the delay; otherwise the wallbox waits up to the configured
    number of seconds before starting a charge (grid-friendly load spreading).
    """

    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = UNITE_RANDOMISED_DELAY_MAX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        device_name: str,
        model_name: str,
    ) -> None:
        super().__init__(coordinator, host, "randomised_delay", device_name, model_name)
        self._pending_value: int | None = None
        self._pending_since = 0.0
        self._update_from_rest()

    def _update_from_rest(self) -> None:
        """Derive the state from the latest REST data."""

        rest_data = self.rest_data
        current = (
            None
            if rest_data is None or rest_data.randomised_delay is None
            else int(rest_data.randomised_delay)
        )
        if self._pending_value is not None and (
            current == self._pending_value or pending_expired(self._pending_since)
        ):
            self._pending_value = None

        if self._pending_value is not None:
            self._attr_native_value = float(self._pending_value)
        else:
            self._attr_native_value = None if current is None else float(current)

    def _handle_coordinator_update(self) -> None:
        self._update_from_rest()
        super()._handle_coordinator_update()

    async def async_set_native_value(self, value: float) -> None:
        """Set the randomised delay via REST API."""

        int_value = round(value)
        self._pending_value = int_value
        self._pending_since = pending_started()
        self._attr_native_value = float(int_value)
        if self.hass is not None:
            self.async_write_ha_state()

        try:
            await self.rest_client.set_randomised_delay(int_value)
        except (RestClientError, ValueError) as err:
            self._pending_value = None
            self._update_from_rest()
            if self.hass is not None:
                self.async_write_ha_state()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="set_randomised_delay_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        # The write itself can be slow: count the timeout from now,
        # so the refresh below can't drop a value it read stale.
        self._pending_since = pending_started()
        await self.coordinator.async_refresh_after_write()
