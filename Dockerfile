# =============================================================================
# palatium-ai — production-grade multi-stage Dockerfile
# =============================================================================
#
# Targets:
#   runtime   (default) — prod API image: venv only, no uv toolchain in final layer
#   builder             — uv + build toolchain (intermediate)
#   deps                — cached dependency layer only
#   test                — runtime + pytest (CI)
#   devtools            — runtime + uv (отладка в контейнере, НЕ для prod)
#
# NOTE:
#   • mcp_servers/ НЕ входит в этот образ. Это отдельные приложения
#     с собственным Dockerfile (mcp_servers/Dockerfile) и PYTHONPATH=/app.
#   • Корневой пакет — [project] / uv_build; lock = uv.lock (025).
#
# Build:
#   docker build -t palatium-ai:local .
#   docker build --build-arg WITH_ATTACHMENTS=1 -t palatium-ai:local .  # + minio/pypdf/python-docx
#   docker build --target test -t palatium-ai:test .
#   docker build --target devtools -t palatium-ai:devtools .
#
# syntax=docker/dockerfile:1.7

ARG PYTHON_VERSION=3.14
ARG UV_VERSION=0.9.4
ARG UVICORN_WORKERS=1
ARG APP_VERSION=0.1.0
ARG VCS_REF=unknown
ARG BUILD_DATE=unknown
ARG WITH_GRAPHITI=0
ARG WITH_ATTACHMENTS=0

# ---------------------------------------------------------------------------
# Stage: base
# ---------------------------------------------------------------------------
# Pinned by digest, not by the mutable `3.14-slim` tag (025): the tag is a moving target,
# so the code we build on could change without a pull request in this repo. The digest
# below is the multi-arch index of `python:3.14-slim` = 3.14.8-slim-trixie (2026-10-06);
# the tag stays on the line as the human-readable hint. Bumping PYTHON_VERSION without
# refreshing the digest fails the build on purpose (`manifest unknown`) — a silent
# base-image swap is the outcome this pin exists to prevent. Drift is gated by
# `scripts/ci_security.py` (base image pin check).
FROM python:${PYTHON_VERSION}-slim@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170 AS base

ARG PYTHON_VERSION
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        tini \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

# ---------------------------------------------------------------------------
# Stage: deps
# ---------------------------------------------------------------------------
FROM base AS deps

ARG UV_VERSION
ENV UV_VERSION=${UV_VERSION} \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_CACHE_DIR=/tmp/uv_cache

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "uv==${UV_VERSION}"

WORKDIR /app

# uv.lock must be in the repo and build context (not .dockerignore).
# LICENSE is required: pyproject declares `license-files = ["LICENSE"]`, and the root
# package is built in the *builder* stage — uv_build fails on a declared-but-absent
# license file, which is exactly how the image shipped without `palatium_ai` (see below).
COPY pyproject.toml uv.lock README.md LICENSE ./

# `uv lock --check` validates lock vs pyproject without rewriting; drift → fail fast.
RUN --mount=type=cache,target=/tmp/uv_cache \
    uv lock --check \
    && uv sync --frozen --no-default-groups --no-install-project

# ---------------------------------------------------------------------------
# Stage: builder
# ---------------------------------------------------------------------------
FROM deps AS builder

ARG WITH_GRAPHITI=0
ARG WITH_ATTACHMENTS=0

# Только src — mcp_servers идёт через свой Dockerfile (не часть этого образа).
COPY src ./src
# Product procedural skills (skills/procedural/**/SKILL.md): the runtime catalog scans
# this tree from the process cwd. Without it every start logged
# `skill_catalog.root_missing /app/skills/procedural` and `skill_reference` had nothing
# to serve (P5). They are product assets, so they ship in the image, not via a dev mount.
COPY skills ./skills
COPY alembic.ini ./
COPY alembic ./alembic

# Lean image = no default (dev) groups. `minio` / `neo4j` are core deps.
# Optional extras: `attachments` (OCR/parsing), `graphiti` (MEMORY_BACKEND=graphiti).
# Install only via ``uv sync --extra …`` — uv venvs do not ship ``pip`` by default
# (``/app/.venv/bin/pip`` → exit 127 broke WITH_GRAPHITI=1 builds).
#
# The import assertions below are not decoration. A failed root install used to be
# swallowed by a trailing `|| true` — the image built while shipping a venv without
# `palatium_ai`. Asserting imports converts that into a build failure (035).
# The second assertion is the composition root, not just the package: `--no-default-groups`
# drops extras and `application/bootstrap.py` imports the DOCX exporter at module level, so
# `import palatium_ai` alone missed a lean image that could not boot (ADR-0039). It cannot be
# `palatium_ai.main`: that calls `get_settings()` at import and the build has no environment.
# Pinned by tests/unit/test_dockerfile_build_contract.py.
RUN --mount=type=cache,target=/tmp/uv_cache \
    set -- --frozen --no-default-groups \
    && if [ "${WITH_ATTACHMENTS}" = "1" ]; then set -- "$@" --extra attachments; fi \
    && if [ "${WITH_GRAPHITI}" = "1" ]; then set -- "$@" --extra graphiti; fi \
    && uv sync "$@" \
    && if [ "${WITH_ATTACHMENTS}" = "1" ]; then \
         /app/.venv/bin/python -c "import PIL, pytesseract, pymupdf"; \
       fi \
    && if [ "${WITH_GRAPHITI}" = "1" ]; then \
         /app/.venv/bin/python -c "import graphiti_core"; \
       fi \
    && /app/.venv/bin/python -c "import palatium_ai; print('palatium_ai ->', palatium_ai.__file__)" \
    && /app/.venv/bin/python -c "import palatium_ai.application.bootstrap as _b; print('bootstrap ->', _b.__file__)"

