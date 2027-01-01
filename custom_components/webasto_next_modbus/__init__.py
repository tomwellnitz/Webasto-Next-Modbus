"""Webasto Next Modbus integration entry points."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import voluptuous as vol
from homeassistant.components.modbus import async_get_unit
from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
    ConfigEntryState,
)
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from modbus_connection import ModbusTcpParams

from .const import (
    CONF_CHARGING_CONTROL,
    CONF_DHCP_HOSTNAME,
    CONF_DHCP_MAC,
    CONF_MODEL,
    CONF_NAME,
    CONF_SCAN_INTERVAL,
    CONF_UNIT_ID,
    CONF_VARIANT,
    DEFAULT_MODEL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_VARIANT,
    DEVICE_NAME,
    DOMAIN,
    KEEPALIVE_TRIGGER_VALUE,
    MANUFACTURER,
    MAX_SCAN_INTERVAL,
    MIN_CHARGING_CURRENT,
    MIN_SCAN_INTERVAL,
    MODEL_NEXT,
    MODEL_UNITE,
    SERVICE_RESTART_WALLBOX,
    SERVICE_SEND_KEEPALIVE,
    SERVICE_SET_CURRENT,
    SERVICE_SET_FAILSAFE,
    SERVICE_SET_FREE_CHARGING,
    SERVICE_SET_LED_BRIGHTNESS,
    SERVICE_START_SESSION,
    SERVICE_STOP_SESSION,
    SESSION_COMMAND_START_VALUE,
    SESSION_COMMAND_STOP_VALUE,
    SIGNAL_REGISTER_WRITTEN,
    get_max_current_for_variant,
    get_model_display_name,
    get_readable_registers,
    get_register,
    legacy_device_slug,
    normalize_model,
)
from .coordinator import (
    WebastoDataCoordinator,
    connection_issue_id,
    forget_connection,
    session_snapshot,
)
from .device_trigger import TRIGGER_KEEPALIVE_SENT, async_fire_device_trigger
from .hub import CURRENT_LIMIT_KEY, ChargingHold, ModbusBridge, WebastoModbusError
from .rest_client import RestClientError
from .rest_coordinator import WebastoRestCoordinator, build_rest_client

_LOGGER = logging.getLogger(__name__)

_INTEGRATION_PATH = Path(__file__).resolve().parent
_INTEGRATION_PATH_LOGGED = False
# Version of the stored Unite charging hold (see _charging_hold_store).
CHARGING_HOLD_STORAGE_VERSION = 1

# Config entries only; there is no YAML configuration.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Config entry minor versions:
#   2: CONF_VARIANT / CONF_MODEL are always stored in entry.data and an empty
#      CONF_NAME is not.
#   3: device identifier and entity unique IDs are based on the entry ID
#      instead of host + unit ID.
#   4: entry.data holds only the connection (host, port, unit ID); the update
#      interval, model, variant and name are in entry.options.
CONFIG_ENTRY_MINOR_VERSION = 4

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.SENSOR,
    Platform.NUMBER,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.TEXT,
]


@dataclass(slots=True)
class RuntimeData:
    """Hold runtime objects for a config entry."""

    bridge: ModbusBridge
    coordinator: WebastoDataCoordinator
    variant: str
    max_current: int
    device_slug: str
    device_name: str
    model: str = MODEL_NEXT
    # Unite only: the charging hold and its switch (CONF_CHARGING_CONTROL).
    charging_control: bool = False
    # Present when the REST API is configured (independent of whether it is
    # currently reachable).
    rest_coordinator: WebastoRestCoordinator | None = None


type WebastoConfigEntry = ConfigEntry[RuntimeData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register integration-wide service actions.

    Done here (not in async_setup_entry) so the actions exist and validate even
    before a config entry is set up, and persist for the lifetime of Home
    Assistant regardless of entry reloads.
    """

    _register_services(hass)

    @callback
    def _forget_disabled_entry(change: ConfigEntryChange, entry: ConfigEntry) -> None:
        # Disabling an entry in setup retry does not call async_unload_entry,
        # so its repair issue and connection memory would stay behind.
        if (
            entry.domain == DOMAIN
            and change is ConfigEntryChange.UPDATED
            and entry.disabled_by is not None
            and entry.state is ConfigEntryState.NOT_LOADED
        ):
            forget_connection(hass, entry.entry_id)

    async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, _forget_disabled_entry)
    return True


