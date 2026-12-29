"""Sim mode: the fake router serving a fixture profile, and ``mcp-server-asusrouter sim``. Only 127.0.0.1."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import replace

import anyio
import pytest
from mcp import Client, StdioServerParameters

from asusrouter_mcp import cli, derive
from asusrouter_mcp.cache import TtlCache
from asusrouter_mcp.client import RouterClient
from asusrouter_mcp.data import SOURCES, RouterData
from asusrouter_mcp.errors import CredentialsRefused
from asusrouter_mcp.sim import PROFILES
from asusrouter_mcp.sim.fake_router import FakeRouter, profile_responses

from .fixtureset import ALL_SETS, HOOK_CLIENTS, HOOK_FALLBACK, read_fixture
from .simdata import CFG

pytestmark = pytest.mark.anyio


def test_profiles():
    assert PROFILES == ("healthy", "stale_node", "hook_fallback")
    assert PROFILES == ALL_SETS


@pytest.mark.parametrize("profile", PROFILES)
def test_a_profile_answers_every_source(profile):
    responses = profile_responses(profile)
    assert len(responses) == len(SOURCES) - (profile != HOOK_FALLBACK)  # the captures hold no client list hook
    assert responses["update_clients.asp"] == read_fixture(profile, "update_clients.txt")
    assert responses["get_port_status.cgi?node_mac=all"] == read_fixture(profile, "port_status.json")


def test_only_the_hook_fallback_profile_answers_the_client_list_hook():
    hook = "appGet.cgi?hook=get_clientlist()"
    assert [p for p in PROFILES if hook in profile_responses(p)] == [HOOK_FALLBACK]
    assert profile_responses(HOOK_FALLBACK)[hook] == read_fixture(HOOK_FALLBACK, HOOK_CLIENTS)
    assert profile_responses("healthy", sources={"hook_clients": "{}"})[hook] == "{}"  # a test may still supply one


def test_cli_sim_offers_every_profile():
    for profile in PROFILES:
        assert cli.build_parser().parse_args(["sim", "--profile", profile]).profile == profile


def test_an_unknown_profile_is_refused():
    with pytest.raises(ValueError, match="profile"):
        profile_responses("nope")
    with pytest.raises(ValueError, match="source"):
        profile_responses("healthy", sources={"nope": "{}"})


def test_a_source_can_be_replaced():
    crafted = '{"wl0_nband":"2"}'
    responses = profile_responses("healthy", sources={"hook_wlan": crafted})
    assert crafted in responses.values()
    assert read_fixture("healthy", "hook_wlan.json") not in responses.values()


def _node_states(topology: dict) -> list[str]:
    onboarding, ports = topology["onboarding"], topology["port_status"]
    router_mac = str(topology["hook_identity"]["lan_hwaddr"]).upper()
    states = []
    for node in onboarding["nodes"]:
        mac = str(node["mac"]).upper()
        if mac == router_mac:
            continue
        attached = sum(len(c) for c in onboarding["attached"].get(mac, {}).values())
        states.append(derive.node_state(node, ports.get(mac), attached)[0])
    return states


async def test_sim_serves_both_profiles(sim_router):
    healthy = await sim_router("healthy")
    stale = await sim_router("stale_node")
    assert _node_states((await healthy.data.fetch("topology"))[0]) == ["online"]
    assert _node_states((await stale.data.fetch("topology"))[0]) == ["stale"]


async def test_the_profile_router_still_wants_a_login():
    router = FakeRouter.with_profile("healthy")
    port = await router.start()
    wrong = replace(CFG, host="127.0.0.1", port=port, tls_sha256=None, allow_insecure_http=True, password="wrong")
    client = RouterClient(wrong)
    try:
        with pytest.raises(CredentialsRefused):
            await client.read("update_clients.asp")
    finally:
        await client.close()
        await router.stop()


def test_cli_sim_points_the_server_at_the_simulated_router(clean_env, monkeypatch):
    """`sim` starts the fake router and runs the real server against it over plain HTTP on 127.0.0.1."""
    seen = {}

    def fake_run(self, *args, **kwargs):  # MCPServer.run: instead of serving stdio, read through the sim
        config = seen["config"]

        async def read():
            data = RouterData(RouterClient(config), TtlCache())
            try:
                return await data.fetch("topology")
            finally:
                await data.close()

        seen["topology"] = anyio.run(read)

    import asusrouter_mcp.server as server

    real_build = server.build_server

    def spy_build(config, **kwargs):
        seen["config"] = config
        return real_build(config, **kwargs)

    monkeypatch.setattr(server, "build_server", spy_build)
    monkeypatch.setattr("mcp.server.MCPServer.run", fake_run)
    assert cli.main(["sim", "--profile", "stale_node"]) == 0
    config = seen["config"]
    assert (config.host, config.allow_insecure_http, config.tls_sha256) == ("127.0.0.1", True, None)
    assert not [p for p in config.problems if p.startswith("ASUSROUTER_")]
    assert _node_states(seen["topology"][0]) == ["stale"]


def test_cli_sim_never_registers_write_tools(clean_env, monkeypatch):
    # The simulator knows no writes, so the environment's flags do not reach it.
    import asusrouter_mcp.server as server

    clean_env.setenv("ASUSROUTER_ENABLE_WRITES", "true")
    clean_env.setenv("ASUSROUTER_ENABLE_DISRUPTIVE", "true")
    seen = []
    real_build = server.build_server
    monkeypatch.setattr(server, "build_server", lambda config: seen.append(config) or real_build(config))
    monkeypatch.setattr("mcp.server.MCPServer.run", lambda self, *args, **kwargs: None)
    assert cli.main(["sim"]) == 0
    assert [(c.enable_writes, c.enable_disruptive) for c in seen] == [(False, False)]


def test_cli_sim_http_spelling(clean_env, monkeypatch):
    seen = []
    monkeypatch.setattr(cli.remote, "serve_http", lambda mcp, cfg: seen.append(cfg))
    assert cli.main(["sim", "--transport", "http"]) == 0
    (cfg,) = seen
    assert (cfg.bind, cfg.port, cfg.path) == ("127.0.0.1", 8709, "/asusrouter/mcp")


def test_cli_sim_refuses_an_unknown_profile(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["sim", "--profile", "nope"])
    assert info.value.code == 2


async def test_sim_over_stdio(clean_env):
    """The installed entry point, as smoke_stdio.py and CI run it: `sim --profile stale_node` answers status."""
    exe = shutil.which("mcp-server-asusrouter", path=os.path.dirname(sys.executable))
    if exe is None:
        pytest.fail("entry point not installed (pip install -e .)")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ASUSROUTER_", "MCP_"))}
    params = StdioServerParameters(command=exe, args=["sim", "--profile", "stale_node"], env=env)
    async with Client(params) as c:
        names = [t.name for t in (await c.list_tools()).tools]
        result = await c.call_tool("asusrouter_get_status", {})
    assert "asusrouter_get_status" in names
    assert not result.is_error


# --- the standalone fake router (deploy/alpine/smoke-test.sh's SMOKE_ROUTER=sim) ------------------------------


async def test_standalone_router_serves_a_profile_over_pinned_tls(tls_material, tmp_path):
    """Run as smoke-test.sh runs it: a separate process, TLS with a throwaway certificate, a ready file of env lines
    the service's env file takes as they are. The real client reads through it with the pin."""
    import subprocess

    ready = tmp_path / "ready"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "asusrouter_mcp.sim.standalone",
            "--profile",
            "stale_node",
            "--port",
            "0",
            "--certfile",
            tls_material.certfile,
            "--keyfile",
            tls_material.keyfile,
            "--ready-file",
            str(ready),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        with anyio.fail_after(20):
            while not ready.exists():
                assert proc.poll() is None, proc.communicate()
                await anyio.sleep(0.05)
        env = dict(line.split("=", 1) for line in ready.read_text().splitlines())
        assert set(env) == {"ASUSROUTER_HOST", "ASUSROUTER_PORT", "ASUSROUTER_USERNAME", "ASUSROUTER_PASSWORD"}
        assert env["ASUSROUTER_HOST"] == "127.0.0.1"
        from asusrouter_mcp.config import load_config

        config = load_config({**env, "ASUSROUTER_TLS_SHA256": tls_material.sha256})
        assert config.problems == () and not config.allow_insecure_http
        data = RouterData(RouterClient(config), TtlCache())
        try:
            assert _node_states((await data.fetch("topology"))[0]) == ["stale"]
        finally:
            await data.close()
    finally:
        proc.terminate()
        proc.wait(10)
    assert proc.returncode == 0


def test_standalone_router_has_no_plain_http_mode(capsys):
    from asusrouter_mcp.sim import standalone

    with pytest.raises(SystemExit) as info:
        standalone.main(["--profile", "healthy", "--port", "0", "--ready-file", "x"])
    assert info.value.code == 2
    assert "--certfile" in capsys.readouterr().err
