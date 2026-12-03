"""The router session's transport: HTTPS pinned to one certificate fingerprint, or plain HTTP only when allowed.

Spec section 5.5. ``make_session`` builds the one ``aiohttp.ClientSession`` the client uses, with
``aiohttp.Fingerprint``: the SHA-256 of the router's leaf certificate is checked in the handshake, before any
request (and so before any credential) is written. A router's certificate is self-signed, so the chain and the
hostname are not checked; the pin is the whole check. There is no HTTP fallback and no upgrade dance: plain
HTTP is used only with ``ASUSROUTER_ALLOW_INSECURE_HTTP=true``.

``async_fetch_fingerprint`` is for ``doctor``: it completes a TLS handshake, reads the presented leaf
certificate, and closes. It sends no HTTP request and no credentials.
"""

from __future__ import annotations

import asyncio
import hashlib
import ssl

import aiohttp

from .config import Config
from .errors import NotConfigured, Unreachable

# The router answers in well under a second (spec section 4); a stalled request should fail, not hang a tool.
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15, sock_connect=5)


def base_url(config: Config) -> str:
    """``https://host:port`` (or ``http://`` when insecure HTTP is allowed). IPv6 literals get brackets."""
    host = config.host or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    scheme = "http" if config.allow_insecure_http else "https"
    return f"{scheme}://{host}:{config.port}"


def make_session(config: Config) -> aiohttp.ClientSession:
    """The router session: fingerprint-pinned HTTPS, or plain HTTP only when ``allow_insecure_http``.

    Raises ``NotConfigured`` for HTTPS without a pin rather than ever connecting unpinned. Cookies the router
    sets are ignored (``DummyCookieJar``): the client sends its token explicitly, as the library does.
    """
    if config.allow_insecure_http:
        connector = aiohttp.TCPConnector()
    else:
        if not config.tls_sha256:
            raise NotConfigured(["ASUSROUTER_TLS_SHA256"])
        connector = aiohttp.TCPConnector(ssl=aiohttp.Fingerprint(bytes.fromhex(config.tls_sha256)))
    return aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar(), timeout=REQUEST_TIMEOUT)


def _unverified_context() -> ssl.SSLContext:
    # Only to read the certificate the router presents; nothing is sent over this connection.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def async_fetch_fingerprint(host: str, port: int, timeout: float = 5.0) -> str:
    """Lowercase hex SHA-256 of the leaf certificate ``host:port`` presents. Sends no HTTP request.

    Raises ``Unreachable`` when nothing answers, the handshake fails (for example a plain HTTP server), or it
    takes longer than ``timeout`` seconds.
    """
    writer: asyncio.StreamWriter | None = None
    try:
        async with asyncio.timeout(timeout):
            _, writer = await asyncio.open_connection(host, port, ssl=_unverified_context(), server_hostname=host)
            ssl_object = writer.get_extra_info("ssl_object")
            der = ssl_object.getpeercert(binary_form=True) if ssl_object is not None else None
    except (OSError, TimeoutError, ssl.SSLError) as exc:
        raise Unreachable(
            f"Could not complete a TLS handshake with the router on port {port} ({type(exc).__name__})."
        ) from None
    finally:
        if writer is not None:
            writer.close()
            try:
                async with asyncio.timeout(1):
                    await writer.wait_closed()
            except (OSError, TimeoutError, ssl.SSLError):
                pass
    if not der:
        raise Unreachable(f"The router on port {port} presented no TLS certificate.")
    return hashlib.sha256(der).hexdigest()
