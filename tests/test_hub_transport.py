"""Transport-level tests for the Modbus bridge (retries, close, life bit)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest
from modbus_connection import (
    AcknowledgeError,
    IllegalDataAddressError,
    IllegalFunctionError,
    ModbusConnectionError,
    ModbusTcpParams,
    ModbusTimeoutError,
    ServerDeviceBusyError,
)

from custom_components.webasto_next_modbus import hub as hub_module
from custom_components.webasto_next_modbus.const import (
    MODEL_UNITE,
    RegisterDefinition,
    get_register,
)
from custom_components.webasto_next_modbus.hub import (
    LIFE_BIT_DEFAULT_COM_TIMEOUT,
    LIFE_BIT_DEFAULT_COM_TIMEOUT_UNITE,
    LIFE_BIT_MAX_INTERVAL,
    LIFE_BIT_MIN_INTERVAL,
    OPTIONAL_BLOCK_BACKOFF,
    OPTIONAL_BLOCK_FAILURE_LIMIT,
    READ_ATTEMPTS,
    REQUEST_TIMEOUT,
    WRITE_ATTEMPTS,
    ModbusBridge,
    WebastoModbusDeviceError,
    WebastoModbusError,
    life_bit_interval,
)

CORE = RegisterDefinition(
    key="charge_point_state",
    name="Charge point state",
    address=1000,
    count=1,
    register_type="holding",
    data_type="uint16",
    entity="sensor",
)
OPTIONAL = RegisterDefinition(
    key="smart_vehicle_detected",
    name="Smart vehicle",
    address=1620,
    count=2,
    register_type="holding",
    data_type="uint32",
    entity="sensor",
    optional=True,
)

Behaviour = Callable[[str, int, int], Awaitable[list[int] | None]]


class ScriptedUnit:
    """Fake ``ModbusUnit`` recording every request; behaviour set per test."""

    def __init__(self, behaviour: Behaviour | None = None) -> None:
        self.requests: list[tuple[str, int, int]] = []
        self.disconnects = 0
        self.timeout: float | None = None
        self.behaviour = behaviour

    def require_timeout(self, seconds: float | None) -> None:
        self.timeout = seconds

    async def _run(self, kind: str, address: int, count_or_value: int) -> list[int] | None:
        self.requests.append((kind, address, count_or_value))
        if self.behaviour is not None:
            return await self.behaviour(kind, address, count_or_value)
        return [1] * count_or_value if kind != "write" else None

    async def read_holding_registers(self, address: int, count: int) -> list[int]:
        result = await self._run("holding", address, count)
        assert result is not None
        return result

    async def read_input_registers(self, address: int, count: int) -> list[int]:
        result = await self._run("input", address, count)
        assert result is not None
        return result

    async def write_register(self, address: int, value: int) -> None:
        await self._run("write", address, value)

    async def disconnect(self) -> None:
        self.disconnects += 1


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hub_module, "RETRY_BACKOFF", 0)


def _bridge(unit: Any, *registers: RegisterDefinition) -> ModbusBridge:
    return ModbusBridge(unit, host="wallbox", port=502, unit_id=255, registers=registers or (CORE,))


def _raising(error: Exception) -> Behaviour:
    async def _behaviour(_kind: str, _address: int, _count: int) -> list[int] | None:
        raise error

    return _behaviour


async def test_bridge_asks_for_its_request_timeout() -> None:
    unit = ScriptedUnit()
    _bridge(unit)

    assert unit.timeout == REQUEST_TIMEOUT


async def test_bridge_works_without_require_timeout() -> None:
    """modbus-connection < 4.11 (HA 2026.9) has no ``require_timeout``."""

    class _OldUnit(ScriptedUnit):
        require_timeout = None  # type: ignore[assignment]

    bridge = _bridge(_OldUnit())

    assert await bridge.async_read_register(CORE) == 1


async def test_transport_errors_are_retried() -> None:
    unit = ScriptedUnit(_raising(ModbusConnectionError("connection refused")))
    bridge = _bridge(unit)

    with pytest.raises(WebastoModbusError, match="connection refused"):
        await bridge.async_read_register(CORE)

    assert len(unit.requests) == READ_ATTEMPTS


async def test_write_uses_fewer_attempts_than_read() -> None:
    unit = ScriptedUnit(_raising(ModbusConnectionError("connection lost")))
    bridge = _bridge(unit)

    with pytest.raises(WebastoModbusError):
        await bridge.async_write_register(get_register("set_current_a"), 10)

    assert len(unit.requests) == WRITE_ATTEMPTS


async def test_device_exception_is_not_retried() -> None:
    """The wallbox answered and refused: retrying won't change the answer."""

    unit = ScriptedUnit(_raising(IllegalDataAddressError(2)))
    bridge = _bridge(unit)

    with pytest.raises(WebastoModbusDeviceError, match="Illegal Data Address"):
        await bridge.async_read_register(CORE)

    assert len(unit.requests) == 1


