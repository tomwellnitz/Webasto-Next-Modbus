"""Entity platform tests for the Webasto Next Modbus integration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import EntityCategory

from custom_components.webasto_next_modbus.binary_sensor import WebastoChargingSensor
from custom_components.webasto_next_modbus.button import WebastoButton
from custom_components.webasto_next_modbus.const import (
    KEEPALIVE_TRIGGER_VALUE,
    SESSION_COMMAND_START_VALUE,
    SESSION_COMMAND_STOP_VALUE,
    SIGNAL_REGISTER_WRITTEN,
    get_register,
)
from custom_components.webasto_next_modbus.device_trigger import TRIGGER_KEEPALIVE_SENT
from custom_components.webasto_next_modbus.entity import WebastoRegisterEntity
from custom_components.webasto_next_modbus.hub import WebastoModbusError
from custom_components.webasto_next_modbus.number import WebastoNumber
from custom_components.webasto_next_modbus.sensor import WebastoSensor

pytestmark = pytest.mark.asyncio

DEVICE_NAME = "Test Wallbox"


@pytest.fixture
def coordinator_fixture():
    """Yield a coordinator and bridge pair for entity tests."""

    bridge = AsyncMock()
    bridge.async_write_register = AsyncMock()

    class DummyConfigEntry:
        def __init__(self) -> None:
            self.background_tasks: list[asyncio.Future] = []

        def async_create_background_task(self, _hass, target, *_args, **_kwargs):
            task = asyncio.ensure_future(target)
            self.background_tasks.append(task)
            return task

    class DummyCoordinator:
        def __init__(self) -> None:
            self.data: dict[str, object] = {}
            self.device_model_name = "Next"
            self.device_slug = "test-entry"
            self.async_request_refresh = AsyncMock()
            self.hass = MagicMock()
            self.config_entry = DummyConfigEntry()

        def async_add_listener(self, _update_callback, *_args, **_kwargs):
            return lambda: None

    coordinator = DummyCoordinator()

    return coordinator, bridge


async def _drain_background_tasks(coordinator) -> None:
    """Run any background tasks the entity scheduled to completion."""

    for task in list(coordinator.config_entry.background_tasks):
        await task


async def test_sensor_maps_enum_value(coordinator_fixture) -> None:
    """Ensure enum sensors translate Modbus numeric values to labels."""

    coordinator, bridge = coordinator_fixture
    register = get_register("charge_point_state")
    coordinator.data = {register.key: 3}

    sensor = WebastoSensor(coordinator, bridge, "192.0.2.10", register, DEVICE_NAME)

    assert sensor.unique_id == "test-entry-charge_point_state"
    assert sensor.native_value == "charging"


async def test_charging_binary_sensor_reflects_state(coordinator_fixture) -> None:
    """The charging binary sensor is on only while charging_state == 1."""

    coordinator, _bridge = coordinator_fixture
    sensor = WebastoChargingSensor(coordinator, "192.0.2.10", DEVICE_NAME)

    assert sensor.unique_id == "test-entry-charging"
    assert sensor.translation_key == "charging"

    coordinator.data = {"charging_state": 1}
    assert sensor.is_on is True

    coordinator.data = {"charging_state": 0}
    assert sensor.is_on is False

    coordinator.data = {}
    assert sensor.is_on is None


async def test_entity_has_correct_translation_attributes(coordinator_fixture) -> None:
    """Ensure entities have has_entity_name set and correct translation key."""
    coordinator, bridge = coordinator_fixture
    register = get_register("charge_point_state")

    sensor = WebastoSensor(coordinator, bridge, "192.0.2.10", register, DEVICE_NAME)

    assert sensor.has_entity_name is True
    assert sensor.translation_key == "charge_point_state"
    # Name should be None or handled by HA when has_entity_name is True
    # In our implementation we removed _attr_name, so name property might behave differently
    # depending on base class, but usually it returns None if _attr_name is not set
    # and has_entity_name is True (HA constructs it).
    # Let's check _attr_name is not set or None
    assert not hasattr(sensor, "_attr_name") or sensor._attr_name is None


async def test_number_clamps_and_writes(coordinator_fixture) -> None:
    """Number entities should clamp writes and refresh the coordinator."""

    coordinator, bridge = coordinator_fixture
    register = get_register("failsafe_current_a")
    coordinator.data = {register.key: 12}

    number = WebastoNumber(
        coordinator,
        bridge,
        "192.0.2.11",
        register,
        DEVICE_NAME,
        32,
    )

    number.async_write_ha_state = MagicMock()
    await number.async_set_native_value(99)

    bridge.async_write_register.assert_awaited_with(register, register.max_value)
    coordinator.async_request_refresh.assert_awaited()
    assert number.native_value == register.max_value


async def test_number_respects_variant_limit(coordinator_fixture) -> None:
    """Number entities should clamp to the variant-specific maximum."""

    coordinator, bridge = coordinator_fixture
    register = get_register("failsafe_current_a")
    coordinator.data = {register.key: 12}

    number = WebastoNumber(
        coordinator,
        bridge,
        "192.0.2.11",
        register,
        DEVICE_NAME,
        16,
    )

    number.async_write_ha_state = MagicMock()
    await number.async_set_native_value(99)

    bridge.async_write_register.assert_awaited_with(register, 16)
    coordinator.async_request_refresh.assert_awaited()


@pytest.mark.asyncio
async def test_number_write_failure_raises_homeassistant_error(coordinator_fixture) -> None:
    """Translate Modbus failures into HomeAssistantError for entity writes."""

    coordinator, bridge = coordinator_fixture
    register = get_register("failsafe_current_a")
    bridge.async_write_register.side_effect = WebastoModbusError("boom")

    number = WebastoNumber(
        coordinator,
        bridge,
        "192.0.2.11",
        register,
        DEVICE_NAME,
        32,
    )

    from homeassistant.exceptions import HomeAssistantError

    with pytest.raises(HomeAssistantError):
        await number.async_set_native_value(10)


@pytest.mark.asyncio
async def test_write_only_number_persists_last_value(coordinator_fixture) -> None:
    """Write-only numbers should surface the last written value to the UI."""

    coordinator, bridge = coordinator_fixture
    register = get_register("set_current_a")
    coordinator.data = {}

    number = WebastoNumber(
        coordinator,
        bridge,
        "192.0.2.15",
        register,
        DEVICE_NAME,
        32,
    )

    number.async_write_ha_state = MagicMock()
    await number.async_set_native_value(18)

    bridge.async_write_register.assert_awaited_with(register, 18)
    coordinator.async_request_refresh.assert_awaited()
    assert number.native_value == 18

    coordinator.data = {}
    with patch.object(
        WebastoRegisterEntity,
        "_handle_coordinator_update",
        return_value=None,
    ):
        number._handle_coordinator_update()
    assert number.native_value == 18
    assert number.native_value == 18


async def test_button_triggers_keepalive(coordinator_fixture) -> None:
    """Buttons should fire write-only actions."""

    coordinator, bridge = coordinator_fixture
    register = get_register("send_keepalive")

    button = WebastoButton(
        coordinator,
        bridge,
        "192.0.2.12",
        register,
        DEVICE_NAME,
    )

    with patch("custom_components.webasto_next_modbus.button.async_fire_device_trigger") as fire:
        await button.async_press()

    bridge.async_write_register.assert_awaited_with(register, KEEPALIVE_TRIGGER_VALUE)
    coordinator.async_request_refresh.assert_awaited()
    fire.assert_called_once()
    args, _ = fire.call_args
    assert args[1] == "test-entry"
    assert args[2] == TRIGGER_KEEPALIVE_SENT


async def test_button_start_session(coordinator_fixture) -> None:
    """Start session button should write the start command value."""

    coordinator, bridge = coordinator_fixture
    register = get_register("start_session")

    button = WebastoButton(
        coordinator,
        bridge,
        "192.0.2.12",
        register,
        DEVICE_NAME,
    )

    await button.async_press()

    bridge.async_send_session_command.assert_awaited_once_with(SESSION_COMMAND_START_VALUE)
    coordinator.async_request_refresh.assert_awaited()


async def test_button_stop_session(coordinator_fixture) -> None:
    """Stop session button should write the stop command value."""

    coordinator, bridge = coordinator_fixture
    register = get_register("stop_session")

    button = WebastoButton(
        coordinator,
        bridge,
        "192.0.2.12",
        register,
        DEVICE_NAME,
    )

    await button.async_press()

    bridge.async_send_session_command.assert_awaited_once_with(SESSION_COMMAND_STOP_VALUE)
    coordinator.async_request_refresh.assert_awaited()


async def test_write_only_number_updates_from_dispatcher(coordinator_fixture) -> None:
    """Numbers should update state when services emit dispatcher signals."""

    coordinator, bridge = coordinator_fixture
    register = get_register("set_current_a")
    number = WebastoNumber(
        coordinator,
        bridge,
        "192.0.2.15",
        register,
        DEVICE_NAME,
        32,
    )
    number.hass = MagicMock()
    number.async_write_ha_state = MagicMock()
    number.async_get_last_number_data = AsyncMock(return_value=None)

    captured: list[Callable[[str, str, object | None], None]] = []

    def _connect(hass, signal, callback):
        assert hass is number.hass
        assert signal == SIGNAL_REGISTER_WRITTEN
        captured.append(callback)
        return lambda: None

    with patch(
        "custom_components.webasto_next_modbus.number.async_dispatcher_connect",
        side_effect=_connect,
    ):
        await number.async_added_to_hass()

    assert captured
    callback = captured[0]
    callback("test-entry", "set_current_a", 24)

    assert number.native_value == 24
    assert number._last_written_value == 24
    number.async_write_ha_state.assert_called()

    callback("other-slug", "set_current_a", 30)
    assert number.native_value == 24

    callback("test-entry", "set_current_a", None)
    assert number.native_value is None
    assert number._last_written_value is None

    await _drain_background_tasks(coordinator)


async def test_session_sensors_expose_values(coordinator_fixture) -> None:
    """Session-related sensors should surface coordinator values."""

    coordinator, bridge = coordinator_fixture

    energy_register = get_register("charged_energy_wh")

    coordinator.data = {
        energy_register.key: 480,
    }

    energy_sensor = WebastoSensor(
        coordinator,
        bridge,
        "198.51.100.5",
        energy_register,
        DEVICE_NAME,
    )

    assert energy_sensor.native_value == 480
    # device_class-Assertions entfernt


async def test_ev_max_current_sensor_available(coordinator_fixture) -> None:
    """The EV max current diagnostic sensor should expose coordinator data."""

    coordinator, bridge = coordinator_fixture
    register = get_register("ev_max_current_a")
    coordinator.data = {register.key: 26}

    sensor = WebastoSensor(coordinator, bridge, "198.51.100.6", register, DEVICE_NAME)

    assert sensor.native_value == 26
    # device_class-Assertion entfernt


async def test_fault_code_sensor_maps_and_uses_translation_key(coordinator_fixture) -> None:
    """Fault code sensor should expose mapped label and translation key."""

    coordinator, bridge = coordinator_fixture
    register = get_register("fault_code")
    coordinator.data = {register.key: 1}

    sensor = WebastoSensor(coordinator, bridge, "203.0.113.20", register, DEVICE_NAME)

    assert sensor.native_value == "power_switch_failure"
    assert sensor.translation_key == "fault_code"


async def test_write_only_number_restores_last_value(coordinator_fixture) -> None:
    """Write-only number should restore and re-apply last charging current."""

    coordinator, bridge = coordinator_fixture
    register = get_register("set_current_a")

    number = WebastoNumber(
        coordinator,
        bridge,
        "192.0.2.25",
        register,
        DEVICE_NAME,
        32,
    )
    number.hass = MagicMock()
    number.async_write_ha_state = MagicMock()
    restored = MagicMock()
    restored.native_value = 18
    number.async_get_last_number_data = AsyncMock(return_value=restored)

    with patch(
        "custom_components.webasto_next_modbus.number.async_dispatcher_connect",
        return_value=lambda: None,
    ):
        await number.async_added_to_hass()
        await _drain_background_tasks(coordinator)

    bridge.async_write_register.assert_awaited_with(register, 18)
    coordinator.async_request_refresh.assert_awaited()
    number.async_write_ha_state.assert_called()
    assert number.native_value == 18
    assert number._last_written_value == 18


async def test_write_only_number_seeds_from_wallbox(coordinator_fixture) -> None:
    """A write-only number reads its current value from the wallbox on add."""

    coordinator, bridge = coordinator_fixture
    register = get_register("set_current_a")
    bridge.async_read_register = AsyncMock(return_value=16)

    number = WebastoNumber(coordinator, bridge, "192.0.2.30", register, DEVICE_NAME, 32)
    number.hass = MagicMock()
    number.async_write_ha_state = MagicMock()
    number.async_get_last_number_data = AsyncMock(return_value=MagicMock(native_value=24))

    with patch(
        "custom_components.webasto_next_modbus.number.async_dispatcher_connect",
        return_value=lambda: None,
    ):
        await number.async_added_to_hass()
        await _drain_background_tasks(coordinator)

    assert number.native_value == 16
    assert number._last_written_value == 16
    # The wallbox value wins over the restored value, and the re-apply
    # fallback (which would write back) is not used.
    bridge.async_write_register.assert_not_awaited()


async def test_connectivity_binary_sensor(coordinator_fixture) -> None:
    """The connectivity sensor stays available and tracks last_update_success."""

    from custom_components.webasto_next_modbus.binary_sensor import WebastoConnectivitySensor

    coordinator, _bridge = coordinator_fixture
    coordinator.last_update_success = True

    sensor = WebastoConnectivitySensor(coordinator, "192.0.2.40", DEVICE_NAME)

    assert sensor.unique_id == "test-entry-connected"
    assert sensor.translation_key == "connected"
    assert sensor.available is True
    assert sensor.is_on is True

    coordinator.last_update_success = False
    assert sensor.available is True
    assert sensor.is_on is False


class _DummyRestCoordinator:
    """Minimal stand-in for WebastoRestCoordinator."""

    def __init__(self, data: object) -> None:
        self.data = data
        self.device_slug = "test-entry"
        self.client = MagicMock()
        self.last_update_success = True
        self.async_refresh_after_write = AsyncMock()

    def async_add_listener(self, _update_callback, *_args, **_kwargs):
        return lambda: None


async def test_led_brightness_does_not_revert_to_stale_value() -> None:
    """Setting LED brightness forces a REST refresh and isn't bounced back by stale cache."""

    from custom_components.webasto_next_modbus.number import WebastoLedBrightness

    rest = _DummyRestCoordinator(MagicMock(led_brightness=19))
    rest.client.set_led_brightness = AsyncMock()

    led = WebastoLedBrightness(rest, "192.0.2.50", DEVICE_NAME, "Next")  # type: ignore[arg-type]
    led.hass = MagicMock()
    led.async_write_ha_state = MagicMock()

    async def _refresh() -> None:
        # The wallbox now reports the value we just set.
        rest.data = MagicMock(led_brightness=5)
        led._handle_coordinator_update()

    rest.async_refresh_after_write.side_effect = _refresh

    await led.async_set_native_value(5)

    rest.client.set_led_brightness.assert_awaited_once_with(5)
    assert led.native_value == 5
    assert led._pending_value is None
    # A later coordinator poll with the (still-correct) value must not revert it.
    led._handle_coordinator_update()
    assert led.native_value == 5


