"""``asusrouter_get_wan``: WAN link and internet state, connection type, unit, and uptime; addresses only with
``ASUSROUTER_SHOW_WAN_ADDRESSES=true``. Group ``wan``.

A stub until Task 8 of the plan fills it in: ``build_wan(data, config, ...)`` and its TypedDict payload, and
``register`` adding the tool (see ``reads/common.py`` for the pattern).
"""

from __future__ import annotations

from mcp.server import MCPServer

from ..context import AppContext


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Adds nothing yet."""
