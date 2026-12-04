"""``asusrouter_get_firmware``: per node, the current version and whether an update is available. It never
requests a check. Group ``firmware``.

A stub until Task 10 of the plan fills it in: ``build_firmware(data, config, ...)`` and its TypedDict payload, and
``register`` adding the tool (see ``reads/common.py`` for the pattern).
"""

from __future__ import annotations

from mcp.server import MCPServer

from ..context import AppContext


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Adds nothing yet."""