@callback
def _async_set_default_manufacturer(
    hass: HomeAssistant, entry: WebastoConfigEntry, device_slug: str, model: str
) -> None:
    """Give the device its default manufacturer.

    Entities do not send one, so the brand a Unite reports (read after the
    first poll) stays when entities are added. On the Unite the default is
    set only while the device has none, so a restart does not reset the brand.
    """

    device_registry = dr.async_get(hass)
    identifiers = {(DOMAIN, device_slug)}
    device = next(
        (
            device
            for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id)
            if device.identifiers & identifiers
        ),
        None,
    )
    if model == MODEL_UNITE and device is not None and device.manufacturer is not None:
        return
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers=identifiers, manufacturer=MANUFACTURER
    )


async def async_setup_entry(hass: HomeAssistant, entry: WebastoConfigEntry) -> bool:
    """Set up Webasto Next Modbus from a config entry."""

    global _INTEGRATION_PATH_LOGGED
    if not _INTEGRATION_PATH_LOGGED:
        _LOGGER.debug("Webasto Next Modbus integration loaded from %s", _INTEGRATION_PATH)
        _INTEGRATION_PATH_LOGGED = True

    host = entry.data[CONF_HOST]
    port = entry.data[CONF_PORT]
    unit_id = entry.data[CONF_UNIT_ID]
    scan_interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    variant = entry.options.get(CONF_VARIANT, DEFAULT_VARIANT)
    model = normalize_model(entry.options.get(CONF_MODEL, DEFAULT_MODEL))
    max_current = get_max_current_for_variant(variant)
    # The config entry ID is the wallbox's identity: it doesn't change when
    # the host is reconfigured, unlike the host-based slug used before 1.3.
    device_slug = entry.entry_id
    device_name = entry.options.get(CONF_NAME) or entry.title or DEVICE_NAME

    # Home Assistant's modbus integration owns the connection: entries (of
    # any integration) that talk to the same wallbox share it, and it is
    # released when this entry unloads or its setup fails. Getting the unit
    # does no I/O; an unreachable wallbox surfaces from the first refresh
    # below as ConfigEntryNotReady, and Home Assistant retries the setup.
    try:
        unit = async_get_unit(hass, entry, ModbusTcpParams(host=host, port=port), unit_id)
    except HomeAssistantError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"error": str(err)},
        ) from err

    bridge = ModbusBridge(
        unit,
        host=host,
        port=port,
        unit_id=unit_id,
        registers=get_readable_registers(model),
        model=model,
    )
    # Unite charging control: the hold is restored before the first poll and
    # before the platforms, so neither a restart nor a disabled switch
    # entity loses it, and the first poll writes 0 A again.
    charging_control = model == MODEL_UNITE and bool(
        entry.options.get(CONF_CHARGING_CONTROL, False)
    )
    # Loaded for every model: after a change from the Unite to the Next, or
    # with the option off, an active hold is lifted after the first poll.
    hold_store = _charging_hold_store(hass, entry.entry_id)
    stored_data = await hold_store.async_load()
    stored_hold = ChargingHold.from_dict(stored_data) if stored_data is not None else None
    if charging_control and stored_hold is not None:
        bridge.restore_charging_hold(stored_hold)

    update_interval = timedelta(seconds=_clamp(scan_interval, MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL))
    coordinator = WebastoDataCoordinator(
        hass,
        entry.entry_id,
        bridge,
        update_interval,
        device_slug,
        config_entry=entry,
        device_model_name=get_model_display_name(model),
        model=model,
        charging_fallback_current=max_current if charging_control else None,
    )
    if charging_control:

        @callback
        def _charging_hold_changed() -> None:
            # Saved at once, as a task of the entry: the entry waits for it
            # when it unloads, so a reload right after a change keeps it.
            entry.async_create_task(
                hass,
                hold_store.async_save(bridge.charging_hold.as_dict()),
                f"{DOMAIN} save charging hold {entry.entry_id}",
            )
            # The Charging enabled switch takes its state from the bridge.
            coordinator.async_update_listeners()

        bridge.set_charging_hold_listener(_charging_hold_changed)

    def _create_background_task(coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        return entry.async_create_background_task(
            hass, coro, name=f"{DOMAIN} life bit {entry.entry_id}"
        )

    _async_set_default_manufacturer(hass, entry, device_slug, model)

    try:
        await coordinator.async_config_entry_first_refresh()
        if not charging_control and stored_hold is not None:
            await _async_lift_stored_hold(hold_store, bridge, stored_hold, max_current)

        rest_coordinator: WebastoRestCoordinator | None = None
        if (rest_client := build_rest_client(hass, entry, model)) is not None:
            rest_coordinator = WebastoRestCoordinator(hass, entry, rest_client, device_slug, model)

        # Start the Life Bit loop after coordinator is ready
        await bridge.start_life_bit_loop(_create_background_task)

        entry.runtime_data = RuntimeData(
            bridge=bridge,
            coordinator=coordinator,
            variant=variant,
            max_current=max_current,
            device_slug=device_slug,
            device_name=device_name,
            model=model,
            rest_coordinator=rest_coordinator,
            charging_control=charging_control,
        )

        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

        if rest_coordinator is not None:
            rest_coordinator.async_start_initial_refresh()
    except BaseException:
        # Stop the life-bit loop; Home Assistant then releases the connection
        # (the wallbox accepts only one Modbus TCP connection).
        await _async_shutdown_runtime(bridge)
        raise

    loaded_settings = _settings(entry)

    async def _async_reload_on_change(hass: HomeAssistant, entry: WebastoConfigEntry) -> None:
        """Reload the entry, unless only its DHCP identity was learned."""

        if _settings(entry) != loaded_settings:
            await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_reload_on_change))

    return True


