#!/usr/bin/env python3
# scripts/edms_selection_hybrid_bench.py

"""Benchmark only: hybrid EDMS tool ranking on the frozen dev/test label split.

Nothing here is product code. The script answers one question with numbers: *would a
hybrid of lexical evidence, description embeddings and a domain classifier rank the
right EDMS tool higher than today's `_score_bindings`?* It is tuned on
``labels_dev.jsonl`` and reported once on ``labels_test.jsonl`` (the test half is never
used to choose a weight).

Backends
--------
* ``hash`` (default) — deterministic char-3-gram TF-IDF vectors, L2-normalised. No
  network, no model download: the benchmark is reproducible on any machine. It is a
  *stand-in* for semantic embeddings, not a replacement — the report says so.
* ``gateway`` — real description embeddings through the product's LiteLLM adapter
  (needs ``env/.env`` with an embedding provider). Vectors are cached to
  ``artifacts/edms_selection/desc_embeddings.json`` so later runs are offline and
  bit-identical.

Usage::

    uv run python scripts/edms_selection_hybrid_bench.py                  # hash backend
    uv run python scripts/edms_selection_hybrid_bench.py --embeddings gateway
    uv run python scripts/edms_selection_hybrid_bench.py --json out.json

Exit code is 0 even when the hybrid loses: this is a measurement, not a gate.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import sys

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from palatium_ai.application.services.mcp_capabilities import (  # noqa: E402
    _score_bindings,
    _summary_to_bindings,
)
from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name  # noqa: E402
from palatium_ai.domain.mcp.models import MCPToolSummary  # noqa: E402

_FIXTURES = _REPO / "tests" / "fixtures" / "edms_selection"
_DEV_LABELS = _FIXTURES / "labels_dev.jsonl"
_TEST_LABELS = _FIXTURES / "labels_test.jsonl"
_EMBED_CACHE = _REPO / "artifacts" / "edms_selection" / "desc_embeddings.json"

#: Weight grid tuned on dev only. ``w`` blends embeddings against lexical evidence;
#: ``boost`` is added to tools of the classifier's predicted domain.
_W_GRID: tuple[float, ...] = (0.0, 0.3, 0.5, 0.7, 1.0)
_BOOST_GRID: tuple[float, ...] = (0.0, 0.1, 0.2)
#: Below this cosine the domain classifier abstains (no boost) instead of guessing.
_DOMAIN_FLOOR: float = 0.20


@dataclass(frozen=True, slots=True)
class ToolCard:
    name: str
    description: str
    args: tuple[str, ...]
    schema: dict[str, Any]

    @property
    def summary(self) -> MCPToolSummary:
        return MCPToolSummary(name=self.name, description=self.description, property_names=self.args)

    @property
    def doc_text(self) -> str:
        """What gets embedded: the same surface a lexical index can see, no schema."""
        return " ".join(f"{self.name} {self.description} {' '.join(self.args)}".split())


def _rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


async def _cards() -> list[ToolCard]:
    from mcp_servers.edms.edms_adapter.server import mcp as server

    cards: list[ToolCard] = []
    for tool in await server.list_tools():
        schema = dict(getattr(tool, "parameters", None) or {})
        properties = schema.get("properties")
        args = tuple(str(key) for key in properties) if isinstance(properties, dict) else ()
        cards.append(
            ToolCard(
                name=str(tool.name),
                description=str(getattr(tool, "description", "") or ""),
                args=args,
                schema=schema,
            )
        )
    return cards


# --- vectors -----------------------------------------------------------------


def _hash_vector(text: str, *, dim: int = 512, n: int = 3) -> list[float]:
    """Deterministic char-n-gram hashed TF vector (sublinear tf, L2-normalised)."""
    padded = f" {text.casefold()} "
    counts: dict[int, float] = defaultdict(float)
    for size in range(1, n + 1):
        for start in range(max(len(padded) - size + 1, 0)):
            gram = padded[start : start + size]
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest, "big") % dim
            counts[bucket] += 1.0
    vector = [0.0] * dim
    for bucket, count in counts.items():
        vector[bucket] = 1.0 + math.log(count)
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


async def _gateway_vectors(texts: list[str], *, env_file: Path) -> list[list[float]]:
    """Real embeddings through the product adapter; cached by text hash."""
    cache_key = hashlib.sha256("\n".join(texts).encode("utf-8")).hexdigest()
    if _EMBED_CACHE.exists():
        cached = json.loads(_EMBED_CACHE.read_text(encoding="utf-8"))
        if cached.get("key") == cache_key:
            print("embeddings: cache hit", file=sys.stderr)
            return [[float(value) for value in row] for row in cached["vectors"]]

    from scenario_stack import load_env_file

    from palatium_ai.core.config.settings import Settings
    from palatium_ai.infrastructure.embeddings.factory import create_embedding_client

    load_env_file(env_file)
    settings = Settings()
    client = create_embedding_client(settings)
    vectors = await client.embed(texts)
    _EMBED_CACHE.parent.mkdir(parents=True, exist_ok=True)
    _EMBED_CACHE.write_text(
        json.dumps({"key": cache_key, "vectors": vectors}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"embeddings: gateway, {len(vectors)} vectors cached", file=sys.stderr)
    return [list(vector) for vector in vectors]


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=False))


def _min_max(values: dict[str, float]) -> dict[str, float]:
    if not values:
        return {}
    low = min(values.values())
    high = max(values.values())
    span = high - low
    if span <= 0:
        return {key: (1.0 if value > 0 else 0.0) for key, value in values.items()}
    return {key: (value - low) / span for key, value in values.items()}


# --- lexical ranking (production path) ----------------------------------------


def _lexical_scores(text: str, cards: list[ToolCard]) -> dict[str, float]:
    bindings = [binding for card in cards for binding in _summary_to_bindings("edms", card.summary)]
    scored = _score_bindings(bindings, task_text=text, requested_capabilities=(), local_retrieval_empty=False)
    scores: dict[str, float] = defaultdict(float)
    for score, binding in scored:
        scores[binding.tool_name] = max(scores[binding.tool_name], float(score))
    return dict(scores)


def _rank(scores: dict[str, float], order: list[str], *, positive_only: bool = False) -> list[str]:
    """Rank tools by score; ``positive_only`` mimics the resolver (unscored = not a candidate)."""
    position = {name: index for index, name in enumerate(order)}
    candidates = [name for name in order if not positive_only or scores.get(name, 0.0) > 0.0]
    return sorted(candidates, key=lambda name: (-scores.get(name, 0.0), position[name]))


# --- evaluation ---------------------------------------------------------------


def _recall(rows: list[dict[str, Any]], rankings: dict[str, list[str]], *, k: int) -> float:
    graded = [row for row in rows if row["expect"]]
    if not graded:
        return 0.0
    hits = sum(1 for row in graded if set(row["expect"]) & set(rankings[str(row["id"])][:k]))
    return hits / len(graded)


def _evaluate(rows: list[dict[str, Any]], rankings: dict[str, list[str]]) -> dict[str, float]:
    return {f"recall@{k}": round(_recall(rows, rankings, k=k), 4) for k in (1, 5, 8)}


def _tune(
    dev: list[dict[str, Any]],
    *,
    lex: dict[str, dict[str, float]],
    emb: dict[str, dict[str, float]],
    domain: dict[str, str],
    yields: dict[str, dict[str, float]],
    order: list[str],
    boosts: tuple[float, ...] = _BOOST_GRID,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Grid over (w, boost) on dev; the returned config is the only thing test sees."""
    best: tuple[tuple[float, float, float], dict[str, Any], dict[str, Any]] | None = None
    for weight in _W_GRID:
        for boost in boosts:
            config = {"weight": weight, "boost": boost}
            metrics = _evaluate(
                dev,
                _hybrid_rankings(dev, config=config, lex=lex, emb=emb, domain=domain, yields=yields, order=order),
            )
            key = (metrics["recall@5"], metrics["recall@8"], metrics["recall@1"])
            if best is None or key > best[0]:
                best = (key, config, metrics)
    if best is None:
        raise SystemExit("empty grid: nothing to tune")
    return best[1], best[2]


