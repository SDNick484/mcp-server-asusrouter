"""Pinned TLS against a local self-signed server (made at test time). No real router, no LAN."""

from __future__ import annotations

import pytest

from asusrouter_mcp.client import RouterClient
from asusrouter_mcp.errors import NotConfigured, TlsMismatch, Unreachable
from asusrouter_mcp.tls import async_fetch_fingerprint, make_session

from .conftest import router_config

pytestmark = pytest.mark.anyio

PRODUCT = [("nvram_get", "productid")]
PRODUCT_KEY = "appGet.cgi?hook=nvram_get(productid)"
WRONG_PIN = "00" * 32


async def test_right_pin_connects(tls_server, clock):
    tls_server.responses[PRODUCT_KEY] = '{"productid":"RT-TEST"}'
    c = RouterClient(router_config(tls_server.port, pin=tls_server.sha256), clock=clock)
    try:
        assert await c.read_hook(PRODUCT) == '{"productid":"RT-TEST"}'
    finally:
        await c.close()
    assert tls_server.endpoints == ["login.cgi", "appGet.cgi", "Logout.asp"]


async def test_wrong_pin_fails_in_handshake(tls_server, clock):
    c = RouterClient(router_config(tls_server.port, pin=WRONG_PIN), clock=clock)
    try:
        with pytest.raises(TlsMismatch) as info:
            await c.read_hook(PRODUCT)
    finally:
        await c.close()
    assert info.value.detail["presented_sha256"] == tls_server.sha256
    assert tls_server.sha256 in str(info.value) and "firmware update" in str(info.value)
    assert tls_server.requests == []  # failed in the handshake: no request, so no credentials, ever left
    assert c.state.backing_off_until is not None


async def test_no_http_fallback(tls_server_http_only, clock):
    pin = "ab" * 32
    c = RouterClient(router_config(tls_server_http_only.port, pin=pin), clock=clock)
    try:
        with pytest.raises(Unreachable):
            await c.read_hook(PRODUCT)
    finally:
        await c.close()
    assert tls_server_http_only.requests == []  # no plain request, no downgrade


async def test_insecure_http_only_when_allowed(fake, clock):
    fake.responses[PRODUCT_KEY] = "{}"
    c = RouterClient(router_config(fake.port), clock=clock)
    try:
        assert await c.read_hook(PRODUCT) == "{}"
    finally:
        await c.close()


async def test_https_without_a_pin_is_refused(clock):
    config = router_config(1, pin=None, allow_insecure_http=False, problems=("ASUSROUTER_TLS_SHA256",))
    with pytest.raises(NotConfigured) as info:
        make_session(config)
    assert info.value.detail["missing"] == ["ASUSROUTER_TLS_SHA256"]


async def test_fetch_fingerprint_sends_no_request(tls_server):
    assert await async_fetch_fingerprint("127.0.0.1", tls_server.port) == tls_server.sha256
    assert tls_server.requests == []


async def test_fetch_fingerprint_unreachable(closed_port):
    with pytest.raises(Unreachable):
        await async_fetch_fingerprint("127.0.0.1", closed_port, timeout=2.0)


async def test_fetch_fingerprint_from_a_plain_http_server_is_unreachable(tls_server_http_only):
    with pytest.raises(Unreachable):
        await async_fetch_fingerprint("127.0.0.1", tls_server_http_only.port, timeout=2.0)
    assert tls_server_http_only.requests == []
