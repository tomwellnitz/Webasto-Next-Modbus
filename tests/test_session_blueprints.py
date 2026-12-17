"""Run the session blueprints as real automations, with and without a phone."""

from __future__ import annotations

import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

BLUEPRINT_DIR = (
    Path(__file__).resolve().parents[1] / "blueprints" / "automation" / "webasto_next_modbus"
)
POWER = "sensor.wallbox_active_power_total"
ENERGY = "sensor.wallbox_session_energy"
TARGET = "input_number.charge_target"
ACTIVE = "input_boolean.charge_target_active"


class Calls:
    """Records the stop_session and notify calls the automation makes."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.stops: list[ServiceCall] = []
        self.messages: list[str] = []
        hass.services.async_register("webasto_next_modbus", "stop_session", self.stops.append)
        hass.services.async_register("input_boolean", "turn_off", lambda call: None)
        hass.services.async_register("notify", "mobile_app_my_phone", self._notify)

    def _notify(self, call: ServiceCall) -> None:
        self.messages.append(call.data["message"])


def _phone(hass: HomeAssistant) -> str:
    entry = MockConfigEntry(domain="mobile_app")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("mobile_app", "phone-1")},
        name="My Phone",
    )
    return device.id


async def _setup(hass: HomeAssistant, blueprint: str, inputs: dict[str, Any]) -> Calls:
    target = Path(hass.config.path("blueprints/automation/webasto_next_modbus"))

    def _install() -> None:
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(BLUEPRINT_DIR / blueprint, target / blueprint)

    await hass.async_add_executor_job(_install)
    calls = Calls(hass)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {
                    "path": f"webasto_next_modbus/{blueprint}",
                    "input": {"webasto_device": "wallbox-device", **inputs},
                }
            }
        },
    )
    await hass.async_block_till_done()
    return calls


@pytest.mark.parametrize("with_phone", [False, True])
async def test_charge_until_full_stops_with_or_without_phone(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, with_phone: bool
) -> None:
    """Leaving the optional phone empty must not make the automation invalid."""

    inputs: dict[str, Any] = {"power_sensor": POWER}
    if with_phone:
        inputs["notify_device"] = _phone(hass)
    hass.states.async_set(POWER, "7000", {"unit_of_measurement": "W"})
    calls = await _setup(hass, "charge_until_full.yaml", inputs)

    hass.states.async_set(POWER, "10", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert len(calls.stops) == 1
    assert calls.messages == (
        ["Charging finished (power dropped below threshold)."] if with_phone else []
    )


@pytest.mark.parametrize("with_phone", [False, True])
async def test_charge_target_stops_with_or_without_phone(
    hass: HomeAssistant, with_phone: bool
) -> None:
    inputs: dict[str, Any] = {
        "target_kwh_helper": TARGET,
        "active_switch_helper": ACTIVE,
        "session_energy_sensor": ENERGY,
    }
    if with_phone:
        inputs["notify_device"] = _phone(hass)
    hass.states.async_set(TARGET, "10")
    hass.states.async_set(ACTIVE, "on")
    hass.states.async_set(ENERGY, "9000")
    calls = await _setup(hass, "charge_target.yaml", inputs)

    hass.states.async_set(ENERGY, "10000")
    await hass.async_block_till_done()

    assert len(calls.stops) == 1
    assert calls.messages == (["Target energy reached. Charging stopped."] if with_phone else [])