async def test_timeout_drops_the_link() -> None:
    """A dead peer gets a fresh link on the next attempt instead of more waiting."""

    unit = ScriptedUnit(_raising(ModbusTimeoutError("no response")))
    bridge = _bridge(unit)

    with pytest.raises(WebastoModbusError, match="timed out"):
        await bridge.async_read_register(CORE)

    assert unit.disconnects == READ_ATTEMPTS


async def test_operation_has_a_total_time_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """A wallbox that never answers can't block a call for minutes."""

    monkeypatch.setattr(hub_module, "OPERATION_TIMEOUT", 0.2)

    async def _hang(_kind: str, _address: int, _count: int) -> list[int] | None:
        await asyncio.sleep(3600)
        return None

    unit = ScriptedUnit(_hang)
    bridge = _bridge(unit)

    async with asyncio.timeout(5):
        with pytest.raises(WebastoModbusError, match="timed out"):
            await bridge.async_read_register(CORE)
    # The request that was still waiting when the budget ran out never saw
    # its own timeout, so the budget drops the link itself.
    assert unit.disconnects == 1


@pytest.mark.parametrize(
    ("error", "disconnects"),
    [(ModbusTimeoutError("no response"), 1), (ModbusConnectionError("connection lost"), 0)],
)
async def test_single_attempt_read_is_not_retried(error: Exception, disconnects: int) -> None:
    """A read that must not delay a poll is not retried.

    Only a request that was sent and timed out drops the link; the read has
    no budget of its own that could expire while it waits in the queue.
    """

    unit = ScriptedUnit(_raising(error))
    bridge = _bridge(unit)

    with pytest.raises(WebastoModbusError):
        await bridge.async_read_register_single_attempt(CORE)

    assert len(unit.requests) == 1
    assert unit.disconnects == disconnects


async def test_single_attempt_read_returns_the_value() -> None:
    assert await _bridge(ScriptedUnit()).async_read_register_single_attempt(CORE) == 1


async def test_cancellation_is_not_swallowed() -> None:
    async def _hang(_kind: str, _address: int, _count: int) -> list[int] | None:
        await asyncio.sleep(3600)
        return None

    unit = ScriptedUnit(_hang)
    bridge = _bridge(unit)

    task = asyncio.create_task(bridge.async_read_register(CORE))
    await asyncio.sleep(0.05)
    task.cancel()
    async with asyncio.timeout(2):
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(unit.requests) == 1


async def test_close_is_final_even_for_a_running_operation() -> None:
    """After close (the entry releases the shared connection) nothing is sent."""

    release = asyncio.Event()

    async def _slow_then_lost(_kind: str, _address: int, _count: int) -> list[int] | None:
        await release.wait()
        raise ModbusConnectionError("connection is closed")

    unit = ScriptedUnit(_slow_then_lost)
    bridge = _bridge(unit)
    task = asyncio.create_task(bridge.async_read_register(CORE))
    await asyncio.sleep(0.01)

    await bridge.async_close()
    release.set()

    with pytest.raises(WebastoModbusError):
        await task
    # The retry loop must not send another request after the close.
    assert len(unit.requests) == 1
    with pytest.raises(WebastoModbusError, match="closed"):
        await bridge.async_read_register(CORE)
    assert len(unit.requests) == 1