async def async_migrate_entry(hass: HomeAssistant, entry: WebastoConfigEntry) -> bool:
    """Migrate old config entries to the current schema."""

    if entry.version > 1:
        # Downgraded from a future version we don't know how to read.
        return False

    if entry.minor_version < 2:
        data = dict(entry.data)
        data.setdefault(CONF_VARIANT, entry.options.get(CONF_VARIANT, DEFAULT_VARIANT))
        data.setdefault(CONF_MODEL, normalize_model(entry.options.get(CONF_MODEL, DEFAULT_MODEL)))
        if not data.get(CONF_NAME):
            data.pop(CONF_NAME, None)
        hass.config_entries.async_update_entry(entry, data=data, minor_version=2)

    if entry.minor_version < 3:
        _async_migrate_identity(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=3)

    if entry.minor_version < 4:
        data = dict(entry.data)
        options = dict(entry.options)
        for key in (CONF_SCAN_INTERVAL, CONF_MODEL, CONF_VARIANT, CONF_NAME):
            if key in data:
                # An option the user changed wins over the value from setup.
                options.setdefault(key, data.pop(key))
        hass.config_entries.async_update_entry(entry, data=data, options=options, minor_version=4)

    _LOGGER.debug("Config entry %s is at version 1.%s", entry.entry_id, entry.minor_version)
    return True


