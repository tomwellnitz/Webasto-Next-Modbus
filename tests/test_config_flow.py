"""Config, reauth, reconfigure, discovery and options flow tests."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_IGNORE,
    SOURCE_USER,
    ConfigEntry,
    ConfigFlowResult,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from pytest_homeassistant.common import MockConfigEntry

from custom_components.webasto_next_modbus import config_flow
from custom_components.webasto_next_modbus.const import (
    CONF_CHARGING_CONTROL,
    CONF_DHCP_HOSTNAME,
    CONF_DHCP_MAC,
    CONF_MODEL,
    CONF_NAME,
    CONF_REST_ENABLED,
    CONF_REST_HOST,
    CONF_REST_PASSWORD,
    CONF_REST_USERNAME,
    CONF_SCAN_INTERVAL,
    CONF_UNIT_ID,
    CONF_VARIANT,
    DOMAIN,
    MODEL_NEXT,
    MODEL_UNITE,
    VARIANT_11_KW,
    VARIANT_22_KW,
)
from custom_components.webasto_next_modbus.hub import ModbusBridge, WebastoModbusError
from custom_components.webasto_next_modbus.rest_client import (
    AuthenticationError,
    RestClient,
    RestClientError,
)
from tests.conftest import HA_HOST, HA_PORT, HA_UNIT_ID, make_config_entry
from virtual_wallbox.simulator import Scenario, VirtualWallboxState, register_virtual_wallbox

pytestmark = pytest.mark.usefixtures("fake_modbus", "setup_entry")

NEW_HOST = "192.0.2.99"
HOSTNAME = "next-ws123456"
MAC = "aa:bb:cc:00:00:01"
OTHER_MAC = "aa:bb:cc:00:00:02"
UNITE_MAC = "90:98:77:00:00:01"
UNITE_MAC_2 = "90:98:77:00:00:02"
CONNECTION = {CONF_HOST: HA_HOST, CONF_PORT: HA_PORT, CONF_UNIT_ID: HA_UNIT_ID}
SETTINGS = {CONF_SCAN_INTERVAL: 5, CONF_MODEL: MODEL_NEXT, CONF_VARIANT: VARIANT_22_KW}
CREDENTIALS = {CONF_REST_USERNAME: "admin", CONF_REST_PASSWORD: "new"}

CONNECTION_ERRORS = pytest.mark.parametrize(
    ("exception", "error"),
    [
        (WebastoModbusError("offline"), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
        (RuntimeError("boom"), "unknown"),
    ],
)
REST_ERRORS = pytest.mark.parametrize(
    ("exception", "error"),
    [
        (AuthenticationError("rejected"), "invalid_auth"),
        (RestClientError("offline"), "rest_cannot_connect"),
    ],
)


@pytest.fixture
def setup_entry() -> Generator[AsyncMock]:
    """Skip the entry setup: these tests are about the flows."""

    with patch(
        "custom_components.webasto_next_modbus.async_setup_entry", AsyncMock(return_value=True)
    ) as mock:
        yield mock


@pytest.fixture
def modbus_test() -> Generator[AsyncMock]:
    """Replace the Modbus test read; answers by default."""

    with patch.object(ModbusBridge, "async_test_connection", AsyncMock()) as mock:
        yield mock


@pytest.fixture
def rest_login() -> Generator[AsyncMock]:
    """Replace the REST login; accepts every password by default."""

    with patch.object(RestClient, "connect", AsyncMock()) as mock:
        yield mock


async def _add(hass: HomeAssistant, **kwargs: Any) -> MockConfigEntry:
    entry: MockConfigEntry = make_config_entry(**kwargs)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    return entry


async def _submit(hass: HomeAssistant, result: Any, data: dict[str, Any]) -> ConfigFlowResult:
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


# --------------------------------------------------------------------------- #
# User step
# --------------------------------------------------------------------------- #


@pytest.mark.usefixtures("wallbox")
@pytest.mark.parametrize(
    ("name", "title"),
    [("", f"{HA_HOST} (unit {HA_UNIT_ID})"), (" Garage ", "Garage")],
)
async def test_user_flow(hass: HomeAssistant, name: str, title: str) -> None:
    """The real connection test passes and the entry separates data and options."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await _submit(hass, result, {**CONNECTION, **SETTINGS, CONF_NAME: name})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == title
    assert result["data"] == CONNECTION
    expected = {**SETTINGS, CONF_NAME: "Garage"} if name else SETTINGS
    assert result["options"] == expected
    assert result["result"].unique_id == f"{HA_HOST}-{HA_UNIT_ID}"