# Best-effort cleanup, deliberately its own step: a stray __pycache__ must never be able to
# fail the build, and — the other half of the same bug — its `|| true` must never be able to
# hide a failed install by terminating the `&&` chain that precedes it.
RUN find /app/.venv -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true; \
    find /app/.venv -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete 2>/dev/null || true

# ---------------------------------------------------------------------------
# Stage: runtime (default)
# ---------------------------------------------------------------------------
FROM base AS runtime

ARG APP_VERSION
ARG VCS_REF
ARG BUILD_DATE
ARG UVICORN_WORKERS
ARG PYTHON_VERSION
ARG WITH_ATTACHMENTS=0

LABEL org.opencontainers.image.title="palatium-ai" \
      org.opencontainers.image.description="ZeroTrust multi-agent AI platform API" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.source="https://github.com/your-org/palatium-ai" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="palatium-ai"

ENV PATH="/app/.venv/bin:$PATH" \
    APP_HOME=/app \
    UVICORN_HOST=0.0.0.0 \
    UVICORN_PORT=8000 \
    UVICORN_WORKERS=${UVICORN_WORKERS} \
    RUN_MIGRATIONS=0 \
    TINI_SUBREAPER=1

RUN groupadd --system --gid 999 app \
    && useradd --system --uid 999 --gid app \
        --home-dir /app --shell /usr/sbin/nologin app \
    && mkdir -p /app/logs /app/tmp \
    && chown -R app:app /app \
    && if [ "${WITH_ATTACHMENTS}" = "1" ]; then \
         apt-get -o Acquire::Retries=10 update \
         && apt-get -o Acquire::Retries=10 install -y --no-install-recommends \
              tesseract-ocr \
              tesseract-ocr-eng \
              tesseract-ocr-rus \
         && rm -rf /var/lib/apt/lists/* \
         && apt-get clean \
         && test -x /usr/bin/tesseract \
         && tesseract --list-langs 2>&1 | grep -q eng \
         && tesseract --list-langs 2>&1 | grep -q rus; \
       fi

WORKDIR /app

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --from=builder --chown=app:app /app/src /app/src
# Procedural skills are read-only product assets: `skill_reference` only ever reads them.
COPY --from=builder --chown=app:app /app/skills /app/skills
COPY --from=builder --chown=app:app /app/alembic.ini /app/alembic.ini
COPY --from=builder --chown=app:app /app/alembic /app/alembic
# Build with `npm --prefix web run build` before `docker compose up --build`.
# Docker packages the same production artifact the host UI build produces.
COPY --chown=app:app web/dist /app/web/dist
# Shipped for licence compliance: the image carries MIT code, so it carries the notice
# (OCI `org.opencontainers.image.licenses` above is a label, not the licence text).
COPY --chown=app:app LICENSE /app/LICENSE
COPY --chown=app:app scripts/docker-entrypoint.sh /app/scripts/docker-entrypoint.sh

# The Compose runtime sets read_only: true; avoid rewriting permissions on the
# virtualenv on every UI-only image rebuild.
RUN sed -i 's/\r$//' /app/scripts/docker-entrypoint.sh \
    && chmod 0555 /app/scripts/docker-entrypoint.sh \
    && chmod -R a-w /app/web /app/skills /app/LICENSE \
    && chmod u+w /app/logs /app/tmp

USER app
EXPOSE 8000
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD python -c "import os,urllib.request; p=os.environ.get('UVICORN_PORT','8000'); urllib.request.urlopen(f'http://127.0.0.1:{p}/health', timeout=3)"

ENTRYPOINT ["/usr/bin/tini", "--", "sh", "/app/scripts/docker-entrypoint.sh"]
CMD ["uvicorn"]

# ---------------------------------------------------------------------------
# Stage: test
# ---------------------------------------------------------------------------
FROM builder AS test

ENV PATH="/app/.venv/bin:$PATH" \
    UV_CACHE_DIR=/tmp/uv_cache

COPY tests ./tests
COPY tox.ini ./tox.ini

RUN --mount=type=cache,target=/tmp/uv_cache \
    uv sync --frozen --group test

USER root
RUN groupadd --system --gid 999 app 2>/dev/null || true \
    && useradd --system --uid 999 --gid app --home-dir /app --shell /usr/sbin/nologin app 2>/dev/null || true \
    && chown -R app:app /app
USER app

WORKDIR /app
ENTRYPOINT []
CMD ["pytest", "-q", "--tb=short"]

# ---------------------------------------------------------------------------
# Stage: devtools
# ---------------------------------------------------------------------------
FROM builder AS devtools

ENV PATH="/app/.venv/bin:$PATH" \
    UV_CACHE_DIR=/tmp/uv_cache

USER root
RUN groupadd --system --gid 999 app 2>/dev/null || true \
    && useradd --system --uid 999 --gid app --home-dir /app --shell /bin/bash app 2>/dev/null || true \
    && chown -R app:app /app \
    && apt-get update \
    && apt-get install -y --no-install-recommends bash \
    && rm -rf /var/lib/apt/lists/*
USER app

WORKDIR /app
ENTRYPOINT []
CMD ["bash"]