@callback
def _async_migrate_identity(hass: HomeAssistant, entry: WebastoConfigEntry) -> None:
    """Move the device and entities from the host-based slug to the entry ID.

    Only registry entries of the current host are migrated. Leftovers from an
    earlier IP change (which used to create a second device) stay as they
    are and can be deleted from the device page.
    """

    old_slug = legacy_device_slug(entry.data[CONF_HOST], entry.data[CONF_UNIT_ID])
    new_slug = entry.entry_id
    # Free charging tag ID entities from before 1.1.7 used yet another scheme.
    legacy_tag_uid = f"{entry.data[CONF_HOST]}_{entry.data[CONF_UNIT_ID]}_free_charging_tag_id"

    entity_registry = er.async_get(hass)
    for entity_entry in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        unique_id = entity_entry.unique_id
        if unique_id == legacy_tag_uid:
            new_unique_id = f"{new_slug}-rest-free_charging_tag_id"
        elif unique_id.startswith(f"{old_slug}-"):
            new_unique_id = new_slug + unique_id[len(old_slug) :]
        else:
            continue
        if entity_registry.async_get_entity_id(entity_entry.domain, DOMAIN, new_unique_id):
            _LOGGER.warning(
                "Not migrating %s: unique ID %s is already taken",
                entity_entry.entity_id,
                new_unique_id,
            )
            continue
        entity_registry.async_update_entity(entity_entry.entity_id, new_unique_id=new_unique_id)

    device_registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        if (DOMAIN, old_slug) in device.identifiers:
            device_registry.async_update_device(device.id, new_identifiers={(DOMAIN, new_slug)})


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: WebastoConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow deleting devices that are not the entry's current wallbox.

    Such stale devices are left over from versions that created a new device
    whenever the host was reconfigured.
    """

    return (DOMAIN, entry.entry_id) not in device_entry.identifiers


async def _async_shutdown_runtime(bridge: ModbusBridge) -> None:
    """Stop background work; Home Assistant releases the shared connection."""

    await bridge.stop_life_bit_loop()
    await bridge.async_close()


async def async_unload_entry(hass: HomeAssistant, entry: WebastoConfigEntry) -> bool:
    """Unload a config entry."""
    _LOGGER.debug("Unloading config entry %s", entry.entry_id)

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if not unload_ok:
        # If any platform failed to unload its entities, those entities may
        # still be active and would point at a closed bridge/coordinator if
        # we tore the runtime down here. Leave the runtime alive so the
        # entry stays consistent until Home Assistant retries / the user
        # restarts.
        _LOGGER.warning(
            "Config entry %s did not fully unload; keeping runtime alive",
            entry.entry_id,
        )
        return unload_ok

    runtime: RuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is not None:
        _LOGGER.debug("Stopping life bit loop and closing connection...")
        await _async_shutdown_runtime(runtime.bridge)
        if runtime.rest_coordinator is not None:
            await runtime.rest_coordinator.client.disconnect()
        _LOGGER.debug("Connection closed for entry %s", entry.entry_id)

    # Nothing polls an unloaded entry any more, so its connection issue could
    # never clear itself. The failure count and connection state stay: after a
    # reload the next failed poll continues counting and recreates the issue.
    ir.async_delete_issue(hass, DOMAIN, connection_issue_id(entry.entry_id))

    _LOGGER.info("Config entry %s unloaded successfully", entry.entry_id)
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: WebastoConfigEntry) -> None:
    """Clean up when a config entry is deleted."""

    forget_connection(hass, entry.entry_id)
    await _charging_hold_store(hass, entry.entry_id).async_remove()


async def _async_lift_stored_hold(
    store: Store[dict[str, Any]], bridge: ModbusBridge, hold: ChargingHold, max_current: int
) -> None:
    """Lift a stored hold when charging control is not in effect.

    That is the case when the option was turned off, or the model was
    changed from the Unite to the Next. Without charging control nothing
    would lift the 0 A limit, and the hold would come back when the option
    is turned on again. A failed write keeps the
    store, so the next setup tries again.
    """

    if hold.paused:
        current = hold.requested_current if hold.requested_current is not None else max_current
        try:
            await bridge.async_write_register(get_register(CURRENT_LIMIT_KEY), current)
        except WebastoModbusError as err:
            _LOGGER.warning("Could not lift the charging hold (charging control is off): %s", err)
            return
        _LOGGER.info("Charging control is off: lifted the charging hold (%s A)", current)
    await store.async_remove()


def _charging_hold_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the store that keeps the Unite charging hold of an entry."""

    return Store(hass, CHARGING_HOLD_STORAGE_VERSION, f"{DOMAIN}.{entry_id}.charging_hold")


