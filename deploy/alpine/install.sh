#!/bin/sh
# Install mcp-server-asusrouter as an OpenRC service on Alpine (e.g. a Proxmox LXC).
#
#   sh deploy/alpine/install.sh [SOURCE]      # SOURCE: a checkout dir or a pip spec
#
# Layout (each part owned so the service can read its settings, keep its
# credentials to itself, and change nothing else):
#   /opt/mcp-server-asusrouter/venv     the code                     root:root              0755
#   /opt/mcp-server-asusrouter/run.sh   the service command          root:root              0755
#   /opt/mcp-server-asusrouter/COMMIT   the installed commit, if any root:root              0644
#   /etc/mcp-server-asusrouter/env      router and HTTP settings,    root:mcp-asusrouter    0640
#                                         including the admin password
#   /var/lib/mcp-server-asusrouter/     the service user's home;     mcp-asusrouter         0700
#                                         v1 keeps nothing on disk
#   /var/log/mcp-server-asusrouter/     server.log                   mcp-asusrouter         0750
#   /etc/init.d/mcp-server-asusrouter   the OpenRC script
# The router's admin login is the one secret, so it lives in the env file and
# nowhere else. The service only ever reads the router, and only over the network.
# Re-running upgrades the code and keeps the env file and everything under /var/lib:
# the env file is written only when it is absent, and nothing here deletes data.
# COMMIT (the SHA installed, and this repo) is what /healthz and /asusrouter/mcp/healthz report; the
# default SOURCE is pinned to main's current commit first, so the stamp names what pip installed.
set -eu

SRC="${1:-git+https://github.com/SDNick484/mcp-server-asusrouter}"
USER_NAME=mcp-asusrouter
PREFIX=/opt/mcp-server-asusrouter
ETC=/etc/mcp-server-asusrouter
STATE=/var/lib/mcp-server-asusrouter
HERE=$(cd "$(dirname "$0")" && pwd)

[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }

# python3 and its venv module; every compiled dependency ships a musl wheel,
# so no compiler is needed.
apk add --no-cache python3 py3-pip openrc git >/dev/null

if ! id "$USER_NAME" >/dev/null 2>&1; then
	addgroup -S "$USER_NAME"
	adduser -S -D -H -h "$STATE" -s /sbin/nologin -G "$USER_NAME" "$USER_NAME"
fi

# Which commit SOURCE is, worked out before pip (commit.sh, shared with the sibling servers)
# shellcheck source=commit.sh
. "$HERE/commit.sh"
REPO=SDNick484/mcp-server-asusrouter
pinned=$(commit_source "$SRC" "$REPO")
SRC=$(printf '%s\n' "$pinned" | sed -n 1p)
COMMIT=$(printf '%s\n' "$pinned" | sed -n 2p)

python3 -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --upgrade pip
"$PREFIX/venv/bin/pip" install --quiet --upgrade "$SRC"
# Every commit carries the same version number, so pip calls an installed copy "already satisfied"
# and keeps it: re-running this script would upgrade nothing. Reinstall the package itself (not its
# dependencies) so it always gets the code from SOURCE.
"$PREFIX/venv/bin/pip" install --quiet --force-reinstall --no-deps "$SRC"
# Only now that pip succeeded (set -e stops before this otherwise), so COMMIT never names code that isn't installed
write_commit "$PREFIX" "$COMMIT" "$REPO"
install -m 0755 "$HERE/run.sh" "$PREFIX/run.sh"

install -d -m 0750 -o root -g "$USER_NAME" "$ETC"
# Never overwrite: this file holds the router's address, admin login, and TLS pin.
[ -e "$ETC/env" ] || install -m 0640 -o root -g "$USER_NAME" "$HERE/env.example" "$ETC/env"
install -d -m 0700 -o "$USER_NAME" -g "$USER_NAME" "$STATE"
install -d -m 0750 -o "$USER_NAME" -g "$USER_NAME" /var/log/mcp-server-asusrouter
install -m 0755 "$HERE/mcp-server-asusrouter.initd" /etc/init.d/mcp-server-asusrouter

AS_SERVICE="su -s /bin/sh $USER_NAME -c"
echo "Installed $("$PREFIX/venv/bin/mcp-server-asusrouter" --version)."
echo "Next: set the router's address, admin login, and TLS pin in $ETC/env, check, then start:"
echo "  vim $ETC/env"
# doctor reads its settings from the environment, so load the env file the way run.sh does
echo "  $AS_SERVICE 'set -a; . $ETC/env; set +a; $PREFIX/venv/bin/python -m asusrouter_mcp doctor'"
echo "  rc-update add mcp-server-asusrouter default && rc-service mcp-server-asusrouter start"
