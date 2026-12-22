"""Contract snapshots: each tool's output schema, as ``tools/list`` advertises it, pinned in a JSON file.

A tool's payload is a contract with whatever polls this server (spec section 10), so a change to it has to be
deliberate. Each read-tool test calls::

    assert_schema_snapshot("asusrouter_get_wan")

which compares the ``outputSchema`` the server lists for that tool with ``tests/contract/<tool>.schema.json``. A
difference, or a missing file, fails. To accept a change on purpose, run the test with ``UPDATE_SNAPSHOTS=1``
(which rewrites the file) and commit the file with the change that caused it.

Titles are left out of the comparison: they only repeat the field's name, and whether the MCP SDK lists them
depends on its version (2.4.0 stopped).

The server is built with no configuration (tools are listed either way) and listed over the SDK's in-memory
client, in a worker thread with its own event loop, so the helper can be called from sync and async tests alike.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import anyio
from mcp import Client
from mcp.server import MCPServer

SNAPSHOTS = Path(__file__).parent


def _listed_output_schema(server: MCPServer | None, tool_name: str) -> dict[str, Any] | None:
    async def listed() -> dict[str, Any] | None:
        if server is None:
            from asusrouter_mcp.config import load_config
            from asusrouter_mcp.server import build_server

            mcp = build_server(load_config({}))
        else:
            mcp = server
        async with Client(mcp) as client:
            tools = (await client.list_tools()).tools
        by_name = {t.name: t for t in tools}
        assert tool_name in by_name, f"{tool_name} is not among the listed tools: {sorted(by_name)}"
        return by_name[tool_name].output_schema

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(anyio.run, listed).result()


def _without_titles(node: Any, *, names: bool = False) -> Any:
    """``node`` without its schemas' titles. ``names``: its keys are field or type names, so "title" is one of them."""
    if isinstance(node, dict):
        return {
            key: _without_titles(value, names=not names and key in ("properties", "$defs"))
            for key, value in node.items()
            if names or key != "title"
        }
    if isinstance(node, list):
        return [_without_titles(item) for item in node]
    return node


def render(schema: dict[str, Any]) -> str:
    """The snapshot file's text: no titles, stable key order, two-space indent, one trailing newline."""
    return json.dumps(_without_titles(schema), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def assert_schema_snapshot(tool_name: str, *, server: MCPServer | None = None, directory: Path = SNAPSHOTS) -> None:
    """Fail unless ``tool_name``'s listed output schema matches ``<directory>/<tool_name>.schema.json``.

    ``UPDATE_SNAPSHOTS=1`` writes the file instead. ``server`` and ``directory`` exist for this helper's own tests.
    """
    schema = _listed_output_schema(server, tool_name)
    assert schema is not None, f"{tool_name} has no output schema: its return type must be a TypedDict"
    path = directory / f"{tool_name}.schema.json"
    text = render(schema)
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        path.write_text(text, encoding="utf-8")
        return
    assert path.exists(), f"no snapshot at {path}: run the test with UPDATE_SNAPSHOTS=1, then commit the file"
    recorded = path.read_text(encoding="utf-8")
    assert recorded == text, (
        f"{tool_name}'s output schema differs from {path.name}. If the change is deliberate, rerun with "
        f"UPDATE_SNAPSHOTS=1 and commit the file.\nrecorded: {recorded}\nlisted:   {text}"
    )
