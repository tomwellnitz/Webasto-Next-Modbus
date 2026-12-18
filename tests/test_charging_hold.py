"""Tests for the Unite "Charging enabled" switch and the bridge's charging hold."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from modbus_connection import IllegalDataAddressError
from modbus_connection.mock import MockModbusConnection, MockModbusUnit
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.webasto_next_modbus.const import (
    CONF_CHARGING_CONTROL,
    DOMAIN,
    MODEL_NEXT,
    MODEL_UNITE,
    get_register,
)
from custom_components.webasto_next_modbus.hub import (
    ModbusBridge,
    SessionSnapshot,
    WebastoModbusError,
)
from tests.conftest import HA_HOST, HA_PORT, HA_UNIT_ID, make_config_entry
from virtual_wallbox.simulator import Scenario, VirtualWallboxState, register_virtual_wallbox

CURRENT_LIMIT = 5004
SWITCH = "switch.wallbox_charging_enabled"
NUMBER = "number.wallbox_charging_current_limit"
APPLIED = "sensor.wallbox_applied_current_limit"


def _bridge(unit: MockModbusUnit) -> ModbusBridge:
    return ModbusBridge(unit, host="wallbox", port=502, unit_id=255, model=MODEL_UNITE)


def _unit() -> MockModbusUnit:
    return MockModbusConnection().for_unit(255)


# --------------------------------------------------------------------------- #
# Bridge
# --------------------------------------------------------------------------- #


async def test_pause_writes_zero_and_keeps_the_wallbox_limit_for_resume() -> None:
    unit = _unit()
    unit.holding[CURRENT_LIMIT] = 16
    bridge = _bridge(unit)

    await bridge.async_pause_charging()

    assert bridge.charging_paused
    assert unit.holding[CURRENT_LIMIT] == 0
    assert await bridge.async_resume_charging(fallback_current=32) == 16
    assert not bridge.charging_paused
    assert unit.holding[CURRENT_LIMIT] == 16


async def test_current_written_while_paused_is_held_and_used_on_resume() -> None:
    unit = _unit()
    bridge = _bridge(unit)
    await bridge.async_pause_charging()
    await bridge.async_write_register(get_register("set_current_a"), 10)

    assert unit.holding[CURRENT_LIMIT] == 0
    assert bridge.requested_current == 10
    assert await bridge.async_resume_charging(fallback_current=32) == 10
    assert unit.holding[CURRENT_LIMIT] == 10


async def test_resume_without_a_usable_current_uses_the_fallback() -> None:
    unit = _unit()
    unit.fail_read(CURRENT_LIMIT, IllegalDataAddressError(2))
    bridge = _bridge(unit)
    await bridge.async_pause_charging()

    assert await bridge.async_resume_charging(fallback_current=16) == 16
    assert unit.holding[CURRENT_LIMIT] == 16


async def test_failed_pause_leaves_charging_enabled() -> None:
    unit = _unit()
    unit.fail_write(CURRENT_LIMIT, IllegalDataAddressError(2))
    bridge = _bridge(unit)

    with pytest.raises(WebastoModbusError):
        await bridge.async_pause_charging()

    assert not bridge.charging_paused


async def test_reassert_writes_zero_only_when_the_wallbox_changed_the_limit() -> None:
    unit = _unit()
    bridge = _bridge(unit)
    writes: list[int] = []
    unit.on_write(
        lambda event: writes.extend(event.values) if event.address == CURRENT_LIMIT else None
    )

    await bridge.async_reassert_charging_hold()  # not paused: nothing happens
    await bridge.async_pause_charging()
    writes.clear()

    await bridge.async_reassert_charging_hold()
    assert writes == []

    unit.holding[CURRENT_LIMIT] = 6  # plug-in or new connection
    await bridge.async_reassert_charging_hold()
    assert writes == [0]
    assert unit.holding[CURRENT_LIMIT] == 0


# --------------------------------------------------------------------------- #
# Entity in a real Home Assistant
# --------------------------------------------------------------------------- #

fake_modbus = pytest.mark.usefixtures("fake_modbus")


@pytest.fixture
def unite_wallbox() -> Generator[VirtualWallboxState]:
    # A car is connected (cable_state 3): stop_session does nothing without one.
    scenario = Scenario(
        unit_id=HA_UNIT_ID,
        model=MODEL_UNITE,
        values={"charge_point_state": 0, "cable_state": 3, "session_end_time": 101500},
    )
    with register_virtual_wallbox(host=HA_HOST, port=HA_PORT, scenario=scenario) as state:
        yield state


HOLD_ENTRY = "01JWEBASTOHOLDENTRY0000000"
HOLD_STORE = f"{DOMAIN}.{HOLD_ENTRY}.charging_hold"


async def _setup(hass: HomeAssistant, model: str, *, charging_control: bool = True) -> None:
    entry = make_config_entry(
        model=model, options={CONF_CHARGING_CONTROL: charging_control}, entry_id=HOLD_ENTRY
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _poll(hass: HomeAssistant) -> None:
    entry = hass.config_entries.async_entries("webasto_next_modbus")[0]
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


@fake_modbus
async def test_switch_stops_and_holds_charging_on_the_unite(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    await _setup(hass, MODEL_UNITE)
    assert hass.states.get(SWITCH).state == STATE_ON
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 12}, blocking=True
    )

    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]

    # The wallbox changes the limit (0 A becomes 6 A for a car without a
    # session); the next poll writes 0 A again.
    unite_wallbox.write_register(CURRENT_LIMIT, 6)
    await _poll(hass)
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]

    # A new limit while paused does not start charging.
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 14}, blocking=True
    )
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]

    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == STATE_ON
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [14]
    assert float(hass.states.get(NUMBER).state) == 14


@fake_modbus
async def test_stored_hold_survives_a_restart(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState, hass_storage: dict[str, Any]
) -> None:
    """The hold comes from the store, also when the switch was unavailable."""

    hass_storage[HOLD_STORE] = {
        "version": 1,
        "key": HOLD_STORE,
        "data": {"paused": True, "requested_current": 14, "until_unplug": False},
    }
    unite_wallbox.write_register(CURRENT_LIMIT, 16)

    await _setup(hass, MODEL_UNITE)

    # Restored before the first poll, which writes 0 A.
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]
    # The requested limit survived too: the resume does not write the maximum.
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [14]


@fake_modbus
async def test_polled_limit_during_a_hold_does_not_change_the_hold(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    """The Unite polls 5004: a value the wallbox sets during a hold is shown, then held again."""

    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 12}, blocking=True
    )
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    await _poll(hass)
    assert float(hass.states.get(APPLIED).state) == 0

    # The wallbox sets its minimum by itself (0 A without a session).
    unite_wallbox.write_register(CURRENT_LIMIT, 6)
    await _poll(hass)

    # The poll shows the wallbox value, and the re-assert after it writes 0 A.
    assert float(hass.states.get(APPLIED).state) == 6
    assert float(hass.states.get(NUMBER).state) != 6
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]
    bridge = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.bridge
    assert bridge.charging_paused
    assert bridge.requested_current == 12
    assert hass.states.get(SWITCH).state == STATE_OFF

    await _poll(hass)
    assert float(hass.states.get(APPLIED).state) == 0

    # The resume writes the requested limit, not the polled 6 A.
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [12]


@fake_modbus
async def test_hold_changes_are_stored(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState, hass_storage: dict[str, Any]
) -> None:
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 12}, blocking=True
    )
    await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    # Saved at once, without the store's delay.
    await hass.async_block_till_done()

    assert hass_storage[HOLD_STORE]["data"] == {
        "paused": True,
        "requested_current": 12,
        "until_unplug": True,
        "vehicle_seen": True,
        "session_end_time": 101500,
        "session_energy": 0,
    }


@fake_modbus
async def test_option_off_lifts_a_stored_hold(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState, hass_storage: dict[str, Any]
) -> None:
    """Turning the option off during a hold writes the requested limit back."""

    hass_storage[HOLD_STORE] = {
        "version": 1,
        "key": HOLD_STORE,
        "data": {"paused": True, "requested_current": 14},
    }
    unite_wallbox.write_register(CURRENT_LIMIT, 0)
    await _setup(hass, MODEL_UNITE, charging_control=False)

    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [14]
    assert HOLD_STORE not in hass_storage


@fake_modbus
async def test_removing_the_entry_removes_the_stored_hold(
    hass: HomeAssistant,
    unite_wallbox: VirtualWallboxState,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert HOLD_STORE in hass_storage

    assert await hass.config_entries.async_remove(HOLD_ENTRY)
    await hass.async_block_till_done()
    assert HOLD_STORE not in hass_storage


@fake_modbus
async def test_stop_session_hold_ends_when_the_car_is_unplugged(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 12}, blocking=True
    )
    unite_wallbox.apply_values({"cable_state": 3})
    await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    await _poll(hass)
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]

    unite_wallbox.apply_values({"cable_state": 0})
    await _poll(hass)

    assert hass.states.get(SWITCH).state == STATE_ON
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [12]


@fake_modbus
async def test_unplug_release_writes_a_requested_zero_as_it_is(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    """A solar automation's 0 A survives the unplug; no grid charging at the maximum."""

    unite_wallbox.apply_values({"cable_state": 3})
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 0}, blocking=True
    )
    await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    await _poll(hass)
    unite_wallbox.apply_values({"cable_state": 0})
    await _poll(hass)

    assert hass.states.get(SWITCH).state == STATE_ON
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]