async def test_free_charging_switch_does_not_revert_to_stale_value() -> None:
    """Toggling free charging forces a REST refresh and isn't bounced back by stale cache."""

    from custom_components.webasto_next_modbus.switch import WebastoFreeChargingSwitch

    rest = _DummyRestCoordinator(MagicMock(free_charging_enabled=False))
    rest.client.set_free_charging = AsyncMock()

    switch = WebastoFreeChargingSwitch(rest, "192.0.2.51", DEVICE_NAME, "Next")  # type: ignore[arg-type]
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()

    async def _refresh() -> None:
        rest.data = MagicMock(free_charging_enabled=True)
        switch._handle_coordinator_update()

    rest.async_refresh_after_write.side_effect = _refresh

    await switch.async_turn_on()

    rest.client.set_free_charging.assert_awaited_once_with(True)
    assert switch.is_on is True
    assert switch._pending_state is None
    switch._handle_coordinator_update()
    assert switch.is_on is True


async def test_free_charging_switch_shows_real_state_when_write_is_not_applied() -> None:
    """The wallbox accepted the write but kept free charging on: show "on" again."""

    from custom_components.webasto_next_modbus import entity as entity_module
    from custom_components.webasto_next_modbus.switch import WebastoFreeChargingSwitch

    rest = _DummyRestCoordinator(MagicMock(free_charging_enabled=True))
    rest.client.set_free_charging = AsyncMock()

    switch = WebastoFreeChargingSwitch(rest, "192.0.2.51", DEVICE_NAME, "Unite")  # type: ignore[arg-type]
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()

    with patch.object(entity_module.time, "monotonic", return_value=1000.0):
        await switch.async_turn_off()
        switch._handle_coordinator_update()
    assert switch.is_on is False  # optimistic, still within the timeout

    with patch.object(
        entity_module.time,
        "monotonic",
        return_value=1000.0 + entity_module.PENDING_STATE_TIMEOUT + 1,
    ):
        switch._handle_coordinator_update()
    assert switch.is_on is True
    assert switch._pending_state is None


