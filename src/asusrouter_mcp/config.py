"""Settings from the environment (or an env file the service manager loads into it).

``load_config`` never raises. A missing or malformed required value goes into ``Config.problems`` as the
*variable name*, never the value, so the server can still start and every tool can answer ``not_configured``
with a hint instead of the process dying (the siblings do the same). The password is kept out of ``repr``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

DEFAULT_PORT = 8443
DEFAULT_HTTP_BIND = "127.0.0.1"
DEFAULT_HTTP_PORT = 8709
DEFAULT_HTTP_PATH = "/asusrouter/mcp"

_PIN = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Config:
    host: str | None
    username: str | None
    password: str | None = field(repr=False)
    tls_sha256: str | None  # lowercase hex, no colons
    port: int = DEFAULT_PORT
    allow_insecure_http: bool = False
    show_wan_addresses: bool = False
    system_label: str = "default"
    enable_writes: bool = False  # register the write tools and build the client's write path (spec section 11)
    enable_disruptive: bool = False  # and the ones that reboot something; does nothing without enable_writes
    http_bind: str = DEFAULT_HTTP_BIND
    http_port: int = DEFAULT_HTTP_PORT
    http_path: str = DEFAULT_HTTP_PATH
    problems: tuple[str, ...] = ()  # names of missing or malformed variables, never values


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _text(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    return value.strip() or None if value is not None else None


def _port(env: Mapping[str, str], name: str, default: int, problems: list[str]) -> int:
    raw = _text(env, name)
    if raw is None:
        return default
    try:
        port = int(raw)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        problems.append(name)
        return default
    return port


def normalise_pin(raw: str) -> str | None:
    """Lowercase hex without colons, or None when it is not a SHA-256 (64 hex digits)."""
    pin = raw.strip().replace(":", "").lower()
    return pin if _PIN.fullmatch(pin) else None


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Read the ASUSROUTER_* (and shared MCP_HTTP_*) variables. Never raises."""
    env = os.environ if env is None else env
    problems: list[str] = []

    host = _text(env, "ASUSROUTER_HOST")
    username = _text(env, "ASUSROUTER_USERNAME")
    password = env.get("ASUSROUTER_PASSWORD") or None  # not stripped: a password may start or end with a space
    insecure = _flag(env.get("ASUSROUTER_ALLOW_INSECURE_HTTP"))

    for name, value in (
        ("ASUSROUTER_HOST", host),
        ("ASUSROUTER_USERNAME", username),
        ("ASUSROUTER_PASSWORD", password),
    ):
        if value is None:
            problems.append(name)

    pin: str | None = None
    raw_pin = _text(env, "ASUSROUTER_TLS_SHA256")
    if raw_pin is not None:
        pin = normalise_pin(raw_pin)
    if pin is None and not insecure:
        problems.append("ASUSROUTER_TLS_SHA256")  # missing, or not 64 hex digits; either way the name only

    return Config(
        host=host,
        username=username,
        password=password,
        tls_sha256=pin,
        port=_port(env, "ASUSROUTER_PORT", DEFAULT_PORT, problems),
        allow_insecure_http=insecure,
        show_wan_addresses=_flag(env.get("ASUSROUTER_SHOW_WAN_ADDRESSES")),
        system_label=_text(env, "ASUSROUTER_SYSTEM_LABEL") or "default",
        enable_writes=_flag(env.get("ASUSROUTER_ENABLE_WRITES")),
        enable_disruptive=_flag(env.get("ASUSROUTER_ENABLE_DISRUPTIVE")),
        http_bind=_text(env, "MCP_HTTP_BIND") or DEFAULT_HTTP_BIND,
        http_port=_port(env, "MCP_HTTP_PORT", DEFAULT_HTTP_PORT, problems),
        http_path=_text(env, "MCP_HTTP_PATH") or DEFAULT_HTTP_PATH,
        problems=tuple(dict.fromkeys(problems)),
    )