@fake_modbus
async def test_start_without_a_hold_leaves_the_limit(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    """start_session and switch-on write nothing when nothing is held."""

    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 10}, blocking=True
    )
    writes: list[int] = []
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    real_write = entry.runtime_data.bridge._async_write_current_limit

    async def _record(value: int) -> None:
        writes.append(value)
        await real_write(value)

    entry.runtime_data.bridge._async_write_current_limit = _record  # type: ignore[method-assign]
    await hass.services.async_call(DOMAIN, "start_session", {}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: SWITCH}, blocking=True)

    assert writes == []
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [10]


async def test_switch_off_during_the_unplug_release_is_kept() -> None:
    """The release decides and writes under the lock, so a switch-off after it wins."""

    unit = _unit()
    bridge = _bridge(unit)
    await bridge.async_write_register(get_register("set_current_a"), 16)
    await bridge.async_pause_charging(until_unplug=True)
    car = SessionSnapshot(vehicle_connected=True)
    assert await bridge.async_release_after_unplug(car, 32) is None  # car seen

    write_started = asyncio.Event()
    release_write = asyncio.Event()
    real_write = bridge._async_write_current_limit

    async def _slow_write(value: int) -> None:
        if value == 16:
            write_started.set()
            await release_write.wait()
        await real_write(value)

    bridge._async_write_current_limit = _slow_write  # type: ignore[method-assign]
    release = asyncio.create_task(
        bridge.async_release_after_unplug(SessionSnapshot(vehicle_connected=False), 32)
    )
    await write_started.wait()
    switch_off = asyncio.create_task(bridge.async_pause_charging())
    await asyncio.sleep(0)
    release_write.set()
    await asyncio.gather(release, switch_off)

    assert bridge.charging_paused
    assert not bridge.charging_hold.until_unplug
    assert unit.holding[CURRENT_LIMIT] == 0