async def test_optimistic_timeout_counts_from_the_end_of_a_slow_write() -> None:
    """A write that takes longer than the timeout must not drop the value at once."""

    from custom_components.webasto_next_modbus import entity as entity_module
    from custom_components.webasto_next_modbus.switch import WebastoFreeChargingSwitch

    clock = [1000.0]

    async def _slow_write(_enabled: bool) -> None:
        clock[0] += entity_module.PENDING_STATE_TIMEOUT + 30

    rest = _DummyRestCoordinator(MagicMock(free_charging_enabled=True))
    rest.client.set_free_charging = AsyncMock(side_effect=_slow_write)

    switch = WebastoFreeChargingSwitch(rest, "192.0.2.53", DEVICE_NAME, "Unite")  # type: ignore[arg-type]
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()

    with patch.object(entity_module.time, "monotonic", side_effect=lambda: clock[0]):
        await switch.async_turn_off()
        switch._handle_coordinator_update()  # first refresh still reads the old value
        assert switch.is_on is False

        clock[0] += entity_module.PENDING_STATE_TIMEOUT + 1
        switch._handle_coordinator_update()
        assert switch.is_on is True


def _at(offset: float):
    """Patch the clock that the optimistic-state timeout reads."""

    from custom_components.webasto_next_modbus import entity as entity_module

    return patch.object(entity_module.time, "monotonic", return_value=1000.0 + offset)


