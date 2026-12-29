"""A fake router that can be written to, and a rig that runs the real server against it with writes enabled.

The package's own fake router (``sim/fake_router.py``) knows no writes. This one, for tests only, also keeps a small
nvram: it answers a read of keys it holds, and a write saves the fields it is sent. The ``write_rig`` fixture in
``conftest.py`` starts both::

    rig = await write_rig(nvram={"led_val": "1"})
    preview = await rig.call("asusrouter_set_leds", on=False)
    done = await rig.call("asusrouter_set_leds", on=False, confirm_token=preview["confirm_token"])
    assert done["status"] == "applied" and rig.router.writes == [{...}]
"""

from __future__ import annotations

import ast
import json
import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from aiohttp import web
from mcp import Client

from asusrouter_mcp import write_tools
from asusrouter_mcp.cache import TtlCache
from asusrouter_mcp.config import Config
from asusrouter_mcp.confirm import Confirmations
from asusrouter_mcp.context import AppContext
from asusrouter_mcp.server import build_server
from asusrouter_mcp.sim.fake_router import FakeRouter
from asusrouter_mcp.writes import make_writes

from .simdata import CFG

WRITE_ENDPOINT = "applyapp.cgi"


class WritableRouter(FakeRouter):
    """``FakeRouter`` plus an nvram and the write endpoint.

    - ``nvram``: what a read of only these keys answers, and where a write saves its fields.
    - ``writes``: every write that reached it past the login, as the fields it carried.
    - ``saves``: ``False`` to accept a write and save nothing.
    - ``answer``: what a write is answered with, instead of naming the service it ran (a JSON object, or raw text).
    - ``drops``: ``True`` to save the write and then cut the connection without an answer.
    - ``on_write``: called with the fields before they are saved.
    """

    def __init__(self, *, nvram: dict[str, str] | None = None, **knobs: Any) -> None:
        super().__init__(**knobs)
        self.nvram: dict[str, str] = dict(nvram or {})
        self.writes: list[dict[str, str]] = []
        self.saves = True
        self.answer: dict[str, object] | str | None = None
        self.drops = False
        self.on_write: Callable[[dict[str, str]], None] | None = None

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        endpoint = request.match_info["endpoint"]
        payload = urllib.parse.unquote(await request.text())
        if endpoint == "appGet.cgi":
            keys = re.findall(r"nvram_get\(([^)]*)\)", payload)
            if keys and payload.count("(") == len(keys) and set(keys) <= set(self.nvram):
                self.responses[f"{endpoint}?{payload}"] = json.dumps({key: self.nvram[key] for key in keys})
        response = await super()._handle(request)  # records the request, and checks the session
        if endpoint != WRITE_ENDPOINT or response.status != 404:
            return response
        fields = ast.literal_eval(payload)
        self.writes.append(fields)
        if self.on_write is not None:
            self.on_write(fields)
        if self.saves:
            self.nvram.update({k: v for k, v in fields.items() if k not in ("rc_service", "action_mode")})
        if self.drops:
            assert request.transport is not None
            request.transport.close()
        if isinstance(self.answer, str):
            return web.Response(text=self.answer, content_type="text/html")
        default = {"modify": "1", "run_service": fields.get("rc_service", "")}
        return web.Response(text=json.dumps(self.answer or default), content_type="text/html")


def error_text(result: Any) -> str:
    return re.sub(r"^Error executing tool \w+: ", "", result.content[0].text)


@dataclass
class WriteRig:
    """The server with writes enabled, an in-process client of it, and the router behind it."""

    router: WritableRouter
    ctx: AppContext
    clock: Any
    client: Client

    async def names(self) -> list[str]:
        return [t.name for t in (await self.client.list_tools()).tools]

    async def call(self, tool: str, **args: object) -> dict[str, Any]:
        """The tool's payload. An error answer fails the test."""
        result = await self.client.call_tool(tool, args)
        assert not result.is_error, result.content
        assert result.structured_content is not None
        return result.structured_content

    async def error(self, tool: str, **args: object) -> str:
        """The error a refused call answers with, ``<code>: <message>``, without the SDK's own lead-in."""
        result = await self.client.call_tool(tool, args)
        assert result.is_error, result.structured_content
        return error_text(result)

    async def confirm(self, tool: str, **args: object) -> dict[str, Any]:
        """Preview, then confirm with the token it gave."""
        preview = await self.call(tool, **args)
        assert preview["status"] == "preview", preview
        return await self.call(tool, **args, confirm_token=preview["confirm_token"])


def write_config(port: int, router: FakeRouter, *, disruptive: bool = False) -> Config:
    return replace(
        CFG,
        host="127.0.0.1",
        port=port,
        username=router.username,
        password=router.password,
        tls_sha256=None,
        allow_insecure_http=True,
        enable_writes=True,
        enable_disruptive=disruptive,
    )


async def start_write_rig(
    stack: Any,
    clock: Any,
    *,
    nvram: dict[str, str] | None = None,
    disruptive: bool = False,
    profile: str = "healthy",
    client_options: dict[str, Any] | None = None,
) -> WriteRig:
    """Start one on ``stack`` (an ``AsyncExitStack`` that closes it). Waits move ``clock`` instead of taking time.
    ``client_options`` go to the MCP client (``elicitation_callback`` for a costly tool)."""
    router = WritableRouter.with_profile(profile, nvram=nvram)
    assert isinstance(router, WritableRouter)
    port = await router.start()
    stack.push_async_callback(router.stop)
    config = write_config(port, router, disruptive=disruptive)
    writes = make_writes(
        config,
        [action for module in write_tools.enabled(config) for action in module.ACTIONS],
        client_options={"clock": clock, "sleep": clock.sleep},
        cache=TtlCache(clock=clock),
        confirmations=Confirmations(clock=clock),
        sleep=clock.sleep,
    )
    ctx = AppContext(config, writes.data, writes)
    client = await stack.enter_async_context(Client(build_server(config, context=ctx), **(client_options or {})))
    return WriteRig(router, ctx, clock, client)
