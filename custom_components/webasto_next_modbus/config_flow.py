"""Config and options flow for the Webasto Next Modbus integration."""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusTcpParams

from .const import (
    CONF_CHARGING_CONTROL,
    CONF_DHCP_HOSTNAME,
    CONF_DHCP_MAC,
    CONF_MODEL,
    CONF_NAME,
    CONF_REST_ENABLED,
    CONF_REST_HOST,
    CONF_REST_PASSWORD,
    CONF_REST_USERNAME,
    CONF_SCAN_INTERVAL,
    CONF_UNIT_ID,
    CONF_VARIANT,
    DEFAULT_MODEL,
    DEFAULT_PORT,
    DEFAULT_REST_USERNAME,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DEFAULT_VARIANT,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    MODEL_LABELS,
    MODEL_NEXT,
    MODEL_UNITE,
    UNITE_BRAND_REGISTER,
    UNITE_SERIAL_NUMBER_REGISTER,
    VARIANT_LABELS,
    get_readable_registers,
    rest_host,
)
from .hub import ModbusBridge, WebastoModbusError
from .rest_client import AuthenticationError, RestClient, RestClientError

if TYPE_CHECKING:
    from . import WebastoConfigEntry

_LOGGER = logging.getLogger(__name__)

# One or more DNS labels: letters, digits and hyphens, no hyphen at either end.
_HOSTNAME_RE = re.compile(
    r"(?=.{1,253}\.?\Z)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.?"
)


# Same as in manifest.json.
NEXT_HOSTNAME_PREFIX = "next-ws"
# Registered to Vestel, who builds the Unite (IEEE list). That a Unite uses one
# of them is an assumption; no address of a real one is known.
VESTEL_MAC_PREFIXES = (
    "0009DF",
    "486DBB",
    "54DF1B",
    "64D81B",
    "7054B4",
    "909877",
    "A808CF",
    "CCD3C1",
    "ECBE5F",
)
# The brand a Unite reports over Modbus.
UNITE_BRANDS = ("ampure", "webasto")


def _is_ip_address(value: str) -> bool:
    """Return True for an IPv4 or IPv6 address."""
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _is_valid_rest_host(value: str) -> bool:
    """Return True for a bare hostname or IP address (no scheme, port or path)."""
    return _is_ip_address(value) or _HOSTNAME_RE.fullmatch(value) is not None


class WebastoConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a Webasto Next Modbus config flow."""

    VERSION = 1
    MINOR_VERSION = 4

    _discovered: DhcpServiceInfo
    _discovered_model: str
    _discovered_name: str

    async def async_step_user(
        self, user_input: Mapping[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial configuration step."""

        errors: dict[str, str] = {}

        normalized_input: dict[str, Any] | None = None

        if user_input is not None:
            normalized_input = _normalize_config_entry(user_input)
            errors = await self._async_test_connection(normalized_input)
            if not errors:
                await self.async_set_unique_id(
                    _build_unique_id(normalized_input[CONF_HOST], normalized_input[CONF_UNIT_ID])
                )
                self._abort_if_unique_id_configured(reload_on_update=False)

                name = normalized_input[CONF_NAME]
                host = normalized_input[CONF_HOST]
                unit_id = normalized_input[CONF_UNIT_ID]
                # entry.data holds what the connection needs, everything the
                # options flow can change lives in entry.options.
                options = {
                    CONF_SCAN_INTERVAL: normalized_input[CONF_SCAN_INTERVAL],
                    CONF_VARIANT: normalized_input[CONF_VARIANT],
                    CONF_MODEL: normalized_input[CONF_MODEL],
                }
                if name:
                    options[CONF_NAME] = name

                return self.async_create_entry(
                    title=name or _default_title(host, unit_id),
                    data={
                        CONF_HOST: host,
                        CONF_PORT: normalized_input[CONF_PORT],
                        CONF_UNIT_ID: unit_id,
                    },
                    options=options,
                )

        defaults = normalized_input or {}

        data_schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): vol.All(
                    str,
                    vol.Length(min=1),
                ),
                vol.Required(
                    CONF_PORT,
                    default=defaults.get(CONF_PORT, DEFAULT_PORT),
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=1, max=65535),
                ),
                vol.Required(
                    CONF_UNIT_ID,
                    default=defaults.get(CONF_UNIT_ID, DEFAULT_UNIT_ID),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=255,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        mode=selector.NumberSelectorMode.SLIDER,
                    )
                ),
                vol.Required(
                    CONF_MODEL,
                    default=defaults.get(CONF_MODEL, DEFAULT_MODEL),
                ): vol.In(MODEL_LABELS),
                vol.Required(
                    CONF_VARIANT,
                    default=defaults.get(CONF_VARIANT, DEFAULT_VARIANT),
                ): vol.In(VARIANT_LABELS),
                vol.Optional(CONF_NAME, default=defaults.get(CONF_NAME, "")): vol.All(
                    str,
                    vol.Length(max=100),
                ),
            }
        )

        return self.async_show_form(step_id="user", data_schema=data_schema, errors=errors)

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> config_entries.ConfigFlowResult:
        """Handle a wallbox seen by DHCP discovery.

        A new Next is found by its hostname (``NEXT-WS`` + serial number). The
        Unite has no known hostname: every device with a MAC address of its
        maker Vestel (who also makes TVs) comes here, and its own answer over
        Modbus decides. A configured wallbox of either model comes here by its
        own MAC address (see ``WebastoDataCoordinator._async_learn_mac``).
        """

        hostname = discovery_info.hostname.lower()
        mac = format_mac(discovery_info.macaddress)
        if self._async_update_known_wallbox(discovery_info.ip, hostname, mac):
            return self.async_abort(reason="already_configured")

        self._discovered = discovery_info
        if hostname.startswith(NEXT_HOSTNAME_PREFIX):
            return await self._async_discovered_next(hostname)
        if mac.replace(":", "").upper().startswith(VESTEL_MAC_PREFIXES):
            return await self._async_discovered_unite(mac)
        # Another network interface of a configured wallbox.
        return self.async_abort(reason="already_configured")

    async def _async_discovered_next(self, hostname: str) -> config_entries.ConfigFlowResult:
        """Offer a Webasto Next if it answers over Modbus."""

        # The wallbox can be on Ethernet and Wi-Fi at once; the hostname keeps
        # that to one discovery, and lets the user ignore it for good.
        await self.async_set_unique_id(hostname)
        self._abort_if_unique_id_configured()

        if await self._async_test_connection(
            {
                CONF_HOST: self._discovered.ip,
                CONF_PORT: DEFAULT_PORT,
                CONF_UNIT_ID: DEFAULT_UNIT_ID,
                CONF_MODEL: MODEL_NEXT,
            }
        ):
            return self.async_abort(reason="cannot_connect")

        self._discovered_model = MODEL_NEXT
        self._discovered_name = hostname.upper()
        return await self._async_offer_discovered()

    async def _async_discovered_unite(self, mac: str) -> config_entries.ConfigFlowResult:
        """Offer a Unite if the device identifies itself as one over Modbus."""

        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured()

        host = self._discovered.ip
        params = ModbusTcpParams(host=host, port=DEFAULT_PORT)
        try:
            async with async_get_temporary_unit(self.hass, params, DEFAULT_UNIT_ID) as unit:
                bridge = ModbusBridge(
                    unit,
                    host=host,
                    port=DEFAULT_PORT,
                    unit_id=DEFAULT_UNIT_ID,
                    model=MODEL_UNITE,
                )
                brand = await bridge.async_read_register_single_attempt(UNITE_BRAND_REGISTER)
                if str(brand).strip().lower() not in UNITE_BRANDS:
                    return self.async_abort(reason="not_supported")
                serial = str(
                    await bridge.async_read_register_single_attempt(UNITE_SERIAL_NUMBER_REGISTER)
                    or ""
                ).strip()
        except (HomeAssistantError, WebastoModbusError, TimeoutError) as err:
            _LOGGER.debug("No Unite answers at a discovered address: %s", err)
            return self.async_abort(reason="cannot_connect")

        if serial:
            # Like the Next's hostname: one wallbox, also with two interfaces.
            await self.async_set_unique_id(f"unite-{serial}")
            self._abort_if_unique_id_configured()
            device_registry = dr.async_get(self.hass)
            for entry in self._async_current_entries(include_ignore=False):
                for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
                    if device.serial_number == serial:
                        return self.async_abort(reason="already_configured")

        self._discovered_model = MODEL_UNITE
        self._discovered_name = f"{str(brand).strip()} Unite"
        return await self._async_offer_discovered()

    async def _async_offer_discovered(self) -> config_entries.ConfigFlowResult:
        """Show the discovered wallbox to the user."""

        self.context["title_placeholders"] = {"name": self._discovered_name}
        return await self.async_step_discovery_confirm()

    @callback
    def _async_update_known_wallbox(self, ip: str, hostname: str, mac: str) -> bool:
        """Return True if an entry already uses this wallbox, and update its address.

        The address changes only for the network interface (MAC) the entry was
        seen with: the other interface of the same wallbox is a second address,
        not a new one.
        """

        entries = self._async_current_entries(include_ignore=False)
        for entry in entries:
            if entry.data.get(CONF_DHCP_MAC) != mac:
                continue
            host = entry.data[CONF_HOST]
            unit_id = entry.data[CONF_UNIT_ID]
            unique_id = _build_unique_id(ip, unit_id)
            if (
                host != ip
                and _is_ip_address(host)
                and all(other.unique_id != unique_id for other in entries)
            ):
                old_title = _default_title(host, unit_id)
                # The update listener reloads the entry.
                self.hass.config_entries.async_update_entry(
                    entry,
                    data={**entry.data, CONF_HOST: ip},
                    title=_default_title(ip, unit_id) if entry.title == old_title else entry.title,
                    unique_id=unique_id,
                )
            return True

        for entry in entries:
            host = entry.data[CONF_HOST].lower()
            if host == ip or (hostname and host.split(".")[0] == hostname):
                if CONF_DHCP_MAC not in entry.data:
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data={**entry.data, CONF_DHCP_MAC: mac, CONF_DHCP_HOSTNAME: hostname},
                    )
                return True
            if hostname and entry.data.get(CONF_DHCP_HOSTNAME) == hostname:
                return True
        return False

    async def async_step_discovery_confirm(
        self, user_input: Mapping[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask for the variant of a discovered wallbox and create the entry."""

        host = self._discovered.ip
        hostname = self._discovered.hostname.lower()

        if user_input is not None:
            await self.async_set_unique_id(
                _build_unique_id(host, DEFAULT_UNIT_ID), raise_on_progress=False
            )
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=_default_title(host, DEFAULT_UNIT_ID),
                data={
                    CONF_HOST: host,
                    CONF_PORT: DEFAULT_PORT,
                    CONF_UNIT_ID: DEFAULT_UNIT_ID,
                    CONF_DHCP_MAC: format_mac(self._discovered.macaddress),
                    CONF_DHCP_HOSTNAME: hostname,
                },
                options={
                    CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                    CONF_VARIANT: user_input[CONF_VARIANT],
                    CONF_MODEL: self._discovered_model,
                },
            )

        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=vol.Schema(
                {vol.Required(CONF_VARIANT, default=DEFAULT_VARIANT): vol.In(VARIANT_LABELS)}
            ),
            description_placeholders={"name": self._discovered_name, "host": host},
        )

    async def async_step_reconfigure(
        self, user_input: Mapping[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Let the user change the connection settings of an existing entry.

        The new settings are tested before they are saved. Probing the same
        wallbox the entry already talks to shares the entry's connection, so
        the single Modbus TCP slot is not an obstacle.
        """

        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input[CONF_PORT])
            unit_id = int(user_input[CONF_UNIT_ID])
            name = str(user_input.get(CONF_NAME, "")).strip()

            new_unique_id = _build_unique_id(host, unit_id)
            for other in self._async_current_entries():
                if other.entry_id != entry.entry_id and other.unique_id == new_unique_id:
                    return self.async_abort(reason="already_configured")

            errors = await self._async_test_connection(
                {
                    CONF_HOST: host,
                    CONF_PORT: port,
                    CONF_UNIT_ID: unit_id,
                    CONF_MODEL: entry.options.get(CONF_MODEL, DEFAULT_MODEL),
                }
            )
            if not errors:
                new_data = {
                    **entry.data,
                    CONF_HOST: host,
                    CONF_PORT: port,
                    CONF_UNIT_ID: unit_id,
                }
                if host != entry.data[CONF_HOST]:
                    # A new address may be another wallbox or its other network
                    # interface; the next discovery learns it again.
                    new_data.pop(CONF_DHCP_MAC, None)
                    new_data.pop(CONF_DHCP_HOSTNAME, None)
                new_options = dict(entry.options)
                if name:
                    new_options[CONF_NAME] = name
                else:
                    new_options.pop(CONF_NAME, None)

                # Update the entry and let the existing update listener perform
                # the single reload. We deliberately do not use a reloading
                # config-flow helper here: combining it with the update listener
                # is deprecated (HA 2026.6, error from 2026.12) because it
                # reloads twice.
                self.hass.config_entries.async_update_entry(
                    entry,
                    data=new_data,
                    options=new_options,
                    title=name or _default_title(host, unit_id),
                    unique_id=new_unique_id,
                )
                return self.async_abort(reason="reconfigure_successful")

        current = entry.data
        data_schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=current.get(CONF_HOST, "")): vol.All(
                    str,
                    vol.Length(min=1),
                ),
                vol.Required(
                    CONF_PORT,
                    default=current.get(CONF_PORT, DEFAULT_PORT),
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=1, max=65535),
                ),
                vol.Required(
                    CONF_UNIT_ID,
                    default=current.get(CONF_UNIT_ID, DEFAULT_UNIT_ID),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=255,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CONF_NAME, default=entry.options.get(CONF_NAME, "")): vol.All(
                    str,
                    vol.Length(max=100),
                ),
            }
        )

        if user_input is not None:
            # Keep what the user typed when the test failed.
            data_schema = self.add_suggested_values_to_schema(data_schema, user_input)
        return self.async_show_form(step_id="reconfigure", data_schema=data_schema, errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Handle re-authentication when the REST API rejects the credentials."""

        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: Mapping[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask the user for new REST API credentials and validate them."""

        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        current_username = entry.options.get(CONF_REST_USERNAME, DEFAULT_REST_USERNAME)

        if user_input is not None:
            username = str(user_input.get(CONF_REST_USERNAME, current_username)).strip()
            password = str(user_input.get(CONF_REST_PASSWORD, ""))
            try:
                await _async_validate_rest(
                    self.hass,
                    rest_host(entry.data, entry.options),
                    username,
                    password,
                    entry.options.get(CONF_MODEL, DEFAULT_MODEL),
                )
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except RestClientError as err:
                _LOGGER.warning("REST API validation failed during reauth: %s", err)
                errors["base"] = "rest_cannot_connect"
            else:
                new_options = dict(entry.options)
                new_options[CONF_REST_ENABLED] = True
                new_options[CONF_REST_USERNAME] = username
                new_options[CONF_REST_PASSWORD] = password
                # The update listener performs the single reload (see the note
                # in async_step_reconfigure). With unchanged credentials (for
                # example after a temporary account lock) the listener does not
                # fire, but REST polling stopped on the rejected login, so
                # reload explicitly.
                if not self.hass.config_entries.async_update_entry(entry, options=new_options):
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")

        data_schema = vol.Schema(
            {
                vol.Required(CONF_REST_USERNAME, default=current_username): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
                ),
                vol.Required(CONF_REST_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }
        )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=data_schema,
            errors=errors,
            description_placeholders={"host": rest_host(entry.data, entry.options)},
        )

    async def _async_test_connection(self, data: Mapping[str, Any]) -> dict[str, str]:
        """Test the connection settings and return the form errors."""

        try:
            await self._async_validate_and_connect(data)
        except CannotConnect, TimeoutError:
            return {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error while testing the connection")
            return {"base": "unknown"}
        return {}

    async def _async_validate_and_connect(self, data: Mapping[str, Any]) -> None:
        """Validate user input with a single Modbus test read.

        The temporary unit shares the connection of an entry that already
        talks to this wallbox (its only Modbus TCP slot), and opens and closes
        its own one otherwise.
        """
        host = data[CONF_HOST]
        port = int(data[CONF_PORT])
        unit_id = int(data[CONF_UNIT_ID])
        params = ModbusTcpParams(host=host, port=port)

        try:
            async with async_get_temporary_unit(self.hass, params, unit_id) as unit:
                bridge = ModbusBridge(
                    unit,
                    host=host,
                    port=port,
                    unit_id=unit_id,
                    registers=get_readable_registers(data.get(CONF_MODEL, DEFAULT_MODEL)),
                )
                await bridge.async_test_connection()
        except (WebastoModbusError, HomeAssistantError) as err:
            raise CannotConnect from err

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: WebastoConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow handler."""

        return WebastoOptionsFlow()


class WebastoOptionsFlow(config_entries.OptionsFlow):
    """Handle Webasto Next options flow.

    Home Assistant injects ``self.config_entry`` on the instance after
    construction (since 2024.12); we deliberately do not store our own
    reference, which avoids the deprecation warning about explicit
    options-flow ``config_entry`` assignment.
    """

    async def async_step_init(
        self, user_input: Mapping[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Manage the options."""

        config_entry = self.config_entry

        errors: dict[str, str] = {}
        current_interval = config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        current_variant = config_entry.options.get(CONF_VARIANT, DEFAULT_VARIANT)
        current_model = config_entry.options.get(CONF_MODEL, DEFAULT_MODEL)
        current_name = config_entry.options.get(CONF_NAME, "")
        current_rest_enabled = config_entry.options.get(CONF_REST_ENABLED, False)
        current_rest_username = config_entry.options.get(CONF_REST_USERNAME, DEFAULT_REST_USERNAME)
        current_rest_host = config_entry.options.get(CONF_REST_HOST, "")
        current_charging_control = bool(config_entry.options.get(CONF_CHARGING_CONTROL, False))

        if user_input is not None:
            interval = int(user_input[CONF_SCAN_INTERVAL])
            variant = user_input[CONF_VARIANT]
            model = user_input.get(CONF_MODEL, current_model)
            name = str(user_input.get(CONF_NAME, "")).strip()
            rest_enabled = user_input.get(CONF_REST_ENABLED, False)
            rest_username = str(user_input.get(CONF_REST_USERNAME, DEFAULT_REST_USERNAME)).strip()
            rest_password = user_input.get(CONF_REST_PASSWORD, "")
            # Empty means "same host as Modbus".
            rest_host_override = str(user_input.get(CONF_REST_HOST, "")).strip()

            # The selector already limits the interval to the supported range.
            if rest_enabled and rest_host_override and not _is_valid_rest_host(rest_host_override):
                errors[CONF_REST_HOST] = "invalid_rest_host"
            elif rest_enabled and not rest_password:
                # Check if password was previously set (we don't show it)
                rest_password = config_entry.options.get(CONF_REST_PASSWORD, "")
                if not rest_password:
                    errors["base"] = "rest_password_required"

            # Validate the REST connection if enabled.
            if not errors and rest_enabled:
                try:
                    await _async_validate_rest(
                        self.hass,
                        rest_host_override or config_entry.data[CONF_HOST],
                        rest_username,
                        rest_password,
                        model,
                    )
                except AuthenticationError:
                    errors["base"] = "invalid_auth"
                except RestClientError as err:
                    _LOGGER.warning("REST API validation failed: %s", err)
                    errors["base"] = "rest_cannot_connect"

            if not errors:
                title = name or _default_title(
                    config_entry.data[CONF_HOST], config_entry.data[CONF_UNIT_ID]
                )
                options_data: dict[str, Any] = {
                    CONF_SCAN_INTERVAL: interval,
                    CONF_VARIANT: variant,
                    CONF_MODEL: model,
                    CONF_REST_ENABLED: rest_enabled,
                    # Unite only; ignored (and not stored) for the Next.
                    CONF_CHARGING_CONTROL: model == MODEL_UNITE
                    and bool(user_input.get(CONF_CHARGING_CONTROL, False)),
                }
                if name:
                    options_data[CONF_NAME] = name
                if rest_enabled:
                    options_data[CONF_REST_USERNAME] = rest_username
                    options_data[CONF_REST_PASSWORD] = rest_password
                    if rest_host_override:
                        options_data[CONF_REST_HOST] = rest_host_override

                # Apply title and options in one update so the update
                # listener reloads the entry once. Finishing the flow with the
                # same options afterwards is then a no-op. Saving unchanged
                # options fires no listener, so reload explicitly: it is the
                # way to resume REST polling after a rejected login.
                if not self.hass.config_entries.async_update_entry(
                    config_entry,
                    title=title,
                    options=options_data,
                ):
                    self.hass.config_entries.async_schedule_reload(config_entry.entry_id)
                return self.async_create_entry(title="", data=options_data)

        data_schema = vol.Schema(
            {
                vol.Required(CONF_SCAN_INTERVAL, default=current_interval): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        mode=selector.NumberSelectorMode.SLIDER,
                    )
                ),
                vol.Required(CONF_MODEL, default=current_model): vol.In(MODEL_LABELS),
                vol.Required(CONF_VARIANT, default=current_variant): vol.In(VARIANT_LABELS),
                vol.Optional(CONF_NAME, default=current_name): vol.All(
                    str,
                    vol.Length(max=100),
                ),
                vol.Optional(CONF_CHARGING_CONTROL, default=current_charging_control): bool,
                vol.Optional(CONF_REST_ENABLED, default=current_rest_enabled): bool,
                vol.Optional(
                    CONF_REST_HOST, description={"suggested_value": current_rest_host}
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
                ),
                vol.Optional(
                    CONF_REST_USERNAME, default=current_rest_username
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
                ),
                vol.Optional(CONF_REST_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }
        )

        return self.async_show_form(step_id="init", data_schema=data_schema, errors=errors)


