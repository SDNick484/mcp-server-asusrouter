"""Entry point: ``mcp-server-asusrouter [serve] | doctor | sim``.

``serve`` is the default, so ``mcp-server-asusrouter`` alone runs the MCP server over stdio, and
``mcp-server-asusrouter --http`` works as well as ``mcp-server-asusrouter serve --http`` and
``serve --transport http`` (the spelling the sibling servers accept).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

from . import __version__, logsafe, remote
from .config import DEFAULT_HTTP_PATH, DEFAULT_HTTP_PORT, load_config

log = logging.getLogger(__name__)


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _setup_logging(args: argparse.Namespace) -> None:
    """stderr only (stdout belongs to the MCP stdio transport), redacted: addresses and MACs are masked
    unless --no-redact / ASUSROUTER_LOG_UNREDACTED=1; secrets always are."""
    debug = getattr(args, "debug", False) or _flag(os.environ.get("ASUSROUTER_DEBUG"))
    unredacted = getattr(args, "no_redact", False) or _flag(os.environ.get("ASUSROUTER_LOG_UNREDACTED"))
    logsafe.setup_logging(logging.DEBUG if debug else logging.INFO, redacted=not unredacted)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcp-server-asusrouter", description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--debug", action="store_true", help="debug logging to stderr (ASUSROUTER_DEBUG=1)")
    common.add_argument(
        "--no-redact",
        action="store_true",
        help="show addresses and MACs in logs (ASUSROUTER_LOG_UNREDACTED=1); secrets always stay hidden",
    )
    sub = parser.add_subparsers(dest="cmd")
    p_serve = sub.add_parser("serve", parents=[common], help="run the MCP server (stdio by default, or HTTP)")
    p_serve.add_argument("--transport", choices=["stdio", "http"], help="stdio (default) or http (same as --http)")
    remote.add_http_arguments(p_serve, default_port=DEFAULT_HTTP_PORT, default_path=DEFAULT_HTTP_PATH)
    p_doctor = sub.add_parser(
        "doctor", parents=[common], help="check the config and the TLS pin, and with --login the login (read-only)"
    )
    p_doctor.add_argument(
        "--login", action="store_true", help="also log in with the configured credentials, then log out"
    )
    sub.add_parser("sim", parents=[common], help="serve sanitised fixtures instead of a router (not implemented yet)")
    return parser


def normalize(argv: list[str]) -> list[str]:
    """No subcommand means serve: `mcp-server-asusrouter --http` is `serve --http`."""
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")):
        return ["serve", *argv]
    return list(argv)


def _serve(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.http and args.transport == "stdio":
        parser.error("--http and --transport stdio contradict each other")
    http = args.http or args.transport == "http"

    from .server import build_server  # imported late: `doctor` and `sim` don't need the server code

    config = load_config()
    for name in config.problems:
        log.warning("Config: %s is missing or malformed", name)  # the name, never the value
    mcp = build_server(config)

    # stdio by default (the client launches us); http runs a long-lived service for an LXC behind
    # Cloudflare Access (see remote.py).
    if http:
        try:
            remote.serve_http(mcp, remote.http_config(args))
        except remote.ConfigError as exc:
            print(f"mcp-server-asusrouter: {exc}", file=sys.stderr)
            return 2
    else:
        mcp.run()
    return 0


def _doctor(args: argparse.Namespace) -> int:
    from .doctor import async_run_doctor

    return asyncio.run(async_run_doctor(load_config(), check_login=args.login, out=sys.stdout))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(normalize(sys.argv[1:] if argv is None else argv))
    _setup_logging(args)
    if args.cmd == "doctor":
        return _doctor(args)
    if args.cmd == "sim":
        print(f"mcp-server-asusrouter {args.cmd}: not implemented yet", file=sys.stderr)
        return 2
    return _serve(args, parser)
