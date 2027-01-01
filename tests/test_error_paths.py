"""What the user gets when the wallbox refuses or sends nonsense (real Home Assistant)."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from typing import Any
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry, mock_restore_cache_with_extra_data

from custom_components.webasto_next_modbus.const import (
    CONF_REST_ENABLED,
    CONF_REST_PASSWORD,
    CONF_REST_USERNAME,
    DOMAIN,
    MODEL_NEXT,
    MODEL_UNITE,
    SIGNAL_REGISTER_WRITTEN,
    get_max_current_for_variant,
    get_register,
)
from custom_components.webasto_next_modbus.hub import ModbusBridge, WebastoModbusError
from custom_components.webasto_next_modbus.rest_client import RestClient, RestClientError, RestData
from tests.conftest import HA_HOST, HA_PORT, HA_UNIT_ID, make_config_entry
from virtual_wallbox.simulator import Scenario, register_virtual_wallbox

pytestmark = pytest.mark.usefixtures("fake_modbus")

REST = {CONF_REST_ENABLED: True, CONF_REST_USERNAME: "admin", CONF_REST_PASSWORD: "secret"}
LIMIT = "number.wallbox_charging_current_limit"
MODELS = pytest.mark.parametrize("model", [MODEL_NEXT, MODEL_UNITE])


@pytest.fixture(autouse=True)
def _enable_all_entities() -> Generator[None]:
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


@pytest.fixture
async def setup(hass: HomeAssistant) -> AsyncGenerator[Any]:
    """Set up an entry with or without the REST API."""

    entries: list[MockConfigEntry] = []
    data = RestData(
        led_brightness=40,
        led_dimming_level="mid",
        randomised_delay=600,
        free_charging_enabled=False,
        free_charging_tag_id="TAG",
        authorization_mode="local_list",
        active_errors=["E1", "E2"],
        reported_fields=("authorization_mode",),
    )

    async def _setup(model: str, options: dict[str, Any] | None = None) -> MockConfigEntry:
        entry: MockConfigEntry = make_config_entry(model=model, options=options)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        rest = entry.runtime_data.rest_coordinator
        if rest is not None:
            await rest.initial_refresh
            await hass.async_block_till_done()
        entries.append(entry)
        return entry

    with (
        register_virtual_wallbox(host=HA_HOST, port=HA_PORT, scenario=Scenario(HA_UNIT_ID)),
        patch.object(RestClient, "get_data", AsyncMock(return_value=data)),
    ):
        yield _setup
        for entry in entries:
            if entry.state is ConfigEntryState.LOADED:
                assert await hass.config_entries.async_unload(entry.entry_id)
                await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("model", "method", "service", "entity_id", "data"),
    [
        (MODEL_NEXT, "set_led_brightness", "number.set_value", "led_brightness", {"value": 80}),
        (
            MODEL_UNITE,
            "set_randomised_delay",
            "number.set_value",
            "randomised_start_delay",
            {"value": 60},
        ),
        (
            MODEL_UNITE,
            "set_led_dimming_level",
            "select.select_option",
            "led_dimming_level",
            {"option": "high"},
        ),
        (
            MODEL_NEXT,
            "set_free_charging_tag_id",
            "text.set_value",
            "free_charging_tag_id",
            {"value": "NEW"},
        ),
        (
            MODEL_UNITE,
            "set_free_charging_tag_id",
            "text.set_value",
            "free_charging_tag_id",
            {"value": "NEW"},
        ),
        (MODEL_NEXT, "restart_system", "button.press", "restart_wallbox", {}),
        (MODEL_UNITE, "restart_system", "button.press", "restart_wallbox", {}),
    ],
)
async def test_rest_entity_writes(
    hass: HomeAssistant,
    setup: Any,
    model: str,
    method: str,
    service: str,
    entity_id: str,
    data: dict[str, Any],
) -> None:
    """A write reaches the client; a failed one raises and restores the old state."""

    await setup(model, REST)
    domain, action = service.split(".")
    call = {ATTR_ENTITY_ID: f"{domain}.wallbox_{entity_id}", **data}

    with patch.object(RestClient, method, AsyncMock(side_effect=RestClientError("no"))) as write:
        before = hass.states.get(call[ATTR_ENTITY_ID])
        assert before is not None
        with pytest.raises(HomeAssistantError, match="no"):
            await hass.services.async_call(domain, action, call, blocking=True)
        if domain != "button":
            assert hass.states.get(call[ATTR_ENTITY_ID]).state == before.state

        write.side_effect = None
        await hass.services.async_call(domain, action, call, blocking=True)
        assert write.await_args.args == tuple(data.values())


@MODELS
@pytest.mark.parametrize(
    ("action", "method", "data"),
    [
        ("set_free_charging", "set_free_charging", {"enabled": True}),
        ("restart_wallbox", "restart_system", {}),
    ],
)
async def test_rest_actions(
    hass: HomeAssistant, setup: Any, model: str, action: str, method: str, data: dict[str, Any]
) -> None:
    await setup(model, REST)
    with patch.object(RestClient, method, AsyncMock()) as write:
        await hass.services.async_call(DOMAIN, action, data, blocking=True)
        write.assert_awaited_once_with(*data.values())
        write.side_effect = RestClientError("no")
        with pytest.raises(HomeAssistantError, match="no"):
            await hass.services.async_call(DOMAIN, action, data, blocking=True)


async def test_led_brightness_action_failure(hass: HomeAssistant, setup: Any) -> None:
    await setup(MODEL_NEXT, REST)
    with (
        patch.object(
            RestClient, "set_led_brightness", AsyncMock(side_effect=RestClientError("no"))
        ),
        pytest.raises(HomeAssistantError, match="no"),
    ):
        await hass.services.async_call(
            DOMAIN, "set_led_brightness", {"brightness": 10}, blocking=True
        )


async def test_authorization_mode_keeps_the_choice_until_the_wallbox_confirms_it(
    hass: HomeAssistant, setup: Any
) -> None:
    entry = await setup(MODEL_UNITE, REST)
    rest = entry.runtime_data.rest_coordinator
    entity_id = "select.wallbox_authorization_mode"
    assert hass.states.get(entity_id).state == "local_list"

    with patch.object(RestClient, "set_unite_setting", AsyncMock()):
        await hass.services.async_call(
            "select",
            "select_option",
            {ATTR_ENTITY_ID: entity_id, "option": "accept_all"},
            blocking=True,
        )
    # The refresh after the write still returned the old mode.
    assert hass.states.get(entity_id).state == "accept_all"

    for mode in ("accept_all", "local_list"):
        with patch.object(
            RestClient, "get_data", AsyncMock(return_value=RestData(authorization_mode=mode))
        ):
            await rest.async_refresh()
        assert hass.states.get(entity_id).state == mode


@pytest.mark.parametrize(
    ("data", "sw_version", "macs"),
    [
        (RestData(mac_address_wifi="AA:BB:CC:DD:EE:FF"), None, {"aa:bb:cc:dd:ee:ff"}),
        (RestData(comboard_sw_version="3.1"), "3.1", set()),
    ],
)
async def test_device_page_with_partial_rest_data(
    hass: HomeAssistant, setup: Any, data: RestData, sw_version: str | None, macs: set[str]
) -> None:
    with patch.object(RestClient, "get_data", AsyncMock(return_value=data)):
        entry = await setup(MODEL_NEXT, REST)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.sw_version == sw_version
    assert {value for _, value in device.connections} == macs


@MODELS
@pytest.mark.parametrize("options", [None, {CONF_REST_ENABLED: True}])
async def test_rest_action_without_rest(
    hass: HomeAssistant, setup: Any, model: str, options: dict[str, Any] | None
) -> None:
    """The REST API is off, or on without a password."""

    await setup(model, options)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "restart_wallbox", {}, blocking=True)
    assert err.value.translation_key == "rest_not_enabled"


async def test_several_rest_errors_are_joined(hass: HomeAssistant, setup: Any) -> None:
    await setup(MODEL_NEXT, REST)
    assert hass.states.get("sensor.wallbox_active_errors").state == "E1, E2"


@MODELS
async def test_modbus_write_failures(hass: HomeAssistant, setup: Any, model: str) -> None:
    await setup(model)
    calls: list[tuple[str, str, dict[str, Any]]] = [
        (DOMAIN, "send_keepalive", {}),
        ("number", "set_value", {ATTR_ENTITY_ID: LIMIT, "value": 10}),
    ]
    if model == MODEL_NEXT:
        calls.append(("button", "press", {ATTR_ENTITY_ID: "button.wallbox_start_charging"}))
    error = AsyncMock(side_effect=WebastoModbusError("no"))
    with (
        patch.object(ModbusBridge, "async_write_register", error),
        patch.object(ModbusBridge, "async_send_session_command", error),
    ):
        for domain, action, data in calls:
            with pytest.raises(HomeAssistantError, match="no"):
                await hass.services.async_call(domain, action, data, blocking=True)


@MODELS
async def test_current_below_the_minimum_is_rejected(
    hass: HomeAssistant, setup: Any, model: str
) -> None:
    """1 to 5 A do not exist in the charging standard; 0 A pauses."""

    await setup(model)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: LIMIT, "value": 3}, blocking=True
        )


async def test_fractional_current_is_rejected(hass: HomeAssistant, setup: Any) -> None:
    await setup(MODEL_NEXT)
    with pytest.raises(vol.Invalid, match="whole number"):
        await hass.services.async_call(DOMAIN, "set_current", {"amps": 10.5}, blocking=True)


@MODELS
@pytest.mark.parametrize(("stored", "state"), [(12.0, "12.0"), ("broken", STATE_UNKNOWN)])
async def test_limit_is_restored_when_the_wallbox_does_not_answer(
    hass: HomeAssistant, setup: Any, model: str, stored: Any, state: str
) -> None:
    """The stored limit is shown, and a failed attempt to write it again only logs."""

    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(LIMIT, str(stored)),
                {
                    "native_max_value": 32,
                    "native_min_value": 0,
                    "native_step": 1,
                    "native_unit_of_measurement": "A",
                    "native_value": stored,
                },
            )
        ],
    )
    error = AsyncMock(side_effect=WebastoModbusError("no"))
    with (
        patch.object(ModbusBridge, "async_read_register", error),
        patch.object(ModbusBridge, "async_write_register", error),
    ):
        await setup(model)
        await hass.async_block_till_done(wait_background_tasks=False)
        assert hass.states.get(LIMIT).state == state


@MODELS
async def test_limit_ignores_an_invalid_written_value(
    hass: HomeAssistant, setup: Any, model: str
) -> None:
    from homeassistant.helpers.dispatcher import async_dispatcher_send

    entry = await setup(model)
    slug = entry.runtime_data.device_slug
    async_dispatcher_send(hass, SIGNAL_REGISTER_WRITTEN, slug, "set_current_a", 11)
    async_dispatcher_send(hass, SIGNAL_REGISTER_WRITTEN, slug, "set_current_a", "broken")
    await hass.async_block_till_done()
    assert hass.states.get(LIMIT).state == "11"


@MODELS
async def test_unusable_poll_values(hass: HomeAssistant, setup: Any, model: str) -> None:
    """Values that are not numbers leave states unknown and fire no triggers."""

    entry = await setup(model)
    coordinator = entry.runtime_data.coordinator
    keys = ("charging_state", "cable_state", "fault_code", "session_start_time")
    broken = dict.fromkeys(keys, "broken")
    with patch.object(ModbusBridge, "async_read_data", AsyncMock(return_value=broken)):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert coordinator.last_update_success
    assert hass.states.get("binary_sensor.wallbox_charging").state == STATE_UNKNOWN


def test_unknown_register_and_variant() -> None:
    with pytest.raises(KeyError):
        get_register("does_not_exist")
    assert get_max_current_for_variant(None) == get_max_current_for_variant("22kw")


async def test_entry_waits_when_the_modbus_connection_is_refused(hass: HomeAssistant) -> None:
    entry = make_config_entry()
    entry.add_to_hass(hass)
    with patch(
        "custom_components.webasto_next_modbus.async_get_unit",
        side_effect=HomeAssistantError("other settings"),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


@MODELS
async def test_failed_unload_keeps_the_runtime(hass: HomeAssistant, setup: Any, model: str) -> None:
    from custom_components.webasto_next_modbus import async_unload_entry

    entry = await setup(model)
    with patch.object(hass.config_entries, "async_unload_platforms", AsyncMock(return_value=False)):
        assert not await async_unload_entry(hass, entry)
    await entry.runtime_data.coordinator.async_refresh()
    assert entry.runtime_data.coordinator.last_update_success
