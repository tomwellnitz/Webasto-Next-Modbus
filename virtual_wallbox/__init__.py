"""Virtual Webasto Next wallbox simulator utilities."""

from .server import VirtualWallboxRegisters, build_router, serve_tcp
from .simulator import (
    FakeModbusException,
    Scenario,
    VirtualWallboxState,
    VirtualWallboxUnit,
    build_default_scenario,
    register_virtual_wallbox,
    registry,
)

__all__ = [
    "FakeModbusException",
    "Scenario",
    "VirtualWallboxRegisters",
    "VirtualWallboxState",
    "VirtualWallboxUnit",
    "build_default_scenario",
    "build_router",
    "register_virtual_wallbox",
    "registry",
    "serve_tcp",
]
