"""Our own router client: one session, allowlisted reads only, bounded re-login and back-off.

Why not the ``asusrouter`` library's connection object: it writes to the router on its own, probes the ping
and traceroute endpoints on connect, falls back to plain HTTP, and retries logins without bound. This client
has no write method at all (``writes.py`` adds one, in a subclass that is built only when the owner enabled writes),
never falls back, and fails closed. The library is used only to parse what this client returns (``parse.py``).

The exchange (spec section 5.2) matches the library's: ``POST login.cgi`` with the quoted body
``login_authorization=<base64 user:pass>`` and the header ``user-agent: asusrouter--DUTUtil-``; success is JSON
with ``asus_token``, sent afterwards as ``cookie: asus_token=<token>`` with the same user agent. Each read uses
the HTTP method the library uses for that endpoint (``REQUEST_METHODS``).

Every request is built only after ``allowlist.check_request`` (or ``allowlist.build_hook``) has passed it, so a
request off the allowlist raises ``NotAllowed`` before a socket is touched.

Session rules (spec section 5.4):

- One session, created lazily on the first read, logged out by ``close``.
- An expired session (JSON ``error_status`` 2 or 8, or a 200 HTML page where data was expected) gets one
  re-login and one retry. The login is single-flight: calls that find the session expired together wait for
  one login and share it.
- If that fails, or the router cannot be reached, back off: 30 s, doubling to 15 minutes, plus up to 10 %
  jitter (never past the cap). While backing off every call raises ``BackingOff`` without touching the router,
  so the cache serves stale data. A success ends the back-off.
- Bad credentials (3), captcha (10), and reset required (11) stop the client for good: every later call raises
  the same error without a request, until a restart with a new config.
- A lockout (7) waits the router's ``remaining_lock_time``; calls raise ``LockedOut`` with the seconds left.
- Login attempts that reach the router are capped at ``LOGIN_LIMIT`` in any ``LOGIN_WINDOW`` (the shared
  ``ratelimit.WindowLimit``), so no path can hammer the login page. A connection that failed before anything
  was sent (refused, or a TLS pin mismatch) does not count: the back-off schedule paces those.

Logs carry the method, endpoint, HTTP status, duration, and error code. Never a body, token, or credential.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import random
import time
import urllib.parse
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final, NamedTuple

import aiohttp

from .allowlist import READ_ENDPOINTS, build_hook, check_request
from .config import Config
from .errors import (
    BackingOff,
    CaptchaRequired,
    CredentialsRefused,
    LockedOut,
    NotAllowed,
    NotConfigured,
    ParseFailed,
    ResetRequired,
    RouterError,
    TlsMismatch,
    Unreachable,
)
from .ratelimit import WindowLimit
from .tls import base_url, make_session

log = logging.getLogger(__name__)

USER_AGENT: Final = "asusrouter--DUTUtil-"
LOGIN: Final = "login.cgi"
LOGOUT: Final = "Logout.asp"
HOOK: Final = "appGet.cgi"

# The HTTP method the library uses for each endpoint: asusrouter.modules.endpoint.get_endpoint_request_type (POST
# unless the endpoint's metadata says otherwise), as of 2.0.2. A parse-side test checks this against the library.
REQUEST_METHODS: Final[Mapping[str, str]] = MappingProxyType(
    {endpoint: "GET" if endpoint == "get_port_status.cgi" else "POST" for endpoint in sorted(READ_ENDPOINTS)}
)

# Query parameters a plain read may carry, and their allowed values. Only the port status read takes one: the
# library asks for every AiMesh node at once with node_mac=all.
READ_PARAMS: Final[Mapping[str, Mapping[str, frozenset[str]]]] = MappingProxyType(
    {"get_port_status.cgi": MappingProxyType({"node_mac": frozenset({"all"})})}
)

BACKOFF_START: Final = 30.0
BACKOFF_CAP: Final = 900.0
BACKOFF_JITTER: Final = 0.1  # up to +10 %, never past the cap
LOGIN_LIMIT: Final = 6
LOGIN_WINDOW: Final = 3600.0

# A ceiling on one answer, so a misbehaving device cannot fill a small host's memory. The largest real answer
# (update_clients.asp on a busy network) is a few hundred KB.
MAX_BODY: Final = 8 * 1024 * 1024

_EXPIRED_STATUS = frozenset({2, 8})  # authorization expired, logged out
_OK_STATUS = frozenset({0, 200})
_STOP_ERRORS: Final[Mapping[int, type[RouterError]]] = MappingProxyType(
    {3: CredentialsRefused, 10: CaptchaRequired, 11: ResetRequired}
)
_HTML_STARTS = ("<!doctype html", "<html", "<head", "<body", "<script", "<meta")


@dataclass(frozen=True)
class ClientState:
    logged_in: bool
    backing_off_until: float | None  # on the client's clock; set while backing off or locked out
    stopped: str | None  # the error code that stopped the client for good, if one did


class _Answer(NamedTuple):
    status: int
    body: str
    location: str


class _Transport(Exception):
    """Internal: the request failed below HTTP. ``reached`` is False when nothing was sent."""

    def __init__(self, error: RouterError, *, reached: bool) -> None:
        super().__init__(error.code)
        self.error = error
        self.reached = reached


class _Expired(Exception):
    """Internal: the router says this session is gone."""


def _json_object(body: str) -> dict[str, Any] | None:
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _error_status(body: str) -> tuple[int, dict[str, Any]] | None:
    """The router's ``error_status`` and the object carrying it, when the body is one of its error answers."""
    if "error_status" not in body[:4096]:
        return None
    obj = _json_object(body)
    if obj is None or "error_status" not in obj:
        return None
    try:
        return int(str(obj["error_status"]).strip()), obj
    except ValueError:
        return -1, obj