async def test_user_flow_unite(hass: HomeAssistant, modbus_test: AsyncMock) -> None:
    """The model is stored as an option."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await _submit(hass, result, {**CONNECTION, **SETTINGS, CONF_MODEL: MODEL_UNITE})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_MODEL] == MODEL_UNITE
    assert result["result"].unique_id == f"{HA_HOST}-{HA_UNIT_ID}"


@CONNECTION_ERRORS
async def test_user_flow_recovers_from_errors(
    hass: HomeAssistant, modbus_test: AsyncMock, exception: Exception, error: str
) -> None:
    modbus_test.side_effect = exception
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await _submit(hass, result, {**CONNECTION, **SETTINGS})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    modbus_test.side_effect = None
    result = await _submit(hass, result, {**CONNECTION, **SETTINGS})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == f"{HA_HOST}-{HA_UNIT_ID}"


async def test_user_flow_rejects_a_duplicate(hass: HomeAssistant, modbus_test: AsyncMock) -> None:
    await _add(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await _submit(hass, result, {**CONNECTION, **SETTINGS})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


# --------------------------------------------------------------------------- #
# Reconfigure
# --------------------------------------------------------------------------- #


@CONNECTION_ERRORS
async def test_reconfigure_recovers_from_errors(
    hass: HomeAssistant, modbus_test: AsyncMock, exception: Exception, error: str
) -> None:
    """Failing settings leave the entry alone; working ones are saved."""

    entry = await _add(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults == {**CONNECTION, CONF_NAME: ""}

    new = {CONF_HOST: NEW_HOST, CONF_PORT: 1502, CONF_UNIT_ID: 10}
    modbus_test.side_effect = exception
    result = await _submit(hass, result, new)
    assert result["errors"] == {"base": error}
    assert entry.data == CONNECTION

    modbus_test.side_effect = None
    result = await _submit(hass, result, new)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == new
    assert entry.unique_id == f"{NEW_HOST}-10"
    assert entry.title == f"{NEW_HOST} (unit 10)"


async def test_reconfigure_name(hass: HomeAssistant, modbus_test: AsyncMock) -> None:
    """A name is stored as an option and removed when it is emptied."""

    entry = await _add(hass)
    for name, title in (("Garage", "Garage"), ("", f"{HA_HOST} (unit {HA_UNIT_ID})")):
        result = await entry.start_reconfigure_flow(hass)
        result = await _submit(hass, result, {**CONNECTION, CONF_NAME: name})
        assert result["reason"] == "reconfigure_successful"
        assert entry.options.get(CONF_NAME, "") == name
        assert entry.title == title


async def test_reconfigure_forgets_the_network_identity_of_the_old_host(
    hass: HomeAssistant, modbus_test: AsyncMock
) -> None:
    entry = await _add(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DHCP_MAC: MAC, CONF_DHCP_HOSTNAME: HOSTNAME}
    )
    result = await entry.start_reconfigure_flow(hass)
    await _submit(hass, result, CONNECTION)
    assert entry.data[CONF_DHCP_MAC] == MAC

    result = await entry.start_reconfigure_flow(hass)
    await _submit(hass, result, {**CONNECTION, CONF_HOST: NEW_HOST})
    assert entry.data == {**CONNECTION, CONF_HOST: NEW_HOST}


@pytest.mark.parametrize("model", [MODEL_NEXT, MODEL_UNITE])
async def test_reconfigure_tests_the_registers_of_the_model(
    hass: HomeAssistant, model: str
) -> None:
    entry = await _add(hass, model=model)
    result = await entry.start_reconfigure_flow(hass)
    with patch(
        "custom_components.webasto_next_modbus.config_flow.get_readable_registers",
        side_effect=WebastoModbusError("stop here"),
    ) as registers:
        await _submit(hass, result, CONNECTION)
    registers.assert_called_once_with(model)


async def test_reconfigure_rejects_another_entrys_wallbox(
    hass: HomeAssistant, modbus_test: AsyncMock
) -> None:
    entry = await _add(hass)
    MockConfigEntry(domain=DOMAIN, unique_id=f"{NEW_HOST}-{HA_UNIT_ID}").add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    result = await _submit(hass, result, {**CONNECTION, CONF_HOST: NEW_HOST})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == CONNECTION


# --------------------------------------------------------------------------- #
# Reauthentication
# --------------------------------------------------------------------------- #


@REST_ERRORS
async def test_reauth_recovers_from_errors(
    hass: HomeAssistant, rest_login: AsyncMock, exception: Exception, error: str
) -> None:
    entry = await _add(hass, options={CONF_REST_ENABLED: True, CONF_REST_PASSWORD: "old"})
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    rest_login.side_effect = exception
    result = await _submit(hass, result, CREDENTIALS)
    assert result["errors"] == {"base": error}
    assert entry.options[CONF_REST_PASSWORD] == "old"

    rest_login.side_effect = None
    result = await _submit(hass, result, CREDENTIALS)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.options[CONF_REST_PASSWORD] == "new"
    assert entry.options[CONF_REST_ENABLED] is True


async def test_reauth_with_unchanged_credentials_reloads(
    hass: HomeAssistant, rest_login: AsyncMock
) -> None:
    """Without a change no update listener fires, but REST polling must restart."""

    entry = await _add(hass, options={CONF_REST_ENABLED: True, **CREDENTIALS})
    result = await entry.start_reauth_flow(hass)
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await _submit(hass, result, CREDENTIALS)
    assert result["reason"] == "reauth_successful"
    reload.assert_called_once_with(entry.entry_id)


# --------------------------------------------------------------------------- #
# DHCP discovery: the Next by its hostname, the Unite by its maker's MAC prefix
# and its answer over Modbus; address changes of both by their MAC address
# --------------------------------------------------------------------------- #


async def _discover(
    hass: HomeAssistant, *, ip: str = HA_HOST, mac: str = MAC, hostname: str = HOSTNAME
) -> ConfigFlowResult:
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(ip=ip, hostname=hostname, macaddress=mac.replace(":", "")),
    )


async def _add_known(hass: HomeAssistant, **data: Any) -> MockConfigEntry:
    entry = await _add(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, **data})
    return entry


@pytest.mark.usefixtures("wallbox")
async def test_discovery(hass: HomeAssistant) -> None:
    result = await _discover(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["description_placeholders"] == {"name": HOSTNAME.upper(), "host": HA_HOST}

    result = await _submit(hass, result, {CONF_VARIANT: VARIANT_11_KW})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"{HA_HOST} (unit {HA_UNIT_ID})"
    assert result["data"] == {**CONNECTION, CONF_DHCP_MAC: MAC, CONF_DHCP_HOSTNAME: HOSTNAME}
    assert result["options"][CONF_MODEL] == MODEL_NEXT
    assert result["options"][CONF_VARIANT] == VARIANT_11_KW
    assert result["result"].unique_id == f"{HA_HOST}-{HA_UNIT_ID}"


@CONNECTION_ERRORS
async def test_discovery_without_modbus_can_be_repeated(
    hass: HomeAssistant, modbus_test: AsyncMock, exception: Exception, error: str
) -> None:
    modbus_test.side_effect = exception
    result = await _discover(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"

    modbus_test.side_effect = None
    result = await _discover(hass)
    result = await _submit(hass, result, {CONF_VARIANT: VARIANT_22_KW})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_discovery_on_both_interfaces_shows_one_flow(
    hass: HomeAssistant, modbus_test: AsyncMock
) -> None:
    assert (await _discover(hass))["type"] is FlowResultType.FORM
    result = await _discover(hass, ip=NEW_HOST, mac=OTHER_MAC)
    assert result["reason"] == "already_in_progress"


async def test_discovery_respects_an_ignored_wallbox(
    hass: HomeAssistant, modbus_test: AsyncMock
) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=HOSTNAME, source=SOURCE_IGNORE).add_to_hass(hass)
    assert (await _discover(hass))["reason"] == "already_configured"
    modbus_test.assert_not_awaited()


async def test_discovery_confirm_after_manual_setup(
    hass: HomeAssistant, modbus_test: AsyncMock
) -> None:
    """A wallbox added by hand while the discovery was waiting is not added twice."""

    result = await _discover(hass)
    await _add(hass)
    result = await _submit(hass, result, {CONF_VARIANT: VARIANT_22_KW})
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize("host", [HA_HOST, HOSTNAME.upper(), f"{HOSTNAME}.fritz.box"])
async def test_discovery_learns_the_interface_of_an_entry(hass: HomeAssistant, host: str) -> None:
    entry = await _add_known(hass, **{CONF_HOST: host})
    assert (await _discover(hass))["reason"] == "already_configured"
    assert entry.data == {
        **CONNECTION,
        CONF_HOST: host,
        CONF_DHCP_MAC: MAC,
        CONF_DHCP_HOSTNAME: HOSTNAME,
    }


@pytest.mark.parametrize("title", [f"{HA_HOST} (unit {HA_UNIT_ID})", "Garage"])
async def test_discovery_updates_a_changed_address(hass: HomeAssistant, title: str) -> None:
    entry = await _add_known(hass, **{CONF_DHCP_MAC: MAC, CONF_DHCP_HOSTNAME: HOSTNAME})
    hass.config_entries.async_update_entry(entry, title=title)

    assert (await _discover(hass, ip=NEW_HOST))["reason"] == "already_configured"

    assert entry.data[CONF_HOST] == NEW_HOST
    assert entry.unique_id == f"{NEW_HOST}-{HA_UNIT_ID}"
    assert entry.title == title.replace(HA_HOST, NEW_HOST)


@pytest.mark.parametrize(
    ("known", "found"),
    [
        # The same wallbox on its other network interface.
        ({CONF_DHCP_MAC: MAC, CONF_DHCP_HOSTNAME: HOSTNAME}, {"ip": NEW_HOST, "mac": OTHER_MAC}),
        # Another wallbox got the address of the entry.
        ({CONF_DHCP_MAC: OTHER_MAC, CONF_DHCP_HOSTNAME: "next-ws999999"}, {}),
        # An entry set up by hostname follows DNS.
        ({CONF_HOST: HOSTNAME, CONF_DHCP_MAC: MAC}, {"ip": NEW_HOST}),
    ],
)
async def test_discovery_keeps_the_address(
    hass: HomeAssistant, known: dict[str, str], found: dict[str, str]
) -> None:
    entry = await _add_known(hass, **known)
    before = dict(entry.data)
    assert (await _discover(hass, **found))["reason"] == "already_configured"
    assert entry.data == before


async def test_discovery_does_not_take_another_entrys_address(hass: HomeAssistant) -> None:
    entry = await _add_known(hass, **{CONF_DHCP_MAC: MAC})
    MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"{NEW_HOST}-{HA_UNIT_ID}",
        data={**CONNECTION, CONF_HOST: NEW_HOST},
    ).add_to_hass(hass)
    assert (await _discover(hass, ip=NEW_HOST))["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == HA_HOST


async def test_changed_address_of_a_unite(hass: HomeAssistant, modbus_test: AsyncMock) -> None:
    """A configured Unite is followed by its MAC address, whatever its hostname is."""

    entry = make_config_entry(model=MODEL_UNITE)
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_DHCP_MAC: MAC})

    result = await _discover(hass, ip=NEW_HOST, hostname="")
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == NEW_HOST
    assert entry.options[CONF_MODEL] == MODEL_UNITE

    # Its second interface is neither a new address nor a new Next.
    result = await _discover(hass, ip="192.0.2.77", mac=OTHER_MAC, hostname="wallbox")
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == NEW_HOST
    modbus_test.assert_not_awaited()


def _unite(
    host: str = HA_HOST, **values: Any
) -> contextlib.AbstractContextManager[VirtualWallboxState]:
    values = {"brand": "Ampure", "serial_number": "SN-0001", **values}
    scenario = Scenario(unit_id=HA_UNIT_ID, model=MODEL_UNITE, values=values)
    return register_virtual_wallbox(host=host, port=HA_PORT, scenario=scenario)


@pytest.mark.parametrize("brand", ["Ampure", "Webasto"])
async def test_discovery_of_a_unite(hass: HomeAssistant, brand: str) -> None:
    with _unite(brand=brand), _unite(NEW_HOST):
        result = await _discover(hass, mac=UNITE_MAC, hostname="")
        assert result["step_id"] == "discovery_confirm"
        assert result["description_placeholders"] == {"name": f"{brand} Unite", "host": HA_HOST}

        # The same serial number on the other network interface.
        other = await _discover(hass, ip=NEW_HOST, mac=UNITE_MAC_2, hostname="")
        assert other["reason"] == "already_in_progress"

    result = await _submit(hass, result, {CONF_VARIANT: VARIANT_11_KW})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {**CONNECTION, CONF_DHCP_MAC: UNITE_MAC, CONF_DHCP_HOSTNAME: ""}
    assert result["options"][CONF_MODEL] == MODEL_UNITE
    assert result["result"].unique_id == f"{HA_HOST}-{HA_UNIT_ID}"


async def test_discovery_of_a_unite_without_a_serial_number(hass: HomeAssistant) -> None:
    with _unite(serial_number=""):
        result = await _discover(hass, mac=UNITE_MAC, hostname="")
    assert result["type"] is FlowResultType.FORM


async def test_discovery_rejects_other_vestel_devices(hass: HomeAssistant) -> None:
    """A TV does not answer; another maker's wallbox reports another brand."""

    result = await _discover(hass, mac=UNITE_MAC, hostname="tv")
    assert result["reason"] == "cannot_connect"
    with _unite(brand="Other"):
        result = await _discover(hass, mac=UNITE_MAC, hostname="tv")
    assert result["reason"] == "not_supported"


