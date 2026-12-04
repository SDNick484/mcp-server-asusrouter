"""``asusrouter_list_clients``: who is on the network, where they are attached, and how they are named.
Group ``clients``.

A stub until Task 6 of the plan fills it in: ``build_clients(data, config, ...)`` and its TypedDict payload, and
``register`` adding the tool (see ``reads/common.py`` for the pattern).
"""

from __future__ import annotations

from mcp.server import MCPServer

from ..context import AppContext


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Adds nothing yet."""
