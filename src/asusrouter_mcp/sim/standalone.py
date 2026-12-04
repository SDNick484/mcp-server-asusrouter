"""The fake router on its own, over TLS: what ``deploy/alpine/smoke-test.sh`` (``SMOKE_ROUTER=sim``) runs.

    python -m asusrouter_mcp.sim.standalone --profile healthy --port 18443 \\
        --certfile cert.pem --keyfile key.pem --ready-file ready.env

It serves a fixture profile on 127.0.0.1 with the given certificate (a throwaway one, made at test time), so the
installed service reaches it the ordinary way: ``serve --http`` with a TLS pin, exactly as it reaches a router.
There is no plain HTTP mode. Once listening it writes ``ready-file``: the ``ASUSROUTER_HOST``, ``ASUSROUTER_PORT``,
``ASUSROUTER_USERNAME``, and ``ASUSROUTER_PASSWORD`` lines for the service's env file (the pin comes from the
certificate). It runs until SIGTERM or SIGINT. Not a CLI subcommand: a test fixture for the deployment smoke test.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import signal
import ssl
import sys
from pathlib import Path

from . import PROFILES
from .fake_router import FakeRouter

HOST = "127.0.0.1"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m asusrouter_mcp.sim.standalone", description=__doc__.split("\n")[0])
    parser.add_argument("--profile", choices=PROFILES, default="healthy")
    parser.add_argument("--port", type=int, required=True, help="the port to listen on (0: any free one)")
    parser.add_argument("--certfile", required=True, help="PEM certificate the router presents")
    parser.add_argument("--keyfile", required=True, help="PEM private key for it")
    parser.add_argument("--ready-file", required=True, type=Path, help="written once listening: env lines")
    return parser


async def _serve(args: argparse.Namespace, context: ssl.SSLContext) -> None:
    router = FakeRouter.with_profile(args.profile)
    port = await router.start(ssl_context=context, port=args.port)
    lines = {
        "ASUSROUTER_HOST": HOST,
        "ASUSROUTER_PORT": str(port),
        "ASUSROUTER_USERNAME": router.username,
        "ASUSROUTER_PASSWORD": router.password,
    }
    partial = args.ready_file.with_name(args.ready_file.name + ".tmp")
    partial.write_text("".join(f"{k}={v}\n" for k, v in lines.items()), encoding="utf-8")
    os.replace(partial, args.ready_file)  # whole or absent: a reader never sees half of it
    print(f"Simulated router (profile {args.profile}) on {HOST}:{port} over TLS", file=sys.stderr, flush=True)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):  # Windows has no signal handlers on the loop
            loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        await router.stop()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(args.certfile, args.keyfile)
    asyncio.run(_serve(args, context))
    return 0


if __name__ == "__main__":
    sys.exit(main())