async def test_rest_numbers_and_select_show_real_value_when_write_is_not_applied() -> None:
    """LED brightness (Next), randomised delay and LED dimming (Unite) expire too."""

    from custom_components.webasto_next_modbus.entity import PENDING_STATE_TIMEOUT
    from custom_components.webasto_next_modbus.number import (
        WebastoLedBrightness,
        WebastoRandomisedDelay,
    )
    from custom_components.webasto_next_modbus.select import WebastoLedDimming

    rest = _DummyRestCoordinator(
        MagicMock(led_brightness=19, randomised_delay=600, led_dimming_level="high")
    )
    rest.client.set_led_brightness = AsyncMock()
    rest.client.set_randomised_delay = AsyncMock()
    rest.client.set_led_dimming_level = AsyncMock()

    led = WebastoLedBrightness(rest, "192.0.2.52", DEVICE_NAME, "Next")  # type: ignore[arg-type]
    delay = WebastoRandomisedDelay(rest, "192.0.2.52", DEVICE_NAME, "Unite")  # type: ignore[arg-type]
    dimming = WebastoLedDimming(rest, "192.0.2.52", DEVICE_NAME, "Unite")  # type: ignore[arg-type]
    for entity in (led, delay, dimming):
        entity.hass = MagicMock()
        entity.async_write_ha_state = MagicMock()

    with _at(0):
        await led.async_set_native_value(5)
        await delay.async_set_native_value(0)
        await dimming.async_select_option("low")
    with _at(PENDING_STATE_TIMEOUT - 1):
        for entity in (led, delay, dimming):
            entity._handle_coordinator_update()
    assert (led.native_value, delay.native_value, dimming.current_option) == (5, 0, "low")

    with _at(PENDING_STATE_TIMEOUT + 1):
        for entity in (led, delay, dimming):
            entity._handle_coordinator_update()
    assert (led.native_value, delay.native_value, dimming.current_option) == (19, 600, "high")
    assert led._pending_value is None
    assert delay._pending_value is None
    assert dimming._pending_option is None


