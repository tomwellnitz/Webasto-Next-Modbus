"""Tests for the model-aware REST client (Next vs Unite)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.webasto_next_modbus.const import MODEL_NEXT, MODEL_UNITE
from custom_components.webasto_next_modbus.rest_client import RestClient, RestClientError

pytestmark = pytest.mark.asyncio

# A trimmed sample of the Unite's GET /api/configuration-fields/ response
# (scrubbed dump from issue #97).
UNITE_FIELDS = [
    {"fieldKey": "wifiSettings.ssid", "value": "irrelevant"},
    {"fieldKey": "ocppConfigurations.freeModeActive", "value": "FALSE"},
    {"fieldKey": "ocppConfigurations.freeModeRfid", "value": "TAG-123"},
    {"fieldKey": "generalSettings.ledDimmingLevel", "value": "mid"},
    {"fieldKey": "generalSettings.randomisedDelayMaximumDuration", "value": 0},
    {"fieldKey": "installationSettings.lockableCable", "value": "1"},
]


def _unite_client() -> RestClient:
    client = RestClient("host", "admin", "pw", MagicMock(), model=MODEL_UNITE)
    client._ensure_token = AsyncMock()  # type: ignore[method-assign]
    return client


def _next_client() -> RestClient:
    client = RestClient("host", "admin", "pw", MagicMock(), model=MODEL_NEXT)
    client._ensure_token = AsyncMock()  # type: ignore[method-assign]
    return client


async def test_unite_get_data_parses_configuration_fields() -> None:
    client = _unite_client()
    client._get = AsyncMock(return_value=UNITE_FIELDS)  # type: ignore[method-assign]

    data = await client.get_data()

    client._get.assert_awaited_once_with("/configuration-fields/")
    assert data.free_charging_enabled is False
    assert data.free_charging_tag_id == "TAG-123"
    assert data.led_dimming_level == "mid"
    assert data.randomised_delay == 0
    assert data.lockable_cable is True
    # Diagnostic sensors are not available on the Unite.
    assert data.comboard_sw_version is None


SETTINGS_FIELDS = [
    {"fieldKey": "authorizationMode.mode", "value": "acceptAll"},
    {"fieldKey": "installationSettings.operationMode", "value": 2},
    {"fieldKey": "generalSettings.ecoCharge", "value": 1},
    {"fieldKey": "generalSettings.ecoChargeWeekends", "value": 0},
    {"fieldKey": "installationSettings.currentLimiterValue", "value": 16},
    {"fieldKey": "installationSettings.loadSheddingMinimumCurrent", "value": "8"},
    {"fieldKey": "installationSettings.unbalancedLoadDetection", "value": 1},
    {"fieldKey": "installationSettings.unbalancedLoadDetectionMaxCurrent", "value": 20},
    {"fieldKey": "dlmSettings.dlmMode", "value": "Enabled"},
    {"fieldKey": "wifiHotspotSettings.enable", "value": "true"},
    {"fieldKey": "ocppConfigurations.continueChargingAfterPowerLoss", "value": "True"},
    {"fieldKey": "wifiSettings.password", "value": "wifi-secret"},
    {"fieldKey": "wifiHotspotSettings.password", "value": "hotspot-secret"},
    {"fieldKey": "ocppConfigurations.authorizationKey", "value": "ocpp-secret"},
    {"fieldKey": "authorizationMode.localList", "value": "04A1B2,04C3D4"},
]


async def test_unite_settings_are_parsed() -> None:
    client = _unite_client()
    client._get = AsyncMock(return_value=SETTINGS_FIELDS)  # type: ignore[method-assign]

    data = await client.get_data()

    assert data.authorization_mode == "accept_all"
    assert data.operation_mode == "peak_off_peak"
    assert data.off_peak_charging is True
    assert data.off_peak_weekends is False
    assert data.installation_current_limit == 16
    assert data.load_shedding_minimum_current == 8
    assert data.unbalanced_load_detection is True
    assert data.unbalanced_load_max_current == 20
    assert data.load_management_mode == "master_slave"
    assert data.wifi_hotspot_enabled is True
    assert data.continue_charging_after_power_loss is True


async def test_unite_secrets_are_not_kept() -> None:
    """The endpoint returns passwords and keys; none may end up in RestData."""

    from dataclasses import asdict

    client = _unite_client()
    client._get = AsyncMock(return_value=SETTINGS_FIELDS)  # type: ignore[method-assign]

    data = await client.get_data()

    kept = repr(asdict(data))
    for secret in ("wifi-secret", "hotspot-secret", "ocpp-secret", "04A1B2"):
        assert secret not in kept


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("authorizationMode.mode", "somethingNew"),
        ("installationSettings.operationMode", 9),
        ("dlmSettings.dlmMode", "Other"),
        ("generalSettings.ecoCharge", "maybe"),
        ("installationSettings.currentLimiterValue", "n/a"),
    ],
)
async def test_unite_unknown_setting_values_are_unknown(field: str, value: object) -> None:
    """An unexpected value shows as unknown, never as a wrong state."""

    client = _unite_client()
    client._get = AsyncMock(  # type: ignore[method-assign]
        return_value=[{"fieldKey": field, "value": value}]
    )

    data = await client.get_data()

    attribute = {
        "authorizationMode.mode": "authorization_mode",
        "installationSettings.operationMode": "operation_mode",
        "dlmSettings.dlmMode": "load_management_mode",
        "generalSettings.ecoCharge": "off_peak_charging",
        "installationSettings.currentLimiterValue": "installation_current_limit",
    }[field]
    assert getattr(data, attribute) is None


async def test_unite_free_charging_true_parses() -> None:
    client = _unite_client()
    client._get = AsyncMock(  # type: ignore[method-assign]
        return_value=[{"fieldKey": "ocppConfigurations.freeModeActive", "value": "TRUE"}]
    )

    data = await client.get_data()

    assert data.free_charging_enabled is True


async def test_unite_malformed_field_items_are_skipped() -> None:
    """A null or string item must not fail the whole poll."""

    client = _unite_client()
    client._get = AsyncMock(  # type: ignore[method-assign]
        return_value=[None, "x", {"fieldKey": "ocppConfigurations.freeModeActive", "value": "TRUE"}]
    )

    data = await client.get_data()

    assert data.free_charging_enabled is True


async def test_unite_unknown_led_level_is_dropped() -> None:
    client = _unite_client()
    client._get = AsyncMock(  # type: ignore[method-assign]
        return_value=[{"fieldKey": "generalSettings.ledDimmingLevel", "value": "bogus"}]
    )

    data = await client.get_data()

    assert data.led_dimming_level is None


async def test_unite_set_free_charging_payload() -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    await client.set_free_charging(enabled=False)

    client._update_config.assert_awaited_once_with(
        [
            {
                "fieldKey": "ocppConfigurations.freeModeActive",
                "value": "FALSE",
            }
        ]
    )


@pytest.mark.parametrize(("enabled", "value"), [(True, "1"), (False, "0")])
async def test_unite_set_lockable_cable_payload(enabled: bool, value: str) -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    await client.set_lockable_cable(enabled)

    client._update_config.assert_awaited_once_with(
        [{"fieldKey": "installationSettings.lockableCable", "value": value}]
    )


async def test_next_rejects_lockable_cable() -> None:
    client = _next_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(RestClientError):
        await client.set_lockable_cable(True)

    client._update_config.assert_not_awaited()


@pytest.mark.parametrize(
    ("field_key", "value"),
    [
        ("authorizationMode.mode", "localList"),
        ("generalSettings.ecoCharge", "1"),
        ("ocppConfigurations.continueChargingAfterPowerLoss", "False"),
        ("wifiHotspotSettings.enable", "true"),
    ],
)
async def test_unite_set_setting_payload(field_key: str, value: str) -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    await client.set_unite_setting(field_key, value)

    client._update_config.assert_awaited_once_with([{"fieldKey": field_key, "value": value}])


@pytest.mark.parametrize(
    "field_key",
    [
        # Installer settings stay read-only (they protect the house connection).
        "installationSettings.currentLimiterValue",
        "installationSettings.loadSheddingMinimumCurrent",
        "installationSettings.unbalancedLoadDetection",
        "installationSettings.unbalancedLoadDetectionMaxCurrent",
        "installationSettings.operationMode",
        # Leaving Modbus TCP could cut the Modbus control.
        "loadManagement.mode",
        # Off-peak on weekends is shown, not written.
        "generalSettings.ecoChargeWeekends",
        # Network fields and secrets.
        "wifiHotspotSettings.password",
        "networkSettings.wifiPassword",
        "ocppConfigurations.authorizationKey",
    ],
)
async def test_unite_set_setting_refuses_fields_outside_the_allow_list(field_key: str) -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(ValueError, match="cannot be changed"):
        await client.set_unite_setting(field_key, "1")

    client._update_config.assert_not_awaited()


async def test_next_rejects_unite_settings() -> None:
    client = _next_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(RestClientError):
        await client.set_unite_setting("generalSettings.ecoCharge", "1")

    client._update_config.assert_not_awaited()


async def test_unite_set_free_charging_tag_payload() -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    await client.set_free_charging_tag_id("NEW-TAG")

    client._update_config.assert_awaited_once_with(
        [
            {
                "fieldKey": "ocppConfigurations.freeModeRfid",
                "value": "NEW-TAG",
            }
        ]
    )


async def test_unite_set_led_dimming_payload() -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    await client.set_led_dimming_level("veryLow")

    client._update_config.assert_awaited_once_with(
        [
            {
                "fieldKey": "generalSettings.ledDimmingLevel",
                "value": "veryLow",
            }
        ]
    )


async def test_unite_set_led_dimming_rejects_unknown_level() -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(ValueError, match="Unknown LED dimming level"):
        await client.set_led_dimming_level("bogus")
    client._update_config.assert_not_awaited()


async def test_unite_set_randomised_delay_payload() -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    await client.set_randomised_delay(600)

    client._update_config.assert_awaited_once_with(
        [
            {
                "fieldKey": "generalSettings.randomisedDelayMaximumDuration",
                "value": "600",
            }
        ]
    )


async def test_unite_set_randomised_delay_out_of_range() -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(ValueError, match="Randomised delay must be"):
        await client.set_randomised_delay(3600)
    client._update_config.assert_not_awaited()


async def test_unite_led_brightness_not_supported() -> None:
    client = _unite_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(RestClientError):
        await client.set_led_brightness(50)
    client._update_config.assert_not_awaited()


async def test_unite_unknown_bool_is_none() -> None:
    client = _unite_client()
    client._get = AsyncMock(  # type: ignore[method-assign]
        return_value=[{"fieldKey": "ocppConfigurations.freeModeActive", "value": "maybe"}]
    )

    data = await client.get_data()

    assert data.free_charging_enabled is None


async def test_next_led_dimming_not_supported() -> None:
    client = _next_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(RestClientError):
        await client.set_led_dimming_level("mid")
    client._update_config.assert_not_awaited()


async def test_next_randomised_delay_not_supported() -> None:
    client = _next_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(RestClientError):
        await client.set_randomised_delay(60)
    client._update_config.assert_not_awaited()


async def test_next_set_free_charging_uses_boolean_update_type() -> None:
    client = _next_client()
    client._update_config = AsyncMock()  # type: ignore[method-assign]

    await client.set_free_charging(enabled=True)

    client._update_config.assert_awaited_once_with(
        [
            {
                "fieldKey": "free-charging",
                "value": True,
                "configurationFieldUpdateType": "boolean-configuration-field-update",
            }
        ]
    )


async def test_next_get_data_uses_sections() -> None:
    client = _next_client()
    client._get_section = AsyncMock(return_value=[])  # type: ignore[method-assign]
    client._get_current_errors = AsyncMock(return_value=[])  # type: ignore[method-assign]

    await client.get_data()

    # Next reads the per-section endpoints, not the Unite's flat one.
    assert client._get_section.await_count == 2


async def test_next_malformed_section_items_are_skipped() -> None:
    """A null or string item in a section must not fail the whole poll."""

    client = _next_client()

    async def _get(path: str) -> object:
        if path == "/sections/system":
            return [None, "x", {"fieldKey": "comboard-sw-version", "value": "3.1.27"}]
        return []

    client._get = AsyncMock(side_effect=_get)  # type: ignore[method-assign]
    client._get_current_errors = AsyncMock(return_value=[])  # type: ignore[method-assign]

    data = await client.get_data()

    assert data.comboard_sw_version == "3.1.27"


async def test_next_section_without_any_object_counts_as_failed() -> None:
    """Only malformed items: keep the previous values and retry next poll."""

    from custom_components.webasto_next_modbus.rest_client import RestData

    client = _next_client()

    async def _get(path: str) -> object:
        if path == "/sections/system":
            return [None]
        return []

    client._get = AsyncMock(side_effect=_get)  # type: ignore[method-assign]
    client._get_current_errors = AsyncMock(return_value=[])  # type: ignore[method-assign]

    data = await client.get_data(RestData(comboard_sw_version="3.1.27"), include_system=True)

    assert data.comboard_sw_version == "3.1.27"
    assert client.system_fetched is False


async def test_unite_fields_without_any_object_fail_the_poll() -> None:
    client = _unite_client()
    client._get = AsyncMock(return_value=[None, "x"])  # type: ignore[method-assign]

    with pytest.raises(RestClientError):
        await client.get_data()


async def test_next_device_info_fields_are_strings() -> None:
    """Values that feed DeviceInfo are coerced to str (registry rejects others)."""
    client = _next_client()
    system_fields = [
        {"fieldKey": "comboard-sw-version", "value": " 3.1.27 "},
        {"fieldKey": "comboard-hw-version", "value": 2},
        {"fieldKey": "MAC-Address Eth0", "value": "AA:BB:CC:DD:EE:FF"},
        {"fieldKey": "MAC-Address WiFi", "value": ""},
    ]
    client._get_section = AsyncMock(side_effect=[system_fields, []])  # type: ignore[method-assign]
    client._get_current_errors = AsyncMock(return_value=[])  # type: ignore[method-assign]

    data = await client.get_data()

    assert data.comboard_sw_version == "3.1.27"
    assert data.comboard_hw_version == "2"
    assert data.mac_address_ethernet == "AA:BB:CC:DD:EE:FF"
    assert data.mac_address_wifi is None
