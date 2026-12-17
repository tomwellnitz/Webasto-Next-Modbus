"""Data update coordinator for Webasto Next Modbus integration."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DOMAIN,
    FAILURE_ISSUE_THRESHOLD,
    MODEL,
    MODEL_NEXT,
)
from .device_trigger import (
    TRIGGER_CABLE_CONNECTED,
    TRIGGER_CABLE_DISCONNECTED,
    TRIGGER_CHARGING_STARTED,
    TRIGGER_CHARGING_STOPPED,
    TRIGGER_CONNECTION_LOST,
    TRIGGER_CONNECTION_RESTORED,
    TRIGGER_FAULT_OCCURRED,
    async_fire_device_trigger,
)
from .hub import ModbusBridge, WebastoModbusError

_LOGGER = logging.getLogger(__name__)


def connection_issue_id(entry_id: str) -> str:
    """Return the repair issue id used for a config entry's connection problems."""

    return f"connection_failed_{entry_id}"


_FAILURE_COUNTS_KEY = f"{DOMAIN}_failure_counts"


def _failure_counts(hass: HomeAssistant) -> dict[str, int]:
    """Failed polls in a row per entry, kept outside the coordinator.

    Home Assistant creates a new coordinator for every setup retry; a count
    on the coordinator restarted at 0 each time, so a wallbox that was
    offline at startup never reached FAILURE_ISSUE_THRESHOLD.
    """

    counts: dict[str, int] = hass.data.setdefault(_FAILURE_COUNTS_KEY, {})
    return counts


def clear_failure_count(hass: HomeAssistant, entry_id: str) -> None:
    """Forget an entry's failure count (on unload and removal)."""

    _failure_counts(hass).pop(entry_id, None)


class WebastoDataCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinate Modbus polling and expose decoded values."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        bridge: ModbusBridge,
        update_interval: timedelta,
        device_slug: str,
        config_entry: ConfigEntry | None = None,
        device_model_name: str = MODEL,
        model: str = MODEL_NEXT,
    ) -> None:
        self._bridge = bridge
        self._device_slug = device_slug
        # Stable identity of the wallbox (the config entry ID): device registry
        # identifier, entity unique-ID prefix and device-trigger signal.
        self.device_slug = device_slug
        self.device_model_name = device_model_name
        self._model = model
        self.entry_id = entry_id
        self.consecutive_failures = _failure_counts(hass).get(entry_id, 0)
        self.last_success: datetime | None = None
        self.last_failure: datetime | None = None
        self.last_error: str | None = None
        # None until the first poll: a wallbox that was never reachable has no
        # connection to lose. Home Assistant creates a new coordinator for
        # every setup retry, so starting "online" fired connection_lost on
        # each retry and connection_restored never followed.
        self._connection_online: bool | None = None
        self._issue_id = connection_issue_id(entry_id)

        super().__init__(
            hass,
            _LOGGER,
            name="Webasto Next Modbus",
            config_entry=config_entry,
            update_interval=update_interval,
        )

    async def _async_update_data(self) -> dict[str, Any]:
        previous_data: dict[str, Any] | None = self.data if isinstance(self.data, dict) else None
        try:
            data = await self._bridge.async_read_data()
        except WebastoModbusError as err:
            self.consecutive_failures += 1
            _failure_counts(self.hass)[self.entry_id] = self.consecutive_failures
            self.last_failure = datetime.now(UTC)
            self.last_error = str(err)
            if self._connection_online:
                self._connection_online = False
                async_fire_device_trigger(
                    self.hass,
                    self._device_slug,
                    TRIGGER_CONNECTION_LOST,
                    {"error": str(err)},
                )
            if self.consecutive_failures >= FAILURE_ISSUE_THRESHOLD:
                self._create_connection_issue()
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        else:
            restored = self._connection_online is False
            self._connection_online = True
            self.consecutive_failures = 0
            clear_failure_count(self.hass, self.entry_id)
            self.last_success = datetime.now(UTC)
            self.last_error = None
            self._delete_connection_issue()
            self._bridge.notify_reachable()
            if restored:
                async_fire_device_trigger(
                    self.hass,
                    self._device_slug,
                    TRIGGER_CONNECTION_RESTORED,
                    {"timestamp": self.last_success.isoformat()},
                )
            self._emit_charging_triggers(previous_data, data)
            self._emit_cable_triggers(previous_data, data)
            self._emit_fault_trigger(previous_data, data)

            return data

    def _emit_charging_triggers(
        self,
        previous: dict[str, Any] | None,
        current: dict[str, Any],
    ) -> None:
        if not previous:
            return

        previous_state_raw = previous.get("charging_state")
        current_state_raw = current.get("charging_state")
        if previous_state_raw is None or current_state_raw is None:
            return

        try:
            previous_state = int(previous_state_raw)
            current_state = int(current_state_raw)
        except TypeError, ValueError:
            return

        if previous_state == current_state:
            return

        extra = {
            "charging_state": current_state,
            "previous_state": previous_state,
            "charge_point_state": current.get("charge_point_state"),
        }

        if current_state == 1:
            async_fire_device_trigger(
                self.hass,
                self._device_slug,
                TRIGGER_CHARGING_STARTED,
                extra,
            )
        elif previous_state == 1 and current_state == 0:
            async_fire_device_trigger(
                self.hass,
                self._device_slug,
                TRIGGER_CHARGING_STOPPED,
                extra,
            )

    def _emit_cable_triggers(
        self,
        previous: dict[str, Any] | None,
        current: dict[str, Any],
    ) -> None:
        if not previous:
            return
        previous_raw = previous.get("cable_state")
        current_raw = current.get("cable_state")
        if previous_raw is None or current_raw is None:
            return
        try:
            previous_state = int(previous_raw)
            current_state = int(current_raw)
        except TypeError, ValueError:
            return
        if previous_state == current_state:
            return

        extra = {"cable_state": current_state, "previous_state": previous_state}
        if previous_state == 0 and current_state >= 1:
            async_fire_device_trigger(self.hass, self._device_slug, TRIGGER_CABLE_CONNECTED, extra)
        elif previous_state >= 1 and current_state == 0:
            async_fire_device_trigger(
                self.hass, self._device_slug, TRIGGER_CABLE_DISCONNECTED, extra
            )

    def _emit_fault_trigger(
        self,
        previous: dict[str, Any] | None,
        current: dict[str, Any],
    ) -> None:
        if not previous:
            return
        previous_raw = previous.get("fault_code")
        current_raw = current.get("fault_code")
        if previous_raw is None or current_raw is None:
            return
        try:
            previous_code = int(previous_raw)
            current_code = int(current_raw)
        except TypeError, ValueError:
            return

        # Fire only on the 0 -> non-zero edge so a persisting fault does not
        # re-fire on every poll.
        if previous_code == 0 and current_code != 0:
            async_fire_device_trigger(
                self.hass,
                self._device_slug,
                TRIGGER_FAULT_OCCURRED,
                {"fault_code": current_code},
            )

    def _create_connection_issue(self) -> None:
        """Surface a lasting connection problem as a repair issue.

        The issue resolves itself: it is deleted on the next successful poll.
        """
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="connection_failed",
            translation_placeholders={
                "name": self.config_entry.title if self.config_entry else self.name,
                "error": self.last_error or "",
            },
        )

    def _delete_connection_issue(self) -> None:
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
