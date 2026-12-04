"""``asusrouter_get_topology``: per AiMesh node, its state (online, stale, offline) with the evidence,
backhaul, ports, and client counts. Group ``topology``.

A stub until Task 7 of the plan fills it in: ``build_topology(data, config, ...)`` and its TypedDict payload, and
``register`` adding the tool (see ``reads/common.py`` for the pattern).
"""

from __future__ import annotations

from mcp.server import MCPServer

from ..context import AppContext


def register(mcp: MCPServer, ctx: AppContext) -> None:
    """Adds nothing yet."""
