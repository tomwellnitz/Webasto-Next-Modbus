"""Asynchronous Modbus transport and decoding helpers."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from dataclasses import asdict, dataclass, replace
from typing import Any, Final, TypeVar

from modbus_connection import (
    ModbusError,
    ModbusExceptionError,
    ModbusTimeoutError,
    ModbusUnit,
)

from .const import (
    MIN_CHARGING_CURRENT,
    MODEL_NEXT,
    MODEL_UNITE,
    REGISTER_TYPE,
    SESSION_COMMAND_IDLE_VALUE,
    SESSION_COMMAND_RESET_DELAY,
    RegisterDefinition,
    get_readable_registers,
    get_register,
)

_LOGGER = logging.getLogger(__name__)

MAX_REGISTERS_PER_REQUEST: Final = 110

# Retry policy of a single bridge operation (read, bulk read, write). Each
# attempt is one request on the shared connection (which does not retry by
# itself), and the whole operation is bounded by OPERATION_TIMEOUT.
READ_ATTEMPTS: Final = 3
WRITE_ATTEMPTS: Final = 2
RETRY_BACKOFF: Final = 1.0  # seconds, multiplied by the attempt number
OPERATION_TIMEOUT: Final = 30.0  # seconds

# Per-request timeout the bridge asks the shared connection for. Only honoured
# from modbus-connection 4.11 on (``ModbusUnit.require_timeout``); older Home
# Assistant cores keep the connection's 10 s default, which OPERATION_TIMEOUT
# still bounds.
REQUEST_TIMEOUT: Final = 5.0  # seconds


# Life bit ("keep-alive"): the spec says the energy manager "writes 1 every
# 1/2 of comTimeout" (register 2002) and the wallbox clears it. A Next on
# firmware 3.1.16 clears it about comTimeout/2 after each write, so right
# before the next write it still holds our 1 and is not read back. The
# interval is clamped so a 0/garbage timeout can't spin the loop and a long
# timeout doesn't leave the wallbox unattended for minutes.
LIFE_BIT_DEFAULT_COM_TIMEOUT: Final = 60  # seconds, if 2002 can't be read
# The Unite (a Vestel EVC04) gets a wider margin: write every comTimeout/4,
# and assume its 20 s default when 2002 can't be read. evcc's Vestel driver,
# which serves the Unite, uses the same values; at comTimeout/2 a write that
# is late by a few seconds can already let the wallbox fall into fail-safe.
LIFE_BIT_DEFAULT_COM_TIMEOUT_UNITE: Final = 20  # seconds
LIFE_BIT_DIVISOR: Final = {MODEL_NEXT: 2, MODEL_UNITE: 4}
LIFE_BIT_MIN_INTERVAL: Final = 2.0
LIFE_BIT_MAX_INTERVAL: Final = 30.0

# Backoff (seconds) while the wallbox is unreachable. Capped at the longest
# keep-alive interval, and cut short as soon as a data poll succeeds again,
# so a wallbox that comes back is not left in fail-safe for minutes.
LIFE_BIT_BACKOFF_MIN: Final = 2.0
LIFE_BIT_BACKOFF_MAX: Final = LIFE_BIT_MAX_INTERVAL

# Modbus exception codes that mean "this register does not exist here".
# Only these remove an optional block from the read plan; anything else
# (busy, acknowledge, ...) is transient.
_UNSUPPORTED_REGISTER_CODES: Final = frozenset({1, 2})
# An optional block that times out (or drops the link) this many polls in a
# row is skipped for OPTIONAL_BLOCK_BACKOFF seconds, then probed again. Each
# timeout costs a request timeout and a reconnect of the shared connection,
# so a firmware that never answers the block would slow down every poll; a
# short outage must not drop a register that works, so the block comes back.
OPTIONAL_BLOCK_FAILURE_LIMIT: Final = 3
OPTIONAL_BLOCK_BACKOFF: Final = 600.0  # seconds

# The dynamic charging-current limit (5004), which the charging hold drives.
CURRENT_LIMIT_KEY: Final = "set_current_a"


class WebastoModbusError(Exception):
    """Raised when a Modbus communication error occurs."""


class WebastoModbusDeviceError(WebastoModbusError):
    """Raised when the wallbox answered but returned a Modbus exception.

    Distinct from transport errors (connection refused, timeout, …): the
    device understood the request and rejected it, so closing the connection
    and retrying immediately won't help. Typically seen while the wallbox is
    still booting, or for a register a given firmware doesn't implement.
    """


_MODBUS_EXCEPTION_NAMES: Final[dict[int, str]] = {
    1: "Illegal Function",
    2: "Illegal Data Address",
    3: "Illegal Data Value",
    4: "Server Device Failure",
    5: "Acknowledge",
    6: "Server Device Busy",
    8: "Memory Parity Error",
    10: "Gateway Path Unavailable",
    11: "Gateway Target Device Failed To Respond",
}


def _describe_modbus_exception(err: ModbusExceptionError) -> str:
    """Return a human-readable description of a Modbus exception response."""

    code = err.exception_code
    if code is not None:
        code = int(code)
        return f"exception code {code} ({_MODBUS_EXCEPTION_NAMES.get(code, 'unknown')})"
    return str(err) or repr(err)


@dataclass(slots=True, frozen=True)
class ReadRequest:
    """Aggregate multiple register definitions into a single Modbus read call."""

    start_address: int
    count: int
    register_type: REGISTER_TYPE
    registers: tuple[RegisterDefinition, ...]


def _build_read_plan(definitions: Iterable[RegisterDefinition]) -> tuple[ReadRequest, ...]:
    """Build the read requests for a set of register definitions.

    Registers are grouped by type (input/holding). Only overlapping
    definitions share a request; adjacent registers are deliberately read one
    request each, which is how the integration has always polled the wallbox
    and avoids depending on how a firmware handles reads spanning several
    registers. Blocks of optional registers come last.
    """

    requests: list[ReadRequest] = []
    by_type: dict[REGISTER_TYPE, list[RegisterDefinition]] = {"input": [], "holding": []}

    for definition in definitions:
        by_type[definition.register_type].append(definition)

    for register_type, items in by_type.items():
        if not items:
            continue

        items.sort(key=lambda reg: reg.address)
        current_regs: list[RegisterDefinition] = []
        current_start: int | None = None
        current_end: int | None = None

        for definition in items:
            reg_start = definition.address
            reg_end = definition.address + definition.count

            if (
                current_start is None
                or current_end is None
                or reg_start >= current_end
                or reg_end - current_start > MAX_REGISTERS_PER_REQUEST
            ):
                if current_regs:
                    assert current_start is not None
                    assert current_end is not None
                    requests.append(
                        ReadRequest(
                            start_address=current_start,
                            count=current_end - current_start,
                            register_type=register_type,
                            registers=tuple(current_regs),
                        )
                    )
                current_regs = [definition]
                current_start = reg_start
                current_end = reg_end
            else:
                current_regs.append(definition)
                current_end = max(current_end, reg_end)

        if current_regs and current_start is not None and current_end is not None:
            requests.append(
                ReadRequest(
                    start_address=current_start,
                    count=current_end - current_start,
                    register_type=register_type,
                    registers=tuple(current_regs),
                )
            )

    # Blocks made only of optional registers go last: the first block decides
    # whether the wallbox is reachable at all, so it must be one every firmware
    # implements (see _async_read_data_once).
    requests.sort(
        key=lambda request: (
            all(reg.optional for reg in request.registers),
            request.register_type,
            request.start_address,
        )
    )
    return tuple(requests)


T = TypeVar("T")


def life_bit_interval(com_timeout: object, model: str = MODEL_NEXT) -> float:
    """Return the keep-alive write interval for a comTimeout value (seconds)."""

    if not isinstance(com_timeout, (int, float)) or com_timeout <= 0:
        com_timeout = (
            LIFE_BIT_DEFAULT_COM_TIMEOUT_UNITE
            if model == MODEL_UNITE
            else LIFE_BIT_DEFAULT_COM_TIMEOUT
        )
    interval = com_timeout / LIFE_BIT_DIVISOR.get(model, 2)
    return float(min(max(interval, LIFE_BIT_MIN_INTERVAL), LIFE_BIT_MAX_INTERVAL))


@dataclass(slots=True)
class ChargingHold:
    """State of the Unite charging hold; stored per entry across restarts."""

    paused: bool = False
    # The limit to write back on resume (the last one requested for 5004).
    requested_current: int | None = None
    # A hold from stop_session ends when the car is unplugged, like a session
    # on the Next. A hold from the Charging enabled switch stays until the
    # switch is turned on.
    until_unplug: bool = False
    # A car was connected during an until-unplug hold, so the next
    # "no car" ends the hold (a hold started without a car does not end at
    # once).
    vehicle_seen: bool = False
    # Session markers of an until-unplug hold, to find an unplug that no
    # poll saw (a re-plug within one scan interval, or Home Assistant or
    # the wallbox offline): the end time of the last session (it changes
    # when a session ends, which on the Unite is the unplug) and the
    # highest session energy seen (it drops to 0 when the session ends).
    session_end_time: int | None = None
    session_energy: int | None = None

    def as_dict(self) -> dict[str, bool | int | None]:
        """Return the hold as JSON-safe data for the store."""

        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChargingHold:
        """Build a hold from stored data; unknown or invalid fields are ignored."""

        def _int(key: str) -> int | None:
            value = data.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) else None

        return cls(
            paused=data.get("paused") is True,
            requested_current=_int("requested_current"),
            until_unplug=data.get("until_unplug") is True,
            vehicle_seen=data.get("vehicle_seen") is True,
            session_end_time=_int("session_end_time"),
            session_energy=_int("session_energy"),
        )


@dataclass(frozen=True)
class SessionSnapshot:
    """What the last poll showed about the car and the session (None: unknown)."""

    vehicle_connected: bool | None = None
    session_end_time: int | None = None
    session_energy: int | None = None


class ModbusBridge:
    """Read and write wallbox registers over a Modbus unit.

    The unit comes from Home Assistant's ``modbus`` integration
    (``async_get_unit`` / ``async_get_temporary_unit``), which owns the TCP
    connection: it connects on the first request, reconnects on the next
    request after the link dropped, serialises the requests of every
    integration talking to the same wallbox, and closes the socket when the
    last holder lets go. The bridge adds the register map, decoding, bounded
    retries and the life-bit loop on top.
    """

    def __init__(
        self,
        unit: ModbusUnit,
        *,
        host: str,
        port: int,
        unit_id: int,
        registers: tuple[RegisterDefinition, ...] | None = None,
        model: str = MODEL_NEXT,
    ) -> None:
        self._unit = unit
        self._model = model
        # comTimeout (register 2002) as last read by the regular poll or
        # written by set_failsafe. The life-bit loop takes its interval from
        # here instead of reading 2002 itself: that read, with retries, could
        # take longer than a short comTimeout and delay the next write.
        self._com_timeout: int | float | None = None
        self._host = host
        self._port = port
        self._unit_id = unit_id
        require_timeout = getattr(unit, "require_timeout", None)
        if callable(require_timeout):
            require_timeout(REQUEST_TIMEOUT)
        self._readable_registers: tuple[RegisterDefinition, ...] = (
            tuple(registers) if registers is not None else get_readable_registers()
        )
        self._read_plan: tuple[ReadRequest, ...] = _build_read_plan(self._readable_registers)
        # Transport failures in a row per optional block (start address).
        self._optional_block_failures: dict[int, int] = {}
        # Monotonic time until which a silent optional block is not read.
        self._optional_block_skip_until: dict[int, float] = {}
        # Blocks that were backed off at least once (warned about once).
        self._optional_block_warned: set[int] = set()
        # Last good values of each optional block. A block that failed, or
        # that this poll skipped, keeps them until it is backed off, so one
        # lost answer does not make its entities unknown.
        self._optional_block_values: dict[int, dict[str, float | int | str | None]] = {}
        self._clock: Callable[[], float] = time.monotonic
        self._life_bit_task: asyncio.Task[None] | None = None
        # Set by the coordinator after a successful poll; wakes the life-bit
        # loop out of its error backoff.
        self._reachable = asyncio.Event()
        # Set by async_close(): the entry is unloading and releases its hold
        # on the shared connection, so no request (not even a retry of one
        # that was in flight) may use the unit afterwards.
        self._closed = False
        # Charging hold (Unite "Charging enabled" switch). While paused, every
        # write to the current limit (5004) writes 0 A instead and the
        # requested value is kept for the resume.
        self._hold = ChargingHold()
        # Serialises everything that writes 5004 or changes the hold, so a
        # re-assert can't write 0 A after a resume (or the other way round).
        self._hold_lock = asyncio.Lock()
        self._hold_listener: Callable[[], None] | None = None

    # ------------------------------------------------------------------ #
    # Life bit
    # ------------------------------------------------------------------ #

    async def start_life_bit_loop(
        self,
        create_task: Callable[[Coroutine[Any, Any, None]], asyncio.Task[None]] | None = None,
    ) -> None:
        """Start the background life bit loop.

        ``create_task`` lets the caller own the task (Home Assistant passes
        ``entry.async_create_background_task`` so the loop is tracked with the
        config entry and cancelled on unload even if setup fails half-way).
        """
        if self._life_bit_task and not self._life_bit_task.done():
            return
        factory = create_task or asyncio.create_task
        self._life_bit_task = factory(self._life_bit_loop())

    async def stop_life_bit_loop(self) -> None:
        """Stop the background life bit loop."""
        if self._life_bit_task:
            _LOGGER.debug("Stopping life bit loop...")
            self._life_bit_task.cancel()
            try:
                await asyncio.wait_for(self._life_bit_task, timeout=5.0)
            except asyncio.CancelledError:
                pass
            except TimeoutError:
                _LOGGER.warning("Life bit loop did not stop within timeout")
            self._life_bit_task = None
            _LOGGER.debug("Life bit loop stopped")

    def notify_reachable(self) -> None:
        """Tell the life-bit loop that the wallbox answered a data poll."""

        self._reachable.set()

    async def _life_bit_loop(self) -> None:
        """Write the life bit every comTimeout/2, as the Modbus spec requires.

        There is no "wallbox ready" status register: while the wallbox is still
        booting (which can take a couple of minutes) reads and writes come back
        as Modbus exceptions, and a powered-off wallbox refuses the connection.
        Either way the loop backs off, logs the failure once (then at DEBUG),
        and resumes the normal cadence as soon as an operation succeeds or the
        coordinator reports the wallbox reachable again.
        """
        loop = asyncio.get_running_loop()
        backoff = LIFE_BIT_BACKOFF_MIN
        warned = False

        while True:
            cycle_start = loop.time()
            try:
                interval = await self._async_life_bit_cycle()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - keep the loop alive
                if not warned:
                    _LOGGER.warning("Life bit loop error (will keep retrying): %s", err)
                    warned = True
                else:
                    _LOGGER.debug("Life bit loop still failing: %s", err)
                await self._async_wait_reachable(backoff)
                backoff = min(backoff * 2, LIFE_BIT_BACKOFF_MAX)
                continue

            if warned:
                _LOGGER.info("Life bit loop recovered")
                warned = False
            backoff = LIFE_BIT_BACKOFF_MIN
            # Fixed schedule from the start of the write: a slow write counts
            # against the interval, so the next write is due one interval
            # after the previous one began, whatever the wallbox's latency.
            await asyncio.sleep(max(0.0, interval - (loop.time() - cycle_start)))

    async def _async_life_bit_cycle(self) -> float:
        """Write the life bit once and return the interval until the next write.

        The cycle sends nothing but the write: comTimeout comes from the
        regular poll (see ``_com_timeout``), so the time between two writes
        is the interval, not the interval plus a slow read.
        """

        await self.async_write_register(get_register("send_keepalive"), 1)
        return life_bit_interval(self._com_timeout, self._model)

    async def _async_wait_reachable(self, delay: float) -> None:
        """Sleep up to ``delay`` seconds, waking early on notify_reachable()."""

        self._reachable.clear()
        try:
            async with asyncio.timeout(delay):
                await self._reachable.wait()
        except TimeoutError:
            pass

    # ------------------------------------------------------------------ #
    # Requests
    # ------------------------------------------------------------------ #

    async def _request(self, func: Callable[[], Awaitable[T]], description: str) -> T:
        """Run one unit request, mapping transport failures to WebastoModbusError.

        Modbus exception responses (``ModbusExceptionError``) are left to the
        caller, which knows whether a rejected register is fatal.
        """

        if self._closed:
            raise WebastoModbusError(f"Connection to {self._host} has been closed")
        try:
            return await func()
        except ModbusExceptionError:
            raise
        except ModbusTimeoutError as err:
            # The link is up but the wallbox stopped answering (e.g. it lost
            # power without closing the socket). Drop the link so the next
            # attempt opens a fresh one instead of waiting on a dead peer.
            with contextlib.suppress(ModbusError, OSError):
                await self._unit.disconnect()
            raise WebastoModbusError(f"{description} timed out ({self.endpoint})") from err
        except (ModbusError, OSError) as err:
            # Connection refused or lost (another client may hold the
            # wallbox's only Modbus TCP slot), or a protocol error. The
            # connection reconnects by itself on the next request.
            raise WebastoModbusError(f"{description} failed ({self.endpoint}): {err}") from err

    async def _read_block(
        self, register_type: REGISTER_TYPE, address: int, count: int
    ) -> list[int]:
        if register_type == "input":
            return await self._request(
                lambda: self._unit.read_input_registers(address, count),
                f"reading input registers @{address}",
            )
        return await self._request(
            lambda: self._unit.read_holding_registers(address, count),
            f"reading holding registers @{address}",
        )

    async def async_close(self) -> None:
        """Stop using the unit; the bridge does not send requests afterwards.

        The connection itself belongs to Home Assistant's ``modbus``
        integration and is released with the config entry, so it is not
        closed here (another integration may share it).
        """

        _LOGGER.debug("Closing the Modbus bridge for %s", self.endpoint)
        self._closed = True

    # ------------------------------------------------------------------ #
    # Public operations
    # ------------------------------------------------------------------ #

    async def async_test_connection(self) -> None:
        """Read one register once to validate the connection.

        No retries, so a config flow gets a quick answer for an unreachable or
        occupied wallbox.
        """

        if not self._readable_registers:
            return
        await self._async_read_register_once(self._readable_registers[0])

    async def async_read_register(self, register: RegisterDefinition) -> int | float | str | None:
        """Read a single register definition and return the decoded value."""

        return await self._call_with_retry(
            lambda: self._async_read_register_once(register),
            f"read register {register.key}",
            READ_ATTEMPTS,
        )

    async def async_read_register_single_attempt(
        self, register: RegisterDefinition
    ) -> int | float | str | None:
        """Read a register once, with no retry, for reads that must not delay a poll.

        There is no budget of its own: the connection queues requests, so a
        budget would also count the wait behind other requests, and a
        timeout there must not drop the link under the request in flight.
        The connection's request timeout (``REQUEST_TIMEOUT``) bounds the
        read once it is sent, and ``_request`` drops the link only then.
        """

        return await self._async_read_register_once(register)

    async def async_read_data(self) -> dict[str, float | int | str | None]:
        """Read all relevant registers and return a dictionary."""

        data = await self._call_with_retry(self._async_read_data_once, "bulk read", READ_ATTEMPTS)
        com_timeout = data.get("failsafe_timeout_s")
        if isinstance(com_timeout, (int, float)):
            self._com_timeout = com_timeout
        return data

    async def async_write_register(self, register: RegisterDefinition, value: int) -> None:
        """Write a single holding register."""

        if not register.writable:
            raise ValueError(f"Register {register.key} is not writable")

        if register.key == CURRENT_LIMIT_KEY:
            async with self._hold_lock:
                self._hold.requested_current = value
                self._hold_changed()
                if self._hold.paused:
                    _LOGGER.debug(
                        "Charging is paused: keeping %s A for the resume, writing 0 A", value
                    )
                    value = 0
                await self._async_write_current_limit(value)
            return

        await self._call_with_retry(
            lambda: self._async_write_register_once(register, value),
            f"write register {register.key}",
            WRITE_ATTEMPTS,
        )
        if register.key == "failsafe_timeout_s":
            self._com_timeout = value

    async def async_send_session_command(self, value: int) -> None:
        """Start (1) or cancel (2) a charging session via register 5006.

        The wallbox only acts when the register value changes, so a second
        start after an earlier one would be ignored if we wrote 1 again. Write
        the idle value first so every command produces the required edge.
        """

        register = get_register("session_command")
        await self.async_write_register(register, SESSION_COMMAND_IDLE_VALUE)
        await asyncio.sleep(SESSION_COMMAND_RESET_DELAY)
        await self.async_write_register(register, value)

    # ------------------------------------------------------------------ #
    # Charging hold
    # ------------------------------------------------------------------ #

    @property
    def charging_paused(self) -> bool:
        """Return True while the charging hold keeps the current limit at 0 A."""

        return self._hold.paused

    @property
    def requested_current(self) -> int | None:
        """Return the last current limit requested for register 5004."""

        return self._hold.requested_current

    @property
    def charging_hold(self) -> ChargingHold:
        """Return a copy of the hold state (for the store)."""

        return replace(self._hold)

    def restore_charging_hold(self, hold: ChargingHold) -> None:
        """Restore the stored hold at setup, before the first poll (no write).

        The first poll writes 0 A when the hold is active.
        """

        self._hold = replace(hold)

    def set_charging_hold_listener(self, listener: Callable[[], None] | None) -> None:
        """Call ``listener`` after every change of the hold state."""

        self._hold_listener = listener

    def _hold_changed(self) -> None:
        if self._hold_listener is not None:
            self._hold_listener()

    async def async_pause_charging(
        self, *, until_unplug: bool = False, session: SessionSnapshot | None = None
    ) -> None:
        """Stop charging by holding the current limit (5004) at 0 A.

        The Unite has no session command register. A 0 A limit stops the
        session (SuspendedEVSE). The wallbox can still change the limit: on
        firmware 3.187 it turns 0 A into its minimum (6 A) while a car waits
        without a session, an OCPP restart offers the default current for
        about a second, and the fail-safe sets its own current. So
        async_reassert_charging_hold() runs after every poll while the hold
        is active. See docs/unite-charging-control.md.

        ``until_unplug`` (stop_session) ends the hold when the car is
        unplugged. A hold without it (the switch) stays, and it wins over an
        until-unplug hold that is already active. ``session`` is the last
        poll: its session markers let a later poll see an unplug it missed.
        """

        async with self._hold_lock:
            previous = replace(self._hold)
            if previous.requested_current is None and not previous.paused:
                # Nothing was written since setup: remember the wallbox's own
                # limit, so the resume writes that back instead of the maximum.
                try:
                    value = await self.async_read_register(get_register(CURRENT_LIMIT_KEY))
                except WebastoModbusError as err:
                    _LOGGER.debug("Reading the current limit before the pause failed: %s", err)
                else:
                    if isinstance(value, int) and value >= MIN_CHARGING_CURRENT:
                        self._hold.requested_current = value
            self._hold.paused = True
            if previous.paused:
                self._hold.until_unplug = previous.until_unplug and until_unplug
            else:
                snapshot = session or SessionSnapshot()
                self._hold.until_unplug = until_unplug
                self._hold.vehicle_seen = snapshot.vehicle_connected is True
                self._hold.session_end_time = snapshot.session_end_time
                self._hold.session_energy = snapshot.session_energy
            try:
                await self._async_write_current_limit(0)
            except WebastoModbusError:
                self._hold = previous
                raise
            finally:
                self._hold_changed()

    async def async_resume_charging(self, fallback_current: int) -> int | None:
        """End the hold and write the requested current limit back.

        Returns the current written, or None when nothing was held (then
        nothing is written, so a limit set elsewhere stays). When no usable
        current was requested (none, or below the minimum),
        ``fallback_current`` is used.
        """

        async with self._hold_lock:
            if not self._hold.paused:
                return None
            requested = self._hold.requested_current
            current = (
                requested
                if requested is not None and requested >= MIN_CHARGING_CURRENT
                else fallback_current
            )
            return await self._async_end_hold(current)

    async def async_release_after_unplug(
        self, session: SessionSnapshot, fallback_current: int
    ) -> int | None:
        """Track the session during a stop_session hold; end the hold after an unplug.

        The hold ends when a poll sees the car gone after it saw one, or
        when the session markers show that the session ended in between
        (an unplug no poll saw). Decides and writes under the hold lock, so
        a switch-off in between is not lost. The requested limit is written
        back as it is, 0 included (for example from a solar automation);
        ``fallback_current`` only when no limit is known. Returns the
        current written, or None.
        """

        async with self._hold_lock:
            hold = self._hold
            if not (hold.paused and hold.until_unplug):
                return None
            before = replace(hold)
            ended = False
            if session.session_end_time is not None:
                if hold.session_end_time is None:
                    hold.session_end_time = session.session_end_time
                elif session.session_end_time != hold.session_end_time:
                    ended = True
            if session.session_energy is not None:
                if hold.session_energy is not None and session.session_energy < hold.session_energy:
                    ended = True
                elif hold.session_energy is None or session.session_energy > hold.session_energy:
                    hold.session_energy = session.session_energy
            if session.vehicle_connected is True:
                hold.vehicle_seen = True
            elif session.vehicle_connected is False and hold.vehicle_seen:
                ended = True
            if ended:
                requested = hold.requested_current
                return await self._async_end_hold(
                    requested if requested is not None else fallback_current
                )
            if hold != before:
                self._hold_changed()
            return None

    async def _async_end_hold(self, current: int) -> int:
        """Write ``current`` and clear the hold (call with the hold lock held)."""

        await self._async_write_current_limit(current)
        self._hold = ChargingHold(requested_current=current)
        self._hold_changed()
        return current

    async def async_reassert_charging_hold(self) -> None:
        """Write 0 A again if the wallbox changed the current limit.

        Reads the limit first, so the register is only written when the
        wallbox changed it. If the read fails, write 0 A anyway. Runs under
        the hold lock, so a resume during the read can't end at 0 A.
        """

        async with self._hold_lock:
            if not self._hold.paused:
                return
            register = get_register(CURRENT_LIMIT_KEY)
            try:
                value = await self.async_read_register(register)
            except WebastoModbusError as err:
                _LOGGER.debug("Reading the current limit failed, writing 0 A: %s", err)
                value = None
            if value == 0:
                return
            _LOGGER.debug("Current limit is %s while charging is paused, writing 0 A", value)
            await self._async_write_current_limit(0)

    async def _async_write_current_limit(self, value: int) -> None:
        register = get_register(CURRENT_LIMIT_KEY)
        await self._call_with_retry(
            lambda: self._async_write_register_once(register, value),
            f"write register {register.key}",
            WRITE_ATTEMPTS,
        )

    async def _call_with_retry(
        self,
        func: Callable[[], Awaitable[T]],
        description: str,
        attempts: int,
    ) -> T:
        """Run ``func`` with a bounded number of attempts and a total time budget."""

        last_err: WebastoModbusError | None = None
        try:
            async with asyncio.timeout(OPERATION_TIMEOUT):
                for attempt in range(1, attempts + 1):
                    try:
                        return await func()
                    except WebastoModbusDeviceError:
                        # The wallbox answered and rejected the request.
                        # Retrying won't change the answer.
                        raise
                    except WebastoModbusError as err:
                        last_err = err
                        # Per-attempt detail at DEBUG only: the caller
                        # (coordinator / life-bit loop) logs the failure once.
                        _LOGGER.debug(
                            "Attempt %s/%s to %s failed: %s", attempt, attempts, description, err
                        )
                        if self._closed:
                            break
                        if attempt < attempts:
                            await asyncio.sleep(RETRY_BACKOFF * attempt)
        except TimeoutError as err:
            # The budget ran out, usually while a request was still waiting on
            # a silent peer (the cancelled request never reaches _request's
            # timeout handling). Drop the link here too.
            with contextlib.suppress(ModbusError, OSError):
                await self._unit.disconnect()
            raise WebastoModbusError(
                f"{description} timed out after {OPERATION_TIMEOUT:.0f} s"
            ) from err
        assert last_err is not None
        raise last_err

    async def _async_read_register_once(
        self,
        register: RegisterDefinition,
    ) -> int | float | str | None:
        try:
            registers = await self._read_block(
                register.register_type, register.address, register.count
            )
        except ModbusExceptionError as err:
            raise WebastoModbusDeviceError(
                f"reading {register.key} (@{register.address}) failed: "
                f"{_describe_modbus_exception(err)}"
            ) from err

        return _decode_register(register, registers)

    async def _async_read_data_once(self) -> dict[str, float | int | str | None]:
        data: dict[str, float | int | str | None] = {}

        read_any = False
        # The whole bulk read shares one OPERATION_TIMEOUT. After an optional
        # block timed out, the others are not read in this poll either: a
        # second silent block could use up the budget and lose the core data.
        optional_timed_out = False
        now = self._clock()
        # Read optional blocks that failed before last: a timeout on one of
        # them then skips no block that answers.
        plan = sorted(
            self._read_plan,
            key=lambda r: (
                r.start_address in self._optional_block_failures
                and all(reg.optional for reg in r.registers)
            ),
        )
        for request in plan:
            optional_block = all(reg.optional for reg in request.registers)
            if (
                optional_block
                and self._optional_block_skip_until.get(request.start_address, 0.0) > now
            ):
                for definition in request.registers:
                    data[definition.key] = None
                continue
            if optional_block and optional_timed_out:
                self._keep_last_values(request, data)
                continue
            try:
                registers = await self._read_block(
                    request.register_type, request.start_address, request.count
                )
            except ModbusExceptionError as err:
                detail = _describe_modbus_exception(err)
                if not read_any and not optional_block:
                    # The first (core) block came back as an error: the
                    # wallbox is offline or still booting. Don't bother with
                    # the remaining blocks (they'll fail too) and let the
                    # coordinator emit a single "not responding" log line.
                    raise WebastoModbusDeviceError(
                        f"wallbox not responding (read @{request.start_address} returned {detail})"
                    ) from err
                code = err.exception_code
                if optional_block and code is not None and int(code) in _UNSUPPORTED_REGISTER_CODES:
                    # This firmware doesn't implement the register.
                    _LOGGER.info(
                        "Removing optional register block @%s from read plan "
                        "(not supported by this wallbox: %s)",
                        request.start_address,
                        detail,
                    )
                    self._read_plan = tuple(r for r in self._read_plan if r is not request)
                    self._optional_block_values.pop(request.start_address, None)
                elif optional_block:
                    _LOGGER.debug(
                        "Optional register block @%s temporarily failed: %s",
                        request.start_address,
                        detail,
                    )
                else:
                    _LOGGER.warning(
                        "Modbus error reading block @%s (%s): %s",
                        request.start_address,
                        request.count,
                        detail,
                    )
                for definition in request.registers:
                    data[definition.key] = None
                continue
            except WebastoModbusError as err:
                # A timeout or dropped link on an optional block (for example
                # a firmware that does not answer the Unite phase register)
                # must not fail the whole poll once core data was read.
                # Optional blocks are read after every core block, so an
                # outage that starts here shows up one poll later, when the
                # first core block of the next poll fails.
                if self._closed or not read_any or not optional_block:
                    raise
                optional_timed_out = True
                address = request.start_address
                failures = self._optional_block_failures.get(address, 0) + 1
                self._optional_block_failures[address] = failures
                if failures >= OPTIONAL_BLOCK_FAILURE_LIMIT:
                    # The count stays at the limit: a failed probe after the
                    # backoff starts the next backoff at once.
                    self._optional_block_skip_until[address] = now + OPTIONAL_BLOCK_BACKOFF
                    self._optional_block_values.pop(address, None)
                    warned = address in self._optional_block_warned
                    log = _LOGGER.debug if warned else _LOGGER.warning
                    self._optional_block_warned.add(address)
                    log(
                        "Optional register block @%s did not answer in %s polls in a row; "
                        "skipping it for %.0f minutes: %s",
                        address,
                        failures,
                        OPTIONAL_BLOCK_BACKOFF / 60,
                        err,
                    )
                else:
                    _LOGGER.debug(
                        "Optional register block @%s temporarily failed (%s/%s): %s",
                        address,
                        failures,
                        OPTIONAL_BLOCK_FAILURE_LIMIT,
                        err,
                    )
                self._keep_last_values(request, data)
                continue

            read_any = True
            self._optional_block_failures.pop(request.start_address, None)
            if self._optional_block_skip_until.pop(request.start_address, None) is not None:
                _LOGGER.info("Optional register block @%s answers again", request.start_address)
            for definition in request.registers:
                offset = definition.address - request.start_address
                slice_end = offset + definition.count
                register_values = registers[offset:slice_end]
                if len(register_values) != definition.count:
                    _LOGGER.warning(
                        "Received %s values for %s, expected %s",
                        len(register_values),
                        definition.key,
                        definition.count,
                    )
                    data[definition.key] = None
                    continue
                data[definition.key] = _decode_register(definition, register_values)
            if all(reg.optional for reg in request.registers):
                self._optional_block_values[request.start_address] = {
                    definition.key: data[definition.key] for definition in request.registers
                }

        return data

    def _keep_last_values(
        self, request: ReadRequest, data: dict[str, float | int | str | None]
    ) -> None:
        """Fill a block that was not read with its last good values (or None)."""

        last = self._optional_block_values.get(request.start_address, {})
        for definition in request.registers:
            data[definition.key] = last.get(definition.key)

    async def _async_write_register_once(self, register: RegisterDefinition, value: int) -> None:
        try:
            await self._request(
                lambda: self._unit.write_register(register.address, value),
                f"writing {register.key} (@{register.address})",
            )
        except ModbusExceptionError as err:
            raise WebastoModbusDeviceError(
                f"writing {register.key} (@{register.address}) failed: "
                f"{_describe_modbus_exception(err)}"
            ) from err

    @property
    def host(self) -> str:
        """Return the configured Modbus host."""

        return self._host

    @property
    def unit_id(self) -> int:
        """Return the configured Modbus unit / device id."""

        return self._unit_id

    @property
    def endpoint(self) -> str:
        """Return the Modbus endpoint for logging/diagnostics."""

        return f"{self._host}:{self._port} (device_id {self._unit_id})"


def _decode_register(definition: RegisterDefinition, data: list[int]) -> float | int | str:
    """Decode a Modbus response into a Python value."""

    if definition.data_type == "string":
        byte_buffer = bytearray()
        for register in data:
            byte_buffer.extend(register.to_bytes(2, "big"))
        byte_buffer = byte_buffer.rstrip(b"\x00")
        text = byte_buffer.decode(
            definition.encoding or "utf-8",
            errors="ignore",
        )
        return text.strip()

    if definition.data_type == "uint16":
        raw_value = data[0]
    elif definition.data_type == "uint32":
        raw_value = (data[0] << 16) + data[1]
    else:  # pragma: no cover - defensive fallback
        raise ValueError(f"Unsupported data type: {definition.data_type}")

    value = raw_value * definition.scale
    if definition.scale == 1:
        # Return integer for whole numbers to keep entity states clean.
        return int(value)
    return value
