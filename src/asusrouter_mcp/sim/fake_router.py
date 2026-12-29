"""A programmable stand-in for a stock ASUSWRT router's web API, served by aiohttp on 127.0.0.1.

It speaks the exchange ``client.py`` speaks (spec section 5.2): ``POST login.cgi`` with a quoted
``login_authorization=<base64 user:pass>`` body answers ``{"asus_token": ...}`` or a JSON ``error_status``;
every other endpoint wants ``cookie: asus_token=<token>`` and answers the canned body the test supplied.
An expired or unknown token gets ``{"error_status":"2"}`` (``expired_mode="json"``) or, as some firmware
does, a 200 HTML page that sends the browser to the login page (``expired_mode="html"``).

Canned answers live in ``responses``, keyed by the endpoint plus the decoded request payload when there is
one, falling back to the bare endpoint::

    "appGet.cgi?hook=nvram_get(productid);cpu_usage(appobj)"   # one exact hook request
    "get_port_status.cgi?node_mac=all"
    "update_clients.asp"                                       # any request to this endpoint

A missing answer is a 404. Every request is recorded in ``requests``, the login included, so a test can
check what was sent, in what order, and that nothing was sent at all.

``FakeRouter.with_profile("stale_node")`` answers every source in ``data.SOURCES`` with that fixture set
(``profile_responses``), keyed by the exact request the server sends for it. ``serve_in_thread`` runs one on its
own event loop for the ``sim`` command, where the server runs on another.

The fake knows nothing about writes: it has no handler for any write endpoint, and a request to one would
be a 404 like any other unknown path. The client refuses such a request before a socket is touched anyway.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import secrets
import ssl
import threading
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Any, Literal

from aiohttp import web

from . import PROFILES

USER_AGENT = "asusrouter--DUTUtil-"

# The fixture file holding each source's answer (data.SOURCES names the sources). A profile without the file does not
# answer that source: only hook_fallback has hook_clients.json, because the captures hold no answer from that hook.
FIXTURE_FILES: Mapping[str, str] = {
    "onboarding": "onboarding.txt",
    "update_clients": "update_clients.txt",
    "hook_clients": "hook_clients.json",
    "port_status": "port_status.json",
    "firmware": "firmware.txt",
    "devicemap": "devicemap.xml",
    "hook_main": "hook_main.json",
    "hook_identity": "hook_identity.json",
    "hook_wan": "hook_wan.json",
    "hook_wlan": "hook_wlan.json",
}


_NOT_IN: Mapping[str, tuple[str, ...]] = {"hook_clients": ("healthy", "stale_node")}


def read_profile_file(profile: str, name: str) -> str:
    """One fixture file of a profile, as text (a leading byte order mark kept: the router sends one too)."""
    if profile not in PROFILES:
        raise ValueError(f"unknown sim profile {profile!r}; choose from {', '.join(PROFILES)}")
    return files(__package__).joinpath("fixtures", profile, name).read_text(encoding="utf-8")


def profile_responses(profile: str, sources: Mapping[str, str] | None = None) -> dict[str, str]:
    """``FakeRouter.responses`` answering every source the profile has a fixture for; ``sources`` replaces or adds
    single answers by source name (``{"hook_wlan": crafted}``), for tests of what the fixtures do not show."""
    from ..allowlist import build_hook
    from ..data import SOURCES  # late: the client's own tests use the fake without the parsers and library

    unknown = set(sources or {}) - set(FIXTURE_FILES)
    if unknown:
        choices = ", ".join(sorted(FIXTURE_FILES))
        raise ValueError(f"unknown source(s) {', '.join(sorted(unknown))}; choose from {choices}")
    texts = {
        name: read_profile_file(profile, file)
        for name, file in FIXTURE_FILES.items()
        if profile not in _NOT_IN.get(name, ())
    }
    texts.update(sources or {})
    responses: dict[str, str] = {}
    for name, source in SOURCES.items():
        if name not in texts:
            continue
        if isinstance(source.request, tuple):
            key = f"{source.endpoint}?{build_hook(source.request)}"
        elif source.request:
            key = f"{source.endpoint}?" + "&".join(f"{k}={v}" for k, v in source.request.items())
        else:
            key = source.endpoint
        responses[key] = texts[name]
    return responses


# What some firmware answers an expired session with: a 200 HTML page that redirects to the login page.
LOGIN_PAGE_HTML = (
    "<html>\n<head>\n<script>\ntop.location.href='/Main_Login.asp';\n</script>\n</head>\n<body></body>\n</html>\n"
)


@dataclass(frozen=True)
class FakeRequest:
    """One request as the fake router saw it. ``payload`` is the URL-decoded body (POST) or query (GET)."""

    method: str
    endpoint: str
    payload: str
    headers: dict[str, str] = field(compare=False)

    @property
    def token(self) -> str | None:
        """The ``asus_token`` the request carried in its cookie header, if any."""
        for part in self.headers.get("cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "asus_token":
                return value
        return None


def _error(code: int, **extra: object) -> web.Response:
    return web.json_response({"error_status": str(code), **extra})


class FakeRouter:
    """The knobs are plain attributes; change them between requests to script a test.

    - ``username``, ``password``: the credentials ``login.cgi`` accepts (anything else answers error 3).
    - ``responses``: canned bodies, keyed as the module docstring says.
    - ``fail_login_with``: answer every login with this ``error_status`` (7 adds ``remaining_lock_time``).
    - ``lock_seconds``: the ``remaining_lock_time`` sent with error 7.
    - ``expire_token_after``: a token is good for this many authenticated requests, then it is expired.
    - ``expired_mode``: how an expired token is answered, ``"json"`` (error_status 2) or ``"html"``.
    """

    def __init__(
        self,
        *,
        username: str = "admin",
        password: str = "sim-password",
        responses: dict[str, str] | None = None,
        fail_login_with: int | None = None,
        lock_seconds: int = 0,
        expire_token_after: int | None = None,
        expired_mode: Literal["json", "html"] = "json",
    ) -> None:
        self.username = username
        self.password = password
        self.responses: dict[str, str] = dict(responses or {})
        self.fail_login_with = fail_login_with
        self.lock_seconds = lock_seconds
        self.expire_token_after = expire_token_after
        self.expired_mode: Literal["json", "html"] = expired_mode
        self.requests: list[FakeRequest] = []
        self._tokens: dict[str, int] = {}  # live token -> authenticated requests made with it
        self._runner: web.AppRunner | None = None
        self.port: int | None = None

    @classmethod
    def with_profile(cls, profile: str, *, sources: Mapping[str, str] | None = None, **knobs: Any) -> FakeRouter:
        """A fake router answering every source with a fixture profile (one of ``PROFILES``)."""
        return cls(responses=profile_responses(profile, sources), **knobs)

    # -- what a test reads -------------------------------------------------------------------------------

    @property
    def login_count(self) -> int:
        return sum(1 for r in self.requests if r.endpoint == "login.cgi")

    @property
    def endpoints(self) -> list[str]:
        return [r.endpoint for r in self.requests]

    def expire_all_tokens(self) -> None:
        """Every token issued so far is now expired, as when the router drops its sessions."""
        self._tokens.clear()

    # -- serving -----------------------------------------------------------------------------------------

    def make_app(self) -> web.Application:
        app = web.Application()
        app.router.add_route("*", "/{endpoint}", self._handle)
        return app

    async def start(self, *, ssl_context: ssl.SSLContext | None = None, port: int = 0) -> int:
        """Serve on 127.0.0.1 (HTTPS when ``ssl_context`` is given); return the port."""
        runner = web.AppRunner(self.make_app(), access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", port, ssl_context=ssl_context)
        await site.start()
        self._runner = runner
        self.port = int(runner.addresses[0][1])
        return self.port

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # -- the router --------------------------------------------------------------------------------------

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        endpoint = request.match_info["endpoint"]
        if request.method == "POST":
            payload = urllib.parse.unquote(await request.text())
        else:
            payload = urllib.parse.unquote(request.query_string)
        seen = FakeRequest(request.method, endpoint, payload, {k.lower(): v for k, v in request.headers.items()})
        self.requests.append(seen)

        if endpoint == "login.cgi":
            return self._login(seen)
        if endpoint == "Logout.asp":
            if seen.token is not None:
                self._tokens.pop(seen.token, None)
            return _error(8)  # what the router answers a logout with; the library treats it as success

        if not self._authenticated(seen.token):
            if self.expired_mode == "html":
                return web.Response(text=LOGIN_PAGE_HTML, content_type="text/html")
            return _error(2)

        body = self.responses.get(f"{endpoint}?{payload}") if payload else None
        if body is None:
            body = self.responses.get(endpoint)
        if body is None:
            return web.Response(status=404, text="Not Found")
        return web.Response(text=body, content_type="text/html")  # the router labels JSON and JS as text/html

    def _login(self, seen: FakeRequest) -> web.Response:
        if seen.method != "POST" or seen.headers.get("user-agent") != USER_AGENT:
            return _error(3)
        if self.fail_login_with is not None:
            if self.fail_login_with == 7:
                return _error(7, remaining_lock_time=str(self.lock_seconds))
            return _error(self.fail_login_with)
        name, _, value = seen.payload.partition("=")
        try:
            user, _, password = base64.b64decode(value, validate=True).decode().partition(":")
        except (binascii.Error, UnicodeDecodeError):
            return _error(3)
        if name != "login_authorization" or (user, password) != (self.username, self.password):
            return _error(3)
        token = secrets.token_hex(16)
        self._tokens[token] = 0
        return web.Response(text=json.dumps({"asus_token": token}), content_type="text/html")

    def _authenticated(self, token: str | None) -> bool:
        if token is None or token not in self._tokens:
            return False
        used = self._tokens[token] + 1
        if self.expire_token_after is not None and used > self.expire_token_after:
            del self._tokens[token]
            return False
        self._tokens[token] = used
        return True


class SimThread:
    """A fake router served on its own event loop in a daemon thread (the ``sim`` command's router).

    The MCP server runs its own loop (stdio or uvicorn), so the router gets a thread of its own rather than
    sharing it. ``start`` returns the port; ``stop`` shuts the router down and ends the thread.
    """

    def __init__(self, router: FakeRouter) -> None:
        self.router = router
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="sim-router", daemon=True)
        self._started = threading.Event()
        self._error: BaseException | None = None

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self.router.start())
        except BaseException as exc:  # reported to start(), in the caller's thread
            self._error = exc
            self._started.set()
            return
        self._started.set()
        self._loop.run_forever()
        self._loop.run_until_complete(self.router.stop())
        self._loop.close()

    def start(self, timeout: float = 10.0) -> int:
        self._thread.start()
        if not self._started.wait(timeout):
            raise RuntimeError("the simulated router did not start")
        if self._error is not None:
            raise RuntimeError("the simulated router could not start") from self._error
        assert self.router.port is not None
        return self.router.port

    def stop(self, timeout: float = 10.0) -> None:
        if self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout)