@fake_modbus
async def test_stop_session_without_a_car_does_nothing(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    """As on the Next: no hold that would stop the next car."""

    unite_wallbox.apply_values({"cable_state": 1})
    unite_wallbox.write_register(CURRENT_LIMIT, 16)
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    await _poll(hass)

    assert hass.states.get(SWITCH).state == STATE_ON
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [16]


@pytest.mark.parametrize(
    "missed_unplug",
    [
        pytest.param({"session_end_time": 193000}, id="session-end-time-changed"),
        pytest.param({"charged_energy_wh": 0}, id="session-energy-reset"),
    ],
)
@fake_modbus
async def test_stop_session_hold_ends_after_an_unplug_no_poll_saw(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState, missed_unplug: dict[str, int]
) -> None:
    """Unplugged and plugged in again between two polls: the hold still ends."""

    unite_wallbox.apply_values({"charged_energy_wh": 5170})
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 12}, blocking=True
    )
    await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    await _poll(hass)
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]

    # The car is connected at every poll; only the session markers changed.
    unite_wallbox.apply_values(missed_unplug)
    await _poll(hass)

    assert hass.states.get(SWITCH).state == STATE_ON
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [12]


@fake_modbus
async def test_stop_session_hold_stays_while_the_session_goes_on(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    """Unchanged markers and a car still connected keep the hold."""

    unite_wallbox.apply_values({"charged_energy_wh": 5170})
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    for _ in range(3):
        await _poll(hass)

    assert hass.states.get(SWITCH).state == STATE_OFF
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]


