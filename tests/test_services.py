"""Service handler and runtime resolution tests for the Webasto Next Modbus integration."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.webasto_next_modbus import (
    DOMAIN,
    KEEPALIVE_TRIGGER_VALUE,
    TRIGGER_KEEPALIVE_SENT,
    RuntimeData,
    _async_service_send_keepalive,
    _async_service_set_current,
    _async_service_set_failsafe,
    _async_service_set_led_brightness,
    _async_service_start_session,
    _async_service_stop_session,
    _resolve_runtime,
)
from custom_components.webasto_next_modbus.const import (
    MODEL_NEXT,
    MODEL_UNITE,
    SESSION_COMMAND_START_VALUE,
    SESSION_COMMAND_STOP_VALUE,
    SIGNAL_REGISTER_WRITTEN,
    VARIANT_11_KW,
    VARIANT_22_KW,
    get_max_current_for_variant,
    get_register,
)
from custom_components.webasto_next_modbus.coordinator import WebastoDataCoordinator
from custom_components.webasto_next_modbus.hub import ModbusBridge, WebastoModbusError


def _make_hass(runtime_map: dict[str, RuntimeData] | None) -> HomeAssistant:
    """Create a minimal HomeAssistant stub exposing loaded entries with runtime_data.

    The integration looks up runtime data via
    ``hass.config_entries.async_loaded_entries(DOMAIN)`` and reads
    ``entry.runtime_data`` from each. We fake that surface here so the unit
    tests can construct a hass-like object without spinning up the real core.
    """

    entries: list[SimpleNamespace] = []
    if runtime_map is not None:
        entries = [
            SimpleNamespace(entry_id=entry_id, runtime_data=runtime)
            for entry_id, runtime in runtime_map.items()
        ]

    def _async_loaded_entries(domain: str) -> list[SimpleNamespace]:
        return list(entries) if domain == DOMAIN else []

    config_entries = SimpleNamespace(async_loaded_entries=_async_loaded_entries)
    hass = cast(HomeAssistant, SimpleNamespace(data={}, config_entries=config_entries))
    return hass


def _make_call(data: dict[str, Any], hass: HomeAssistant | None = None) -> ServiceCall:
    call = cast(ServiceCall, SimpleNamespace(data=data))
    if hass is not None:
        call.hass = hass  # type: ignore[attr-defined]
    return call


def _make_runtime(variant: str = VARIANT_22_KW) -> RuntimeData:
    bridge = cast(ModbusBridge, SimpleNamespace())
    bridge.async_write_register = AsyncMock()  # type: ignore[attr-defined]
    bridge.async_send_session_command = AsyncMock()  # type: ignore[attr-defined]
    coordinator = cast(WebastoDataCoordinator, SimpleNamespace())
    coordinator.async_request_refresh = AsyncMock()  # type: ignore[attr-defined]
    return RuntimeData(
        bridge=bridge,
        coordinator=coordinator,
        variant=variant,
        max_current=get_max_current_for_variant(variant),
        device_slug="test-entry",
        device_name="Test Wallbox",
    )


@pytest.fixture
def dispatcher_stub():
    with patch("custom_components.webasto_next_modbus.async_dispatcher_send") as mock_dispatch:
        yield mock_dispatch


def test_resolve_runtime_single_entry() -> None:
    """Single configured wallbox should resolve without config_entry_id."""

    runtime = _make_runtime()
    hass = _make_hass({"entry": runtime})
    call = _make_call({})

    result = _resolve_runtime(hass, call)

    assert result is runtime


def test_resolve_runtime_requires_entry_id() -> None:
    """When multiple wallboxes exist, config_entry_id must be provided."""

    runtime_a = _make_runtime()
    runtime_b = _make_runtime()
    hass = _make_hass({"entry_a": runtime_a, "entry_b": runtime_b})

    call_missing = _make_call({})
    with pytest.raises(ServiceValidationError):
        _resolve_runtime(hass, call_missing)

    call = _make_call({"config_entry_id": "entry_b"})
    assert _resolve_runtime(hass, call) is runtime_b


def test_resolve_runtime_missing_runtime_data() -> None:
    """Raise an error if runtime data has not been stored yet."""

    hass = _make_hass({"entry": cast(RuntimeData, SimpleNamespace())})
    call = _make_call({})

    with pytest.raises(ServiceValidationError):
        _resolve_runtime(hass, call)


@pytest.mark.asyncio
async def test_service_set_current_clamps_and_refreshes(dispatcher_stub) -> None:
    """Current service should clamp value and trigger coordinator refresh."""

    runtime = _make_runtime()
    hass = _make_hass({"entry": runtime})
    call = _make_call({"amps": 40}, hass=hass)

    register = get_register("set_current_a")

    await _async_service_set_current(call)

    runtime.bridge.async_write_register.assert_awaited_once_with(  # type: ignore[attr-defined]
        register,
        runtime.max_current,
    )
    runtime.coordinator.async_request_refresh.assert_awaited_once()  # type: ignore[attr-defined]
    dispatcher_stub.assert_called_once_with(
        call.hass,
        SIGNAL_REGISTER_WRITTEN,
        runtime.device_slug,
        register.key,
        runtime.max_current,
    )


@pytest.mark.asyncio
async def test_service_set_failsafe_writes_optional_timeout(dispatcher_stub) -> None:
    """Failsafe service should write both registers when timeout provided."""

    runtime = _make_runtime(VARIANT_11_KW)
    hass = _make_hass({"entry": runtime})
    call = _make_call({"amps": 32, "timeout_s": 90}, hass=hass)

    current_register = get_register("failsafe_current_a")
    timeout_register = get_register("failsafe_timeout_s")

    await _async_service_set_failsafe(call)

    runtime.bridge.async_write_register.assert_any_await(  # type: ignore[attr-defined]
        current_register,
        runtime.max_current,
    )
    runtime.bridge.async_write_register.assert_any_await(  # type: ignore[attr-defined]
        timeout_register,
        90,
    )
    runtime.coordinator.async_request_refresh.assert_awaited_once()  # type: ignore[attr-defined]
    assert dispatcher_stub.call_count == 2
    dispatcher_stub.assert_any_call(
        call.hass,
        SIGNAL_REGISTER_WRITTEN,
        runtime.device_slug,
        current_register.key,
        runtime.max_current,
    )
    dispatcher_stub.assert_any_call(
        call.hass,
        SIGNAL_REGISTER_WRITTEN,
        runtime.device_slug,
        timeout_register.key,
        90,
    )


@pytest.mark.asyncio
async def test_service_variant_limits_current(dispatcher_stub) -> None:
    """Clamp current service to the variant limit when below register max."""

    runtime = _make_runtime(variant=VARIANT_11_KW)
    hass = _make_hass({"entry": runtime})
    call = _make_call({"amps": 40}, hass=hass)

    register = get_register("set_current_a")

    await _async_service_set_current(call)

    runtime.bridge.async_write_register.assert_awaited_once_with(  # type: ignore[attr-defined]
        register,
        runtime.max_current,
    )
    runtime.coordinator.async_request_refresh.assert_awaited_once()  # type: ignore[attr-defined]
    dispatcher_stub.assert_called_once_with(
        call.hass,
        SIGNAL_REGISTER_WRITTEN,
        runtime.device_slug,
        register.key,
        runtime.max_current,
    )


@pytest.mark.asyncio
async def test_service_variant_limits_failsafe(dispatcher_stub) -> None:
    """Clamp failsafe current to the variant limit."""

    runtime = _make_runtime(variant=VARIANT_11_KW)
    hass = _make_hass({"entry": runtime})
    call = _make_call({"amps": 40}, hass=hass)

    current_register = get_register("failsafe_current_a")

    await _async_service_set_failsafe(call)

    runtime.bridge.async_write_register.assert_any_await(  # type: ignore[attr-defined]
        current_register,
        runtime.max_current,
    )
    runtime.coordinator.async_request_refresh.assert_awaited_once()  # type: ignore[attr-defined]
    dispatcher_stub.assert_called_once_with(
        call.hass,
        SIGNAL_REGISTER_WRITTEN,
        runtime.device_slug,
        current_register.key,
        runtime.max_current,
    )


@pytest.mark.asyncio
async def test_service_send_keepalive_triggers_write_and_refresh(dispatcher_stub) -> None:
    """Keepalive service writes the trigger value and refreshes coordinator."""

    runtime = _make_runtime()
    hass = _make_hass({"entry": runtime})
    call = _make_call({}, hass=hass)

    register = get_register("send_keepalive")

    with patch("custom_components.webasto_next_modbus.async_fire_device_trigger") as mock_fire:
        await _async_service_send_keepalive(call)

    runtime.bridge.async_write_register.assert_awaited_once_with(  # type: ignore[attr-defined]
        register,
        KEEPALIVE_TRIGGER_VALUE,
    )
    runtime.coordinator.async_request_refresh.assert_awaited_once()  # type: ignore[attr-defined]
    mock_fire.assert_called_once_with(
        call.hass,
        runtime.device_slug,
        TRIGGER_KEEPALIVE_SENT,
        {"source": "service"},
    )
    dispatcher_stub.assert_not_called()


@pytest.mark.asyncio
async def test_service_start_session_writes_command(dispatcher_stub) -> None:
    """Start session service should write the start command."""

    runtime = _make_runtime()
    hass = _make_hass({"entry": runtime})
    call = _make_call({}, hass=hass)

    await _async_service_start_session(call)

    runtime.bridge.async_send_session_command.assert_awaited_once_with(  # type: ignore[attr-defined]
        SESSION_COMMAND_START_VALUE
    )
    runtime.coordinator.async_request_refresh.assert_awaited_once()  # type: ignore[attr-defined]
    dispatcher_stub.assert_not_called()


@pytest.mark.asyncio
async def test_service_stop_session_writes_command(dispatcher_stub) -> None:
    """Stop session service should write the stop command."""

    runtime = _make_runtime()
    hass = _make_hass({"entry": runtime})
    call = _make_call({}, hass=hass)

    await _async_service_stop_session(call)

    runtime.bridge.async_send_session_command.assert_awaited_once_with(  # type: ignore[attr-defined]
        SESSION_COMMAND_STOP_VALUE
    )
    runtime.coordinator.async_request_refresh.assert_awaited_once()  # type: ignore[attr-defined]
    dispatcher_stub.assert_not_called()


@pytest.mark.asyncio
async def test_session_services_surface_errors(dispatcher_stub) -> None:
    """Modbus errors should bubble up as HomeAssistantError."""

    runtime = _make_runtime()
    runtime.bridge.async_send_session_command.side_effect = WebastoModbusError("boom")  # type: ignore[attr-defined]
    hass = _make_hass({"entry": runtime})
    call = _make_call({}, hass=hass)

    with pytest.raises(HomeAssistantError):
        await _async_service_start_session(call)
    dispatcher_stub.assert_not_called()


@pytest.mark.asyncio
async def test_service_write_errors_surface_as_homeassistant_error(dispatcher_stub) -> None:
    """A Modbus write failure should surface as a HomeAssistantError."""

    runtime = _make_runtime()
    runtime.bridge.async_write_register.side_effect = WebastoModbusError("boom")  # type: ignore[attr-defined]
    hass = _make_hass({"entry": runtime})
    call = _make_call({"amps": 10}, hass=hass)

    with pytest.raises(HomeAssistantError):
        await _async_service_set_current(call)
    dispatcher_stub.assert_not_called()


@pytest.mark.asyncio
async def test_service_set_led_brightness_is_not_supported_on_unite() -> None:
    """The Unite has no brightness: a validation error, and nothing is sent."""

    runtime = _make_runtime()
    runtime.model = MODEL_UNITE
    rest = SimpleNamespace(
        client=SimpleNamespace(set_led_brightness=AsyncMock()),
        async_refresh_after_write=AsyncMock(),
    )
    runtime.rest_coordinator = rest  # type: ignore[assignment]
    call = _make_call({"brightness": 50}, hass=_make_hass({"entry": runtime}))

    with pytest.raises(ServiceValidationError) as err:
        await _async_service_set_led_brightness(call)

    assert err.value.translation_key == "led_brightness_unsupported"
    rest.client.set_led_brightness.assert_not_awaited()


@pytest.mark.asyncio
async def test_service_set_led_brightness_on_unite_without_rest() -> None:
    """Without the REST API a Unite still gets the model error, not "enable REST"."""

    runtime = _make_runtime()
    runtime.model = MODEL_UNITE
    runtime.rest_coordinator = None
    call = _make_call({"brightness": 50}, hass=_make_hass({"entry": runtime}))

    with pytest.raises(ServiceValidationError) as err:
        await _async_service_set_led_brightness(call)

    assert err.value.translation_key == "led_brightness_unsupported"


@pytest.mark.asyncio
async def test_service_set_led_brightness_writes_on_next() -> None:
    """The Next still gets the brightness, followed by a REST refresh."""

    runtime = _make_runtime()
    runtime.model = MODEL_NEXT
    rest = SimpleNamespace(
        client=SimpleNamespace(set_led_brightness=AsyncMock()),
        async_refresh_after_write=AsyncMock(),
    )
    runtime.rest_coordinator = rest  # type: ignore[assignment]
    call = _make_call({"brightness": 50}, hass=_make_hass({"entry": runtime}))

    await _async_service_set_led_brightness(call)

    rest.client.set_led_brightness.assert_awaited_once_with(50)
    rest.async_refresh_after_write.assert_awaited_once()


@pytest.mark.asyncio
async def test_service_set_failsafe_says_the_current_was_set_when_the_timeout_fails(
    dispatcher_stub,
) -> None:
    """The two registers are written one by one: the error names what is set."""

    runtime = _make_runtime()
    timeout_register = get_register("failsafe_timeout_s")

    async def _write(register, value):
        if register.key == timeout_register.key:
            raise WebastoModbusError("timeout write failed")

    runtime.bridge.async_write_register.side_effect = _write  # type: ignore[attr-defined]
    call = _make_call({"amps": 10, "timeout_s": 90}, hass=_make_hass({"entry": runtime}))

    with pytest.raises(HomeAssistantError) as err:
        await _async_service_set_failsafe(call)

    assert err.value.translation_key == "failsafe_timeout_write_failed"
    assert err.value.translation_placeholders == {
        "amps": "10",
        "error": "timeout write failed",
    }
    # No rollback: the current stays as the user asked.
    writes = [
        (c.args[0].key, c.args[1])
        for c in runtime.bridge.async_write_register.await_args_list  # type: ignore[attr-defined]
    ]
    assert writes == [("failsafe_current_a", 10), ("failsafe_timeout_s", 90)]
