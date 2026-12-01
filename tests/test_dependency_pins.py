"""The dev pins of the Modbus stack match Home Assistant's `modbus` integration.

pytest-homeassistant does not install integration requirements, so the dev
group pins modbus-connection / tmodbus / pymodbus itself (AGENTS.md § 5). Renovate does not
bump them, so this test fails the Home Assistant update that changes them: set the pins by
hand on that PR.
"""

from __future__ import annotations

import json
from importlib.metadata import version
from pathlib import Path

import homeassistant
import pytest
from homeassistant.const import __version__ as HA_VERSION

PINNED = ("modbus-connection", "pymodbus", "tmodbus")


def _ha_modbus_requirements() -> dict[str, str]:
    manifest = Path(homeassistant.__file__).parent / "components/modbus/manifest.json"
    pins: dict[str, str] = {}
    for requirement in json.loads(manifest.read_text())["requirements"]:
        name, _, pinned = requirement.partition("==")
        pins[name.split("[")[0]] = pinned
    return pins


@pytest.mark.parametrize("package", PINNED)
def test_modbus_pin_matches_home_assistant(package: str) -> None:
    required = _ha_modbus_requirements()
    assert package in required, f"Home Assistant's modbus manifest no longer requires {package}"
    assert version(package) == required[package], (
        f"{package} {version(package)} is installed, but Home Assistant {HA_VERSION} "
        f"requires {required[package]}: update the dev pin in pyproject.toml and run `uv lock`"
    )