@fake_modbus
async def test_model_changed_to_the_next_lifts_a_stored_hold(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A hold stored while the entry was a Unite is lifted on the Next."""

    hass_storage[HOLD_STORE] = {
        "version": 1,
        "key": HOLD_STORE,
        "data": {"paused": True, "requested_current": 14},
    }
    scenario = Scenario(unit_id=HA_UNIT_ID, model=MODEL_NEXT, values={"charge_point_state": 0})
    with register_virtual_wallbox(host=HA_HOST, port=HA_PORT, scenario=scenario) as wallbox:
        wallbox.write_register(CURRENT_LIMIT, 0)
        await _setup(hass, MODEL_NEXT)

        assert wallbox.read_block("holding", CURRENT_LIMIT, 1) == [14]
    assert HOLD_STORE not in hass_storage


@pytest.mark.parametrize("stop_session_first", [False, True])
@fake_modbus
async def test_switch_hold_stays_after_an_unplug(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState, stop_session_first: bool
) -> None:
    """Switching off keeps the hold, also over an earlier stop_session hold."""

    unite_wallbox.apply_values({"cable_state": 3})
    await _setup(hass, MODEL_UNITE)
    if stop_session_first:
        await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    if not stop_session_first:
        # stop_session on a switch hold does not make it end on unplug.
        await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    await _poll(hass)
    unite_wallbox.apply_values({"cable_state": 0})
    await _poll(hass)

    assert hass.states.get(SWITCH).state == STATE_OFF
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]


async def test_resume_during_a_reassert_does_not_end_at_zero() -> None:
    """The hold lock: a re-assert can't write 0 A after a resume."""

    unit = _unit()
    bridge = _bridge(unit)
    await bridge.async_write_register(get_register("set_current_a"), 16)
    await bridge.async_pause_charging()
    unit.holding[CURRENT_LIMIT] = 6  # the wallbox changed it

    read_started = asyncio.Event()
    release_read = asyncio.Event()
    real_read = bridge.async_read_register

    async def _slow_read(register: Any) -> Any:
        read_started.set()
        await release_read.wait()
        return await real_read(register)

    bridge.async_read_register = _slow_read  # type: ignore[method-assign]
    reassert = asyncio.create_task(bridge.async_reassert_charging_hold())
    await read_started.wait()
    resume = asyncio.create_task(bridge.async_resume_charging(fallback_current=32))
    await asyncio.sleep(0)
    release_read.set()
    await asyncio.gather(reassert, resume)

    assert not bridge.charging_paused
    assert unit.holding[CURRENT_LIMIT] == 16


@fake_modbus
async def test_switch_write_failure_raises(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    await _setup(hass, MODEL_UNITE)
    entry = hass.config_entries.async_entries("webasto_next_modbus")[0]

    async def _fail() -> None:
        raise WebastoModbusError("boom")

    entry.runtime_data.bridge.async_pause_charging = _fail  # type: ignore[method-assign]
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True
        )
    assert hass.states.get(SWITCH).state == STATE_ON


@fake_modbus
async def test_session_actions_stop_and_start_charging_on_the_unite(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: NUMBER, "value": 12}, blocking=True
    )

    await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]

    await hass.services.async_call(DOMAIN, "start_session", {}, blocking=True)
    assert hass.states.get(SWITCH).state == STATE_ON
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [12]
    assert float(hass.states.get(NUMBER).state) == 12


@fake_modbus
async def test_session_actions_work_without_the_switch_entity(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    """With the switch entity disabled, the actions hold and release directly."""

    unite_wallbox.write_register(CURRENT_LIMIT, 16)
    await _setup(hass, MODEL_UNITE)
    hass.states.async_remove(SWITCH)

    await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [0]
    await hass.services.async_call(DOMAIN, "start_session", {}, blocking=True)
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [16]


@fake_modbus
async def test_unite_without_charging_control_has_no_switch(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    unite_wallbox.write_register(CURRENT_LIMIT, 16)
    await _setup(hass, MODEL_UNITE, charging_control=False)
    assert hass.states.get(SWITCH) is None

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "stop_session", {}, blocking=True)
    assert err.value.translation_key == "charging_control_disabled"
    await _poll(hass)
    assert unite_wallbox.read_block("holding", CURRENT_LIMIT, 1) == [16]


@fake_modbus
async def test_next_has_no_charging_enabled_switch(
    hass: HomeAssistant, wallbox: VirtualWallboxState
) -> None:
    await _setup(hass, MODEL_NEXT)

    assert hass.states.get(SWITCH) is None
    assert hass.states.get("button.wallbox_start_charging") is not None


async def test_failed_resume_keeps_the_hold() -> None:
    unit = _unit()
    bridge = _bridge(unit)
    await bridge.async_pause_charging()
    unit.fail_write(CURRENT_LIMIT, IllegalDataAddressError(2))

    with pytest.raises(WebastoModbusError):
        await bridge.async_resume_charging(fallback_current=16)

    assert bridge.charging_paused


@fake_modbus
async def test_failed_reassert_does_not_fail_the_poll(
    hass: HomeAssistant, unite_wallbox: VirtualWallboxState
) -> None:
    await _setup(hass, MODEL_UNITE)
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    entry = hass.config_entries.async_entries("webasto_next_modbus")[0]

    async def _fail() -> None:
        raise WebastoModbusError("boom")

    entry.runtime_data.bridge.async_reassert_charging_hold = _fail  # type: ignore[method-assign]
    await _poll(hass)

    assert entry.runtime_data.coordinator.last_update_success
    assert hass.states.get(SWITCH).state == STATE_OFF
