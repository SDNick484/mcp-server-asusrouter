"""Entry point: ``mcp-server-asusrouter [serve] | doctor | sim``.

``serve`` is the default, so ``mcp-server-asusrouter`` alone runs the MCP server over stdio, and
``mcp-server-asusrouter --http`` works as well as ``mcp-server-asusrouter serve --http`` and
``serve --transport http`` (the spelling the sibling servers accept).
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import os
import sys

from . import __version__, logsafe, remote
from .config import DEFAULT_HTTP_PATH, DEFAULT_HTTP_PORT, Config, load_config
from .sim import PROFILES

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
    p_sim = sub.add_parser(
        "sim",
        parents=[common],
        help="run the server against a simulated router serving sanitised fixtures (no real router is contacted)",
    )
    p_sim.add_argument("--profile", choices=PROFILES, default="healthy", help="the fixture set to serve")
    p_sim.add_argument("--transport", choices=["stdio", "http"], help="stdio (default) or http (same as --http)")
    remote.add_http_arguments(p_sim, default_port=DEFAULT_HTTP_PORT, default_path=DEFAULT_HTTP_PATH)
    return parser


def normalize(argv: list[str]) -> list[str]:
    """No subcommand means serve: `mcp-server-asusrouter --http` is `serve --http`."""
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")):
        return ["serve", *argv]
    return list(argv)


def _serve(args: argparse.Namespace, parser: argparse.ArgumentParser, config: Config | None = None) -> int:
    if args.http and args.transport == "stdio":
        parser.error("--http and --transport stdio contradict each other")
    http = args.http or args.transport == "http"

    from . import server  # imported late: `doctor` doesn't need the server code

    if config is None:
        config = load_config()
    for name in config.problems:
        log.warning("Config: %s is missing or malformed", name)  # the name, never the value
    mcp = server.build_server(config)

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


def _sim(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """The real server, pointed at a fake router on 127.0.0.1 serving a fixture profile over plain HTTP.

    The ASUSROUTER_* connection settings are replaced (and their problems dropped); the rest of the environment
    (ASUSROUTER_SHOW_WAN_ADDRESSES, ASUSROUTER_SYSTEM_LABEL, MCP_HTTP_*) applies as it does to ``serve``. The write
    tools stay off whatever the environment says: the fake router knows no writes.
    """
    from .sim.fake_router import FakeRouter, SimThread

    sim = SimThread(FakeRouter.with_profile(args.profile))
    port = sim.start()
    base = load_config()
    config = dataclasses.replace(
        base,
        host="127.0.0.1",
        port=port,
        username=sim.router.username,
        password=sim.router.password,
        tls_sha256=None,
        enable_writes=False,
        enable_disruptive=False,
        allow_insecure_http=True,  # sim only: the fake router speaks plain HTTP on loopback
        problems=tuple(p for p in base.problems if not p.startswith("ASUSROUTER_")),
    )
    log.info("Simulated router (profile %s) on 127.0.0.1:%d", args.profile, port)
    try:
        return _serve(args, parser, config)
    finally:
        sim.stop()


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
        return _sim(args, parser)
    return _serve(args, parser)
