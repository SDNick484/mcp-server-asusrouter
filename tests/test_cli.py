"""The command line, and the server end to end over stdio. No router, no network."""

from __future__ import annotations

import os
import shutil
import sys

import pytest
from mcp import Client, StdioServerParameters

from asusrouter_mcp import __version__, cli
from asusrouter_mcp.config import load_config
from asusrouter_mcp.server import build_server

pytestmark = pytest.mark.anyio

FULL = {
    "ASUSROUTER_HOST": "router.example.com",
    "ASUSROUTER_USERNAME": "admin",
    "ASUSROUTER_PASSWORD": "s3cret-pw",
    "ASUSROUTER_TLS_SHA256": "ab" * 32,
}


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])
    assert info.value.code == 0
    assert __version__ in capsys.readouterr().out


@pytest.mark.parametrize("command", ["doctor", "sim"])
def test_unbuilt_subcommands_say_so_and_return_2(command, capsys):
    assert cli.main([command]) == 2
    err = capsys.readouterr().err
    assert "not implemented yet" in err and command in err


def test_no_subcommand_means_serve():
    assert cli.normalize([]) == ["serve"]
    assert cli.normalize(["--http"]) == ["serve", "--http"]
    assert cli.normalize(["doctor"]) == ["doctor"]
    assert cli.normalize(["--version"]) == ["--version"]


def test_serve_defaults_to_stdio_and_to_the_documented_http_port_and_path():
    args = cli.build_parser().parse_args(["serve"])
    assert args.http is False and args.transport is None
    assert (args._http_default_port, args._http_default_path) == (8709, "/asusrouter/mcp")


def test_serve_runs_stdio_by_default(clean_env, monkeypatch):
    ran = []
    monkeypatch.setattr("mcp.server.MCPServer.run", lambda self, *a, **k: ran.append("stdio"))
    assert cli.main([]) == 0
    assert ran == ["stdio"]


@pytest.mark.parametrize("argv", [["serve", "--http"], ["serve", "--transport", "http"], ["--http"]])
def test_http_spellings_all_start_the_http_transport(clean_env, monkeypatch, argv):
    seen = []
    monkeypatch.setattr(cli.remote, "serve_http", lambda mcp, cfg: seen.append(cfg))
    assert cli.main(argv) == 0
    (cfg,) = seen
    assert (cfg.bind, cfg.port, cfg.path) == ("127.0.0.1", 8709, "/asusrouter/mcp")


def test_http_and_stdio_together_is_refused(clean_env):
    with pytest.raises(SystemExit) as info:
        cli.main(["serve", "--http", "--transport", "stdio"])
    assert info.value.code == 2


def test_a_config_error_from_the_http_layer_is_a_clean_exit_2(clean_env, monkeypatch, capsys):
    clean_env.setenv("MCP_HTTP_PORT", "not-a-number")
    assert cli.main(["serve", "--http"]) == 2
    assert "MCP_HTTP_PORT" in capsys.readouterr().err


def test_serve_logs_the_names_of_missing_variables_not_values(clean_env, monkeypatch, capsys):
    for k, v in FULL.items():
        clean_env.setenv(k, v)
    clean_env.delenv("ASUSROUTER_HOST")
    monkeypatch.setattr("mcp.server.MCPServer.run", lambda self, *a, **k: None)
    assert cli.main([]) == 0
    err = capsys.readouterr().err  # logging goes to stderr only: stdout is the stdio transport
    assert "ASUSROUTER_HOST" in err
    assert "s3cret-pw" not in err and "router.example.com" not in err


async def test_status_tool_not_configured_names_the_variables():
    mcp = build_server(load_config({}))
    async with Client(mcp) as c:
        (tool,) = (await c.list_tools()).tools
        assert tool.name == "asusrouter_get_status"
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        status = (await c.call_tool("asusrouter_get_status", {})).structured_content
    assert status is not None and status["status"] == "not_configured"
    assert set(status["problems"]) >= {"ASUSROUTER_HOST", "ASUSROUTER_USERNAME", "ASUSROUTER_PASSWORD"}


async def test_status_tool_configured_is_a_placeholder_and_never_echoes_secrets():
    mcp = build_server(load_config(FULL))
    async with Client(mcp) as c:
        result = await c.call_tool("asusrouter_get_status", {})
    assert result.structured_content == {"status": "not_implemented", "problems": []}
    assert "s3cret-pw" not in repr(result) and "router.example.com" not in repr(result)


async def test_every_tool_is_read_only_and_tiered_read():
    from asusrouter_mcp.remote import tier_of

    from .test_authorization import assert_costly_tools_have_confirm_text, assert_every_tool_has_a_tier

    mcp = build_server(load_config({}))
    # The shared authorization test skips a server built in a function; this is the check it defers to.
    await assert_every_tool_has_a_tier(mcp)
    await assert_costly_tools_have_confirm_text(mcp)
    async with Client(mcp) as c:
        tools = (await c.list_tools()).tools
    assert tools
    for t in tools:
        assert t.name.startswith("asusrouter_")
        assert t.annotations is not None and t.annotations.read_only_hint is True
        fn = mcp._tool_manager.get_tool(t.name).fn  # type: ignore[union-attr]
        spec = tier_of(fn)
        assert spec is not None and spec.tier == "read"


async def test_serve_over_stdio(tmp_path, clean_env):
    exe = shutil.which("mcp-server-asusrouter", path=os.path.dirname(sys.executable))
    if exe is None:
        pytest.skip("entry point not installed (pip install -e .)")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ASUSROUTER_", "MCP_"))}
    params = StdioServerParameters(command=exe, args=[], env=env)
    async with Client(params) as c:
        assert {t.name for t in (await c.list_tools()).tools} == {"asusrouter_get_status"}
        status = (await c.call_tool("asusrouter_get_status", {})).structured_content
    assert status is not None and status["status"] == "not_configured"
    assert "ASUSROUTER_HOST" in status["problems"] and "ASUSROUTER_TLS_SHA256" in status["problems"]
