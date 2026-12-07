# =============================================================================
# palatium-code-execute — one-shot Python sandbox image (ADR 0029)
# =============================================================================
# stdlib + pinned numpy/pandas. No pip at runtime (read-only rootfs).
# Build:
#   docker build -t palatium-code-execute-dev -f deploy/code-execute/Dockerfile deploy/code-execute
# Image ref avoids ``name:tag`` colon so MCP argument_policy does not treat it as a URI.
#
# syntax=docker/dockerfile:1.7

# python:3.12-slim index digest (025). Tag is a human hint only.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    LANG=C.UTF-8 \
    HOME=/work

# Pin package versions; hashes refreshed via renovate / CVE SLA (ADR 0029).
# UID 65534 is already ``nobody`` on debian/python slim — reuse it (ADR 0029 user).
RUN pip install --no-cache-dir \
      "numpy==2.1.3" \
      "pandas==2.2.3" \
    && mkdir -p /work/in /work/out \
    && chown -R 65534:65534 /work

WORKDIR /work
USER 65534:65534

# Default entry is overridden by the runner (`python /work/main.py`).
CMD ["python", "-c", "raise SystemExit('sandbox image: use runner command')"]