async def test_phase_switch_shows_real_mode_when_write_is_not_applied(
    coordinator_fixture,
) -> None:
    """The Unite kept single-phase after the write: show single-phase again."""

    from custom_components.webasto_next_modbus.const import UNITE_PHASE_SWITCH_REGISTER
    from custom_components.webasto_next_modbus.entity import PENDING_STATE_TIMEOUT
    from custom_components.webasto_next_modbus.switch import WebastoPhaseSwitch

    coordinator, bridge = coordinator_fixture
    coordinator.data = {"number_of_phases": 0}

    switch = WebastoPhaseSwitch(
        coordinator, bridge, "192.0.2.62", UNITE_PHASE_SWITCH_REGISTER, DEVICE_NAME
    )
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()

    with _at(0):
        await switch.async_turn_on()
    with _at(PENDING_STATE_TIMEOUT - 1):
        switch._handle_coordinator_update()
    assert switch.is_on is True

    with _at(PENDING_STATE_TIMEOUT + 1):
        switch._handle_coordinator_update()
    assert switch.is_on is False
    assert switch._pending_state is None


async def test_cable_locking_switch_writes_and_keeps_the_new_state() -> None:
    """Turning cable locking off writes it and waits for the REST confirmation."""

    from custom_components.webasto_next_modbus.switch import WebastoCableLockingSwitch

    rest = _DummyRestCoordinator(MagicMock(lockable_cable=True))
    rest.client.set_lockable_cable = AsyncMock()

    switch = WebastoCableLockingSwitch(rest, "192.0.2.51", DEVICE_NAME, "Unite")  # type: ignore[arg-type]
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()
    assert switch.is_on is True

    async def _refresh() -> None:
        rest.data = MagicMock(lockable_cable=False)
        switch._handle_coordinator_update()

    rest.async_refresh_after_write.side_effect = _refresh

    await switch.async_turn_off()

    rest.client.set_lockable_cable.assert_awaited_once_with(False)
    assert switch.is_on is False
    assert switch._pending_state is None


