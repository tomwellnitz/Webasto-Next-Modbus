"""Integration tests that run the config entry inside a real Home Assistant."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.webasto_next_modbus import CONFIG_ENTRY_MINOR_VERSION, async_migrate_entry
from custom_components.webasto_next_modbus import hub as hub_module
from custom_components.webasto_next_modbus.const import (
    CONF_MODEL,
    CONF_NAME,
    CONF_SCAN_INTERVAL,
    CONF_UNIT_ID,
    CONF_VARIANT,
    DOMAIN,
    FAILURE_ISSUE_THRESHOLD,
    MODEL_NEXT,
    MODEL_UNITE,
    SESSION_COMMAND_START_VALUE,
    VARIANT_22_KW,
    get_model_display_name,
)
from tests.conftest import HA_HOST, HA_PORT, HA_UNIT_ID, make_config_entry
from virtual_wallbox.simulator import VirtualWallboxState

HOST = HA_HOST
PORT = HA_PORT
UNIT_ID = HA_UNIT_ID

pytestmark = pytest.mark.usefixtures("fake_modbus")


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant, wallbox: VirtualWallboxState, config_entry: MockConfigEntry
) -> AsyncGenerator[MockConfigEntry]:
    """Set the entry up against the virtual wallbox and unload it afterwards."""

    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    yield config_entry
    if config_entry.state is ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(config_entry.entry_id)
        await hass.async_block_till_done()


async def test_setup_and_unload(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    """The entry loads, creates entities and unloads cleanly."""

    state = hass.states.get("sensor.wallbox_charge_point_state")
    assert state is not None
    assert state.state == "available"

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED


async def test_unite_out_of_service_is_not_home_assistant_unavailable(
    hass: HomeAssistant, wallbox: VirtualWallboxState
) -> None:
    """OCPP "Unavailable" (7) must not read as the entity being unavailable."""

    wallbox.apply_values({"charge_point_state": 7})
    entry = make_config_entry(model=MODEL_UNITE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.wallbox_charge_point_state")
    assert state is not None
    assert state.state == "out_of_service"
    assert "unavailable" not in state.attributes["options"]

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_retries_when_wallbox_unreachable(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """An unreachable wallbox leaves the entry in setup retry, without notifications."""

    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert config_entry.reason is not None
    # The unit is handed out without I/O; the first refresh finds the wallbox
    # unreachable and Home Assistant retries the setup.
    assert "Reading data from the wallbox failed" in config_entry.reason
    assert not hass.states.async_all("persistent_notification")


async def test_connection_issue_appears_while_setup_is_retrying(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Each setup retry has a new coordinator; the failure count must survive it."""

    config_entry.add_to_hass(hass)
    issue_id = f"connection_failed_{config_entry.entry_id}"

    for attempt in range(1, FAILURE_ISSUE_THRESHOLD + 1):
        if attempt == 1:
            await hass.config_entries.async_setup(config_entry.entry_id)
        else:
            # What Home Assistant's retry timer does.
            await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done()
        assert config_entry.state is ConfigEntryState.SETUP_RETRY
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        assert (issue is not None) is (attempt >= FAILURE_ISSUE_THRESHOLD)

    # Removing the entry forgets the count and the issue.
    await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert config_entry.entry_id not in hass.data.get(f"{DOMAIN}_connection_memory", {})


