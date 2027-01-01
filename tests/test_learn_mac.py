"""The entry learns the wallbox's MAC address from Home Assistant's DHCP discovery."""

from __future__ import annotations

import sys
from collections.abc import Generator
from types import ModuleType
from unittest.mock import patch

import pytest
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from custom_components.webasto_next_modbus.const import (
    CONF_DHCP_HOSTNAME,
    CONF_DHCP_MAC,
    CONF_NAME,
    MODEL_NEXT,
    MODEL_UNITE,
)
from tests.conftest import HA_HOST, HA_PORT, HA_UNIT_ID, make_config_entry
from virtual_wallbox.simulator import Scenario, register_virtual_wallbox

pytestmark = pytest.mark.usefixtures("fake_modbus")

MAC = "aa:bb:cc:dd:ee:ff"


def _seen(ip: str, mac: str = "aabbccddeeff") -> DhcpServiceInfo:
    return DhcpServiceInfo(ip=ip, hostname="box", macaddress=mac)


@pytest.fixture
def seen(hass: HomeAssistant) -> Generator[list[DhcpServiceInfo]]:
    """Devices the DHCP integration knows.

    A stand-in module: the test environment lacks the integration's
    requirements. scripts/ha-smoke.sh runs with the real one.
    """

    devices: list[DhcpServiceInfo] = []
    helpers = ModuleType("homeassistant.components.dhcp.helpers")
    helpers.async_discovered_service_info = lambda _hass: devices  # type: ignore[attr-defined]
    package = ModuleType("homeassistant.components.dhcp")
    hass.config.components.add("dhcp")
    with patch.dict(
        sys.modules,
        {
            "homeassistant.components.dhcp": package,
            "homeassistant.components.dhcp.helpers": helpers,
        },
    ):
        yield devices


@pytest.mark.parametrize("model", [MODEL_NEXT, MODEL_UNITE])
async def test_mac_is_learned_without_a_reload(
    hass: HomeAssistant, seen: list[DhcpServiceInfo], model: str
) -> None:
    with register_virtual_wallbox(
        host=HA_HOST, port=HA_PORT, scenario=Scenario(unit_id=HA_UNIT_ID, model=model)
    ):
        entry = make_config_entry(model=model)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        runtime = entry.runtime_data

        # Not seen yet, then an outdated second device with the same address.
        seen.append(_seen("192.0.2.99", "112233445566"))
        await runtime.coordinator.async_refresh()
        seen.extend([_seen(HA_HOST), _seen(HA_HOST, "112233445577")])
        await runtime.coordinator.async_refresh()
        assert CONF_DHCP_MAC not in entry.data

        seen.pop()
        await runtime.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert entry.data[CONF_DHCP_MAC] == MAC
        assert entry.data[CONF_DHCP_HOSTNAME] == "box"
        (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        assert (dr.CONNECTION_NETWORK_MAC, MAC) in device.connections
        assert entry.runtime_data is runtime

        # A changed setting still reloads the entry.
        hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_NAME: "Box"})
        await hass.async_block_till_done()
        assert entry.runtime_data is not runtime

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_hostname_entry_learns_nothing(
    hass: HomeAssistant, seen: list[DhcpServiceInfo]
) -> None:
    seen.append(_seen(HA_HOST))
    with register_virtual_wallbox(
        host="wallbox.lan", port=HA_PORT, scenario=Scenario(unit_id=HA_UNIT_ID)
    ):
        entry = make_config_entry()
        entry.add_to_hass(hass)
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_HOST: "wallbox.lan"})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert CONF_DHCP_MAC not in entry.data
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
