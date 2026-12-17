"""Tests for the optional REST API host (web interface on another address)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.webasto_next_modbus.config_flow import (
    WebastoConfigFlow,
    WebastoOptionsFlow,
)
from custom_components.webasto_next_modbus.const import (
    CONF_REST_ENABLED,
    CONF_REST_HOST,
    CONF_REST_PASSWORD,
    CONF_REST_USERNAME,
    CONF_SCAN_INTERVAL,
    CONF_UNIT_ID,
    CONF_VARIANT,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DEFAULT_VARIANT,
    rest_host,
)
from custom_components.webasto_next_modbus.diagnostics import _redact_host
from custom_components.webasto_next_modbus.rest_coordinator import build_rest_client

MODBUS_HOST = "192.0.2.3"
WEB_HOST = "192.0.2.50"
DATA = {CONF_HOST: MODBUS_HOST, CONF_PORT: DEFAULT_PORT, CONF_UNIT_ID: DEFAULT_UNIT_ID}
VALIDATE = "custom_components.webasto_next_modbus.config_flow._async_validate_rest"


def test_rest_host_falls_back_to_the_modbus_host() -> None:
    assert rest_host(DATA, {}) == MODBUS_HOST
    assert rest_host(DATA, {CONF_REST_HOST: ""}) == MODBUS_HOST
    assert rest_host(DATA, {CONF_REST_HOST: WEB_HOST}) == WEB_HOST


def test_rest_client_uses_the_rest_host() -> None:
    entry = MockConfigEntry(
        domain="webasto_next_modbus",
        data=DATA,
        options={
            CONF_REST_ENABLED: True,
            CONF_REST_PASSWORD: "secret",
            CONF_REST_HOST: WEB_HOST,
        },
    )
    with patch("custom_components.webasto_next_modbus.rest_coordinator.async_get_clientsession"):
        client = build_rest_client(MagicMock(), entry, "next")

    assert client is not None
    assert client._base_url == f"https://{WEB_HOST}/api"


async def _submit_options(user_input: dict[str, object]) -> tuple[Any, AsyncMock]:
    entry = MockConfigEntry(
        domain="webasto_next_modbus",
        data=DATA,
        options={CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL, CONF_VARIANT: DEFAULT_VARIANT},
    )
    flow = WebastoOptionsFlow()
    flow.hass = MagicMock()
    with (
        patch.object(
            WebastoOptionsFlow, "config_entry", new_callable=PropertyMock, return_value=entry
        ),
        patch(VALIDATE, AsyncMock()) as validate,
    ):
        result = await flow.async_step_init(
            {
                CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                CONF_VARIANT: DEFAULT_VARIANT,
                CONF_REST_ENABLED: True,
                CONF_REST_USERNAME: "admin",
                CONF_REST_PASSWORD: "secret",
                **user_input,
            }
        )
    return result, validate


async def _run_options_flow(user_input: dict[str, object]) -> tuple[dict, AsyncMock]:
    result, validate = await _submit_options(user_input)
    assert result.get("type") == FlowResultType.CREATE_ENTRY
    return dict(result["data"]), validate


@pytest.mark.parametrize(
    ("entered", "stored", "validated"),
    [
        (f" {WEB_HOST} ", WEB_HOST, WEB_HOST),
        ("", None, MODBUS_HOST),
    ],
)
async def test_options_flow_stores_and_validates_the_rest_host(
    entered: str, stored: str | None, validated: str
) -> None:
    data, validate = await _run_options_flow({CONF_REST_HOST: entered})

    assert data.get(CONF_REST_HOST) == stored
    assert validate.await_args.args[1] == validated


@pytest.mark.parametrize(
    "entered",
    [
        "https://192.0.2.50",
        "wallbox:8443",
        "192.0.2.50:443",
        "wallbox/api",
        "wall box",
        "[2001:db8::1]",
    ],
)
async def test_options_flow_rejects_a_rest_host_with_scheme_port_or_path(entered: str) -> None:
    result, validate = await _submit_options({CONF_REST_HOST: entered})

    assert result.get("type") == FlowResultType.FORM
    assert result.get("errors") == {CONF_REST_HOST: "invalid_rest_host"}
    validate.assert_not_awaited()


@pytest.mark.parametrize("entered", ["wallbox", "wallbox.local", "2001:db8::1", "192.0.2.50"])
async def test_options_flow_accepts_a_hostname_or_ip_address(entered: str) -> None:
    data, validate = await _run_options_flow({CONF_REST_HOST: entered})

    assert data.get(CONF_REST_HOST) == entered
    assert validate.await_args.args[1] == entered


async def test_options_flow_ignores_an_invalid_rest_host_when_rest_is_off() -> None:
    result, validate = await _submit_options(
        {CONF_REST_ENABLED: False, CONF_REST_HOST: "https://192.0.2.50"}
    )

    assert result.get("type") == FlowResultType.CREATE_ENTRY
    assert CONF_REST_HOST not in result["data"]
    validate.assert_not_awaited()


async def test_reauth_uses_the_rest_host() -> None:
    entry = MockConfigEntry(
        domain="webasto_next_modbus",
        data=DATA,
        options={CONF_REST_ENABLED: True, CONF_REST_USERNAME: "admin", CONF_REST_HOST: WEB_HOST},
    )
    flow = WebastoConfigFlow()
    flow.hass = MagicMock()

    with (
        patch.object(WebastoConfigFlow, "_get_reauth_entry", return_value=entry),
        patch(VALIDATE, AsyncMock()) as validate,
    ):
        form = await flow.async_step_reauth_confirm()
        await flow.async_step_reauth_confirm(
            {CONF_REST_USERNAME: "admin", CONF_REST_PASSWORD: "new"}
        )

    assert form.get("description_placeholders") == {"host": WEB_HOST}
    assert validate.await_args.args[1] == WEB_HOST


def test_diagnostics_redact_both_hosts() -> None:
    text = f"failed for {MODBUS_HOST} and {WEB_HOST}"

    assert _redact_host(text, MODBUS_HOST, WEB_HOST) == "failed for **REDACTED** and **REDACTED**"