async def test_disabling_an_entry_in_setup_retry_forgets_the_connection(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Disabling skips async_unload_entry in setup retry: the issue must still go."""

    config_entry.add_to_hass(hass)
    issue_id = f"connection_failed_{config_entry.entry_id}"
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    for _ in range(FAILURE_ISSUE_THRESHOLD - 1):
        await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    await hass.config_entries.async_set_disabled_by(config_entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert config_entry.entry_id not in hass.data.get(f"{DOMAIN}_connection_memory", {})


async def test_migrate_minor_version_1(hass: HomeAssistant, wallbox: VirtualWallboxState) -> None:
    """Entries from before 1.2 get model/variant stored and an empty name dropped."""

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Wallbox",
        version=1,
        minor_version=1,
        data={
            CONF_HOST: HOST,
            CONF_PORT: PORT,
            CONF_UNIT_ID: UNIT_ID,
            CONF_SCAN_INTERVAL: 10,
            CONF_NAME: "",
        },
        options={CONF_VARIANT: VARIANT_22_KW},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.data) == {CONF_HOST: HOST, CONF_PORT: PORT, CONF_UNIT_ID: UNIT_ID}
    assert dict(entry.options) == {
        CONF_SCAN_INTERVAL: 10,
        CONF_VARIANT: VARIANT_22_KW,
        CONF_MODEL: MODEL_NEXT,
    }

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("model", [MODEL_NEXT, MODEL_UNITE])
async def test_migrate_settings_from_data_to_options(
    hass: HomeAssistant, wallbox: VirtualWallboxState, model: str
) -> None:
    """Entries from before 2.5 keep their settings; a changed option wins."""

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Garage",
        version=1,
        minor_version=3,
        data={
            CONF_HOST: HOST,
            CONF_PORT: PORT,
            CONF_UNIT_ID: UNIT_ID,
            CONF_SCAN_INTERVAL: 10,
            CONF_MODEL: model,
            CONF_VARIANT: VARIANT_22_KW,
            CONF_NAME: "Garage",
        },
        options={CONF_SCAN_INTERVAL: 30},
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)

    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.data) == {CONF_HOST: HOST, CONF_PORT: PORT, CONF_UNIT_ID: UNIT_ID}
    assert dict(entry.options) == {
        CONF_SCAN_INTERVAL: 30,
        CONF_MODEL: model,
        CONF_VARIANT: VARIANT_22_KW,
        CONF_NAME: "Garage",
    }


async def test_set_current_accepts_rendered_template_value(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, wallbox: VirtualWallboxState
) -> None:
    """A float such as a rendered ``{{ states('input_number.x') }}`` is accepted."""

    await hass.services.async_call(DOMAIN, "set_current", {"amps": 16.0}, blocking=True)

    assert wallbox.read_block("holding", 5004, 1) == [16]


@pytest.mark.parametrize("amps", [1, 5])
async def test_set_current_rejects_values_below_minimum(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, amps: int
) -> None:
    """1-5 A is below the IEC 61851 minimum and is rejected, 0 still pauses."""

    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(DOMAIN, "set_current", {"amps": amps}, blocking=True)
    assert exc_info.value.translation_key == "current_below_minimum"

    await hass.services.async_call(DOMAIN, "set_current", {"amps": 0}, blocking=True)


async def test_unknown_config_entry_id_is_rejected(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """An explicit config_entry_id must match a loaded wallbox."""

    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "set_current",
            {"amps": 10, "config_entry_id": "does-not-exist"},
            blocking=True,
        )
    assert exc_info.value.translation_key == "entry_not_found"


async def test_start_session_produces_change_on_register(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, wallbox: VirtualWallboxState
) -> None:
    """Start writes 0 then 1, so it also works when 5006 already holds 1."""

    wallbox.write_register(5006, SESSION_COMMAND_START_VALUE)
    writes: list[tuple[int, int]] = []
    original = wallbox.write_register

    def _record(address: int, value: int) -> None:
        writes.append((address, value))
        original(address, value)

    with (
        patch.object(wallbox, "write_register", side_effect=_record),
        patch.object(hub_module.asyncio, "sleep", AsyncMock()),
    ):
        await hass.services.async_call(DOMAIN, "start_session", {}, blocking=True)

    assert [w for w in writes if w[0] == 5006] == [(5006, 0), (5006, SESSION_COMMAND_START_VALUE)]


async def test_repair_issue_lifecycle(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, wallbox: VirtualWallboxState
) -> None:
    """Repeated poll failures raise a repair issue that clears on recovery."""

    coordinator = loaded_entry.runtime_data.coordinator
    issue_id = f"connection_failed_{loaded_entry.entry_id}"
    issue_registry = ir.async_get(hass)

    with patch.object(
        loaded_entry.runtime_data.bridge,
        "async_read_data",
        AsyncMock(side_effect=hub_module.WebastoModbusError("offline")),
    ):
        for _ in range(FAILURE_ISSUE_THRESHOLD):
            await coordinator.async_refresh()

    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "connection_failed"

    await coordinator.async_refresh()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_diagnostics_are_redacted(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    loaded_entry: MockConfigEntry,
    wallbox: VirtualWallboxState,
) -> None:
    """Diagnostics never contain the host, credentials or the RFID tag."""

    wallbox.apply_values({"session_user_id": "TAG-1234"})
    coordinator = loaded_entry.runtime_data.coordinator
    await coordinator.async_refresh()
    coordinator.last_error = f"Failed to connect to {HOST}:{PORT}: refused"

    assert await async_setup_component(hass, "diagnostics", {})
    diagnostics: dict[str, Any] = await get_diagnostics_for_config_entry(
        hass, hass_client, loaded_entry
    )

    assert diagnostics["config_entry"]["data"][CONF_HOST] == "**REDACTED**"
    assert diagnostics["registers"]["session_user_id"] == "**REDACTED**"
    assert HOST not in str(diagnostics)
    assert "TAG-1234" not in str(diagnostics)
    assert diagnostics["rest"] == {"enabled": False, "last_update_success": None, "data": None}


async def test_options_change_reloads_once(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Renaming via the options flow updates data and options in a single reload."""

    with patch.object(hass.config_entries, "async_reload", AsyncMock()) as reload_mock:
        result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                CONF_SCAN_INTERVAL: 15,
                CONF_MODEL: MODEL_NEXT,
                CONF_VARIANT: VARIANT_22_KW,
                CONF_NAME: "Garage",
            },
        )
        await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    assert loaded_entry.title == "Garage"
    assert loaded_entry.options[CONF_SCAN_INTERVAL] == 15
    reload_mock.assert_awaited_once_with(loaded_entry.entry_id)


