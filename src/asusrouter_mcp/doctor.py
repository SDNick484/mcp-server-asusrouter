"""``mcp-server-asusrouter doctor``: check the config, the TLS pin, and (with ``--login``) the login.

Spec section 5.5. In order:

1. config: the ``ASUSROUTER_*`` variables that are missing or malformed, by name only.
2. tls: the SHA-256 fingerprint of the certificate the router presents, fetched with a bare TLS handshake that
   sends no request and no credentials, compared with ``ASUSROUTER_TLS_SHA256``. Without a pin it prints the
   line to add. With insecure HTTP allowed there is no certificate to check; that is reported as a warning.
3. login (only when asked): one login with the configured credentials through the real client (same
   allowlist, back-off, and rate cap), then a logout.

Exit code 0 only when every check that ran passed and nothing is missing from the config. Nothing here reads
router data or changes anything. Output names variables and codes, never a password or token.
"""

from __future__ import annotations

from typing import TextIO

from .client import RouterClient
from .config import Config
from .errors import RouterError
from .tls import async_fetch_fingerprint


def _groups(sha256: str) -> str:
    return ":".join(sha256[i : i + 2] for i in range(0, len(sha256), 2))


async def async_run_doctor(config: Config, *, check_login: bool, out: TextIO) -> int:
    """Run the checks, print one line per finding to ``out``, and return the exit code (0 when all pass)."""
    ok = True

    problems = [p for p in config.problems]
    if problems:
        ok = False
        print(f"Config: missing or malformed: {', '.join(problems)}", file=out)
    else:
        print("Config: OK", file=out)
    if not config.host:
        print("Stopping: ASUSROUTER_HOST is needed for every other check.", file=out)
        return 1

    pin_ok = False
    if config.allow_insecure_http:
        print(
            "TLS: WARNING: ASUSROUTER_ALLOW_INSECURE_HTTP is on, so the router is reached over plain HTTP and the "
            "password crosses the network unencrypted. No certificate to check.",
            file=out,
        )
        pin_ok = True
    else:
        try:
            presented = await async_fetch_fingerprint(config.host, config.port)
        except RouterError as exc:
            print(f"TLS: {exc.code}: {exc}", file=out)
            return 1
        print(f"TLS: the router presents SHA-256 {presented}", file=out)
        print(f"     ({_groups(presented)})", file=out)
        if config.tls_sha256 is None:
            ok = False
            print(
                "TLS: no pin is set. If this is your router (check the certificate in its web UI first), add:",
                file=out,
            )
            print(f"     ASUSROUTER_TLS_SHA256={presented}", file=out)
        elif config.tls_sha256 == presented:
            pin_ok = True
            print("TLS: matches ASUSROUTER_TLS_SHA256", file=out)
        else:
            ok = False
            print(
                f"TLS: does not match ASUSROUTER_TLS_SHA256 (pinned {config.tls_sha256}). The most likely cause is a "
                "firmware update regenerating the certificate: check the router before re-pinning.",
                file=out,
            )

    if not check_login:
        return 0 if ok else 1
    if not pin_ok:
        print("Login: skipped (no verified TLS pin, so no credentials are sent).", file=out)
        return 1
    if not (config.username and config.password):
        print("Login: skipped (ASUSROUTER_USERNAME and ASUSROUTER_PASSWORD are needed).", file=out)
        return 1

    client = RouterClient(config)
    try:
        await client.login()
    except RouterError as exc:
        print(f"Login: {exc.code}: {exc}", file=out)
        return 1
    finally:
        await client.close()
    print("Login: OK (logged out again)", file=out)
    return 0 if ok else 1
