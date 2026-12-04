# mcp-server-asusrouter

A read-only MCP server for a stock ASUSWRT router and its AiMesh nodes.

Status: scaffold. The package, CI, and guardrails are in place; the six tools (status, clients, topology, WAN,
Wi-Fi, firmware) are being built. See `docs/specs/2026-12-02-asusrouter-mcp-design.md` for the design and
`CONTRIBUTING.md` for how to work on it. The full README arrives with the tools.

## Deployed on every merge (optional)

`deploy/app.toml` is the manifest for [ha-deploy](https://github.com/SDNick484/ha-deploy)'s release
mode, which deploys every merge to `main` whose checks passed and puts the previous release back if
the new one does not come up reporting its commit on `/healthz`. It builds each commit as an
unprivileged user with `deploy/release/build.sh` (a venv and `run.sh`, nothing else), installs it as
`/opt/mcp-server-asusrouter/releases/<sha>`, and points `/opt/mcp-server-asusrouter/current` at it. The
OpenRC script uses `current` when it exists and the plain install otherwise, so one host can move
from `install.sh` to release mode without a reinstall: the settings in
`/etc/mcp-server-asusrouter/env` are never touched. On the deploy host, once:

```sh
# as root, after `sh deploy/alpine/install.sh` has been run at some point (user, settings, service)
vim /etc/ha-deploy/projects.conf      # this server's line: mode=release repo=... user=mcp-asusrouter health=...
rc-service ha-deploy reload
su -s /bin/sh deploy -c 'git -C /srv/mcp/mcp-server-asusrouter pull --ff-only'
su -s /bin/sh deploy -c 'ha-deploy adopt mcp-asusrouter --sha "$(git -C /srv/mcp/mcp-server-asusrouter rev-parse HEAD)"'
rc-update add mcp-server-asusrouter default
```

The CI `release` job (`deploy/release/rehearse.sh`) runs that adoption with the real deployer in an
`alpine:3.24` container, then a deploy of a second commit, and a deploy of a commit that cannot start,
which must end with the previous release running again.

## In a container (optional)

The primary deploy is `deploy/alpine/` (an OpenRC service). `deploy/docker/Dockerfile` builds a non-root image
(user 10001) instead. v1 keeps nothing on disk, so there is no volume. Put the `ASUSROUTER_*` settings in a file of
plain `KEY=value` lines (docker does not strip quotes; `deploy/alpine/env.example` lists them):

```sh
docker build -f deploy/docker/Dockerfile -t mcp-server-asusrouter .
docker run --rm --env-file asusrouter.env mcp-server-asusrouter doctor     # prints the router's TLS pin
docker run -d --name asusrouter -p 127.0.0.1:8709:8709 --env-file asusrouter.env \
  -e MCP_HTTP_BIND=0.0.0.0 -e MCP_PUBLIC_HOSTS=mcp.example.com \
  -e CF_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com -e CF_ACCESS_AUD=<aud tag> \
  mcp-server-asusrouter
```

Inside the container the server has to listen on `0.0.0.0`, which it refuses without the Access settings. The
container needs outbound HTTPS to the router (`ASUSROUTER_PORT`, 8443 by default) and nothing else. CI builds the
image and checks that it runs as non-root and that `serve --http` answers `/healthz`
(`deploy/docker/smoke-test.sh`).
