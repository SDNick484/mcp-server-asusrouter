"""``asusrouter_get_wifi``: radios (band from ``nband``) and guest networks, never a key or password.
Group ``wifi``.

A stub until Task 9 of the plan fills it in: ``build_wifi(data, config, ...)`` and its TypedDict payload, and
``register`` adding the tool (see ``reads/common.py`` for the pattern).
"""

from __future__ import annotations

from mcp.server import MCPServer

from ..context import AppContext


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Adds nothing yet."""