async def test_discovery_knows_a_configured_unite_by_its_serial_number(
    hass: HomeAssistant,
) -> None:
    """A Unite set up on one interface is not offered again on the other one."""

    entry = make_config_entry(model=MODEL_UNITE)
    entry.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        serial_number="SN-0001",
    )
    with _unite(NEW_HOST):
        result = await _discover(hass, ip=NEW_HOST, mac=UNITE_MAC_2, hostname="")
        assert result["reason"] == "already_configured"
    with _unite(NEW_HOST, serial_number="SN-0002"):
        result = await _discover(hass, ip=NEW_HOST, mac=UNITE_MAC_2, hostname="")
        assert result["type"] is FlowResultType.FORM
    assert entry.data[CONF_HOST] == HA_HOST


def test_discovery_matchers_in_the_manifest() -> None:
    """The flow accepts exactly what the manifest asks Home Assistant to report."""

    manifest = json.loads((Path(config_flow.__file__).parent / "manifest.json").read_text())
    assert manifest["dhcp"] == [
        {"hostname": f"{config_flow.NEXT_HOSTNAME_PREFIX}*"},
        *({"macaddress": f"{prefix}*"} for prefix in config_flow.VESTEL_MAC_PREFIXES),
        {"registered_devices": True},
    ]


async def test_discovery_offers_a_second_wallbox(
    hass: HomeAssistant, modbus_test: AsyncMock
) -> None:
    await _add_known(hass, **{CONF_DHCP_MAC: MAC, CONF_DHCP_HOSTNAME: HOSTNAME})
    result = await _discover(hass, ip=NEW_HOST, mac=OTHER_MAC, hostname="next-ws999999")
    assert result["type"] is FlowResultType.FORM


