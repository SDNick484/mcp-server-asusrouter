"""The write tools, one module each, registered after the read tools and only when the owner enabled them.

``enabled(config)`` is the gate: nothing without ``ASUSROUTER_ENABLE_WRITES``, and no module with a disruptive action
without ``ASUSROUTER_ENABLE_DISRUPTIVE`` as well. A module that is not enabled is not registered, and with writes off
none is even imported.

A module has:

- ``ACTIONS``: its ``WriteAction`` constants (``writes.py``), which become the write allowlist.
- ``register(mcp, ctx)``: registers its one tool, whose body is ``run_write``.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Final, Protocol, cast

from ..config import Config

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from ..context import AppContext
    from ..writes import WriteAction

# One module name per line, in the order tools/list gives the tools in. Each goes under its own comment line.
MODULES: Final[tuple[str, ...]] = (
    # block or unblock a client
    "clients",
    # guest network on or off
    "guest",
    # LEDs on or off
    "led",
    # port forward add or remove
    "port_forward",
    # reboot the router or one node
    "reboot",
)


class WriteModule(Protocol):
    ACTIONS: tuple[WriteAction, ...]

    def register(self, mcp: MCPServer, ctx: AppContext) -> None: ...


def load() -> list[WriteModule]:
    """Every write module, imported now, whether or not it is enabled."""
    return [cast(WriteModule, import_module(f"{__name__}.{name}")) for name in MODULES]


def enabled(config: Config) -> list[WriteModule]:
    """The write modules ``config`` allows, in order."""
    if not config.enable_writes:
        return []
    return [m for m in load() if config.enable_disruptive or not any(a.disruptive for a in m.ACTIONS)]
