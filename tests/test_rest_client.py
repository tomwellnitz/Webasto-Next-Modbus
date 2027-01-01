"""Unit tests for the REST client helpers."""

from __future__ import annotations

import base64
from unittest.mock import MagicMock

import pytest

from custom_components.webasto_next_modbus.rest_client import (
    DEFAULT_TOKEN_LIFETIME,
    RestClient,
    _token_lifetime,
)


def test_parse_signal_values_accepts_decimal_comma() -> None:
    result = RestClient._parse_signal_values("L1: 230,5V, L2: 231,0V, L3: 229,8V")
    assert result == {"l1": 230.5, "l2": 231.0, "l3": 229.8}


def test_parse_signal_values_accepts_mapping() -> None:
    result = RestClient._parse_signal_values({"l1": "230,5", "l2": 231, "l3": None})
    assert result == {"l1": 230.5, "l2": 231.0}


def _system(**fields: object) -> dict[str, object]:
    values: dict[str, object] = {}
    _client()._parse_system_fields(
        [{"fieldKey": key, "value": value} for key, value in fields.items()], values
    )
    return values


def _client() -> RestClient:
    return RestClient("192.0.2.10", "admin", "secret", MagicMock())


def test_parse_next_system_fields() -> None:
    """Counters, network address and voltages of the Next's system section."""

    assert _system(
        **{
            "plug-cycles": "12",
            "error-counter": None,
            "total-charging-sessions": 7,
            "interfaces": "lo inet 127.0.0.1 ap inet 172.20.0.1 eth0 inet  192.0.2.10/24",
            "signal-voltage": "L1: 230.5V, L2: 231V, L3: 229,8V",
            "comboard-sw-version": None,
        }
    ) == {
        "plug_cycles": 12,
        "error_counter": None,
        "total_charging_sessions": 7,
        "ip_address": "192.0.2.10",
        "signal_voltage_l1": 230.5,
        "signal_voltage_l2": 231.0,
        "signal_voltage_l3": 229.8,
        "comboard_sw_version": None,
    }


@pytest.mark.parametrize(
    ("interfaces", "expected"),
    [(None, None), ("no address", None), ("inet 127.0.0.1", "127.0.0.1")],
)
def test_interfaces_without_a_usable_address(interfaces: str | None, expected: str | None) -> None:
    assert _system(interfaces=interfaces) == {"ip_address": expected}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("228 V, 227 V", None),
        ("228 V, 227 V, 229 V", {"l1": 228.0, "l2": 227.0, "l3": 229.0}),
        ("a, b, c", None),
        ("", None),
        (None, None),
        (230, None),
        ({"l1": "x", "l2": None}, None),
    ],
)
def test_parse_signal_values_variants(raw: object, expected: dict[str, float] | None) -> None:
    assert RestClient._parse_signal_values(raw) == expected


def test_parse_bool_accepts_native_values() -> None:
    assert RestClient._parse_bool(True) is True
    assert RestClient._parse_bool(None) is None


def test_client_is_not_connected_before_the_login() -> None:
    assert not _client().is_connected


@pytest.mark.parametrize("claims", ["[]", '{"iat": 5}'])
def test_token_without_usable_claims_gets_the_default_lifetime(claims: str) -> None:
    payload = base64.urlsafe_b64encode(claims.encode()).decode().rstrip("=")
    assert _token_lifetime(f"h.{payload}.s") == DEFAULT_TOKEN_LIFETIME
