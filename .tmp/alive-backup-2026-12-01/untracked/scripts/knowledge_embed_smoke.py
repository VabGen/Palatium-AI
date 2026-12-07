"""Smoke local knowledge TEI: /health + OpenAI-compatible embed len==1536.

Usage:
  uv run python scripts/knowledge_embed_smoke.py
  uv run python scripts/knowledge_embed_smoke.py --base-url http://127.0.0.1:8085

Expects ``docker compose --profile embeddings-local`` service
``knowledge-embeddings`` (Infinity + gte-Qwen2-1.5B-instruct, served as
text-embedding-3-small). Does not touch memory/qwen @4096.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import urllib.error
import urllib.request

from pathlib import Path

_HEALTH_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    OSError,
    http.client.HTTPException,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_ENV = _REPO_ROOT / "env" / ".env"
_EXPECTED_DIM = 1536
_DEFAULT_MODEL = "text-embedding-3-small"


def _env_get(path: Path, key: str) -> str | None:
    if not path.is_file():
        return None
    prefix = f"{key}="
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("#") or not line.startswith(prefix):
            continue
        value = line[len(prefix) :].strip().strip('"').strip("'")
        return value or None
    return None


def _resolve_base_url(cli: str | None, env_file: Path) -> str:
    if cli:
        return cli.rstrip("/")
    from_env = os.environ.get("OPENAI_EMBEDDING_BASE_URL")
    if from_env:
        return from_env.rstrip("/")
    published = _env_get(env_file, "KNOWLEDGE_EMBEDDINGS_PUBLISH_PORT") or "8085"
    file_url = _env_get(env_file, "OPENAI_EMBEDDING_BASE_URL")
    if file_url and ("127.0.0.1" in file_url or "localhost" in file_url):
        return file_url.rstrip("/")
    return f"http://127.0.0.1:{published}"


def _http_json(url: str, *, payload: dict[str, object] | None = None) -> object:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method="GET" if data is None else "POST")
    with urllib.request.urlopen(request, timeout=120) as response:
        body = response.read().decode("utf-8")
    return json.loads(body) if body else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=None, help="TEI root, e.g. http://127.0.0.1:8085")
    parser.add_argument("--env-file", type=Path, default=_DEFAULT_ENV)
    parser.add_argument("--model", default=None)
    args = parser.parse_args(argv)

    base = _resolve_base_url(args.base_url, args.env_file)
    # Accept either root or .../v1 from env.
    root = base.removesuffix("/v1")
    model = args.model or _env_get(args.env_file, "OPENAI_EMBEDDING_MODEL") or _DEFAULT_MODEL

    try:
        with urllib.request.urlopen(f"{root}/health", timeout=10) as health:
            if health.status != 200:
                print(f"FAIL health status={health.status}", file=sys.stderr)
                return 1
    except _HEALTH_ERRORS as exc:
        print(f"FAIL health unreachable at {root}/health: {exc}", file=sys.stderr)
        print(
            "Hint: knowledge Infinity still cold-starting (HF weights / torch load), "
            "or crash-looping. Check: docker compose --profile embeddings-local "
            "logs knowledge-embeddings. Retry when ps shows healthy.",
            file=sys.stderr,
        )
        return 1

    # Infinity exposes OpenAI-shaped POST /embeddings (not /v1/embeddings).
    try:
        response = _http_json(
            f"{root}/embeddings",
            payload={"input": "palatium knowledge embed smoke", "model": model},
        )
    except _HEALTH_ERRORS as exc:
        print(f"FAIL embeddings: {exc}", file=sys.stderr)
        return 1

    if not isinstance(response, dict):
        print(f"FAIL unexpected response type: {type(response)!r}", file=sys.stderr)
        return 1
    data = response.get("data")
    if not isinstance(data, list) or not data:
        print(f"FAIL empty embeddings payload: {response!r}", file=sys.stderr)
        return 1
    embedding = data[0].get("embedding") if isinstance(data[0], dict) else None
    if not isinstance(embedding, list):
        print(f"FAIL missing embedding vector: {data[0]!r}", file=sys.stderr)
        return 1
    dim = len(embedding)
    if dim != _EXPECTED_DIM:
        print(f"FAIL dim={dim} expected={_EXPECTED_DIM}", file=sys.stderr)
        return 1
    print(f"OK knowledge Infinity health + embed dim={dim} model={model} base={root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
