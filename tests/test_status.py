"""``asusrouter_get_status`` (``reads/status.py``). Until Task 5 fills it in, the tool keeps the scaffold's answers:
``not_configured`` naming the missing variables, or a ``not_implemented`` placeholder. Task 5 replaces this file."""

from __future__ import annotations

import pytest
from mcp import Client

from asusrouter_mcp.config import load_config
from asusrouter_mcp.server import build_server

pytestmark = pytest.mark.anyio

FULL = {
    "ASUSROUTER_HOST": "router.example.com",
    "ASUSROUTER_USERNAME": "admin",
    "ASUSROUTER_PASSWORD": "s3cret-pw",
    "ASUSROUTER_TLS_SHA256": "ab" * 32,
}


async def test_status_tool_not_configured_names_the_variables():
    mcp = build_server(load_config({}))
    async with Client(mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        tool = tools["asusrouter_get_status"]
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        result = await c.call_tool("asusrouter_get_status", {})
    # Not an error result: CI's smoke tests (scripts/smoke_stdio.py, deploy/alpine/smoke-test.sh) rely on it.
    assert not result.is_error
    status = result.structured_content
    assert status is not None and status["status"] == "not_configured"
    assert set(status["problems"]) >= {"ASUSROUTER_HOST", "ASUSROUTER_USERNAME", "ASUSROUTER_PASSWORD"}
    assert "ASUSROUTER_HOST" in status["hint"]


async def test_status_tool_configured_is_a_placeholder_and_never_echoes_secrets():
    mcp = build_server(load_config(FULL))
    async with Client(mcp) as c:
        result = await c.call_tool("asusrouter_get_status", {})
    assert result.structured_content == {"status": "not_implemented", "problems": []}
    assert "s3cret-pw" not in repr(result) and "router.example.com" not in repr(result)
