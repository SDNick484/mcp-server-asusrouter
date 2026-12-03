#!/bin/sh
# What the OpenRC service runs (as user mcp-asusrouter). Loads the environment
# file, then replaces itself with the server, so supervise-daemon watches the
# server process itself. Run it by hand to see exactly what the service does:
#   su -s /bin/sh mcp-asusrouter -c /opt/mcp-server-asusrouter/run.sh
set -eu
ENV_FILE="${MCP_ASUSROUTER_ENV:-/etc/mcp-server-asusrouter/env}"
if [ -r "$ENV_FILE" ]; then
	set -a  # export every variable the file sets
	# shellcheck disable=SC1090
	. "$ENV_FILE"
	set +a
fi
# MCP_SERVE_ARGS is split into words on purpose (e.g. "--debug")
# shellcheck disable=SC2086
exec /opt/mcp-server-asusrouter/venv/bin/mcp-server-asusrouter serve --http ${MCP_SERVE_ARGS:-}
