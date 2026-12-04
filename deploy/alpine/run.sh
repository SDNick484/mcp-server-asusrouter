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
# The venv beside this script: /opt/mcp-server-asusrouter/venv after install.sh, or the release's own
# under ha-deploy's release mode, where this is /opt/mcp-server-asusrouter/current/run.sh (a link
# to the running release, hence readlink). `python -m`, not the venv's mcp-server-asusrouter script:
# that script names the interpreter by the path the venv was built at, and a release is built in
# one place and run from another.
here=$(dirname "$(readlink -f "$0")")
# MCP_SERVE_ARGS is split into words on purpose (e.g. "--debug")
# shellcheck disable=SC2086
exec "$here/venv/bin/python" -m asusrouter_mcp serve --http ${MCP_SERVE_ARGS:-}
