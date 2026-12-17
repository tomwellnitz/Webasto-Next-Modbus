"""Tests for the Webasto data update coordinator."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.common import MockConfigEntry

from custom_components.webasto_next_modbus.coordinator import WebastoDataCoordinator
from custom_components.webasto_next_modbus.device_trigger import (
    TRIGGER_CABLE_CONNECTED,
    TRIGGER_CABLE_DISCONNECTED,
    TRIGGER_CHARGING_STARTED,
    TRIGGER_CHARGING_STOPPED,
    TRIGGER_CONNECTION_LOST,
    TRIGGER_CONNECTION_RESTORED,
    TRIGGER_FAULT_OCCURRED,
)
from custom_components.webasto_next_modbus.hub import ModbusBridge, WebastoModbusError

pytestmark = pytest.mark.asyncio


def _make_hass() -> MagicMock:
    loop = asyncio.get_running_loop()
    hass = MagicMock()
    hass.loop = loop
    hass.data = {}
    hass.bus = MagicMock()
    hass.bus.async_listen_once = MagicMock(return_value=None)
    hass.config_entries = MagicMock()
    hass.config_entries.async_on_unload = MagicMock()
    hass.async_run_hass_job = MagicMock(return_value=None)
    hass.async_create_task = loop.create_task
    hass.async_add_job = MagicMock()
    hass.async_create_background_task = MagicMock()
    return hass


def _build_coordinator(
    bridge: ModbusBridge, entry: MockConfigEntry, hass: MagicMock | None = None
) -> WebastoDataCoordinator:
    hass = hass or _make_hass()
    with patch("homeassistant.helpers.update_coordinator.Debouncer") as debouncer_cls:
        debouncer = MagicMock()
        debouncer.async_shutdown = MagicMock()
        debouncer.async_cancel = MagicMock()
        debouncer_cls.return_value = debouncer
        return WebastoDataCoordinator(
            hass,
            "1234",
            bridge,
            timedelta(seconds=5),
            "192.0.2.1-255",
            config_entry=entry,
        )


async def test_coordinator_success_resets_failures() -> None:
    """Successful updates should reset failure counters and timestamps."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(return_value={"foo": 1})
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)

    with patch(
        "custom_components.webasto_next_modbus.coordinator.ir.async_delete_issue"
    ) as dismiss:
        data = await coordinator._async_update_data()

    assert data == {"foo": 1}
    assert coordinator.consecutive_failures == 0
    assert coordinator.last_success is not None
    dismiss.assert_called_once()


async def test_coordinator_failure_increments_counter() -> None:
    """Failures should increment counters and raise UpdateFailed."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(side_effect=WebastoModbusError("boom"))
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)

    with (
        patch("custom_components.webasto_next_modbus.coordinator.ir.async_create_issue") as create,
        pytest.raises(UpdateFailed),
    ):
        await coordinator._async_update_data()

    assert coordinator.consecutive_failures == 1
    assert coordinator.last_failure is not None
    assert coordinator.last_error == "boom"
    create.assert_not_called()


async def test_coordinator_failure_creates_repair_issue() -> None:
    """After threshold failures a repair issue should be created."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(side_effect=WebastoModbusError("boom"))
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)
    coordinator.consecutive_failures = 2

    with (
        patch("custom_components.webasto_next_modbus.coordinator.ir.async_create_issue") as create,
        pytest.raises(UpdateFailed),
    ):
        await coordinator._async_update_data()

    create.assert_called_once()


async def test_coordinator_emits_charging_started_trigger() -> None:
    """Starting to charge should fire the charging_started trigger."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(return_value={"charging_state": 1, "charge_point_state": 3})
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)
    coordinator.data = {"charging_state": 0}

    with patch(
        "custom_components.webasto_next_modbus.coordinator.async_fire_device_trigger"
    ) as fire:
        await coordinator._async_update_data()

    fire.assert_any_call(
        coordinator.hass,
        "192.0.2.1-255",
        TRIGGER_CHARGING_STARTED,
        {
            "charging_state": 1,
            "previous_state": 0,
            "charge_point_state": 3,
        },
    )


async def test_coordinator_emits_charging_stopped_trigger() -> None:
    """Stopping charging should fire the charging_stopped trigger."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(return_value={"charging_state": 0})
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)
    coordinator.data = {"charging_state": 1}

    with patch(
        "custom_components.webasto_next_modbus.coordinator.async_fire_device_trigger"
    ) as fire:
        await coordinator._async_update_data()

    fire.assert_any_call(
        coordinator.hass,
        "192.0.2.1-255",
        TRIGGER_CHARGING_STOPPED,
        {
            "charging_state": 0,
            "previous_state": 1,
            "charge_point_state": None,
        },
    )


