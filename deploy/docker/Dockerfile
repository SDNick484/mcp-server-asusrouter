# Optional: the MCP server as a non-root container. The primary deploy is deploy/alpine/ (OpenRC).
#   docker build -f deploy/docker/Dockerfile -t mcp-server-asusrouter .
#   docker run -d --name asusrouter -p 127.0.0.1:8709:8709 --env-file asusrouter.env -e MCP_HTTP_BIND=0.0.0.0 \
#     -e MCP_PUBLIC_HOSTS=... -e CF_ACCESS_TEAM_DOMAIN=... -e CF_ACCESS_AUD=... mcp-server-asusrouter
#   docker run --rm --env-file asusrouter.env mcp-server-asusrouter doctor     # prints the TLS pin to set
# asusrouter.env holds the ASUSROUTER_* settings as plain KEY=value lines (docker does not strip quotes).
# Binding 0.0.0.0 inside the container requires the Cloudflare Access settings (remote.py refuses otherwise).
# v1 keeps nothing on disk (deploy/alpine/install.sh says the same of /var/lib), so there is no volume.
# The container needs outbound HTTPS to the router (ASUSROUTER_PORT, 8443 by default), and nothing else.
FROM python:3.12-alpine AS builder
WORKDIR /build
COPY . .
RUN pip wheel --no-cache-dir --wheel-dir=/wheels .

FROM python:3.12-alpine
RUN addgroup -S mcp && adduser -S -G mcp -u 10001 mcp
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels
USER 10001
WORKDIR /home/mcp
EXPOSE 8709
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1:8709/healthz || exit 1
ENTRYPOINT ["mcp-server-asusrouter"]
CMD ["serve", "--http"]