async def test_cable_locking_switch_reverts_when_the_write_fails() -> None:
    """A failed write restores the REST state and raises a translated error."""

    from homeassistant.exceptions import HomeAssistantError

    from custom_components.webasto_next_modbus.rest_client import RestClientError
    from custom_components.webasto_next_modbus.switch import WebastoCableLockingSwitch

    rest = _DummyRestCoordinator(MagicMock(lockable_cable=True))
    rest.client.set_lockable_cable = AsyncMock(side_effect=RestClientError("boom"))

    switch = WebastoCableLockingSwitch(rest, "192.0.2.51", DEVICE_NAME, "Unite")  # type: ignore[arg-type]
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()

    with pytest.raises(HomeAssistantError) as err:
        await switch.async_turn_off()

    assert err.value.translation_key == "set_lockable_cable_failed"
    assert switch.is_on is True
    rest.async_refresh_after_write.assert_not_awaited()


async def test_phase_switch_writes_and_reads_back(coordinator_fixture) -> None:
    """The Unite phase switch writes register 405 and reflects number_of_phases."""

    from custom_components.webasto_next_modbus.const import UNITE_PHASE_SWITCH_REGISTER
    from custom_components.webasto_next_modbus.switch import WebastoPhaseSwitch

    coordinator, bridge = coordinator_fixture
    coordinator.data = {"number_of_phases": 0}

    switch = WebastoPhaseSwitch(
        coordinator, bridge, "192.0.2.60", UNITE_PHASE_SWITCH_REGISTER, DEVICE_NAME
    )
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()

    assert switch.is_on is False  # single-phase

    await switch.async_turn_on()
    bridge.async_write_register.assert_awaited_with(UNITE_PHASE_SWITCH_REGISTER, 1)
    coordinator.async_request_refresh.assert_awaited()
    assert switch.is_on is True

    # The wallbox confirms three-phase -> the optimistic value is dropped.
    coordinator.data = {"number_of_phases": 1}
    switch._handle_coordinator_update()
    assert switch.is_on is True
    assert switch._pending_state is None

    # A later real read back to single-phase is reflected.
    coordinator.data = {"number_of_phases": 0}
    switch._handle_coordinator_update()
    assert switch.is_on is False


async def test_phase_switch_rolls_back_when_write_fails(coordinator_fixture) -> None:
    """A failed write must not leave the optimistic phase mode displayed."""

    from homeassistant.exceptions import HomeAssistantError

    from custom_components.webasto_next_modbus.const import UNITE_PHASE_SWITCH_REGISTER
    from custom_components.webasto_next_modbus.hub import WebastoModbusError
    from custom_components.webasto_next_modbus.switch import WebastoPhaseSwitch

    coordinator, bridge = coordinator_fixture
    coordinator.data = {"number_of_phases": 0}
    bridge.async_write_register.side_effect = WebastoModbusError("boom")

    switch = WebastoPhaseSwitch(
        coordinator, bridge, "192.0.2.61", UNITE_PHASE_SWITCH_REGISTER, DEVICE_NAME
    )
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()

    with pytest.raises(HomeAssistantError):
        await switch.async_turn_on()

    assert switch.is_on is False
    assert switch._pending_state is None
    coordinator.async_request_refresh.assert_not_awaited()
    # A later poll still reflects the wallbox, not the failed request.
    switch._handle_coordinator_update()
    assert switch.is_on is False