def _looks_like_login_page(body: str) -> bool:
    """A web page where data was expected: the router sending an expired session to its login page.

    No read endpoint answers with an HTML document: they answer JSON, JavaScript assignments, or XML
    (``<?xml``, ``<devicemap>``), so an HTML document here can only be the login redirect.
    """
    head = body.lstrip()[:1024].lower()
    return head.startswith(_HTML_STARTS) or (head.startswith("<") and "main_login.asp" in head)


def _is_client_list_stub(endpoint: str, body: str) -> bool:
    """The client page with no data in it, which the upstream library says newer firmware serves (it loads the list
    through a hook; asusrouter 1.21.4, ``endpoint/update_clients.py``, ``HOOK_STUB``, which 2.x dropped with the page's
    reader). Never seen on hardware.

    It may be an HTML document, and must not pass for the login page: that would back off every read, the hook that has
    the clients included. It goes to the parser, which tells it from a broken page (``ClientListStub``), and
    ``data.py`` then reads the hook (ASSUMPTION AR-016).
    """
    return endpoint == "update_clients.asp" and "httpApi.hookGet" in body and "main_login.asp" not in body.lower()


class RouterClient:
    """Reads from the router through the allowlist. No write method, by design: with writes enabled
    the context builds ``writes.WritingClient`` instead (spec section 11).

    ``session_factory``, ``clock``, and ``sleep`` are injectable for tests. The client never sleeps on a
    caller's behalf: while backing off or locked out it refuses at once, so tools can serve stale data instead
    of hanging. ``sleep`` is accepted for interface compatibility and is not used.
    """

    def __init__(
        self,
        config: Config,
        *,
        session_factory: Callable[[Config], aiohttp.ClientSession] = make_session,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._config = config
        self._session_factory = session_factory
        self._clock = clock
        self._sleep = sleep
        self._session: aiohttp.ClientSession | None = None
        self._token: str | None = None
        self._login_lock = asyncio.Lock()
        self._logins = WindowLimit(LOGIN_LIMIT, LOGIN_WINDOW, clock=clock)
        self._failures = 0
        self._backoff_until: float | None = None
        self._backoff_cause = ""
        self._lock_until: float | None = None
        self._stopped: type[RouterError] | None = None

    # -- the public surface: reads, a login check (for doctor), close, and state ---------------------------

    @property
    def state(self) -> ClientState:
        now = self._clock()
        pending = [t for t in (self._lock_until, self._backoff_until) if t is not None and t > now]
        return ClientState(
            logged_in=self._token is not None,
            backing_off_until=max(pending) if pending else None,
            stopped=self._stopped.code if self._stopped is not None else None,
        )

    async def read(self, endpoint: str, params: Mapping[str, str] | None = None) -> str:
        """The body of one allowlisted read (not ``appGet.cgi``: use ``read_hook``). Raises ``RouterError`` only."""
        payload = self._plain_read_payload(endpoint, params)
        return await self._authenticated(endpoint, payload)

    async def read_hook(self, calls: Sequence[tuple[str, str]]) -> str:
        """The body of one ``appGet.cgi`` read of these ``(function, argument)`` hook calls."""
        payload = build_hook(calls)  # refuses anything off the allowlist, and an empty list
        return await self._authenticated(HOOK, payload)

    async def login(self) -> None:
        """Make sure a session exists, logging in if needed (``doctor`` uses this). Same rules as a read."""
        self._gate()
        await self._session_token(stale=None)

    async def close(self) -> None:
        """``Logout.asp`` if logged in (best effort), then close the session."""
        async with self._login_lock:
            session, token = self._session, self._token
            self._session, self._token = None, None
            if session is None:
                return
            try:
                if token is not None and not session.closed:
                    try:
                        await self._send(session, LOGOUT, "", token)
                    except _Transport as exc:
                        log.info("Logout not confirmed: %s", exc.error.code)
                    except RouterError as exc:
                        log.info("Logout not confirmed: %s", exc.code)
            finally:
                await session.close()

    # -- building a request -------------------------------------------------------------------------------

    @staticmethod
    def _plain_read_payload(endpoint: str, params: Mapping[str, str] | None) -> str:
        check_request(endpoint)
        if endpoint in (LOGIN, LOGOUT, HOOK):
            raise NotAllowed(
                endpoint,
                message=f"Refused a read of {endpoint}: it is not a plain read endpoint. Nothing was sent.",
            )
        allowed = READ_PARAMS.get(endpoint, {})
        items = dict(params or {})
        for name, value in items.items():
            if value not in allowed.get(name, frozenset()):
                raise NotAllowed(
                    endpoint,
                    message=f"Refused a read of {endpoint}: parameter {name[:40]!r} or its value is not on the "
                    "read allowlist. Nothing was sent.",
                )
        return ";".join(f"{name}={value}" for name, value in items.items())  # the library's payload form

    def _ensure_session(self) -> aiohttp.ClientSession:
        router_problems = [p for p in self._config.problems if p.startswith("ASUSROUTER_")]
        if router_problems or not self._config.host:
            raise NotConfigured(router_problems or ["ASUSROUTER_HOST"])
        if self._session is None or self._session.closed:
            self._session = self._session_factory(self._config)
        return self._session

    @staticmethod
    def _method(endpoint: str) -> str:
        """The HTTP method for ``endpoint``. A ``KeyError`` for any other endpoint: this client cannot send there."""
        return REQUEST_METHODS[endpoint]

    async def _send(self, session: aiohttp.ClientSession, endpoint: str, payload: str, token: str | None) -> _Answer:
        """One HTTP exchange. Transport failures become ``_Transport``; HTTP answers are returned as they are."""
        method = self._method(endpoint)
        url = f"{base_url(self._config)}/{endpoint}"
        headers = {"user-agent": USER_AGENT}
        if token is not None:
            headers["cookie"] = f"asus_token={token}"
        data: str | None = None
        if method == "GET":
            if payload:
                url = f"{url}?{payload.replace(';', '&')}"
        elif payload:
            data = urllib.parse.quote(payload)  # as the library sends it
        started = time.perf_counter()
        try:
            async with session.request(method, url, data=data, headers=headers, allow_redirects=False) as resp:
                body = await self._read_body(resp, endpoint)
                answer = _Answer(resp.status, body, resp.headers.get("Location", ""))
        except aiohttp.ServerFingerprintMismatch as exc:
            # Raised in the handshake, before the request is written: nothing, credentials included, was sent.
            self._log_failure(method, endpoint, started, "tls_mismatch")
            raise _Transport(TlsMismatch(exc.got.hex()), reached=False) from None
        except aiohttp.ClientConnectorError as exc:
            self._log_failure(method, endpoint, started, "unreachable")
            raise _Transport(
                Unreachable(f"Could not connect to the router ({type(exc).__name__})."), reached=False
            ) from None
        except (aiohttp.ClientError, TimeoutError, OSError) as exc:
            self._log_failure(method, endpoint, started, "unreachable")
            raise _Transport(
                Unreachable(f"The router stopped answering ({type(exc).__name__})."), reached=True
            ) from None
        log.debug(
            "%s %s -> HTTP %s in %.0f ms", method, endpoint, answer.status, (time.perf_counter() - started) * 1000
        )
        return answer

    @staticmethod
    async def _read_body(resp: aiohttp.ClientResponse, endpoint: str) -> str:
        if resp.content_length is not None and resp.content_length > MAX_BODY:
            raise ParseFailed(endpoint, message=f"The router's answer from {endpoint} is too large to read.")
        chunks: list[bytes] = []
        size = 0
        async for chunk in resp.content.iter_chunked(64 * 1024):
            size += len(chunk)
            if size > MAX_BODY:
                raise ParseFailed(endpoint, message=f"The router's answer from {endpoint} is too large to read.")
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")

    @staticmethod
    def _log_failure(method: str, endpoint: str, started: float, code: str) -> None:
        log.warning("%s %s failed after %.0f ms: %s", method, endpoint, (time.perf_counter() - started) * 1000, code)

    # -- session, expiry, and the stop and back-off rules --------------------------------------------------

    def _gate(self) -> None:
        """Refuse at once, without touching the router, while stopped, locked out, or backing off."""
        if self._stopped is not None:
            raise self._stopped()
        now = self._clock()
        if self._lock_until is not None:
            if now < self._lock_until:
                raise LockedOut(max(1, math.ceil(self._lock_until - now)))
            self._lock_until = None
        if self._backoff_until is not None and now < self._backoff_until:
            seconds = max(1, math.ceil(self._backoff_until - now))
            err = BackingOff(seconds, message=f"Backing off after {self._backoff_cause}; next attempt in {seconds} s.")
            err.detail["cause"] = self._backoff_cause
            raise err

    def _start_backoff(self, cause: str) -> float:
        """Count one more failure and back off for the next step of the schedule; return the delay."""
        self._failures += 1
        base = BACKOFF_START * (1 << min(self._failures - 1, 10))
        delay = min(BACKOFF_CAP, base * (1 + BACKOFF_JITTER * random.random()))
        self._backoff_until = self._clock() + delay
        self._backoff_cause = cause
        log.warning("Router %s; backing off %.0f s (failure %d)", cause, delay, self._failures)
        return delay

    def _failed(self, err: RouterError) -> RouterError:
        """Start the back-off for ``err``; return it for the caller to raise."""
        self._start_backoff(err.code)
        return err

    def _succeeded(self) -> None:
        self._failures = 0
        self._backoff_until = None
        self._backoff_cause = ""

    def _access_error(self, endpoint: str, status: int, obj: Mapping[str, Any]) -> RouterError:
        """The error for a JSON ``error_status`` other than success or expiry, applying the stop and lock rules."""
        stop = _STOP_ERRORS.get(status)
        if stop is not None:
            self._stopped = stop
            self._token = None
            log.error("Router refused %s with %s; stopped until restart", endpoint, stop.code)
            return stop()
        if status == 7:
            try:
                seconds = float(obj.get("remaining_lock_time") or 0)
            except (TypeError, ValueError):
                seconds = 0.0
            if not math.isfinite(seconds) or seconds <= 0:
                seconds = BACKOFF_START  # locked, but the router did not say for how long
            self._lock_until = self._clock() + seconds
            self._token = None
            log.warning("Router locked the login out for %.0f s", seconds)
            return LockedOut(max(1, math.ceil(seconds)))
        return ParseFailed(endpoint, message=f"The router answered {endpoint} with error_status {status}.")

    async def _session_token(self, *, stale: str | None) -> str:
        """A live token: the current one, unless it is ``stale``; else one fresh login, shared by all waiters."""
        token = self._token
        if token is not None and token != stale:
            return token
        async with self._login_lock:
            token = self._token
            if token is not None and token != stale:
                return token  # another call logged in while this one waited
            self._token = None
            self._gate()  # that login may have failed and stopped or paused the client
            return await self._login()

    async def _login(self) -> str:
        session = self._ensure_session()  # NotConfigured here costs no login
        wait = self._logins.take()
        if wait > 0:
            seconds = max(1, math.ceil(wait))
            err = BackingOff(
                seconds,
                message=f"Login rate cap reached ({LOGIN_LIMIT} per hour); next login allowed in {seconds} s.",
            )
            err.detail["cause"] = "login_rate"
            raise err
        user = self._config.username or ""
        password = self._config.password or ""
        credentials = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        try:
            answer = await self._send(session, LOGIN, f"login_authorization={credentials}", None)
        except _Transport as exc:
            if not exc.reached:
                self._logins.refund()  # nothing reached the login page
            raise self._failed(exc.error) from None
        obj = _json_object(answer.body) if answer.status == 200 else None
        token = obj.get("asus_token") if obj is not None else None
        if isinstance(token, str) and token:
            self._token = token
            log.info("Logged in to the router")
            return token
        status = _error_status(answer.body) if answer.status == 200 else None
        if status is not None and (status[0] in _STOP_ERRORS or status[0] == 7):
            raise self._access_error(LOGIN, status[0], status[1])
        if status is not None:
            why = f"refused the login with error_status {status[0]}"
        elif answer.status != 200:
            why = f"answered the login with HTTP {answer.status}"
        else:
            why = "answered the login without a session token"
        raise self._failed(ParseFailed(LOGIN, message=f"The router {why}."))

    async def _authenticated(self, endpoint: str, payload: str) -> str:
        """One read with the session rules: log in if needed; on expiry, one re-login and one retry."""
        self._gate()
        token = await self._session_token(stale=None)
        try:
            body = await self._read_once(endpoint, payload, token)
        except _Expired:
            log.info("Session expired on %s; logging in again", endpoint)
            token = await self._session_token(stale=token)
            try:
                body = await self._read_once(endpoint, payload, token)
            except _Expired:
                if self._token == token:
                    self._token = None
                seconds = max(1, math.ceil(self._start_backoff("session_rejected")))
                err = BackingOff(
                    seconds, message=f"The router rejected a fresh session on {endpoint}; backing off {seconds} s."
                )
                err.detail["cause"] = "session_rejected"
                raise err from None
        self._succeeded()
        return body

    async def _read_once(self, endpoint: str, payload: str, token: str) -> str:
        session = self._ensure_session()
        try:
            answer = await self._send(session, endpoint, payload, token)
        except _Transport as exc:
            raise self._failed(exc.error) from None
        if 300 <= answer.status < 400:
            if "login" in answer.location.lower():
                raise _Expired
            raise ParseFailed(endpoint, message=f"The router redirected the read of {endpoint} (HTTP {answer.status}).")
        if answer.status != 200:
            raise ParseFailed(endpoint, message=f"The router answered {endpoint} with HTTP {answer.status}.")
        if _looks_like_login_page(answer.body) and not _is_client_list_stub(endpoint, answer.body):
            raise _Expired
        status = _error_status(answer.body)
        if status is not None:
            if status[0] in _EXPIRED_STATUS:
                raise _Expired
            if status[0] not in _OK_STATUS:
                raise self._access_error(endpoint, status[0], status[1])
        return answer.body