def _settings(entry: WebastoConfigEntry) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Return everything the setup of an entry depends on."""

    data = {
        key: value
        for key, value in entry.data.items()
        if key not in (CONF_DHCP_MAC, CONF_DHCP_HOSTNAME)
    }
    return entry.title, data, dict(entry.options)


def _whole_number(value: Any) -> int:
    """Coerce a service value to int, accepting rendered templates like ``16.0``."""

    number = float(value)
    if not number.is_integer():
        raise vol.Invalid(f"expected a whole number, got {value}")
    return int(number)


_ENTRY_ID_SCHEMA: dict[Any, Any] = {vol.Optional("config_entry_id"): cv.string}

_SERVICE_SCHEMAS: dict[str, vol.Schema] = {
    SERVICE_SET_CURRENT: vol.Schema(
        {
            **_ENTRY_ID_SCHEMA,
            vol.Required("amps"): vol.All(_whole_number, vol.Range(min=0, max=32)),
        }
    ),
    SERVICE_SET_FAILSAFE: vol.Schema(
        {
            **_ENTRY_ID_SCHEMA,
            vol.Required("amps"): vol.All(_whole_number, vol.Range(min=6, max=32)),
            vol.Optional("timeout_s"): vol.All(_whole_number, vol.Range(min=6, max=120)),
        }
    ),
    SERVICE_SEND_KEEPALIVE: vol.Schema(_ENTRY_ID_SCHEMA),
    SERVICE_START_SESSION: vol.Schema(_ENTRY_ID_SCHEMA),
    SERVICE_STOP_SESSION: vol.Schema(_ENTRY_ID_SCHEMA),
    SERVICE_SET_LED_BRIGHTNESS: vol.Schema(
        {
            **_ENTRY_ID_SCHEMA,
            vol.Required("brightness"): vol.All(_whole_number, vol.Range(min=0, max=100)),
        }
    ),
    SERVICE_SET_FREE_CHARGING: vol.Schema(
        {
            **_ENTRY_ID_SCHEMA,
            vol.Required("enabled"): cv.boolean,
        }
    ),
    SERVICE_RESTART_WALLBOX: vol.Schema(_ENTRY_ID_SCHEMA),
}


def _register_services(hass: HomeAssistant) -> None:
    """Register integration-wide service actions (idempotent per hass)."""

    handlers = {
        SERVICE_SET_CURRENT: _async_service_set_current,
        SERVICE_SET_FAILSAFE: _async_service_set_failsafe,
        SERVICE_SEND_KEEPALIVE: _async_service_send_keepalive,
        SERVICE_START_SESSION: _async_service_start_session,
        SERVICE_STOP_SESSION: _async_service_stop_session,
        SERVICE_SET_LED_BRIGHTNESS: _async_service_set_led_brightness,
        SERVICE_SET_FREE_CHARGING: _async_service_set_free_charging,
        SERVICE_RESTART_WALLBOX: _async_service_restart_wallbox,
    }
    for service, handler in handlers.items():
        if hass.services.has_service(DOMAIN, service):
            continue
        hass.services.async_register(DOMAIN, service, handler, schema=_SERVICE_SCHEMAS[service])


def _resolve_runtime(hass: HomeAssistant, call: ServiceCall) -> RuntimeData:
    """Resolve the runtime data of the wallbox a service call targets.

    ``config_entry_id`` is optional while a single wallbox is configured; with
    several it is required. An explicitly given id must always match.
    """

    entries = [
        entry
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
        if isinstance(getattr(entry, "runtime_data", None), RuntimeData)
    ]
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_configured")

    entry_id = call.data.get("config_entry_id")
    if entry_id:
        for entry in entries:
            if entry.entry_id == entry_id:
                return cast(RuntimeData, entry.runtime_data)
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_found",
            translation_placeholders={"entry_id": str(entry_id)},
        )

    if len(entries) == 1:
        return cast(RuntimeData, entries[0].runtime_data)

    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="multiple_wallboxes")


def _require_session_command_support(runtime: RuntimeData) -> None:
    """Raise if the wallbox can't start and stop sessions with this setup.

    The Next has a session command register (5006). The Unite has none; it
    starts and stops through the charging hold, which the charging control
    option turns on.
    """

    if runtime.model == MODEL_NEXT or runtime.charging_control:
        return
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="charging_control_disabled"
        if runtime.model == MODEL_UNITE
        else "session_command_unsupported",
    )


def _write_failed(err: WebastoModbusError) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="write_failed",
        translation_placeholders={"error": str(err)},
    )


async def _async_write(
    hass: HomeAssistant, runtime: RuntimeData, register_key: str, value: int
) -> None:
    """Write a register and tell the matching entity about the new value."""

    register = get_register(register_key)
    try:
        await runtime.bridge.async_write_register(register, value)
    except WebastoModbusError as err:
        raise _write_failed(err) from err
    async_dispatcher_send(hass, SIGNAL_REGISTER_WRITTEN, runtime.device_slug, register.key, value)


async def _async_service_set_current(call: ServiceCall) -> None:
    """Handle service to set the dynamic charging current."""

    runtime = _resolve_runtime(call.hass, call)
    amps = int(call.data["amps"])
    if 0 < amps < MIN_CHARGING_CURRENT:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="current_below_minimum",
            translation_placeholders={"minimum": str(MIN_CHARGING_CURRENT)},
        )
    # Above the variant's maximum the value is capped, like the number entity
    # does (an 11 kW unit given 32 A charges at 16 A).
    await _async_write(call.hass, runtime, "set_current_a", min(amps, runtime.max_current))
    await runtime.coordinator.async_request_refresh()


async def _async_service_set_failsafe(call: ServiceCall) -> None:
    """Handle service to configure fail-safe parameters."""

    runtime = _resolve_runtime(call.hass, call)
    amps = min(int(call.data["amps"]), runtime.max_current)
    await _async_write(call.hass, runtime, "failsafe_current_a", amps)
    if "timeout_s" in call.data:
        try:
            await _async_write(
                call.hass, runtime, "failsafe_timeout_s", int(call.data["timeout_s"])
            )
        except HomeAssistantError as err:
            # Registers 2000 and 2002 can't be written in one request. Say that
            # the current is already set, so the user knows what to retry.
            cause = err.__cause__ or err
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="failsafe_timeout_write_failed",
                translation_placeholders={"amps": str(amps), "error": str(cause)},
            ) from cause
    await runtime.coordinator.async_request_refresh()


async def _async_service_send_keepalive(call: ServiceCall) -> None:
    """Handle service to send an explicit keep-alive frame."""

    runtime = _resolve_runtime(call.hass, call)
    register = get_register("send_keepalive")
    try:
        await runtime.bridge.async_write_register(register, KEEPALIVE_TRIGGER_VALUE)
    except WebastoModbusError as err:
        raise _write_failed(err) from err
    async_fire_device_trigger(
        call.hass,
        runtime.device_slug,
        TRIGGER_KEEPALIVE_SENT,
        {"source": "service"},
    )
    await runtime.coordinator.async_request_refresh()


async def _async_send_session_command(call: ServiceCall, value: int) -> None:
    runtime = _resolve_runtime(call.hass, call)
    _require_session_command_support(runtime)
    try:
        if runtime.model != MODEL_UNITE:
            await runtime.bridge.async_send_session_command(value)
        elif value == SESSION_COMMAND_START_VALUE:
            # A no-op when nothing is held, so a limit set elsewhere stays.
            current = await runtime.bridge.async_resume_charging(runtime.max_current)
            if current is not None:
                # Show the written limit on the current-limit number entity.
                async_dispatcher_send(
                    call.hass,
                    SIGNAL_REGISTER_WRITTEN,
                    runtime.device_slug,
                    CURRENT_LIMIT_KEY,
                    current,
                )
        else:
            # Like a session on the Next: the hold ends when the car is
            # unplugged. The Charging enabled switch follows the bridge.
            session = session_snapshot(runtime.coordinator.data)
            if session.vehicle_connected is False:
                # As on the Next, stop without a car does nothing; a hold
                # would only stop the next car.
                _LOGGER.debug("stop_session: no vehicle connected, nothing to stop")
                return
            await runtime.bridge.async_pause_charging(until_unplug=True, session=session)
    except WebastoModbusError as err:
        raise _write_failed(err) from err
    await runtime.coordinator.async_request_refresh()


async def _async_service_start_session(call: ServiceCall) -> None:
    """Handle service to start a charging session explicitly."""

    await _async_send_session_command(call, SESSION_COMMAND_START_VALUE)


async def _async_service_stop_session(call: ServiceCall) -> None:
    """Handle service to stop the active charging session."""

    await _async_send_session_command(call, SESSION_COMMAND_STOP_VALUE)


def _require_rest(runtime: RuntimeData) -> WebastoRestCoordinator:
    """Return the REST coordinator, or raise a translated error if REST is off."""

    if runtime.rest_coordinator is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="rest_not_enabled")
    return runtime.rest_coordinator


async def _async_service_set_led_brightness(call: ServiceCall) -> None:
    """Handle service to set LED brightness via REST API."""

    runtime = _resolve_runtime(call.hass, call)
    # Check the model first: enabling the REST API would not help a Unite.
    if runtime.model != MODEL_NEXT:
        # The Unite has no 0-100 brightness, only the LED dimming level select.
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="led_brightness_unsupported"
        )
    rest = _require_rest(runtime)
    try:
        await rest.client.set_led_brightness(int(call.data["brightness"]))
    except RestClientError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="set_led_brightness_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    await rest.async_refresh_after_write()


async def _async_service_set_free_charging(call: ServiceCall) -> None:
    """Handle service to enable/disable free charging via REST API."""

    runtime = _resolve_runtime(call.hass, call)
    rest = _require_rest(runtime)
    try:
        await rest.client.set_free_charging(bool(call.data["enabled"]))
    except RestClientError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="set_free_charging_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    await rest.async_refresh_after_write()


async def _async_service_restart_wallbox(call: ServiceCall) -> None:
    """Handle service to restart the wallbox via REST API."""

    runtime = _resolve_runtime(call.hass, call)
    rest = _require_rest(runtime)
    try:
        await rest.client.restart_system()
    except RestClientError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="restart_failed",
            translation_placeholders={"error": str(err)},
        ) from err


def _clamp(value: float, minimum: float, maximum: float) -> float:
    """Clamp a value to the provided bounds."""

    return max(minimum, min(maximum, value))