async def test_enum_sensor_reports_unknown_for_undocumented_code(coordinator_fixture) -> None:
    """An unmapped enum code becomes None instead of a value outside the options."""

    coordinator, bridge = coordinator_fixture
    register = get_register("fault_code")
    coordinator.data = {register.key: 99}

    sensor = WebastoSensor(coordinator, bridge, "203.0.113.21", register, DEVICE_NAME)
    sensor.hass = MagicMock()
    sensor.async_write_ha_state = MagicMock()

    assert sensor.native_value is None
    # Repeated polls with the same and with other unknown values stay safe.
    sensor._handle_coordinator_update()
    coordinator.data = {register.key: "not-a-number"}
    sensor._handle_coordinator_update()
    assert sensor.native_value is None
    # A documented value afterwards maps normally again.
    coordinator.data = {register.key: 0}
    sensor._handle_coordinator_update()
    assert sensor.native_value == "ok"


async def test_phase_switch_only_on_unite_model() -> None:
    """The phase switch exists for the Unite model and not for the Next."""

    from custom_components.webasto_next_modbus.const import (
        MODEL_NEXT,
        MODEL_UNITE,
        get_switch_registers,
    )

    assert get_switch_registers(MODEL_NEXT) == ()
    assert any(register.key == "phase_switch" for register in get_switch_registers(MODEL_UNITE))


async def test_unite_number_of_phases_tracks_phase_switch_register() -> None:
    """The Unite phase-mode sensor reads the phase-switch register (405), not 404."""

    from custom_components.webasto_next_modbus.const import MODEL_UNITE, get_sensor_registers

    register = next(r for r in get_sensor_registers(MODEL_UNITE) if r.key == "number_of_phases")
    assert register.address == 405
    assert register.register_type == "holding"


def test_unite_settings_are_read_only_entities() -> None:
    """Installer settings and authorization mode are sensors; read-only on/off settings binary."""

    from custom_components.webasto_next_modbus.binary_sensor import (
        UNITE_REST_BINARY_SENSORS,
        WebastoRestBinarySensor,
    )
    from custom_components.webasto_next_modbus.rest_client import RestData
    from custom_components.webasto_next_modbus.sensor import (
        UNITE_REST_SENSORS,
        WebastoRestSensor,
    )

    data = RestData(
        authorization_mode="ocpp_list",
        installation_current_limit=16,
        off_peak_weekends=True,
        unbalanced_load_detection=None,
    )
    rest = _DummyRestCoordinator(data)

    sensors = {
        d.key: WebastoRestSensor(rest, "192.0.2.60", d, DEVICE_NAME, "Unite")  # type: ignore[arg-type]
        for d in UNITE_REST_SENSORS
    }
    authorization = sensors["authorization_mode"]
    assert authorization.native_value == "ocpp_list"
    assert authorization.options == ["local_list", "accept_all", "auto_start", "ocpp_list"]
    # Shown on dashboards, enabled by default.
    assert authorization.entity_category is None
    assert authorization.entity_registry_enabled_default is True
    assert sensors["installation_current_limit"].native_value == 16
    for key in (
        "operation_mode",
        "installation_current_limit",
        "load_shedding_minimum_current",
        "unbalanced_load_max_current",
        "load_management_mode",
    ):
        assert sensors[key].entity_registry_enabled_default is False, key
    # Not reported: unknown, not a wrong state.
    assert sensors["operation_mode"].native_value is None

    binary = {
        d.key: WebastoRestBinarySensor(rest, "192.0.2.60", d, DEVICE_NAME, "Unite")  # type: ignore[arg-type]
        for d in UNITE_REST_BINARY_SENSORS
    }
    # The settings Home Assistant can change are switches, not binary sensors.
    assert set(binary) == {"off_peak_weekends", "unbalanced_load_detection"}
    assert binary["off_peak_weekends"].is_on is True
    assert binary["unbalanced_load_detection"].is_on is None
    assert all(not b.entity_registry_enabled_default for b in binary.values())