async def test_repair_issue_removed_when_entry_unloaded_or_deleted(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """An issue raised while offline doesn't outlive the entry."""

    coordinator = loaded_entry.runtime_data.coordinator
    issue_id = f"connection_failed_{loaded_entry.entry_id}"
    issue_registry = ir.async_get(hass)

    with patch.object(
        loaded_entry.runtime_data.bridge,
        "async_read_data",
        AsyncMock(side_effect=hub_module.WebastoModbusError("offline")),
    ):
        for _ in range(FAILURE_ISSUE_THRESHOLD):
            await coordinator.async_refresh()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    assert await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()

    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_migration_keeps_entities_and_device_but_drops_host_from_ids(
    hass: HomeAssistant, wallbox: VirtualWallboxState
) -> None:
    """1.2 entries move to entry-ID based identities without new entities or devices."""

    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Wallbox",
        unique_id=f"{HOST}-{UNIT_ID}",
        version=1,
        minor_version=2,
        data={
            CONF_HOST: HOST,
            CONF_PORT: PORT,
            CONF_UNIT_ID: UNIT_ID,
            CONF_SCAN_INTERVAL: 10,
            CONF_VARIANT: VARIANT_22_KW,
            CONF_MODEL: MODEL_NEXT,
        },
    )
    entry.add_to_hass(hass)
    old_slug = f"{HOST}-{UNIT_ID}"
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, old_slug)}, name="Wallbox"
    )
    sensor = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{old_slug}-charge_point_state",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id="wallbox_charge_point_state",
    )
    legacy_tag = entity_registry.async_get_or_create(
        "text",
        DOMAIN,
        f"{HOST}_{UNIT_ID}_free_charging_tag_id",
        config_entry=entry,
        device_id=device.id,
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    migrated = entity_registry.async_get(sensor.entity_id)
    assert migrated is not None
    assert migrated.unique_id == f"{entry.entry_id}-charge_point_state"
    assert entity_registry.async_get(legacy_tag.entity_id).unique_id == (
        f"{entry.entry_id}-rest-free_charging_tag_id"
    )
    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    assert [d.id for d in devices] == [device.id]
    assert devices[0].identifiers == {(DOMAIN, entry.entry_id)}
    # The entity keeps its entity_id and is backed by live data again.
    assert hass.states.get(sensor.entity_id).state == "available"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_reconfigure_to_new_host_keeps_entities(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Changing the IP keeps the same device, entity IDs and history."""

    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from virtual_wallbox.simulator import register_virtual_wallbox

    entity_registry = er.async_get(hass)
    before = {
        e.entity_id: e.unique_id
        for e in er.async_entries_for_config_entry(entity_registry, loaded_entry.entry_id)
    }

    with register_virtual_wallbox(host="192.0.2.99", port=PORT):
        result = await loaded_entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "192.0.2.99", CONF_PORT: PORT, CONF_UNIT_ID: UNIT_ID, CONF_NAME: ""},
        )
        await hass.async_block_till_done()
        assert result["reason"] == "reconfigure_successful"
        assert loaded_entry.data[CONF_HOST] == "192.0.2.99"

        after = {
            e.entity_id: e.unique_id
            for e in er.async_entries_for_config_entry(entity_registry, loaded_entry.entry_id)
        }
        assert after == before
        devices = dr.async_entries_for_config_entry(dr.async_get(hass), loaded_entry.entry_id)
        assert len(devices) == 1
        assert hass.states.get("sensor.wallbox_charge_point_state").state == "available"

        assert await hass.config_entries.async_unload(loaded_entry.entry_id)
        await hass.async_block_till_done()


async def test_only_stale_devices_can_be_removed(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    from homeassistant.helpers import device_registry as dr

    from custom_components.webasto_next_modbus import async_remove_config_entry_device

    device_registry = dr.async_get(hass)
    current = dr.async_entries_for_config_entry(device_registry, loaded_entry.entry_id)[0]
    stale = device_registry.async_get_or_create(
        config_entry_id=loaded_entry.entry_id, identifiers={(DOMAIN, "198.51.100.1-255")}
    )

    assert not await async_remove_config_entry_device(hass, loaded_entry, current)
    assert await async_remove_config_entry_device(hass, loaded_entry, stale)


async def test_unite_identity_and_session_rfid(hass: HomeAssistant) -> None:
    """The Unite's identity reaches the device page; the RFID is a sensor.

    The text registers hold one UTF-16BE character per register, as on the
    real wallbox (and as evcc's Vestel driver reads them).
    """

    from homeassistant.helpers import device_registry as dr

    from virtual_wallbox.simulator import Scenario, register_virtual_wallbox

    scenario = Scenario(
        unit_id=HA_UNIT_ID,
        model=MODEL_UNITE,
        values={
            "charge_point_state": 0,
            "serial_number": "SN-0001",
            "firmware_version": "v3.187.42",
            "brand": "Ampure",
            "model": "UNITE",
            "session_user_id": "04A1B2C3",
        },
    )
    with register_virtual_wallbox(host=HA_HOST, port=HA_PORT, scenario=scenario) as state:
        # Two characters, two registers: not packed two per register.
        assert state.read_block("input", 230, 3) == [ord("v"), ord("3"), ord(".")]

        entry = make_config_entry(model=MODEL_UNITE)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        assert len(devices) == 1
        assert devices[0].serial_number == "SN-0001"
        assert devices[0].sw_version == "v3.187.42"
        # The brand replaces the default manufacturer, also after the entities
        # were added; the chosen model stays and the wallbox's code is the model ID.
        assert devices[0].manufacturer == "Ampure"
        assert devices[0].model == get_model_display_name(MODEL_UNITE)
        assert devices[0].model_id == "UNITE"

        assert entry.runtime_data.coordinator.data["session_user_id"] == "04A1B2C3"

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("code", "state"), [(0, "single_phase"), (1, "three_phase"), (3, "three_phase")]
)
async def test_unite_polls_the_installed_phases(hass: HomeAssistant, code: int, state: str) -> None:
    """404 is a code (0/1); 3 also means three-phase, in case a firmware reports a count."""

    from homeassistant.helpers import entity_registry as er

    from virtual_wallbox.simulator import Scenario, register_virtual_wallbox

    scenario = Scenario(
        unit_id=HA_UNIT_ID,
        model=MODEL_UNITE,
        values={"charge_point_state": 0, "installed_phases": code},
    )
    with register_virtual_wallbox(host=HA_HOST, port=HA_PORT, scenario=scenario):
        entry = make_config_entry(model=MODEL_UNITE)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert entry.runtime_data.coordinator.data["installed_phases"] == code
        registry = er.async_get(hass)
        unique_id = f"{entry.runtime_data.device_slug}-installed_phases"
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        assert entity_id is not None
        if registry.async_get(entity_id).disabled_by is not None:
            registry.async_update_entity(entity_id, disabled_by=None)
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == state
        assert hass.states.get(entity_id).attributes["options"] == ["single_phase", "three_phase"]

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_next_does_not_read_the_installed_phases() -> None:
    from custom_components.webasto_next_modbus.const import get_readable_registers

    next_keys = {r.key for r in get_readable_registers(MODEL_NEXT)}
    unite_keys = {r.key for r in get_readable_registers(MODEL_UNITE)}
    assert "installed_phases" not in next_keys
    assert "installed_phases" in unite_keys


def _identity_coordinator(hass: HomeAssistant, model: str) -> tuple[Any, Any]:
    from custom_components.webasto_next_modbus.coordinator import WebastoDataCoordinator

    bridge = AsyncMock()
    bridge.async_read_data.return_value = {}
    bridge.notify_reachable = lambda: None
    bridge.charging_paused = False
    coordinator = WebastoDataCoordinator(
        hass, "entry", bridge, timedelta(seconds=10), "slug", model=model
    )
    return coordinator, bridge


async def test_rejected_identity_registers_are_not_asked_again(hass: HomeAssistant) -> None:
    """A register the Unite rejects is not asked again."""

    from custom_components.webasto_next_modbus.hub import WebastoModbusDeviceError

    coordinator, bridge = _identity_coordinator(hass, MODEL_UNITE)
    bridge.async_read_register_single_attempt.side_effect = WebastoModbusDeviceError(
        "illegal address"
    )

    for _ in range(5):
        await coordinator._async_update_data()
        await hass.async_block_till_done()

    # Each of the four registers once: a rejection is a final answer.
    assert bridge.async_read_register_single_attempt.await_count == 4
    bridge.async_read_register.assert_not_awaited()


async def test_silent_identity_registers_cost_one_request_per_round(hass: HomeAssistant) -> None:
    """A timeout ends the round: the other identity registers are not asked."""

    from custom_components.webasto_next_modbus.hub import WebastoModbusError

    coordinator, bridge = _identity_coordinator(hass, MODEL_UNITE)
    bridge.async_read_register_single_attempt.side_effect = WebastoModbusError("timed out")

    for _ in range(5):
        await coordinator._async_update_data()
        await hass.async_block_till_done()

    assert bridge.async_read_register_single_attempt.await_count == 3


async def test_identity_timeout_mid_round_keeps_what_was_read(hass: HomeAssistant) -> None:
    """A later round asks only for the registers still missing."""

    from custom_components.webasto_next_modbus.hub import WebastoModbusError

    coordinator, bridge = _identity_coordinator(hass, MODEL_UNITE)
    asked: list[str] = []
    failures = {"firmware_version": 1}

    async def _read(register: Any) -> str:
        asked.append(register.key)
        if failures.get(register.key):
            failures[register.key] -= 1
            raise WebastoModbusError("timed out")
        return f"{register.key}-value"

    bridge.async_read_register_single_attempt.side_effect = _read

    await coordinator._async_update_data()
    await hass.async_block_till_done()
    assert coordinator._identity == {"serial_number": "serial_number-value"}

    await coordinator._async_update_data()
    await hass.async_block_till_done()
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert asked == ["serial_number", "firmware_version", "firmware_version", "brand", "model"]
    assert set(coordinator._identity) == {"serial_number", "firmware_version", "brand", "model"}


async def test_identity_read_starts_after_the_charging_hold(hass: HomeAssistant) -> None:
    """The 0 A re-assert never queues behind the identity reads."""

    coordinator, bridge = _identity_coordinator(hass, MODEL_UNITE)
    bridge.charging_paused = True
    order: list[str] = []

    async def _reassert() -> None:
        order.append("hold")

    async def _read(register: Any) -> str:
        order.append(register.key)
        return "x"

    bridge.async_reassert_charging_hold.side_effect = _reassert
    bridge.async_read_register_single_attempt.side_effect = _read

    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert order[0] == "hold"
    assert len(order) == 5


async def test_identity_read_does_not_delay_the_poll(hass: HomeAssistant) -> None:
    """The poll and the charging hold after it do not wait for the identity."""

    import asyncio

    coordinator, bridge = _identity_coordinator(hass, MODEL_UNITE)
    bridge.charging_paused = True
    release = asyncio.Event()

    async def _slow_read(_register: Any) -> str:
        await release.wait()
        return "SN-0001"

    bridge.async_read_register_single_attempt.side_effect = _slow_read

    async with asyncio.timeout(1):
        await coordinator._async_update_data()
        # A second poll while the first read still runs starts no second one.
        await coordinator._async_update_data()
    bridge.async_reassert_charging_hold.assert_awaited()
    assert bridge.async_read_register_single_attempt.await_count == 1

    release.set()
    await hass.async_block_till_done()
    assert coordinator._identity["serial_number"] == "SN-0001"


async def test_next_reads_no_identity_registers(hass: HomeAssistant) -> None:
    coordinator, bridge = _identity_coordinator(hass, MODEL_NEXT)

    await coordinator._async_update_data()
    await hass.async_block_till_done()

    bridge.async_read_register_single_attempt.assert_not_awaited()
    bridge.async_read_register.assert_not_awaited()


async def test_unite_shows_the_applied_current_limit(hass: HomeAssistant) -> None:
    """A diagnostic sensor shows 5004 as the wallbox reports it; the number keeps the write."""

    from virtual_wallbox.simulator import Scenario, register_virtual_wallbox

    scenario = Scenario(
        unit_id=HA_UNIT_ID,
        model=MODEL_UNITE,
        values={"charge_point_state": 0, "set_current_a": 10},
    )
    with register_virtual_wallbox(host=HA_HOST, port=HA_PORT, scenario=scenario) as state:
        entry = make_config_entry(model=MODEL_UNITE)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": "number.wallbox_charging_current_limit", "value": 16},
            blocking=True,
        )
        coordinator = entry.runtime_data.coordinator
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert float(hass.states.get("sensor.wallbox_applied_current_limit").state) == 16

        # The wallbox changes the limit by itself (6 A for 0 A without a session).
        state.write_register(5004, 6)
        await coordinator.async_refresh()
        await hass.async_block_till_done()

        assert float(hass.states.get("sensor.wallbox_applied_current_limit").state) == 6
        # The number still shows what was set, so automations that compare
        # their target with it do not write again.
        assert float(hass.states.get("number.wallbox_charging_current_limit").state) == 16

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_next_does_not_poll_the_current_limit() -> None:
    from custom_components.webasto_next_modbus.const import get_readable_registers

    next_keys = {r.key for r in get_readable_registers(MODEL_NEXT)}
    unite_keys = {r.key for r in get_readable_registers(MODEL_UNITE)}
    assert "applied_current_limit_a" not in next_keys
    assert "applied_current_limit_a" in unite_keys
    # The number stays write-only on both models.
    assert "set_current_a" not in next_keys | unite_keys


async def test_migration_skips_foreign_and_taken_unique_ids(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """An entity the migration cannot rename stays as it is; a newer schema is refused."""

    from homeassistant.helpers import entity_registry as er

    entry = make_config_entry()
    entry.add_to_hass(hass)
    old_slug = f"{HA_HOST}-{HA_UNIT_ID}"
    registry = er.async_get(hass)
    ids = ("foreign", f"{old_slug}-charge_power_w", f"{entry.entry_id}-charge_power_w")
    for unique_id in ids:
        registry.async_get_or_create("sensor", DOMAIN, unique_id, config_entry=entry)

    hass.config_entries.async_update_entry(entry, minor_version=2)
    assert await async_migrate_entry(hass, entry)
    found = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert {entity.unique_id for entity in found} == set(ids)
    assert "already taken" in caplog.text

    hass.config_entries.async_update_entry(entry, version=2)
    assert not await async_migrate_entry(hass, entry)
