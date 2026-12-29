"""The router client against the fake router on 127.0.0.1, on a fake clock. No real router, no LAN."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import logging

import pytest

from asusrouter_mcp import client as client_mod
from asusrouter_mcp.allowlist import READ_ENDPOINTS
from asusrouter_mcp.client import (
    BACKOFF_CAP,
    BACKOFF_JITTER,
    BACKOFF_START,
    LOGIN_LIMIT,
    LOGIN_WINDOW,
    REQUEST_METHODS,
    ClientState,
    RouterClient,
)
from asusrouter_mcp.errors import (
    BackingOff,
    CaptchaRequired,
    CredentialsRefused,
    LockedOut,
    NotAllowed,
    NotConfigured,
    ParseFailed,
    ResetRequired,
    RouterError,
    Unreachable,
)
from asusrouter_mcp.sim.fake_router import USER_AGENT, FakeRouter

from .conftest import SIM_PASSWORD, SIM_USER, router_config
from .fixtureset import read_fixture

pytestmark = pytest.mark.anyio

PRODUCT = [("nvram_get", "productid")]
PRODUCT_KEY = "appGet.cgi?hook=nvram_get(productid)"
PRODUCT_BODY = '{"productid":"RT-TEST"}'


@pytest.fixture
def product(fake):
    fake.responses[PRODUCT_KEY] = PRODUCT_BODY
    return fake


# --- the exchange -------------------------------------------------------------------------------------------


async def test_login_then_read_sends_token_cookie(product, client):
    assert await client.read_hook(PRODUCT) == PRODUCT_BODY
    login, read = product.requests
    assert (login.method, login.endpoint) == ("POST", "login.cgi")
    assert login.payload == "login_authorization=" + base64.b64encode(f"{SIM_USER}:{SIM_PASSWORD}".encode()).decode()
    assert login.headers["user-agent"] == USER_AGENT
    assert (read.method, read.endpoint, read.payload) == ("POST", "appGet.cgi", "hook=nvram_get(productid)")
    assert read.token is not None and read.headers["user-agent"] == USER_AGENT
    assert client.state == ClientState(logged_in=True, backing_off_until=None, stopped=None)


async def test_one_login_serves_many_reads(product, client):
    for _ in range(3):
        await client.read_hook(PRODUCT)
    assert product.login_count == 1


async def test_port_status_is_a_get_with_its_query(fake, client):
    fake.responses["get_port_status.cgi?node_mac=all"] = '{"port_info":{}}'
    assert await client.read("get_port_status.cgi", {"node_mac": "all"}) == '{"port_info":{}}'
    assert (fake.requests[-1].method, fake.requests[-1].payload) == ("GET", "node_mac=all")


async def test_plain_endpoint_is_a_post_with_no_body(fake, client):
    fake.responses["update_clients.asp"] = "originData = {}"
    assert await client.read("update_clients.asp") == "originData = {}"
    assert (fake.requests[-1].method, fake.requests[-1].payload) == ("POST", "")


def test_request_methods_mirror_the_library_for_every_read_endpoint():
    # Task 3 adds the parse-side check against asusrouter.modules.endpoint.get_endpoint_request_type itself.
    assert set(REQUEST_METHODS) == READ_ENDPOINTS
    assert {e for e, m in REQUEST_METHODS.items() if m == "GET"} == {"get_port_status.cgi"}
    assert set(REQUEST_METHODS.values()) == {"GET", "POST"}


def test_client_has_no_write_method():
    public = {name for name in dir(RouterClient) if not name.startswith("_")}
    assert public == {"read", "read_hook", "login", "close", "state"}


def test_state_is_frozen():
    state = ClientState(logged_in=False, backing_off_until=None, stopped=None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        state.logged_in = True  # type: ignore[misc]


# --- the allowlist is the only door ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("endpoint", "params"),
    [
        ("apply.cgi", None),
        ("applyapp.cgi", {"action_mode": "x"}),
        ("netool.cgi", None),
        ("Main_Login.asp", None),
        ("login.cgi", None),  # the session endpoints are the client's own, never a read
        ("Logout.asp", None),
        ("appGet.cgi", None),  # hooks go through read_hook, which checks every call
        ("appGet.cgi", {"hook": "nvram_get(http_passwd)"}),
        ("update_clients.asp", {"x": "1"}),
        ("get_port_status.cgi", {"node_mac": "all;x=1"}),
        ("get_port_status.cgi", {"node_mac": "AA:BB:CC:00:00:01"}),
        ("get_port_status.cgi", {"other": "all"}),
    ],
)
async def test_refuses_non_allowlisted_request_before_any_request(fake, client, endpoint, params):
    with pytest.raises(NotAllowed):
        await client.read(endpoint, params)
    assert fake.requests == []


@pytest.mark.parametrize(
    "calls",
    [
        [],
        [("nvram_get", "http_passwd")],
        [("nvram_get", "wl0_wpa_psk")],
        [("nvram_get", "productid"), ("nvram_get", "wl0_wpa_psk")],
        [("nvram_get", "productid);apply(x")],
        [("get_diag_x", "appobj")],
    ],
)
async def test_refuses_non_allowlisted_hooks_before_any_request(fake, client, calls):
    with pytest.raises(NotAllowed):
        await client.read_hook(calls)
    assert fake.requests == []


# --- expiry: one re-login, then retry once (Review Focus 1 and 2) -----------------------------------------------


async def test_json_expiry_relogs_once_and_retries(product, client):
    await client.read_hook(PRODUCT)
    product.expire_all_tokens()
    assert await client.read_hook(PRODUCT) == PRODUCT_BODY
    assert product.login_count == 2
    assert product.endpoints == ["login.cgi", "appGet.cgi", "appGet.cgi", "login.cgi", "appGet.cgi"]


async def test_html_expiry_relogs_once_and_retries(product, client):
    # Review Focus 1: a 200 HTML login page where JSON was expected is an expired session, never parse_failed.
    product.expired_mode = "html"
    await client.read_hook(PRODUCT)
    product.expire_all_tokens()
    assert await client.read_hook(PRODUCT) == PRODUCT_BODY
    assert product.login_count == 2


@pytest.mark.parametrize("mode", ["json", "html"])
async def test_token_expiring_after_n_requests_is_renewed(product, client, mode):
    product.expire_token_after = 2
    product.expired_mode = mode
    for _ in range(5):
        assert await client.read_hook(PRODUCT) == PRODUCT_BODY
    assert product.login_count == 3  # 2 reads per token: reads 1-2, 3-4, 5


async def test_html_expiry_on_xml_and_js_endpoints_too(fake, client):
    fake.expired_mode = "html"
    fake.responses["ajax_status.xml"] = "<?xml version='1.0'?><devicemap><wan>1</wan></devicemap>"
    fake.responses["update_clients.asp"] = "originData = {}"
    assert (await client.read("ajax_status.xml")).startswith("<?xml")
    fake.expire_all_tokens()
    assert (await client.read("ajax_status.xml")).startswith("<?xml")
    fake.expire_all_tokens()
    assert await client.read("update_clients.asp") == "originData = {}"
    assert fake.login_count == 3


async def test_concurrent_reads_during_expiry_share_one_login(product, client):
    # Review Focus 2: five calls arrive while the session is expired; exactly one login, the others wait for it.
    await client.read_hook(PRODUCT)
    product.expire_all_tokens()
    results = await asyncio.gather(*(client.read_hook(PRODUCT) for _ in range(5)))
    assert results == [PRODUCT_BODY] * 5
    assert product.login_count == 2


@pytest.mark.parametrize("mode", ["json", "html"])
async def test_concurrent_reads_during_html_or_json_expiry_share_one_login(product, client, mode):
    product.expired_mode = mode
    await client.read_hook(PRODUCT)
    product.expire_all_tokens()
    await asyncio.gather(*(client.read_hook(PRODUCT) for _ in range(5)))
    assert product.login_count == 2


async def test_concurrent_first_calls_share_one_login(product, client):
    await asyncio.gather(*(client.read_hook(PRODUCT) for _ in range(5)))
    assert product.login_count == 1


async def test_still_expired_after_relogin_backs_off(product, client, clock):
    product.expire_token_after = 0  # every token is dead on arrival
    with pytest.raises(BackingOff) as info:
        await client.read_hook(PRODUCT)
    assert product.login_count == 2  # the session's login, then the one re-login: never a third
    until = client.state.backing_off_until
    assert until is not None and BACKOFF_START <= until - clock() <= BACKOFF_START * (1 + BACKOFF_JITTER)
    assert info.value.detail["seconds"] >= BACKOFF_START
    sent = len(product.requests)
    with pytest.raises(BackingOff):
        await client.read_hook(PRODUCT)
    assert len(product.requests) == sent  # nothing sent while backing off


# --- the stop rules -----------------------------------------------------------------------------------------


async def test_bad_credentials_stops_for_good(product, clock):
    c = RouterClient(router_config(product.port, password="wrong"), clock=clock)
    try:
        with pytest.raises(CredentialsRefused):
            await c.read_hook(PRODUCT)
        clock.advance(10 * LOGIN_WINDOW)
        with pytest.raises(CredentialsRefused):
            await c.read_hook(PRODUCT)
        assert product.login_count == 1
        assert c.state.stopped == "credentials_refused"
    finally:
        await c.close()


@pytest.mark.parametrize(
    ("status", "error", "code"),
    [(3, CredentialsRefused, "credentials_refused"), (10, CaptchaRequired, "captcha_required"),
     (11, ResetRequired, "reset_required")],
)  # fmt: skip
async def test_permanent_stop_codes(product, client, clock, status, error, code):
    product.fail_login_with = status
    with pytest.raises(error):
        await client.read_hook(PRODUCT)
    product.fail_login_with = None  # even once the router would accept us, we stay stopped until restart
    clock.advance(10 * LOGIN_WINDOW)
    with pytest.raises(error):
        await client.read_hook(PRODUCT)
    assert product.login_count == 1
    assert client.state.stopped == code


async def test_concurrent_calls_with_bad_credentials_log_in_once(product, client):
    product.fail_login_with = 3
    results = await asyncio.gather(*(client.read_hook(PRODUCT) for _ in range(5)), return_exceptions=True)
    assert all(isinstance(r, CredentialsRefused) for r in results)
    assert product.login_count == 1


async def test_lockout_waits_remaining_time(product, client, clock):
    product.fail_login_with = 7
    product.lock_seconds = 120
    with pytest.raises(LockedOut) as info:
        await client.read_hook(PRODUCT)
    assert info.value.detail["seconds"] == 120
    product.fail_login_with = None
    clock.advance(60)
    with pytest.raises(LockedOut) as info:
        await client.read_hook(PRODUCT)
    assert info.value.detail["seconds"] == 60
    clock.advance(59.5)
    with pytest.raises(LockedOut):
        await client.read_hook(PRODUCT)
    assert product.login_count == 1  # no login before +120
    clock.advance(0.5)
    assert await client.read_hook(PRODUCT) == PRODUCT_BODY
    assert product.login_count == 2
    assert client.state.backing_off_until is None


async def test_lockout_on_a_read_also_waits(product, client, clock):
    await client.read_hook(PRODUCT)
    product.responses[PRODUCT_KEY] = '{"error_status":"7","remaining_lock_time":"30"}'
    with pytest.raises(LockedOut):
        await client.read_hook(PRODUCT)
    sent = len(product.requests)
    clock.advance(29)
    with pytest.raises(LockedOut):
        await client.read_hook(PRODUCT)
    assert len(product.requests) == sent


# --- back-off ---------------------------------------------------------------------------------------------


async def test_backoff_schedule(closed_port, clock):
    c = RouterClient(router_config(closed_port), clock=clock)
    attempts: list[float] = []
    delays: list[float] = []
    start = clock()
    try:
        for _ in range(8):
            attempts.append(clock() - start)
            with pytest.raises(Unreachable):
                await c.read_hook(PRODUCT)
            until = c.state.backing_off_until
            assert until is not None
            delays.append(until - clock())
            clock.advance(until - clock() - 1)
            with pytest.raises(BackingOff) as info:  # one second early: refused without an attempt
                await c.read_hook(PRODUCT)
            assert info.value.detail["cause"] == "unreachable"
            clock.advance(1)
    finally:
        await c.close()
    base = [min(BACKOFF_CAP, BACKOFF_START * 2**n) for n in range(8)]  # 30, 60, 120, 240, 480, 900, 900, 900
    slack = 1e-6  # until - now on a float clock
    for delay, expected in zip(delays, base, strict=True):
        assert expected - slack <= delay <= min(BACKOFF_CAP, expected * (1 + BACKOFF_JITTER)) + slack
    assert max(delays) <= BACKOFF_CAP + slack
    assert attempts[:4] == pytest.approx([0, 30, 90, 210], rel=BACKOFF_JITTER)


async def test_backoff_jitter_varies(closed_port, clock, monkeypatch):
    seen = []
    for r in (0.0, 1.0):
        monkeypatch.setattr(client_mod.random, "random", lambda r=r: r)
        c = RouterClient(router_config(closed_port), clock=clock)
        with pytest.raises(Unreachable):
            await c.read_hook(PRODUCT)
        until = c.state.backing_off_until
        assert until is not None
        seen.append(until - clock())
        await c.close()
    assert seen == pytest.approx([BACKOFF_START, BACKOFF_START * (1 + BACKOFF_JITTER)])


async def test_success_clears_backoff(closed_port, clock):
    c = RouterClient(router_config(closed_port), clock=clock)
    router = FakeRouter(username=SIM_USER, password=SIM_PASSWORD, responses={PRODUCT_KEY: PRODUCT_BODY})
    try:
        with pytest.raises(Unreachable):
            await c.read_hook(PRODUCT)
        clock.advance(BACKOFF_CAP)
        await router.start(port=closed_port)
        assert await c.read_hook(PRODUCT) == PRODUCT_BODY
        assert c.state == ClientState(logged_in=True, backing_off_until=None, stopped=None)
        await router.stop()
        with pytest.raises(Unreachable):
            await c.read_hook(PRODUCT)
        until = c.state.backing_off_until
        assert until is not None and until - clock() <= BACKOFF_START * (1 + BACKOFF_JITTER)  # schedule restarted
    finally:
        await c.close()
        await router.stop()


async def test_login_rate_cap(product, client, clock):
    await client.read_hook(PRODUCT)
    for _ in range(LOGIN_LIMIT - 1):
        clock.advance(60)
        product.expire_all_tokens()
        await client.read_hook(PRODUCT)
    assert product.login_count == LOGIN_LIMIT
    product.expire_all_tokens()
    sent = len(product.requests)
    with pytest.raises(BackingOff):
        await client.read_hook(PRODUCT)  # the 7th login inside an hour
    assert product.login_count == LOGIN_LIMIT
    assert len(product.requests) == sent + 1  # the expired read, then no login
    clock.advance(LOGIN_WINDOW)
    assert await client.read_hook(PRODUCT) == PRODUCT_BODY
    assert product.login_count == LOGIN_LIMIT + 1


async def test_login_rate_cap_counts_failed_logins_that_reached_the_router(product, clock):
    product.fail_login_with = 99  # an answer we cannot read: parse_failed, then back-off
    c = RouterClient(router_config(product.port), clock=clock)
    start = clock()
    try:
        for _ in range(LOGIN_LIMIT):
            with pytest.raises(ParseFailed):
                await c.read_hook(PRODUCT)
            until = c.state.backing_off_until
            assert until is not None
            clock.advance(until - clock())
        assert clock() - start < LOGIN_WINDOW  # six attempts on the back-off schedule fit in the hour
        with pytest.raises(BackingOff) as info:
            await c.read_hook(PRODUCT)
        assert info.value.detail["cause"] == "login_rate"
        assert product.login_count == LOGIN_LIMIT
    finally:
        await c.close()


async def test_connection_refused_does_not_spend_a_login(closed_port, clock):
    # Nothing reached the router, so the login page was not touched: the back-off schedule alone paces these.
    c = RouterClient(router_config(closed_port), clock=clock)
    try:
        for _ in range(LOGIN_LIMIT + 2):
            with pytest.raises(Unreachable):
                await c.read_hook(PRODUCT)
            until = c.state.backing_off_until
            assert until is not None
            clock.advance(until - clock())
    finally:
        await c.close()


# --- other answers ----------------------------------------------------------------------------------------


async def test_missing_endpoint_is_parse_failed_without_backoff(fake, client):
    with pytest.raises(ParseFailed) as info:
        await client.read("detect_firmware.asp")
    assert info.value.detail["endpoint"] == "detect_firmware.asp"
    assert client.state.backing_off_until is None


async def test_unknown_error_status_is_parse_failed_and_names_no_body(product, client):
    await client.read_hook(PRODUCT)
    product.responses[PRODUCT_KEY] = '{"error_status":"99","detail":"BODY-MARKER"}'
    with pytest.raises(ParseFailed) as info:
        await client.read_hook(PRODUCT)
    assert "BODY-MARKER" not in str(info.value)


async def test_only_router_errors_escape(fake, client):
    with pytest.raises(RouterError):
        await client.read("ajax_onboarding.asp")


# --- close --------------------------------------------------------------------------------------------------


async def test_close_logs_out(product, client):
    await client.read_hook(PRODUCT)
    token = product.requests[-1].token
    await client.close()
    assert product.requests[-1].endpoint == "Logout.asp"
    assert product.requests[-1].token == token
    assert client.state.logged_in is False


async def test_close_without_a_session_sends_nothing(fake, client):
    await client.close()
    assert fake.requests == []


async def test_close_survives_an_unreachable_router(product, clock):
    c = RouterClient(router_config(product.port), clock=clock)
    await c.read_hook(PRODUCT)
    await product.stop()
    await c.close()  # best effort: no exception
    assert c.state.logged_in is False


# --- logs ---------------------------------------------------------------------------------------------------


async def test_logs_never_carry_bodies_tokens_or_credentials(product, client, caplog):
    caplog.set_level(logging.DEBUG, logger="asusrouter_mcp")
    product.responses[PRODUCT_KEY] = '{"productid":"BODY-MARKER"}'
    await client.read_hook(PRODUCT)
    product.expire_all_tokens()
    await client.read_hook(PRODUCT)
    await client.close()
    tokens = {r.token for r in product.requests if r.token}
    b64 = base64.b64encode(f"{SIM_USER}:{SIM_PASSWORD}".encode()).decode()
    text = caplog.text
    assert "appGet.cgi" in text  # it does log endpoints
    for needle in (*tokens, SIM_PASSWORD, b64, "BODY-MARKER"):
        assert needle not in text


async def test_not_configured_sends_nothing_and_spends_no_login(fake, clock):
    c = RouterClient(router_config(fake.port, problems=("ASUSROUTER_PASSWORD",)), clock=clock)
    try:
        for _ in range(LOGIN_LIMIT + 1):
            with pytest.raises(NotConfigured) as info:
                await c.read_hook(PRODUCT)
        assert info.value.detail["missing"] == ["ASUSROUTER_PASSWORD"]
    finally:
        await c.close()
    assert fake.requests == []


async def test_client_page_stub_is_not_mistaken_for_the_login_page(fake, client):
    """Newer firmware may serve ``update_clients.asp`` with no data (ASSUMPTION AR-016). Taken for the login page, it
    would back off every read, the hook that has the clients included."""
    bare = "<!DOCTYPE html><html><script>httpApi.hookGet('get_clientlist')</script></html>"
    for stub in (bare, read_fixture("hook_fallback", "update_clients.txt")):
        fake.responses["update_clients.asp"] = stub
        assert await client.read("update_clients.asp") == stub
    assert fake.login_count == 1
    fake.responses["update_clients.asp"] = (
        "<html><script>httpApi.hookGet(); top.location='/Main_Login.asp'</script></html>"
    )
    with pytest.raises(BackingOff):
        await client.read("update_clients.asp")
