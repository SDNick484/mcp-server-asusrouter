#!/bin/sh
# CI: install and run the service in a stock Alpine container. Proves the dependencies install on
# musl, the install layout and permissions, that re-running install.sh upgrades the code but keeps
# the env file, that OpenRC starts and stops the service, and that it answers MCP over HTTP.
#   docker run --rm -v "$PWD:/src:ro" python:3.12-alpine sh /src/deploy/alpine/smoke-test.sh
# Any Alpine image with apk works (the script installs python3 itself if install.sh needs it).
#
# SMOKE_ROUTER picks what the service talks to.
#   none (default)  no router configured. The status tool still answers, with `not_configured`
#                   naming the missing variables (SMOKE_EXPECT_STATUS, SMOKE_EXPECT_PROBLEMS).
#   sim             a fake router (python -m asusrouter_mcp.sim.standalone, profile SMOKE_SIM_PROFILE) on
#                   127.0.0.1 over TLS with a throwaway certificate made here; its address, login, and pin go
#                   in the env file, and the service runs the ordinary `serve --http` against it.
set -eux

SMOKE_ROUTER="${SMOKE_ROUTER:-none}"
SMOKE_SIM_PROFILE="${SMOKE_SIM_PROFILE:-healthy}"
SIM_PORT=18443
case "$SMOKE_ROUTER" in
sim)
	# What a configured server's status tool answers. The read tools will change it (plan Task 5).
	default_status=not_implemented
	default_problems=''
	;;
*)
	default_status=not_configured
	# Variables the status tool must name (space separated); env.example leaves these two unset.
	default_problems='ASUSROUTER_PASSWORD ASUSROUTER_TLS_SHA256'
	;;
esac
SMOKE_EXPECT_STATUS="${SMOKE_EXPECT_STATUS:-$default_status}"
SMOKE_EXPECT_PROBLEMS="${SMOKE_EXPECT_PROBLEMS-$default_problems}"  # set but empty: expect none

SRC_DIR="${SRC_DIR:-/src}"
NAME=mcp-server-asusrouter
USER_NAME=mcp-asusrouter
PREFIX=/opt/$NAME
ETC=/etc/$NAME
PORT=8709
MCP_URL="http://127.0.0.1:$PORT/asusrouter/mcp"

# On failure, say where as a GitHub annotation (the job log isn't always at
# hand; annotations are), with the end of the service log if there is one.
report() {
	status=$?
	if [ "$status" != 0 ]; then
		tail_log=$(tail -n 30 "/var/log/$NAME/server.log" 2>/dev/null | sed ':a;N;$!ba;s/%/%25/g;s/\n/%0A/g')
		echo "::error title=Alpine smoke test failed (exit $status)::last step: ${STEP:-?}%0A$tail_log"
	fi
}
trap report EXIT

# Where the router comes from. Called before the service starts.
start_sim() {
	STEP='sim router'
	apk add --no-cache openssl >/dev/null
	sim_dir=$(mktemp -d)
	# A throwaway certificate, made here and never committed; the service pins it as it would a router's.
	openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 2 \
		-subj /CN=router.example.com -keyout "$sim_dir/key.pem" -out "$sim_dir/cert.pem" 2>/dev/null
	pin=$(openssl x509 -in "$sim_dir/cert.pem" -noout -fingerprint -sha256 | sed 's/.*=//')
	"$PREFIX/venv/bin/python" -m asusrouter_mcp.sim.standalone --profile "$SMOKE_SIM_PROFILE" --port "$SIM_PORT" \
		--certfile "$sim_dir/cert.pem" --keyfile "$sim_dir/key.pem" --ready-file "$sim_dir/ready" \
		>"$sim_dir/router.log" 2>&1 &
	for _ in $(seq 100); do [ -s "$sim_dir/ready" ] && break; sleep 0.1; done
	if [ ! -s "$sim_dir/ready" ]; then cat "$sim_dir/router.log" >&2; return 1; fi
	# Later lines win when run.sh sources the file: these replace env.example's placeholders.
	{ cat "$sim_dir/ready"; echo "ASUSROUTER_TLS_SHA256=$pin"; } >>"$ETC/env"

	STEP='sim doctor'
	# The pin and the login, checked the way an operator would, as the service user with its env file.
	su -s /bin/sh "$USER_NAME" -c "set -a; . '$ETC/env'; set +a; '$PREFIX/venv/bin/python' -m asusrouter_mcp doctor --login"
}

STEP='install'
apk add --no-cache openrc curl >/dev/null
# Install from a private copy so a read-only /src works and pip leaves nothing behind in it.
rm -rf /tmp/src1
cp -r "$SRC_DIR" /tmp/src1
sh /tmp/src1/deploy/alpine/install.sh /tmp/src1

