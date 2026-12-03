"""``doctor`` against the local fake router (HTTPS with a throwaway certificate). No real router, no LAN."""

from __future__ import annotations

import io

import anyio
import pytest

from asusrouter_mcp import cli
from asusrouter_mcp.config import Config
from asusrouter_mcp.doctor import async_run_doctor

from .conftest import SIM_PASSWORD, SIM_USER, router_config

pytestmark = pytest.mark.anyio


async def run(config: Config, *, check_login: bool) -> tuple[int, str]:
    out = io.StringIO()
    code = await async_run_doctor(config, check_login=check_login, out=out)
    return code, out.getvalue()


async def test_doctor_prints_fingerprint_without_credentials(tls_server):
    code, text = await run(router_config(tls_server.port, pin=tls_server.sha256), check_login=False)
    assert code == 0
    assert tls_server.sha256 in text and "matches" in text
    assert tls_server.requests == []  # no login.cgi, no request at all
    assert SIM_PASSWORD not in text


async def test_doctor_without_a_pin_says_how_to_pin(tls_server):
    config = router_config(tls_server.port, pin=None, allow_insecure_http=False, problems=("ASUSROUTER_TLS_SHA256",))
    code, text = await run(config, check_login=True)
    assert code == 1
    assert f"ASUSROUTER_TLS_SHA256={tls_server.sha256}" in text
    assert tls_server.requests == []  # no pin, so no login either


async def test_doctor_wrong_pin_fails_and_skips_login(tls_server):
    code, text = await run(router_config(tls_server.port, pin="00" * 32), check_login=True)
    assert code == 1
    assert tls_server.sha256 in text and "does not match" in text
    assert tls_server.requests == []


async def test_doctor_login_ok_logs_out(tls_server):
    code, text = await run(router_config(tls_server.port, pin=tls_server.sha256), check_login=True)
    assert code == 0, text
    assert tls_server.endpoints == ["login.cgi", "Logout.asp"]
    assert "Login: OK" in text
    assert SIM_PASSWORD not in text


async def test_doctor_login_refused(tls_server):
    code, text = await run(
        router_config(tls_server.port, pin=tls_server.sha256, password="wrong-password"), check_login=True
    )
    assert code == 1
    assert "credentials_refused" in text
    assert "wrong-password" not in text
    assert tls_server.login_count == 1


async def test_doctor_not_configured_names_variables_and_touches_nothing():
    code, text = await run(
        Config(host=None, username=None, password=None, tls_sha256=None, problems=("ASUSROUTER_HOST",)),
        check_login=True,
    )
    assert code == 1
    assert "ASUSROUTER_HOST" in text


async def test_doctor_unreachable(closed_port):
    code, text = await run(router_config(closed_port, pin="ab" * 32), check_login=True)
    assert code == 1
    assert "unreachable" in text


async def test_doctor_insecure_http_warns_and_checks_login(fake):
    code, text = await run(router_config(fake.port), check_login=True)
    assert code == 0, text
    assert "insecure" in text.lower()
    assert fake.endpoints == ["login.cgi", "Logout.asp"]


async def test_cli_doctor(tls_server, clean_env, capsys):
    for name, value in {
        "ASUSROUTER_HOST": "127.0.0.1",
        "ASUSROUTER_PORT": str(tls_server.port),
        "ASUSROUTER_USERNAME": SIM_USER,
        "ASUSROUTER_PASSWORD": SIM_PASSWORD,
        "ASUSROUTER_TLS_SHA256": ":".join(tls_server.sha256[i : i + 2] for i in range(0, 64, 2)).upper(),
    }.items():
        clean_env.setenv(name, value)
    # main() runs its own event loop, so it goes to a worker thread while the fake router serves from this one.
    assert await anyio.to_thread.run_sync(cli.main, ["doctor"]) == 0
    assert tls_server.requests == []
    assert await anyio.to_thread.run_sync(cli.main, ["doctor", "--login"]) == 0
    assert tls_server.endpoints == ["login.cgi", "Logout.asp"]
    captured = capsys.readouterr()
    assert tls_server.sha256 in captured.out
    assert SIM_PASSWORD not in captured.out + captured.err


def test_cli_doctor_not_configured_exits_nonzero(clean_env, capsys):
    assert cli.main(["doctor"]) == 1
    assert "ASUSROUTER_HOST" in capsys.readouterr().out
