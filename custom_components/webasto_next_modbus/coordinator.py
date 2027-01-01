"""Data update coordinator for Webasto Next Modbus integration."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_DHCP_HOSTNAME,
    CONF_DHCP_MAC,
    DOMAIN,
    FAILURE_ISSUE_THRESHOLD,
    MODEL,
    MODEL_NEXT,
    SIGNAL_REGISTER_WRITTEN,
    RegisterDefinition,
    get_identity_registers,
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
from .hub import (
    CURRENT_LIMIT_KEY,
    ModbusBridge,
    SessionSnapshot,
    WebastoModbusDeviceError,
    WebastoModbusError,
)

if TYPE_CHECKING:
    from . import WebastoConfigEntry

_LOGGER = logging.getLogger(__name__)


def connection_issue_id(entry_id: str) -> str:
    """Return the repair issue id used for a config entry's connection problems."""

    return f"connection_failed_{entry_id}"


@dataclass
class ConnectionMemory:
    """What an entry knows about its connection, across setup retries and reloads.

    ``failures`` counts failed polls in a row (for the repair issue).
    ``online`` is the last known connection state: None until the first poll
    of a wallbox that was never reached, then True or False (for the
    connection_lost / connection_restored triggers).
    """

    failures: int = 0
    online: bool | None = None


# Kept in hass.data, not on entry.runtime_data, because it must outlive a
# failed setup: Home Assistant creates a new coordinator for every setup retry
# and reload, runtime_data is only set once the first poll succeeded, and the
# entry's async_on_unload callbacks run after every failed setup attempt too.
# It holds plain values, no runtime objects. Cleared on removal and when the
# entry is disabled (forget_connection).
_CONNECTION_MEMORY_KEY = f"{DOMAIN}_connection_memory"


def connection_memory(hass: HomeAssistant, entry_id: str) -> ConnectionMemory:
    """Return the connection memory of an entry, creating it on first use."""

    memories: dict[str, ConnectionMemory] = hass.data.setdefault(_CONNECTION_MEMORY_KEY, {})
    return memories.setdefault(entry_id, ConnectionMemory())


def forget_connection(hass: HomeAssistant, entry_id: str) -> None:
    """Drop an entry's connection memory and its repair issue."""

    memories: dict[str, ConnectionMemory] = hass.data.get(_CONNECTION_MEMORY_KEY, {})
    memories.pop(entry_id, None)
    ir.async_delete_issue(hass, DOMAIN, connection_issue_id(entry_id))


class WebastoDataCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinate Modbus polling and expose decoded values."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        bridge: ModbusBridge,
        update_interval: timedelta,
        device_slug: str,
        config_entry: WebastoConfigEntry | None = None,
        device_model_name: str = MODEL,
        model: str = MODEL_NEXT,
        charging_fallback_current: int | None = None,
    ) -> None:
        self._bridge = bridge
        # The limit a resume writes when none was requested (the variant's
        # maximum); used when a stop_session hold ends after an unplug.
        self._charging_fallback_current = charging_fallback_current
        self._device_slug = device_slug
        # Stable identity of the wallbox (the config entry ID): device registry
        # identifier, entity unique-ID prefix and device-trigger signal.
        self.device_slug = device_slug
        self.device_model_name = device_model_name
        self._model = model
        self.entry_id = entry_id
        # Failure count and connection state survive setup retries and
        # reloads, so the repair issue still appears for a wallbox that is
        # offline at startup, and a connection_lost before a reload is still
        # followed by connection_restored.
        self._memory = connection_memory(hass, entry_id)
        self.last_success: datetime | None = None
        self.last_failure: datetime | None = None
        self.last_error: str | None = None
        self._issue_id = connection_issue_id(entry_id)
        # Unite identity (serial number, firmware) is read once, after the
        # first successful poll; a few tries cover a wallbox that is busy.
        self._identity_registers = get_identity_registers(model)
        self._identity_attempts_left = 3 if self._identity_registers else 0
        self._identity: dict[str, str] = {}
        self._identity_task: asyncio.Task[None] | None = None

        super().__init__(
            hass,
            _LOGGER,
            name="Webasto Next Modbus",
            config_entry=config_entry,
            update_interval=update_interval,
        )

    @property
    def consecutive_failures(self) -> int:
        """Failed polls in a row, counted across setup retries and reloads."""

        return self._memory.failures

    @consecutive_failures.setter
    def consecutive_failures(self, value: int) -> None:
        self._memory.failures = value

    async def _async_update_data(self) -> dict[str, Any]:
        previous_data: dict[str, Any] | None = self.data if isinstance(self.data, dict) else None
        try:
            data = await self._bridge.async_read_data()
        except WebastoModbusError as err:
            self.consecutive_failures += 1
            self.last_failure = datetime.now(UTC)
            self.last_error = str(err)
            # A wallbox that was never reached (None) has no connection to lose.
            if self._memory.online:
                self._memory.online = False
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
            restored = self._memory.online is False
            self._memory.online = True
            self.consecutive_failures = 0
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
            await self._async_update_charging_hold(data)
            # After the hold, so its 0 A write never waits behind these reads.
            self._start_identity_read()
            self._async_learn_mac()

            return data

    @callback
    def _async_learn_mac(self) -> None:
        """Remember the wallbox's MAC address, as Home Assistant's DHCP discovery saw it.

        With the MAC on the device page, Home Assistant reports a new IP
        address of the wallbox to the config flow (``registered_devices`` in
        the manifest). Works for every model, without the REST API. Called
        after a successful poll, so the address really is the wallbox's.
        """

        entry = self.config_entry
        if (
            entry is None
            or CONF_DHCP_MAC in entry.data
            or "dhcp" not in self.hass.config.components
        ):
            return
        # Imported here: its requirements are only installed where DHCP
        # discovery is set up.
        from homeassistant.components.dhcp.helpers import async_discovered_service_info

        try:
            host = ipaddress.ip_address(entry.data[CONF_HOST])
        except ValueError:
            return  # A hostname follows the wallbox through DNS.
        found = [
            info
            for info in async_discovered_service_info(self.hass)
            if ipaddress.ip_address(info.ip) == host
        ]
        # Two devices with this address: one is out of date, so wait.
        if len(found) != 1:
            return
        mac = dr.format_mac(found[0].macaddress)
        self.hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_DHCP_MAC: mac, CONF_DHCP_HOSTNAME: found[0].hostname},
        )
        dr.async_get(self.hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, self._device_slug)},
            connections={(dr.CONNECTION_NETWORK_MAC, mac)},
        )

    async def _async_update_charging_hold(self, data: dict[str, Any]) -> None:
        """End a stop_session hold after an unplug, else keep a paused Unite at 0 A.

        The wallbox can change 5004 by itself, so the hold is written again
        after each poll.
        """

        if not self._bridge.charging_paused:
            return
        try:
            current = (
                await self._bridge.async_release_after_unplug(
                    session_snapshot(data), self._charging_fallback_current
                )
                if self._charging_fallback_current is not None
                else None
            )
            if current is not None:
                _LOGGER.info("Vehicle unplugged: ending the hold from stop_session (%s A)", current)
                async_dispatcher_send(
                    self.hass,
                    SIGNAL_REGISTER_WRITTEN,
                    self._device_slug,
                    CURRENT_LIMIT_KEY,
                    current,
                )
                return
            await self._bridge.async_reassert_charging_hold()
        except WebastoModbusError as err:
            # The next poll tries again; do not fail the data update.
            _LOGGER.warning("Could not update the charging hold: %s", err)

    def _start_identity_read(self) -> None:
        """Read the identity in the background after a successful poll.

        Never inside the poll: a firmware that stays silent on these
        registers must not delay the poll or the charging hold after it.
        """

        if not self._identity_attempts_left or (
            self._identity_task is not None and not self._identity_task.done()
        ):
            return
        name = f"{DOMAIN} identity {self._device_slug}"
        if self.config_entry is not None:
            self._identity_task = self.config_entry.async_create_background_task(
                self.hass, self._async_read_identity(), name
            )
        else:
            self._identity_task = self.hass.async_create_background_task(
                self._async_read_identity(), name
            )

    async def _async_read_identity(self) -> None:
        """Read the Unite's serial number and firmware for the device page.

        One short attempt per register. A register the wallbox rejects is
        skipped; a timeout or a lost link ends the round, so a silent
        firmware costs at most one short request per round.
        """

        self._identity_attempts_left -= 1
        done: list[RegisterDefinition] = []
        try:
            for register in self._identity_registers:
                try:
                    value = await self._bridge.async_read_register_single_attempt(register)
                except WebastoModbusDeviceError as err:
                    # The wallbox rejected it: do not ask again.
                    _LOGGER.debug("Reading %s failed: %s", register.key, err)
                    done.append(register)
                    continue
                except WebastoModbusError as err:
                    _LOGGER.debug(
                        "Reading %s failed, trying again after a later poll: %s",
                        register.key,
                        err,
                    )
                    break
                done.append(register)
                if isinstance(value, str) and value.strip():
                    self._identity[register.key] = value.strip()
        finally:
            # A later round asks only for what is still missing, until every
            # register was read or rejected or the rounds are used up.
            self._identity_registers = tuple(
                register for register in self._identity_registers if register not in done
            )
            if not self._identity_registers:
                self._identity_attempts_left = 0
        self.async_push_identity()

    @callback
    def async_push_identity(self) -> None:
        """Write the identity read from the wallbox to the device page.

        Entities do not send a manufacturer (see ``build_device_info``), so
        entities added later do not reset the brand.
        """

        if not self._identity or self.config_entry is None:
            return
        # Pass only what was read: None would clear a value on the device page.
        # The model chosen in the config flow stays the model; the wallbox's
        # own model code goes to the model ID.
        kwargs: dict[str, str] = {}
        for key, field in (
            ("serial_number", "serial_number"),
            ("firmware_version", "sw_version"),
            ("brand", "manufacturer"),
            ("model", "model_id"),
        ):
            if key in self._identity:
                kwargs[field] = self._identity[key]
        dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.config_entry.entry_id,
            identifiers={(DOMAIN, self._device_slug)},
            **kwargs,  # type: ignore[arg-type]
        )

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


def _int_value(data: dict[str, Any] | None, key: str) -> int | None:
    if data is None:
        return None
    try:
        return int(data[key])
    except KeyError, TypeError, ValueError:
        return None


def session_snapshot(data: dict[str, Any] | None) -> SessionSnapshot:
    """Return what a poll shows about the car and the session.

    ``cable_state`` 2 (vehicle connected) and 3 (vehicle locked) mean a car
    is connected. The end time of the last session changes when a session
    ends, and the session energy drops to 0 (seen on Unite firmware 3.187).
    """

    cable_state = _int_value(data, "cable_state")
    return SessionSnapshot(
        vehicle_connected=None if cable_state is None else cable_state >= 2,
        session_end_time=_int_value(data, "session_end_time"),
        session_energy=_int_value(data, "charged_energy_wh"),
    )
