"""Unit tests for the REST client helpers."""

from __future__ import annotations

from custom_components.webasto_next_modbus.rest_client import RestClient


def test_parse_signal_values_accepts_decimal_comma() -> None:
    result = RestClient._parse_signal_values("L1: 230,5V, L2: 231,0V, L3: 229,8V")
    assert result == {"l1": 230.5, "l2": 231.0, "l3": 229.8}


def test_parse_signal_values_accepts_mapping() -> None:
    result = RestClient._parse_signal_values({"l1": "230,5", "l2": 231, "l3": None})
    assert result == {"l1": 230.5, "l2": 231.0}