async def test_core_block_error_means_wallbox_not_responding() -> None:
    unit = ScriptedUnit(_raising(ServerDeviceBusyError(6)))
    bridge = _bridge(unit, CORE, OPTIONAL)

    with pytest.raises(WebastoModbusDeviceError, match="not responding"):
        await bridge.async_read_data()

    # The remaining blocks are skipped.
    assert unit.requests == [("holding", CORE.address, CORE.count)]


@pytest.mark.parametrize(
    ("error", "pruned"),
    [
        (IllegalFunctionError(1), True),
        (IllegalDataAddressError(2), True),
        (AcknowledgeError(5), False),
        (ServerDeviceBusyError(6), False),
    ],
)
async def test_optional_block_pruned_only_when_unsupported(error: Exception, pruned: bool) -> None:
    async def _optional_fails(_kind: str, address: int, count: int) -> list[int] | None:
        if address == OPTIONAL.address:
            raise error
        return [1] * count

    bridge = _bridge(ScriptedUnit(_optional_fails), CORE, OPTIONAL)

    data = await bridge.async_read_data()

    assert data[CORE.key] == 1
    assert data[OPTIONAL.key] is None
    remaining = [request.start_address for request in bridge._read_plan]
    assert (OPTIONAL.address in remaining) is not pruned


async def test_life_bit_cycle_without_a_polled_timeout_uses_the_default() -> None:
    """Before the first poll reports comTimeout, the model's default applies."""


@pytest.mark.parametrize("error", [OSError("connection reset"), ModbusTimeoutError()])
async def test_optional_block_transport_error_keeps_core_data(error: Exception) -> None:
    """A timeout on an optional block must not fail the poll after core data was read."""

    async def _optional_times_out(_kind: str, address: int, count: int) -> list[int] | None:
        if address == OPTIONAL.address:
            raise error
        return [1] * count

    bridge = _bridge(ScriptedUnit(_optional_times_out), CORE, OPTIONAL)

    data = await bridge.async_read_data()

    assert data[CORE.key] == 1
    assert data[OPTIONAL.key] is None
    # Not pruned: the next poll tries the block again.
    assert OPTIONAL.address in [request.start_address for request in bridge._read_plan]


OPTIONAL_2 = RegisterDefinition(
    key="session_max_current_a",
    name="Session max current",
    address=1100,
    count=1,
    register_type="holding",
    data_type="uint16",
    entity="sensor",
    optional=True,
)


def _optional_requests(unit: ScriptedUnit, address: int) -> int:
    return sum(1 for _kind, requested, _count in unit.requests if requested == address)


