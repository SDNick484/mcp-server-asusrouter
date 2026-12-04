"""``asusrouter_get_status``: call first. Router model, firmware, uptime, load, WAN, mesh health, client counts,
and warnings (groups ``status``, ``topology``, and ``firmware``).

Until Task 5 of the plan fills it in, the tool keeps the scaffold's answers: ``not_configured`` naming the missing
variables, or a ``not_implemented`` placeholder once configured. The not-configured answer is a normal (not an
error) result, which CI's smoke tests rely on: ``scripts/smoke_stdio.py`` fails on an error result, and
``deploy/alpine/smoke-test.sh`` checks ``status``, ``problems``, and ``hint``.
"""

from __future__ import annotations

from typing import Literal, NotRequired

from mcp.server import MCPServer
from typing_extensions import TypedDict

from ..context import AppContext, router_problems
from ..remote import tier
from ..tools import READ_ONLY


class StatusReport(TypedDict):
    status: Literal["not_configured", "not_implemented"]
    problems: list[str]  # names of the missing or malformed ASUSROUTER_* variables, never their values
    hint: NotRequired[str]


def register(mcp: MCPServer, ctx: AppContext) -> None:
    config = ctx.config

    @mcp.tool(name="asusrouter_get_status", title="Get router status", annotations=READ_ONLY)
    @tier("read")
    def asusrouter_get_status() -> StatusReport:
        """Router status. Call this first.

        <use_case>
        Check the server is configured and, once the read tools land, get the router model, firmware,
        mesh health, WAN state, client counts, and warnings in one call.
        </use_case>

        <important_notes>
        - Read-only.
        - When variables are missing, `status` is `not_configured` and `problems` names them.
        </important_notes>
        """
        problems = router_problems(config) or list(config.problems)
        if ctx.data is None or problems:
            return {
                "status": "not_configured",
                "problems": problems,
                "hint": "Set these environment variables: " + ", ".join(problems),
            }
        return {"status": "not_implemented", "problems": []}