async def test_coordinator_emits_cable_connected_trigger() -> None:
    """Plugging a cable should fire the cable_connected trigger."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(return_value={"cable_state": 2})
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)
    coordinator.data = {"cable_state": 0}

    with patch(
        "custom_components.webasto_next_modbus.coordinator.async_fire_device_trigger"
    ) as fire:
        await coordinator._async_update_data()

    fire.assert_any_call(
        coordinator.hass,
        "192.0.2.1-255",
        TRIGGER_CABLE_CONNECTED,
        {"cable_state": 2, "previous_state": 0},
    )


async def test_coordinator_emits_cable_disconnected_trigger() -> None:
    """Unplugging the cable should fire the cable_disconnected trigger."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(return_value={"cable_state": 0})
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)
    coordinator.data = {"cable_state": 2}

    with patch(
        "custom_components.webasto_next_modbus.coordinator.async_fire_device_trigger"
    ) as fire:
        await coordinator._async_update_data()

    fire.assert_any_call(
        coordinator.hass,
        "192.0.2.1-255",
        TRIGGER_CABLE_DISCONNECTED,
        {"cable_state": 0, "previous_state": 2},
    )


async def test_coordinator_emits_fault_trigger() -> None:
    """A fault code appearing should fire the fault_occurred trigger once."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(return_value={"fault_code": 5})
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)
    coordinator.data = {"fault_code": 0}

    with patch(
        "custom_components.webasto_next_modbus.coordinator.async_fire_device_trigger"
    ) as fire:
        await coordinator._async_update_data()

    fire.assert_any_call(
        coordinator.hass,
        "192.0.2.1-255",
        TRIGGER_FAULT_OCCURRED,
        {"fault_code": 5},
    )


async def test_coordinator_emits_connection_triggers() -> None:
    """Connection loss and recovery should emit corresponding triggers."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(
        side_effect=[{"charging_state": 0}, WebastoModbusError("boom"), {"charging_state": 0}]
    )
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)

    with patch(
        "custom_components.webasto_next_modbus.coordinator.async_fire_device_trigger"
    ) as fire:
        await coordinator._async_update_data()
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()
        await coordinator._async_update_data()

    lost_call = next(
        call for call in fire.call_args_list if call.args[2] == TRIGGER_CONNECTION_LOST
    )
    assert lost_call.args[1] == "192.0.2.1-255"
    assert lost_call.args[3] == {"error": "boom"}

    restored_call = next(
        call for call in fire.call_args_list if call.args[2] == TRIGGER_CONNECTION_RESTORED
    )
    assert restored_call.args[1] == "192.0.2.1-255"
    assert "timestamp" in restored_call.args[3]


async def test_never_reached_wallbox_fires_no_connection_triggers() -> None:
    """A failed first poll (setup retry) has no connection to lose or restore."""

    bridge = AsyncMock(spec=ModbusBridge)
    bridge.async_read_data = AsyncMock(
        side_effect=[WebastoModbusError("boom"), {"charging_state": 0}]
    )
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")

    coordinator = _build_coordinator(bridge, entry)

    with patch(
        "custom_components.webasto_next_modbus.coordinator.async_fire_device_trigger"
    ) as fire:
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()
        await coordinator._async_update_data()

    fired = {call.args[2] for call in fire.call_args_list}
    assert TRIGGER_CONNECTION_LOST not in fired
    assert TRIGGER_CONNECTION_RESTORED not in fired


async def test_connection_restored_after_a_reload() -> None:
    """A reload while offline still ends with connection_restored.

    The reload creates a new coordinator; it must know that the connection
    was lost, or automations waiting for connection_restored would hang.
    """

    hass = _make_hass()
    entry = MockConfigEntry(domain="webasto_next_modbus", entry_id="1234")
    before = AsyncMock(spec=ModbusBridge)
    before.async_read_data = AsyncMock(side_effect=[{"charging_state": 0}, WebastoModbusError("x")])
    after = AsyncMock(spec=ModbusBridge)
    after.async_read_data = AsyncMock(side_effect=[WebastoModbusError("x"), {"charging_state": 0}])

    with patch(
        "custom_components.webasto_next_modbus.coordinator.async_fire_device_trigger"
    ) as fire:
        first = _build_coordinator(before, entry, hass)
        await first._async_update_data()
        with pytest.raises(UpdateFailed):
            await first._async_update_data()
        # Reload: a new coordinator, the wallbox is still offline.
        second = _build_coordinator(after, entry, hass)
        with pytest.raises(UpdateFailed):
            await second._async_update_data()
        await second._async_update_data()

    fired = [call.args[2] for call in fire.call_args_list]
    assert fired == [TRIGGER_CONNECTION_LOST, TRIGGER_CONNECTION_RESTORED]
    assert second.consecutive_failures == 0
