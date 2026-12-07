# =============================================================================
# MCP stub / gateway servers — FastMCP Streamable HTTP
# =============================================================================
#
# EDMS adapter entrypoint (from repo root):
#   docker build -f mcp_servers/Dockerfile \
#     --build-arg MCP_NAME=edms --build-arg MCP_MODULE=mcp_servers.edms.edms_mcp_server \
#     --build-arg MCP_PORT=8080 -t palatium-mcp-edms:local .
#
# Gateway (optional profile mcp-gateway → MCP_UPSTREAM_URL=http://mcp-edms:8080):
#   docker build -f mcp_servers/Dockerfile \
#     --build-arg MCP_NAME=gateway --build-arg MCP_MODULE=mcp_servers.gateway.gateway_mcp_server \
#     --build-arg MCP_PORT=8090 -t palatium-mcp-gateway:local .
#
# Prefer Compose: docker-compose.yml (profile docker-mcp / mcp-gateway).
#
# syntax=docker/dockerfile:1.7

ARG PYTHON_VERSION=3.14

# Pinned by digest (025) — same index as the root Dockerfile: `python:3.14-slim` =
# 3.14.8-slim-trixie (2026-10-06). Bumping PYTHON_VERSION without refreshing the digest
# fails the build rather than silently rebuilding on a different base image.
FROM python:${PYTHON_VERSION}-slim@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170 AS runtime

ARG MCP_NAME=edms
ARG MCP_MODULE=mcp_servers.edms.edms_mcp_server
ARG MCP_PORT=8080

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MCP_NAME=${MCP_NAME} \
    MCP_MODULE=${MCP_MODULE} \
    MCP_PORT=${MCP_PORT} \
    PYTHONPATH=/app/src:/app

LABEL org.opencontainers.image.title="palatium-mcp-${MCP_NAME}" \
      org.opencontainers.image.description="Palatium AI MCP adapter/gateway (${MCP_NAME})" \
      org.opencontainers.image.licenses="MIT"

WORKDIR /app

# Pin exact versions — mirror root uv.lock / pyproject extras.
#
# This `pip install` is the declaration of record for the image: `scripts/check_declared_deps.py`
# parses it and fails when a module-level import is not pinned, when a pin is neither imported
# nor recorded as runtime-only, or when a feature (JWTVerifier → pyjwt) loses its pin.
#
# Required by stubs / edms_adapter (do not assume transitive pulls):
#   - fastmcp            : FastMCP, JWTVerifier, FastMCPProxy, ProxyClient
#   - fastapi            : Header, HTTPException, status (mcp_stub_auth)
#   - uvicorn[standard]  : CMD entrypoint
#   - pyjwt              : JWTVerifier (fastmcp.server.auth.providers.jwt)
#   - httpx              : EdmsTransport (fastmcp 4.1.3 does NOT declare httpx)
#
# Transitive (installed automatically):
#   - mcp       (from fastmcp)
#   - starlette (from fastapi)
#   - pydantic  (from fastapi; needed by external_schemas / platform_schemas)
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tini \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir \
        "fastmcp==4.1.3" \
        "fastapi==0.141.1" \
        "uvicorn[standard]==0.53.0" \
        "pyjwt==2.15.0" \
        "httpx==0.28.1" \
    && groupadd --system --gid 999 mcp \
    && useradd --system --uid 999 --gid mcp \
        --home-dir /app --shell /usr/sbin/nologin mcp

# Package layout mirrors the repo (and dev-up): `mcp_servers` is imported as
# a package, sibling imports are absolute (`from mcp_servers.mcp_stub_runtime
# import ...`), and `/app` stays free of a top-level `platform/` dir that
# would shadow the stdlib module.
COPY --chown=mcp:mcp mcp_servers/*.py /app/mcp_servers/
COPY --chown=mcp:mcp mcp_servers/${MCP_NAME}/ /app/mcp_servers/${MCP_NAME}/

# Domain SoT for lean MCP images — only modules the adapters import.
# Other files in domain/mcp/ (models, tool_policy, api_redaction, …) stay out.
# `scripts/check_declared_deps.py` fails if an adapter imports a palatium_ai module that
# has no COPY line below (this subset is not covered by pyproject.toml).
COPY --chown=mcp:mcp src/palatium_ai/__init__.py /app/src/palatium_ai/__init__.py
COPY --chown=mcp:mcp src/palatium_ai/domain/__init__.py /app/src/palatium_ai/domain/__init__.py
COPY --chown=mcp:mcp src/palatium_ai/domain/mcp/__init__.py /app/src/palatium_ai/domain/mcp/__init__.py
COPY --chown=mcp:mcp src/palatium_ai/domain/mcp/external_schemas.py \
    /app/src/palatium_ai/domain/mcp/external_schemas.py
COPY --chown=mcp:mcp src/palatium_ai/domain/mcp/platform_schemas.py \
    /app/src/palatium_ai/domain/mcp/platform_schemas.py
# Closed RU lexicon for tool description binding (server.py).
COPY --chown=mcp:mcp src/palatium_ai/domain/mcp/edms_lexicon.py \
    /app/src/palatium_ai/domain/mcp/edms_lexicon.py
# Lean eval case table for edms://playbook (no tool_policy / domain.types).
COPY --chown=mcp:mcp src/palatium_ai/domain/mcp/edms_eval_cases.py \
    /app/src/palatium_ai/domain/mcp/edms_eval_cases.py

USER mcp

EXPOSE 8080 8081 8082 8090 8091

# Health check: single-quoted shell string so inner double quotes need no escape.
HEALTHCHECK --interval=20s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c 'import os,urllib.request; p=os.environ.get("MCP_PORT","8080"); urllib.request.urlopen(f"http://127.0.0.1:{p}/health", timeout=2)'

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["sh", "-c", "exec uvicorn ${MCP_MODULE}:app --host 0.0.0.0 --port ${MCP_PORT}"]