def _hybrid_rankings(
    rows: list[dict[str, Any]],
    *,
    config: dict[str, Any],
    lex: dict[str, dict[str, float]],
    emb: dict[str, dict[str, float]],
    domain: dict[str, str],
    yields: dict[str, dict[str, float]],
    order: list[str],
) -> dict[str, list[str]]:
    weight = float(config["weight"])
    boost = float(config["boost"])
    rankings: dict[str, list[str]] = {}
    for row in rows:
        row_id = str(row["id"])
        combined = {name: (1.0 - weight) * lex[row_id].get(name, 0.0) + weight * emb[row_id].get(name, 0.0) for name in order}
        predicted = domain.get(row_id, "")
        if boost and predicted:
            for name in yields.get(predicted, {}):
                combined[name] = combined.get(name, 0.0) + boost
        rankings[row_id] = _rank(combined, order)
    return rankings


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    cards = await _cards()
    order = [card.name for card in cards]
    dev = _rows(_DEV_LABELS)
    test = _rows(_TEST_LABELS)

    texts = [card.doc_text for card in cards] + [str(row["text"]) for row in dev] + [str(row["text"]) for row in test]
    if args.embeddings == "gateway":
        vectors = await _gateway_vectors(texts, env_file=args.env_file)
    else:
        vectors = [_hash_vector(text) for text in texts]
    tool_vectors = dict(zip(order, vectors[: len(cards)], strict=False))
    dev_vectors = dict(zip((str(row["id"]) for row in dev), vectors[len(cards) : len(cards) + len(dev)], strict=False))
    test_vectors = dict(zip((str(row["id"]) for row in test), vectors[len(cards) + len(dev) :], strict=False))

    lex: dict[str, dict[str, float]] = {}
    emb: dict[str, dict[str, float]] = {}
    for row in dev:
        lex[str(row["id"])] = _min_max(_lexical_scores(str(row["text"]), cards))
        emb[str(row["id"])] = _min_max(
            {name: _cosine(dev_vectors[str(row["id"])], vector) for name, vector in tool_vectors.items()}
        )
    for row in test:
        lex[str(row["id"])] = _min_max(_lexical_scores(str(row["text"]), cards))
        emb[str(row["id"])] = _min_max(
            {name: _cosine(test_vectors[str(row["id"])], vector) for name, vector in tool_vectors.items()}
        )

    # Domain classifier: nearest domain centroid over *dev* query vectors; tool allowlist
    # per domain learned from dev expectations only (test labels never touch this).
    centroids: dict[str, list[float]] = {}
    for name in sorted({str(row["domain"]) for row in dev}):
        members = [dev_vectors[str(row["id"])] for row in dev if str(row["domain"]) == name]
        dim = len(members[0])
        centroid = [sum(vector[i] for vector in members) / len(members) for i in range(dim)]
        norm = math.sqrt(sum(value * value for value in centroid)) or 1.0
        centroids[name] = [value / norm for value in centroid]
    yields: dict[str, dict[str, float]] = defaultdict(dict)
    for row in dev:
        if not row["expect"]:
            continue
        for tool in row["expect"]:
            yields[str(row["domain"])][str(tool)] = 1.0

    def classify(vector: list[float]) -> str:
        best_name, best_similarity = "", 0.0
        for name, centroid in centroids.items():
            similarity = _cosine(vector, centroid)
            if similarity > best_similarity:
                best_name, best_similarity = name, similarity
        return best_name if best_similarity >= _DOMAIN_FLOOR else ""

    domain = {str(row["id"]): classify(dev_vectors[str(row["id"])]) for row in dev}
    domain.update({str(row["id"]): classify(test_vectors[str(row["id"])]) for row in test})

    # Baselines (test reported once; the config below was chosen on dev).
    baselines = {
        "lexical_prod": {
            "dev": _evaluate(dev, {str(row["id"]): _rank(lex[str(row["id"])], order, positive_only=True) for row in dev}),
            "test": _evaluate(test, {str(row["id"]): _rank(lex[str(row["id"])], order, positive_only=True) for row in test}),
        },
        "embeddings_only": {
            "dev": _evaluate(dev, {str(row["id"]): _rank(emb[str(row["id"])], order) for row in dev}),
            "test": _evaluate(test, {str(row["id"]): _rank(emb[str(row["id"])], order) for row in test}),
        },
    }
    config, dev_metrics = _tune(dev, lex=lex, emb=emb, domain=domain, yields=yields, order=order)
    hybrid = {
        "config": config,
        "dev": dev_metrics,
        "test": _evaluate(
            test,
            _hybrid_rankings(test, config=config, lex=lex, emb=emb, domain=domain, yields=yields, order=order),
        ),
    }
    # Same hybrid without the classifier, tuned on its own: otherwise the dev-optimal
    # boost hides whether embeddings contributed anything at all.
    no_boost_config, no_boost_dev = _tune(dev, lex=lex, emb=emb, domain=domain, yields=yields, order=order, boosts=(0.0,))
    hybrid_no_boost = {
        "config": no_boost_config,
        "dev": no_boost_dev,
        "test": _evaluate(
            test,
            _hybrid_rankings(test, config=no_boost_config, lex=lex, emb=emb, domain={}, yields={}, order=order),
        ),
    }

    # Where the hybrid still misses on test — tool names only, no row text.
    misses = [
        {
            "id": str(row["id"]),
            "expect": [str(tool) for tool in row["expect"]],
            "top5": _hybrid_rankings([row], config=config, lex=lex, emb=emb, domain=domain, yields=yields, order=order)[
                str(row["id"])
            ][:5],
        }
        for row in test
        if row["expect"]
        and not set(row["expect"])
        & set(
            _hybrid_rankings([row], config=config, lex=lex, emb=emb, domain=domain, yields=yields, order=order)[str(row["id"])][
                :5
            ]
        )
    ]

    return {
        "backend": args.embeddings,
        "labels": {
            "dev": hashlib.sha256(_DEV_LABELS.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "test": hashlib.sha256(_TEST_LABELS.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "dev_rows": len(dev),
            "test_rows": len(test),
            "dev_graded": sum(1 for row in dev if row["expect"]),
            "test_graded": sum(1 for row in test if row["expect"]),
        },
        "baselines": baselines,
        "hybrid": hybrid,
        "hybrid_without_classifier": hybrid_no_boost,
        "domain_classifier": {
            "abstained_dev": sum(1 for row in dev if not domain[str(row["id"])]),
            "abstained_test": sum(1 for row in test if not domain[str(row["id"])]),
            "floor": _DOMAIN_FLOOR,
        },
        "lexicon_preference_note": "lexical_prod uses _score_bindings only; prefer_edms_tool_name is not applied here",
        "test_misses_top5": misses,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embeddings", choices=("hash", "gateway"), default="hash")
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    _ = prefer_edms_tool_name  # imported for parity with the audit; intentionally unused here

    payload = asyncio.run(_run(args))
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