# --------------------------------------------------------------------------- #
# Options
# --------------------------------------------------------------------------- #


async def _options(
    hass: HomeAssistant, entry: ConfigEntry, user_input: dict[str, Any], result: Any = None
) -> ConfigFlowResult:
    if result is None:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "init"
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {**SETTINGS, **user_input}
    )


async def test_options_flow(hass: HomeAssistant) -> None:
    """Options are stored, the connection data stays as it is."""

    entry = await _add(hass)
    for name, title in (("Garage", "Garage"), ("", f"{HA_HOST} (unit {HA_UNIT_ID})")):
        result = await _options(hass, entry, {CONF_NAME: name})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.title == title
        assert entry.data == CONNECTION
        assert entry.options == {
            **SETTINGS,
            **({CONF_NAME: name} if name else {}),
            CONF_REST_ENABLED: False,
            CONF_CHARGING_CONTROL: False,
        }


@pytest.mark.parametrize(("model", "stored"), [(MODEL_UNITE, True), (MODEL_NEXT, False)])
async def test_options_flow_charging_control_is_unite_only(
    hass: HomeAssistant, model: str, stored: bool
) -> None:
    entry = await _add(hass)
    await _options(hass, entry, {CONF_MODEL: model, CONF_CHARGING_CONTROL: True})
    assert entry.options[CONF_CHARGING_CONTROL] is stored