STEP='upgrade'
# Re-running install.sh must replace the code even though the version number hasn't changed
# (pip would otherwise keep the installed copy), and must keep the env file. Install a copy
# with a marker, then look for it.
echo 'ASUSROUTER_SYSTEM_LABEL=smoke-test-keep' >>"$ETC/env"
cksum <"$ETC/env" >/tmp/env.cksum
cp -r /tmp/src1 /tmp/src2
echo '# smoke-test upgrade marker' >>/tmp/src2/src/asusrouter_mcp/__init__.py
sh /tmp/src2/deploy/alpine/install.sh /tmp/src2
grep -q 'smoke-test upgrade marker' "$PREFIX"/venv/lib/python3*/site-packages/asusrouter_mcp/__init__.py
cksum <"$ETC/env" | cmp - /tmp/env.cksum
grep -q 'smoke-test-keep' "$ETC/env"
# Put the shipped defaults back for the rest of the run (the label does not matter, but keep it honest)
sed -i '/^ASUSROUTER_SYSTEM_LABEL=smoke-test-keep$/d' "$ETC/env"

STEP='file modes'
[ "$(stat -c '%a %U:%G' "$ETC/env")" = "640 root:$USER_NAME" ]
[ "$(stat -c '%a %U' "$PREFIX/run.sh")" = "755 root" ]
[ "$(stat -c '%a %U' "/var/lib/$NAME")" = "700 $USER_NAME" ]

case "$SMOKE_ROUTER" in
none) ;;
sim) start_sim ;;
*) echo "unknown SMOKE_ROUTER=$SMOKE_ROUTER" >&2; false ;;
esac

STEP='service start'
# OpenRC in a container: it needs to believe it has booted, and that the
# network (which the service `need`s) is provided by the host
printf 'rc_sys="docker"\nrc_provide="loopback net"\n' >>/etc/rc.conf
mkdir -p /run/openrc && touch /run/openrc/softlevel
rc-service $NAME start
for _ in $(seq 50); do curl -fsS "http://127.0.0.1:$PORT/healthz" && break; sleep 0.2; done
rc-service $NAME status

STEP='running commit'
# Installed from a checkout, so install.sh stamped its HEAD (the copy from the upgrade step, same HEAD),
# and both health routes report it: the one under the MCP path is the one a tunnel reaches.
if git -c safe.directory='*' -C "$SRC_DIR" rev-parse HEAD >/dev/null 2>&1; then
	commit=$(git -c safe.directory='*' -C "$SRC_DIR" rev-parse HEAD)
	[ "$(sed -n 1p $PREFIX/COMMIT)" = "$commit" ]
	[ "$(stat -c '%a %U' $PREFIX/COMMIT)" = "644 root" ]
	curl -fsS "http://127.0.0.1:$PORT/asusrouter/mcp/healthz" | grep -q "\"commit\": \"$commit\""
	curl -fsS "http://127.0.0.1:$PORT/healthz" | grep -q '"repo": "SDNick484/mcp-server-asusrouter"'
fi

STEP='service user'
# The process runs as the service user, not root. (busybox ps truncates user
# names to 8 characters, so ask /proc for the owner of the server's process.)
# shellcheck disable=SC2009
pid=$(ps -o pid,args | grep '[a]susrouter_mcp serve --http' | awk 'NR==1 {print $1}')
[ -n "$pid" ] && [ "$(stat -c %U "/proc/$pid")" = "$USER_NAME" ]

STEP='mcp exchange'
# initialize, tools/list, then one read-only tool call, over Streamable HTTP, the way a client would.
# Standard library only, run with the installed venv's Python.
"$PREFIX/venv/bin/python" - "$MCP_URL" "$SMOKE_EXPECT_STATUS" "$SMOKE_EXPECT_PROBLEMS" <<'PY'
import json
import sys
import urllib.request

url, expect_status, expect_problems = sys.argv[1], sys.argv[2], sys.argv[3].split()
session = None


def post(message):
    global session
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if session:
        headers["Mcp-Session-Id"] = session
    request = urllib.request.Request(url, json.dumps(message).encode(), headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        session = response.headers.get("Mcp-Session-Id") or session
        body = response.read().decode()
        kind = response.headers.get("Content-Type", "")
    if "id" not in message:
        return None
    if kind.startswith("text/event-stream"):  # the reply is the SSE event's data line
        body = next(line[5:] for line in body.splitlines() if line.startswith("data:"))
    reply = json.loads(body)
    assert "error" not in reply, reply
    return reply["result"]


info = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}})
print("initialize:", info["serverInfo"])
post({"jsonrpc": "2.0", "method": "notifications/initialized"})
names = [t["name"] for t in post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["tools"]]
print("tools/list:", ", ".join(names))
assert "asusrouter_get_status" in names, names
result = post({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
               "params": {"name": "asusrouter_get_status", "arguments": {}}})
assert not result.get("isError"), result
status = result["structuredContent"]
print("asusrouter_get_status:", json.dumps(status))
assert status["status"] == expect_status, status
for name in expect_problems:
    assert name in status.get("problems", []) and name in status.get("hint", ""), (name, status)
# Names only, never values: the placeholder address from env.example must not be echoed
assert "192.0.2.1" not in json.dumps(status), status
print("OK")
PY

STEP='service stop'
rc-service $NAME stop
cat "/var/log/$NAME/server.log"
echo "Alpine smoke test passed"
