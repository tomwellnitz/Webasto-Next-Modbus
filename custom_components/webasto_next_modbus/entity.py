"""Shared entity helpers for the Webasto Next Modbus integration."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from typing import TYPE_CHECKING, Any, Final

from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    MODEL,
    RegisterDefinition,
)
from .coordinator import WebastoDataCoordinator
from .hub import ModbusBridge, WebastoModbusError
from .rest_client import RestClient, RestData
from .rest_coordinator import WebastoRestCoordinator

if TYPE_CHECKING:
    from . import WebastoConfigEntry


# How long an optimistic value is shown when the wallbox does not report it
# back. A write can be accepted but not applied (an undocumented register, a
# REST setting the firmware ignores); the entity must then show the real state
# again instead of the requested one forever.
PENDING_STATE_TIMEOUT: Final = 90.0


def pending_started() -> float:
    """Return the timestamp to store when an optimistic value is set."""

    return time.monotonic()


def pending_expired(since: float) -> bool:
    """Return True when an optimistic value set at ``since`` is too old."""

    return time.monotonic() - since > PENDING_STATE_TIMEOUT


def build_device_info(
    unique_prefix: str,
    device_name: str,
    model_name: str,
    host: str,
) -> DeviceInfo:
    """Build the DeviceInfo shared by all entities of a wallbox.

    Firmware/hardware versions and MAC addresses come from the REST API and
    are pushed to the device registry by the REST coordinator once known.
    No manufacturer: setup sets the default, and on the Unite the brand the
    wallbox reports replaces it. An entity added later (for example on the
    first REST refresh) would otherwise reset the brand.
    """
    url_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return DeviceInfo(
        identifiers={(DOMAIN, unique_prefix)},
        model=model_name or MODEL,
        name=device_name,
        configuration_url=f"https://{url_host}",
    )


class WebastoRegisterEntity(CoordinatorEntity[WebastoDataCoordinator]):
    """Base entity bound to a Modbus register definition."""

    def __init__(
        self,
        coordinator: WebastoDataCoordinator,
        bridge: ModbusBridge,
        host: str,
        register: RegisterDefinition,
        device_name: str,
    ) -> None:
        super().__init__(coordinator)
        self._bridge = bridge
        self._register = register
        self._unique_prefix = coordinator.device_slug
        self._device_name = device_name

        self._attr_has_entity_name = True
        self._attr_translation_key = register.translation_key or register.key
        self._attr_unique_id = f"{self._unique_prefix}-{register.key}"
        self._attr_device_info = build_device_info(
            self._unique_prefix, self._device_name, coordinator.device_model_name, host
        )

        if register.entity_category:
            with suppress(ValueError):
                self._attr_entity_category = EntityCategory(register.entity_category)
        self._attr_entity_registry_enabled_default = register.entity_registry_enabled_default

    @property
    def register(self) -> RegisterDefinition:
        """Expose the wrapped register definition."""

        return self._register

    async def _async_write_register(self, value: int) -> None:
        """Write a value to the backing Modbus register."""

        try:
            await self._bridge.async_write_register(self._register, value)
        except WebastoModbusError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    def get_coordinator_value(self) -> Any:
        """Helper returning the latest coordinator value for this register."""

        return self.coordinator.data.get(self._register.key)


class WebastoRestEntity(CoordinatorEntity[WebastoRestCoordinator]):
    """Base entity for data from the optional REST API."""

    def __init__(
        self,
        coordinator: WebastoRestCoordinator,
        host: str,
        entity_key: str,
        device_name: str,
        model_name: str,
    ) -> None:
        super().__init__(coordinator)
        self._entity_key = entity_key
        self._unique_prefix = coordinator.device_slug
        self._device_name = device_name

        self._attr_has_entity_name = True
        self._attr_translation_key = entity_key
        self._attr_unique_id = f"{self._unique_prefix}-rest-{entity_key}"
        self._attr_device_info = build_device_info(
            self._unique_prefix, self._device_name, model_name, host
        )

    @property
    def rest_data(self) -> RestData | None:
        """Return the latest REST data, if any was fetched yet."""
        return self.coordinator.data

    @property
    def rest_client(self) -> RestClient:
        """Return the REST client used for writes."""
        return self.coordinator.client

    @property
    def available(self) -> bool:
        """Available while the last REST poll succeeded and data exists."""
        return super().available and self.coordinator.data is not None


def add_rest_entities_when_reported(
    entry: WebastoConfigEntry,
    rest: WebastoRestCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    candidates: Sequence[tuple[str, Callable[[], Entity]]],
) -> None:
    """Add each REST entity once the wallbox reports its field.

    ``candidates`` pairs a ``RestData`` field name with a factory for its
    entity. The REST data arrives after setup, and older firmware may not
    report every field: an entity for a field that never comes would stay
    unknown for good, so it is not added.
    """

    pending = list(candidates)

    @callback
    def _add_reported() -> None:
        data = rest.data
        if data is None or not pending:
            return
        ready = [candidate for candidate in pending if candidate[0] in data.reported_fields]
        if not ready:
            return
        for candidate in ready:
            pending.remove(candidate)
        async_add_entities([factory() for _, factory in ready])

    entry.async_on_unload(rest.async_add_listener(_add_reported))
    _add_reported()