async def test_options_flow_unchanged_reloads(hass: HomeAssistant) -> None:
    """Saving unchanged options reloads the entry (and so resumes REST polling)."""

    entry = await _add(hass)
    await _options(hass, entry, {})
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await _options(hass, entry, {})
    reload.assert_called_once_with(entry.entry_id)


@REST_ERRORS
async def test_options_flow_recovers_from_rest_errors(
    hass: HomeAssistant, rest_login: AsyncMock, exception: Exception, error: str
) -> None:
    entry = await _add(hass)
    rest = {CONF_REST_ENABLED: True, **CREDENTIALS}
    rest_login.side_effect = exception
    result = await _options(hass, entry, rest)
    assert result["errors"] == {"base": error}

    rest_login.side_effect = None
    result = await _options(hass, entry, rest, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_REST_PASSWORD] == "new"


async def test_options_flow_password_is_required_once(
    hass: HomeAssistant, rest_login: AsyncMock
) -> None:
    """Without a password the form asks for it; a stored one is kept."""

    entry = await _add(hass)
    result = await _options(hass, entry, {CONF_REST_ENABLED: True})
    assert result["errors"] == {"base": "rest_password_required"}
    rest_login.assert_not_awaited()

    result = await _options(hass, entry, {CONF_REST_ENABLED: True, **CREDENTIALS}, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY

    result = await _options(hass, entry, {CONF_REST_ENABLED: True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_REST_PASSWORD] == "new"


async def test_options_flow_recovers_from_an_invalid_rest_host(
    hass: HomeAssistant, rest_login: AsyncMock
) -> None:
    entry = await _add(hass)
    rest = {CONF_REST_ENABLED: True, **CREDENTIALS}
    result = await _options(hass, entry, {**rest, CONF_REST_HOST: "https://wallbox"})
    assert result["errors"] == {CONF_REST_HOST: "invalid_rest_host"}

    result = await _options(hass, entry, {**rest, CONF_REST_HOST: "wallbox"}, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_REST_HOST] == "wallbox"
