"""Expose the virtual wallbox state via a Modbus TCP server (tmodbus)."""

from __future__ import annotations

import logging
from collections.abc import Iterable

from tmodbus.pdu import (
    ReadHoldingRegistersPDU,
    ReadInputRegistersPDU,
    WriteMultipleRegistersPDU,
    WriteSingleRegisterPDU,
)
from tmodbus.server import AsyncTcpServer, ModbusRequestRouter

from custom_components.webasto_next_modbus.const import REGISTER_TYPE

from .simulator import VirtualWallboxState

_LOGGER = logging.getLogger(__name__)


class VirtualWallboxRegisters:
    """Register access for the TCP server, backed by :class:`VirtualWallboxState`."""

    def __init__(self, state: VirtualWallboxState, *, zero_mode: bool) -> None:
        self._state = state
        self._zero_mode = zero_mode

    def read(self, register_type: REGISTER_TYPE, address: int, count: int) -> list[int]:
        """Return *count* register values; unknown addresses read as 0."""

        start = self._normalize_address(address)
        values = list(self._state.read_block(register_type, start, count))

        # Some clients address a value through the other register table. If
        # the requested table (`input` vs `holding`) yields zeros, fall back to
        # the opposite table at the same addresses, so such clients still see
        # the configured values.
        if any(v == 0 for v in values):
            other: REGISTER_TYPE = "holding" if register_type == "input" else "input"
            for idx, val in enumerate(values):
                if val == 0:
                    alt = self._state.read_block(other, start + idx, 1)[0]
                    if alt != 0:
                        values[idx] = alt

        return values

    def write(self, address: int, values: Iterable[int]) -> None:
        """Persist holding register writes back into the virtual wallbox state."""

        start = self._normalize_address(address)
        for offset, value in enumerate(values):
            self._state.write_register(start + offset, int(value))

    def _normalize_address(self, address: int) -> int:
        """Map a wire address to the stored register number.

        With ``zero_mode`` the wire address is the register number (how the
        integration and the wallbox address registers). Without it, clients
        are assumed to use 1-based register numbers on a 0-based wire address,
        so one is added.
        """

        if self._zero_mode:
            return address
        return address + 1


def build_router(state: VirtualWallboxState, *, zero_mode: bool = False) -> ModbusRequestRouter:
    """Create a request router serving the virtual wallbox registers to any unit ID."""

    registers = VirtualWallboxRegisters(state, zero_mode=zero_mode)
    router = ModbusRequestRouter()

    @router.register(ReadInputRegistersPDU)
    async def _read_input(_unit_id: int, request: ReadInputRegistersPDU) -> list[int]:
        return registers.read("input", request.start_address, request.quantity)

    @router.register(ReadHoldingRegistersPDU)
    async def _read_holding(_unit_id: int, request: ReadHoldingRegistersPDU) -> list[int]:
        return registers.read("holding", request.start_address, request.quantity)

    @router.register(WriteSingleRegisterPDU)
    async def _write_single(_unit_id: int, request: WriteSingleRegisterPDU) -> int:
        registers.write(request.address, [request.value])
        return request.value

    @router.register(WriteMultipleRegistersPDU)
    async def _write_multiple(_unit_id: int, request: WriteMultipleRegistersPDU) -> int:
        registers.write(request.start_address, request.values)
        return len(request.values)

    return router


async def serve_tcp(
    state: VirtualWallboxState,
    *,
    host: str = "127.0.0.1",
    port: int = 15020,
    zero_mode: bool = False,
) -> None:
    """Run an asynchronous Modbus TCP server until cancelled."""

    server = AsyncTcpServer(host=host, port=port, handler=build_router(state, zero_mode=zero_mode))
    _LOGGER.info("Starting virtual wallbox on %s:%s (unit %s)", host, port, state.unit_id)
    await server.serve_forever()
