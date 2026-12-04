"""The six tools are listed in the order the spec gives (Task 10). Lands after the other five read tools have merged."""

from __future__ import annotations

import pytest
from mcp import Client

from asusrouter_mcp import server
from asusrouter_mcp.config import load_config

pytestmark = pytest.mark.anyio


async def test_server_lists_all_six_tools_in_order():
    async with Client(server.build_server(load_config({}))) as c:
        names = [t.name for t in (await c.list_tools()).tools]
    assert names == list(server.TOOL_ORDER)
    assert names == [
        "asusrouter_get_status",
        "asusrouter_list_clients",
        "asusrouter_get_topology",
        "asusrouter_get_wan",
        "asusrouter_get_wifi",
        "asusrouter_get_firmware",
    ]
