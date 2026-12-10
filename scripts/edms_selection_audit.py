#!/usr/bin/env python3
# scripts/edms_selection_audit.py

"""S0 audit (read-only): how the 35 EDMS tools reach the model and how well they rank.

Measures, without touching product code:
  * tool-descriptor size (tokens) for schemas, descriptions, summary cards, menu cards;
  * lexical tool ranking that ``MCPCapabilityIndex`` uses (same private helpers);
  * recall@1/@5/@8 on the frozen labelled set (tests/fixtures/edms_selection/labels.jsonl);
  * which tool names never win a top-8 slot (dead descriptions).

The labelled file is read, never written. No SED traffic: descriptors come from the
real FastMCP registries in-process (stub mode, no network).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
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

LABELS = _REPO / "tests" / "fixtures" / "edms_selection" / "labels.jsonl"

#: Menu card width used by ``bounded_selection.candidate_menu``.
_MENU_DESC_CHARS = 240


def _tokens(text: str) -> int:
    import tiktoken

    return len(tiktoken.get_encoding("cl100k_base").encode(text, disallowed_special=()))


async def _load_server(name: str) -> list[Any]:
    """Tool objects (name/description/parameters) from the real registry, stub mode."""
    if name == "edms":
        from mcp_servers.edms.edms_adapter.server import mcp as server
    elif name == "platform":
        from mcp_servers.platform.platform_mcp_server import mcp as server
    elif name == "analytics":
        from mcp_servers.analytics.analytics_mcp_server import mcp as server
    else:  # pragma: no cover - closed set
        raise SystemExit(f"unknown server {name!r}")
    return list(await server.list_tools())


@dataclass(frozen=True, slots=True)
class ToolCard:
    server: str
    name: str
    description: str
    schema: dict[str, Any]

    @property
    def summary(self) -> MCPToolSummary:
        props = self.schema.get("properties", {})
        names = tuple(str(key) for key in props) if isinstance(props, dict) else ()
        return MCPToolSummary(name=self.name, description=self.description, property_names=names)

    @property
    def property_names(self) -> tuple[str, ...]:
        return self.summary.property_names

    def schema_tokens(self) -> int:
        blob = json.dumps(
            {"name": self.name, "description": self.description, "input_schema": self.schema},
            ensure_ascii=False,
            sort_keys=True,
        )
        return _tokens(blob)

    def description_tokens(self) -> int:
        return _tokens(self.description)

    def summary_tokens(self) -> int:
        blob = json.dumps(
            {"name": self.name, "description": self.description, "arguments": list(self.property_names)},
            ensure_ascii=False,
            sort_keys=True,
        )
        return _tokens(blob)

    def menu_tokens(self) -> int:
        description = " ".join(self.description.split())[:_MENU_DESC_CHARS]
        return _tokens(f"- {self.server}.{self.name}: {description} (arguments: {', '.join(self.property_names) or '-'})")


async def _cards() -> dict[str, list[ToolCard]]:
    out: dict[str, list[ToolCard]] = {}
    for server in ("edms", "platform", "analytics"):
        cards: list[ToolCard] = []
        for tool in await _load_server(server):
            schema = dict(getattr(tool, "parameters", None) or {})
            cards.append(
                ToolCard(
                    server=server,
                    name=str(tool.name),
                    description=str(getattr(tool, "description", "") or ""),
                    schema=schema,
                )
            )
        out[server] = cards
    return out


def _labels() -> list[dict[str, Any]]:
    return [json.loads(line) for line in LABELS.read_text(encoding="utf-8").splitlines() if line.strip()]


def _rank(
    *,
    text: str,
    cards: dict[str, list[ToolCard]],
    servers: tuple[str, ...],
) -> tuple[list[str], list[str]]:
    """Return (lexical ranking, production-shortlist) of ``tool_name`` values."""
    bindings = []
    for server in servers:
        for card in cards[server]:
            bindings.extend(_summary_to_bindings(server, card.summary))
    scored = _score_bindings(
        bindings,
        task_text=text,
        requested_capabilities=(),
        local_retrieval_empty=False,
    )
    best_by_tool: dict[str, int] = {}
    order: list[str] = []
    for score, binding in scored:
        if binding.tool_name not in best_by_tool:
            order.append(binding.tool_name)
            best_by_tool[binding.tool_name] = score
        else:
            best_by_tool[binding.tool_name] = max(best_by_tool[binding.tool_name], score)
    ranking = sorted(order, key=lambda name: best_by_tool[name], reverse=True)

    # Production: ``_prefer_edms_among_scored`` may hoist a lower-scored EDMS tool.
    edms_names = {card.name for card in cards["edms"]}
    shortlist = list(ranking)
    preferred = prefer_edms_tool_name(text, {name for name in ranking if name in edms_names})
    if preferred is not None and preferred in shortlist:
        shortlist.remove(preferred)
        shortlist.insert(0, preferred)
    return ranking, shortlist


def _recall(rows: list[dict[str, Any]], rankings: dict[str, list[str]], *, k: int) -> float:
    graded = [row for row in rows if row["expect"]]
    if not graded:
        return 0.0
    hits = sum(1 for row in graded if set(row["expect"]) & set(rankings[row["id"]][:k]))
    return hits / len(graded)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, default=None, help="Write raw measurements here")
    args = parser.parse_args(argv)

    cards = asyncio.run(_cards())
    rows = _labels()
    edms = cards["edms"]

    edms_ranking: dict[str, list[str]] = {}
    edms_shortlist: dict[str, list[str]] = {}
    full_ranking: dict[str, list[str]] = {}
    full_shortlist: dict[str, list[str]] = {}
    for row in rows:
        edms_ranking[row["id"]], edms_shortlist[row["id"]] = _rank(text=row["text"], cards=cards, servers=("edms",))
        full_ranking[row["id"]], full_shortlist[row["id"]] = _rank(
            text=row["text"],
            cards=cards,
            servers=("edms", "platform", "analytics"),
        )

    by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_domain[row["domain"]].append(row)

    dead = [card.name for card in edms if not any(card.name in full_shortlist[row["id"]][:8] for row in rows)]

    never_expected = sorted(
        {card.name for card in edms} - {tool for row in rows for tool in row["expect"]},
    )

    payload = {
        "labels_sha256": hashlib.sha256(LABELS.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
        "label_count": len(rows),
        "domains": {name: len(items) for name, items in sorted(by_domain.items())},
        "tools": {
            "edms": len(edms),
            "platform": len(cards["platform"]),
            "analytics": len(cards["analytics"]),
            "pool_total": len(edms) + len(cards["platform"]) + len(cards["analytics"]),
        },
        "tokens": {
            "edms_schema_total": sum(card.schema_tokens() for card in edms),
            "edms_description_total": sum(card.description_tokens() for card in edms),
            "edms_summary_total": sum(card.summary_tokens() for card in edms),
            "edms_menu_total": sum(card.menu_tokens() for card in edms),
            "pool_schema_total": sum(card.schema_tokens() for group in cards.values() for card in group),
            "pool_menu_total": sum(card.menu_tokens() for group in cards.values() for card in group),
            "per_tool": [
                {
                    "name": card.name,
                    "description_chars": len(card.description),
                    "description_tokens": card.description_tokens(),
                    "schema_tokens": card.schema_tokens(),
                    "summary_tokens": card.summary_tokens(),
                    "menu_tokens": card.menu_tokens(),
                    "args": len(card.property_names),
                }
                for card in edms
            ],
        },
        "recall": {
            "edms_pool": {f"at_{k}": round(_recall(rows, edms_shortlist, k=k), 4) for k in (1, 5, 8)},
            "full_pool": {f"at_{k}": round(_recall(rows, full_shortlist, k=k), 4) for k in (1, 5, 8)},
            "lexical_edms": {f"at_{k}": round(_recall(rows, edms_ranking, k=k), 4) for k in (1, 5, 8)},
            "by_domain_edms": {
                name: {f"at_{k}": round(_recall(items, edms_shortlist, k=k), 4) for k in (1, 5, 8)}
                for name, items in sorted(by_domain.items())
            },
            "by_domain_full": {
                name: {f"at_{k}": round(_recall(items, full_shortlist, k=k), 4) for k in (1, 5, 8)}
                for name, items in sorted(by_domain.items())
            },
        },
        "dead_top8": dead,
        "never_expected": never_expected,
        "top1_misses": [
            {
                "id": row["id"],
                "text": row["text"],
                "expect": row["expect"],
                "picked": (full_shortlist[row["id"]][0] if full_shortlist[row["id"]] else None),
            }
            for row in rows
            if row["expect"] and (not full_shortlist[row["id"]] or full_shortlist[row["id"]][0] not in row["expect"])
        ],
    }

    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    compact = {key: payload[key] for key in ("label_count", "domains", "tools", "recall", "dead_top8", "never_expected")}
    print(json.dumps(compact, ensure_ascii=False, indent=2))
    print(f"labels_sha256={payload['labels_sha256']}")
    print(f"top1_misses={len(payload['top1_misses'])}/{sum(1 for r in rows if r['expect'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