async def test_optional_block_backs_off_after_repeated_timeouts(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A silent block is skipped for a while with one warning, then probed again."""

    answers = False

    async def _optional(_kind: str, address: int, count: int) -> list[int] | None:
        if address == OPTIONAL.address and not answers:
            raise ModbusTimeoutError()
        return [1] * count

    unit = ScriptedUnit(_optional)
    bridge = _bridge(unit, CORE, OPTIONAL)
    clock = 1000.0
    bridge._clock = lambda: clock

    for _ in range(OPTIONAL_BLOCK_FAILURE_LIMIT):
        assert (await bridge.async_read_data())[CORE.key] == 1
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert f"@{OPTIONAL.address}" in warnings[0].getMessage()

    # Skipped during the backoff: no request, the value is unknown.
    unit.requests.clear()
    clock += OPTIONAL_BLOCK_BACKOFF - 1
    data = await bridge.async_read_data()
    assert _optional_requests(unit, OPTIONAL.address) == 0
    assert data[OPTIONAL.key] is None
    assert data[CORE.key] == 1

    # After the backoff the block is probed again and comes back.
    answers = True
    clock += 2
    data = await bridge.async_read_data()
    assert _optional_requests(unit, OPTIONAL.address) == 1
    assert data[OPTIONAL.key] is not None
    assert any("answers again" in r.getMessage() for r in caplog.records)


async def test_failed_probe_backs_off_again_without_a_second_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A probe that fails starts the next backoff at once, logged at debug level."""

    async def _optional_times_out(_kind: str, address: int, count: int) -> list[int] | None:
        if address == OPTIONAL.address:
            raise ModbusTimeoutError()
        return [1] * count

    unit = ScriptedUnit(_optional_times_out)
    bridge = _bridge(unit, CORE, OPTIONAL)
    clock = 1000.0
    bridge._clock = lambda: clock
    for _ in range(OPTIONAL_BLOCK_FAILURE_LIMIT):
        await bridge.async_read_data()

    clock += OPTIONAL_BLOCK_BACKOFF + 1
    await bridge.async_read_data()  # the probe, which fails
    unit.requests.clear()
    clock += 1
    await bridge.async_read_data()

    assert _optional_requests(unit, OPTIONAL.address) == 0
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1


async def test_remaining_optional_blocks_skipped_after_a_timeout() -> None:
    """After one optional timeout, the poll reads no further optional blocks.

    The bulk read shares one OPERATION_TIMEOUT; several silent optional
    blocks in one poll would use it up and lose the core data.
    """

    async def _optional_silent(_kind: str, address: int, count: int) -> list[int] | None:
        if address in (OPTIONAL.address, OPTIONAL_2.address):
            raise ModbusTimeoutError()
        return [1] * count

    unit = ScriptedUnit(_optional_silent)
    bridge = _bridge(unit, CORE, OPTIONAL_2, OPTIONAL)
    data = await bridge.async_read_data()

    assert data[CORE.key] == 1
    assert data[OPTIONAL.key] is None
    assert data[OPTIONAL_2.key] is None
    assert (
        _optional_requests(unit, OPTIONAL_2.address) + _optional_requests(unit, OPTIONAL.address)
        == 1
    )


async def test_single_timeout_keeps_the_last_values_until_the_backoff() -> None:
    """One lost answer keeps the block's last values; the backoff clears them."""

    answers = True

    async def _flaky(_kind: str, address: int, count: int) -> list[int] | None:
        if address == OPTIONAL.address and not answers:
            raise ModbusTimeoutError()
        return [1] * count

    bridge = _bridge(ScriptedUnit(_flaky), CORE, OPTIONAL)
    good = (await bridge.async_read_data())[OPTIONAL.key]
    assert good is not None

    answers = False
    for _ in range(OPTIONAL_BLOCK_FAILURE_LIMIT - 1):
        assert (await bridge.async_read_data())[OPTIONAL.key] == good
    # The third timeout starts the backoff: now the value is unknown.
    assert (await bridge.async_read_data())[OPTIONAL.key] is None


async def test_failing_optional_block_is_read_last() -> None:
    """A silent block that comes first in the plan no longer blanks the others."""

    silent = RegisterDefinition(
        key="phase_switch",
        name="Phase switch",
        address=405,
        count=1,
        register_type="holding",
        data_type="uint16",
        entity="sensor",
        optional=True,
    )
    answering = RegisterDefinition(
        key="voltage_l1",
        name="Voltage L1",
        address=1014,
        count=1,
        register_type="input",
        data_type="uint16",
        entity="sensor",
        optional=True,
    )

    async def _silent(_kind: str, address: int, count: int) -> list[int] | None:
        if address == silent.address:
            raise ModbusTimeoutError()
        return [230] * count

    unit = ScriptedUnit(_silent)
    bridge = _bridge(unit, CORE, silent, answering)

    # First poll: 405 is read first and times out, so 1014 is skipped.
    assert (await bridge.async_read_data())[answering.key] is None
    # From now on 405 is read last, and 1014 answers in every poll.
    for _ in range(OPTIONAL_BLOCK_FAILURE_LIMIT):
        unit.requests.clear()
        data = await bridge.async_read_data()
        assert data[answering.key] == 230
        addresses = [address for _kind, address, _count in unit.requests]
        if silent.address in addresses:
            assert addresses.index(answering.address) < addresses.index(silent.address)


async def test_optional_block_failure_count_resets_after_an_answer() -> None:
    """Only failures in a row count: an answer in between starts again from zero."""

    answers = iter([False, False, True, False, False])

    async def _flaky(_kind: str, address: int, count: int) -> list[int] | None:
        if address == OPTIONAL.address and not next(answers):
            raise ModbusTimeoutError()
        return [1] * count

    bridge = _bridge(ScriptedUnit(_flaky), CORE, OPTIONAL)
    for _ in range(5):
        await bridge.async_read_data()

    assert OPTIONAL.address in [request.start_address for request in bridge._read_plan]


async def test_life_bit_write_happens_even_if_reads_fail() -> None:
    """A failed comTimeout read must not gate the keep-alive write."""

    unit = ScriptedUnit()
    interval = await _bridge(unit)._async_life_bit_cycle()

    assert unit.requests == [("write", 6000, 1)]
    assert interval == LIFE_BIT_DEFAULT_COM_TIMEOUT / 2


@pytest.mark.parametrize(
    ("com_timeout", "expected"),
    [
        (60, 30.0),
        (20, 10.0),
        (6, 3.0),
        (2, LIFE_BIT_MIN_INTERVAL),
        (600, LIFE_BIT_MAX_INTERVAL),
        (0, LIFE_BIT_DEFAULT_COM_TIMEOUT / 2),
        (None, LIFE_BIT_DEFAULT_COM_TIMEOUT / 2),
        ("garbage", LIFE_BIT_DEFAULT_COM_TIMEOUT / 2),
    ],
)
def test_life_bit_interval_is_half_the_com_timeout(com_timeout: object, expected: float) -> None:
    assert life_bit_interval(com_timeout) == expected


@pytest.mark.parametrize(
    ("com_timeout", "expected"),
    [
        (60, 15.0),
        (20, 5.0),
        (6, LIFE_BIT_MIN_INTERVAL),
        (600, LIFE_BIT_MAX_INTERVAL),
        (0, LIFE_BIT_DEFAULT_COM_TIMEOUT_UNITE / 4),
        (None, LIFE_BIT_DEFAULT_COM_TIMEOUT_UNITE / 4),
    ],
)
def test_unite_life_bit_interval_is_a_quarter_of_the_com_timeout(
    com_timeout: object, expected: float
) -> None:
    """The Unite gets the margin evcc's Vestel driver uses (comTimeout/4, 20 s default)."""

    assert life_bit_interval(com_timeout, MODEL_UNITE) == expected


async def test_unite_bridge_uses_unite_keep_alive_interval() -> None:
    """The bridge passes its model on: a Unite without a polled 2002 writes every 5 s."""

    bridge = ModbusBridge(
        ScriptedUnit(), host="wallbox", port=502, unit_id=255, registers=(CORE,), model=MODEL_UNITE
    )

    assert await bridge._async_life_bit_cycle() == 5.0


async def test_life_bit_cycle_only_writes_and_uses_the_polled_timeout() -> None:
    """The cycle sends nothing but the write; comTimeout comes from the regular poll.

    A read of 2002 inside the cycle (with retries, up to OPERATION_TIMEOUT)
    would stretch the gap between two writes past a short comTimeout.
    """

    async def _wallbox(kind: str, address: int, count: int) -> list[int] | None:
        if kind == "write":
            return None
        return {2002: [20]}.get(address, [1] * count)

    unit = ScriptedUnit(_wallbox)
    bridge = _bridge(unit, CORE, get_register("failsafe_timeout_s"))
    await bridge.async_read_data()
    unit.requests.clear()

    interval = await bridge._async_life_bit_cycle()

    # The life bit itself is not read back either: the wallbox clears it about
    # comTimeout/2 after the write, so before the next write it still holds 1.
    assert unit.requests == [("write", 6000, 1)]
    assert interval == 10.0


async def test_life_bit_interval_follows_a_written_timeout() -> None:
    """set_failsafe writes 2002: the next keep-alive uses the new timeout at once."""

    bridge = _bridge(ScriptedUnit())
    await bridge.async_write_register(get_register("failsafe_timeout_s"), 6)

    assert await bridge._async_life_bit_cycle() == 3.0


async def test_life_bit_backoff_ends_when_wallbox_reachable() -> None:
    bridge = _bridge(ScriptedUnit())

    waiter = asyncio.create_task(bridge._async_wait_reachable(3600))
    await asyncio.sleep(0)
    bridge.notify_reachable()

    async with asyncio.timeout(1):
        await waiter


async def test_life_bit_loop_survives_failures_and_recovers(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """One warning for an outage, then the normal cadence again."""

    monkeypatch.setattr(hub_module, "LIFE_BIT_BACKOFF_MIN", 0.001)
    caplog.set_level("DEBUG")
    bridge = _bridge(ScriptedUnit())
    recovered = asyncio.Event()
    results = iter([WebastoModbusError("offline"), WebastoModbusError("offline")])

    async def _cycle() -> float:
        if (error := next(results, None)) is not None:
            raise error
        if "recovered" in caplog.text:
            recovered.set()
            return 60
        return 0

    monkeypatch.setattr(bridge, "_async_life_bit_cycle", _cycle)
    await bridge.start_life_bit_loop()
    task = bridge._life_bit_task
    await bridge.start_life_bit_loop()
    assert bridge._life_bit_task is task, "a second start must not add a second loop"
    async with asyncio.timeout(5):
        await recovered.wait()
    await bridge.stop_life_bit_loop()

    assert caplog.text.count("will keep retrying") == 1
    assert "still failing" in caplog.text


async def test_short_answer_leaves_the_value_unknown() -> None:
    async def _short(_kind: str, _address: int, _count: int) -> list[int]:
        return []

    assert await _bridge(ScriptedUnit(_short)).async_read_data() == {CORE.key: None}


async def test_overlapping_registers_share_a_request() -> None:
    wide = replace(CORE, key="wide", count=2, data_type="uint32")
    unit = ScriptedUnit()
    assert await _bridge(unit, wide, CORE).async_read_data() == {CORE.key: 1, "wide": 65537}
    assert unit.requests == [("holding", 1000, 2)]


async def test_read_only_register_cannot_be_written() -> None:
    bridge = _bridge(ScriptedUnit())
    with pytest.raises(ValueError, match="not writable"):
        await bridge.async_write_register(CORE, 1)
    assert (bridge.host, bridge.unit_id) == ("wallbox", 255)


# --------------------------------------------------------------------------- #
# Real modbus-connection (tmodbus) against a server that never answers
# --------------------------------------------------------------------------- #


@pytest.fixture
async def silent_server() -> AsyncGenerator[tuple[int, list[asyncio.StreamWriter]]]:
    connections: list[asyncio.StreamWriter] = []

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        connections.append(writer)
        try:
            while await reader.read(1024):
                pass  # swallow requests, never reply
        finally:
            writer.close()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    yield port, connections
    server.close()
    for writer in connections:
        writer.close()
    await server.wait_closed()


@pytest.mark.enable_socket
async def test_real_connection_recovers_from_a_silent_peer(
    socket_enabled: None,
    silent_server: tuple[int, list[asyncio.StreamWriter]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Timed-out requests drop their link, so no half-dead socket is kept open."""

    from modbus_connection.tmodbus import ModbusConnection

    # From modbus-connection 4.11 on the bridge's own request timeout applies
    # (the link takes the largest one asked for); keep it short here.
    monkeypatch.setattr(hub_module, "REQUEST_TIMEOUT", 0.2)
    port, connections = silent_server
    connection = ModbusConnection(ModbusTcpParams(host="127.0.0.1", port=port), timeout=0.2)
    bridge = ModbusBridge(
        connection.for_unit(255), host="127.0.0.1", port=port, unit_id=255, registers=(CORE,)
    )

    with pytest.raises(WebastoModbusError, match="timed out"):
        await bridge.async_read_register(CORE)
    await asyncio.sleep(0.1)

    # Each attempt used its own link, and every timed-out one was dropped.
    assert len(connections) == READ_ATTEMPTS
    assert [writer for writer in connections if not writer.is_closing()] == []
    await connection.close()