async def _async_validate_rest(
    hass: HomeAssistant, host: str, username: str, password: str, model: str
) -> None:
    """Confirm REST credentials by logging in to the wallbox web interface.

    Raises ``AuthenticationError`` for rejected credentials and another
    ``RestClientError`` if the wallbox can't be reached. Uses Home Assistant's
    shared aiohttp session; ``disconnect()`` only clears the token.
    """

    session = async_get_clientsession(hass, verify_ssl=False)
    client = RestClient(host, username, password, session, model=model)
    try:
        await client.connect()
    finally:
        await client.disconnect()


def _build_unique_id(host: str, unit_id: int) -> str:
    """Create a unique identifier for a wallbox connection."""

    return f"{host.lower()}-{unit_id}"


def _default_title(host: str, unit_id: int) -> str:
    """Return the entry title used when the user gives no name."""

    return f"{host} (unit {unit_id})"


class CannotConnect(HomeAssistantError):
    """Error raised when the Modbus bridge cannot connect."""


def _normalize_config_entry(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return a sanitized copy of user supplied configuration values."""

    return {
        CONF_HOST: str(data[CONF_HOST]).strip(),
        CONF_PORT: int(data[CONF_PORT]),
        CONF_UNIT_ID: int(data[CONF_UNIT_ID]),
        CONF_SCAN_INTERVAL: int(data[CONF_SCAN_INTERVAL]),
        CONF_MODEL: data.get(CONF_MODEL, DEFAULT_MODEL),
        CONF_VARIANT: data.get(CONF_VARIANT, DEFAULT_VARIANT),
        CONF_NAME: str(data.get(CONF_NAME, "")).strip(),
    }