def _setting_switch(key: str, data: Any) -> Any:
    from custom_components.webasto_next_modbus.switch import (
        UNITE_SETTING_SWITCHES,
        WebastoUniteSettingSwitch,
    )

    definition = next(d for d in UNITE_SETTING_SWITCHES if d.key == key)
    rest = _DummyRestCoordinator(data)
    rest.client.set_unite_setting = AsyncMock()
    switch = WebastoUniteSettingSwitch(rest, "192.0.2.61", definition, DEVICE_NAME, "Unite")  # type: ignore[arg-type]
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()
    return switch, rest


@pytest.mark.parametrize(
    ("key", "field", "field_key", "on", "off", "enabled"),
    [
        ("off_peak_charging", "off_peak_charging", "generalSettings.ecoCharge", "1", "0", True),
        (
            "continue_charging_after_power_loss",
            "continue_charging_after_power_loss",
            "ocppConfigurations.continueChargingAfterPowerLoss",
            "True",
            "False",
            False,
        ),
        (
            "wifi_hotspot",
            "wifi_hotspot_enabled",
            "wifiHotspotSettings.enable",
            "true",
            "false",
            False,
        ),
    ],
)
async def test_unite_setting_switch_writes_the_wallbox_values(
    key: str, field: str, field_key: str, on: str, off: str, enabled: bool
) -> None:
    """Each switch writes its field in the form the wallbox reports it."""

    from custom_components.webasto_next_modbus.rest_client import RestData

    switch, rest = _setting_switch(key, RestData(**{field: False}))
    assert switch.is_on is False
    assert switch.entity_category == EntityCategory.CONFIG
    assert switch.entity_registry_enabled_default is enabled

    async def _refresh() -> None:
        rest.data = RestData(**{field: True})
        switch._handle_coordinator_update()

    rest.async_refresh_after_write.side_effect = _refresh
    await switch.async_turn_on()
    rest.client.set_unite_setting.assert_awaited_once_with(field_key, on)
    assert switch.is_on is True
    assert switch._pending_state is None

    rest.client.set_unite_setting.reset_mock()
    rest.async_refresh_after_write.side_effect = None
    await switch.async_turn_off()
    rest.client.set_unite_setting.assert_awaited_once_with(field_key, off)


async def test_unite_setting_switch_reverts_when_the_write_fails() -> None:
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.webasto_next_modbus.rest_client import RestClientError, RestData

    switch, rest = _setting_switch("off_peak_charging", RestData(off_peak_charging=True))
    rest.client.set_unite_setting.side_effect = RestClientError("boom")

    with pytest.raises(HomeAssistantError) as err:
        await switch.async_turn_off()

    assert err.value.translation_key == "set_unite_setting_failed"
    assert switch.is_on is True
    rest.async_refresh_after_write.assert_not_awaited()


def _authorization_select(mode: str | None) -> Any:
    from custom_components.webasto_next_modbus.rest_client import RestData
    from custom_components.webasto_next_modbus.select import WebastoAuthorizationModeSelect

    rest = _DummyRestCoordinator(RestData(authorization_mode=mode))
    rest.client.set_unite_setting = AsyncMock()
    select = WebastoAuthorizationModeSelect(rest, "192.0.2.62", DEVICE_NAME, "Unite")  # type: ignore[arg-type]
    select.hass = MagicMock()
    select.async_write_ha_state = MagicMock()
    return select, rest


async def test_authorization_mode_select_is_a_disabled_config_entity() -> None:
    """Autostart lets anyone charge: the select is opt-in; the sensor stays the default."""

    select, rest = _authorization_select("ocpp_list")

    assert select.entity_category == EntityCategory.CONFIG
    assert select.entity_registry_enabled_default is False
    assert select.options == ["local_list", "accept_all", "auto_start", "ocpp_list"]
    assert select.current_option == "ocpp_list"

    await select.async_select_option("local_list")

    rest.client.set_unite_setting.assert_awaited_once_with("authorizationMode.mode", "localList")
    assert select.current_option == "local_list"
    rest.async_refresh_after_write.assert_awaited_once()


async def test_authorization_mode_select_reverts_when_the_write_fails() -> None:
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.webasto_next_modbus.rest_client import RestClientError

    select, rest = _authorization_select("ocpp_list")
    rest.client.set_unite_setting.side_effect = RestClientError("boom")

    with pytest.raises(HomeAssistantError) as err:
        await select.async_select_option("auto_start")

    assert err.value.translation_key == "set_unite_setting_failed"
    assert select.current_option == "ocpp_list"
