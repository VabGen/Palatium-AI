# src/palatium_ai/application/agents/memory_keeper/parsing.py

"""Decode MemoryKeeper AgentInput and parse LLM output."""

from __future__ import annotations

import json
import math
import re

from typing import cast

from palatium_ai.application.agents.memory_keeper.config import (
    MEMORY_KINDS,
    MEMORY_SCOPES,
    MIN_EVIDENCE_QUOTE_CHARS,
)
from palatium_ai.application.services.pii_gate import classify_for_write
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.types.coerce import coerce_float
from palatium_ai.domain.agents.memory_keeper import (
    MemoryFactCandidate,
    MemoryKeeperInput,
    MemoryKeeperOutput,
    MemoryKind,
    MemoryScope,
)
from palatium_ai.domain.llm.json_codec import loads_llm_json

#: ``render_history_block`` writes one line per turn as ``role: content``; content may be
#: multi-line, so a segment runs to the next role marker (or the end of the excerpt).
_ROLE_SEGMENT = re.compile(r"(?m)^(user|assistant|system):[ \t]?")
_WHITESPACE = re.compile(r"\s+")
_QUOTE_EDGES = " \t\r\n\"'«»“”"

#: Closed drop reasons for ``palatium_memory_extract_fact_dropped_total`` (040).
FACT_DROP_QUOTE_NOT_IN_USER_TURN = "quote_not_in_user_turn"
FACT_DROP_SENSITIVE_PII = "sensitive_pii"
FACT_DROP_SCOPE_NOT_ALLOWED = "scope_not_allowed"


def decode_memory_keeper_input(input_context: dict[str, str]) -> MemoryKeeperInput:
    existing_raw = json.loads(input_context.get("existing_memory_texts_json", "[]"))
    existing = tuple(str(item) for item in existing_raw)
    return MemoryKeeperInput(
        task_id=input_context["_task_id"],
        thread_id=input_context["thread_id"],
        transcript_excerpt=input_context["transcript_excerpt"],
        existing_memory_texts=existing,
    )


def parse_memory_keeper_output(raw: str) -> MemoryKeeperOutput:
    """Parse LLM JSON with per-fact sanitization.

    A fact whose ``scope`` names a tier the extractor may not mint (``org``) is dropped
    rather than silently downgraded: nulling the scope would let kind-based routing send
    an ``incident`` to the org namespace (S-06).
    """
    payload = loads_llm_json(raw)
    if not isinstance(payload, dict):
        raise ValueError("MemoryKeeper JSON must be an object")
    facts_raw = payload.get("facts", [])
    if not isinstance(facts_raw, list):
        raise ValueError("facts must be a list")
    facts: list[MemoryFactCandidate] = []
    for item in facts_raw[:5]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        kind_raw = str(item.get("kind", "fact")).strip().lower()
        # Soft-migrate pre-060 extract labels onto MemoryType (060). ``entity`` is a
        # durable fact about an org/person — its sharing tier belongs to ``scope``.
        if kind_raw == "entity":
            kind_raw = "fact"
        elif kind_raw == "summary":
            kind_raw = "episode"
        kind = cast("MemoryKind", kind_raw if kind_raw in MEMORY_KINDS else "fact")
        scope_raw = item.get("scope")
        scope_key = scope_raw.strip().lower() if isinstance(scope_raw, str) else ""
        if scope_key and scope_key not in MEMORY_SCOPES:
            agent_metrics.record_memory_extract_fact_dropped(reason=FACT_DROP_SCOPE_NOT_ALLOWED)
            continue
        scope = cast("MemoryScope", scope_key) if scope_key else None
        confidence = _clamp_confidence(coerce_float(item.get("confidence", 0.0)))
        key_hint_raw = item.get("key_hint")
        key_hint = str(key_hint_raw)[:128] if isinstance(key_hint_raw, str) and key_hint_raw.strip() else None
        quote_raw = item.get("evidence_quote")
        evidence_quote = str(quote_raw).strip()[:600] if isinstance(quote_raw, str) and quote_raw.strip() else None
        facts.append(
            MemoryFactCandidate(
                text=text[:2000],
                kind=kind,
                scope=scope,
                confidence=confidence,
                evidence_quote=evidence_quote,
                key_hint=key_hint,
            )
        )
    return MemoryKeeperOutput(
        facts=tuple(facts),
        reasoning=str(payload.get("reasoning", ""))[:1000],
    )


def filter_unsupported_facts(output: MemoryKeeperOutput, *, transcript_excerpt: str) -> MemoryKeeperOutput:
    """Keep only facts a user actually said and that are safe to store (S-06).

    Two deterministic gates, in this order:

    1. ``evidence_quote`` must be a verbatim span of a ``user`` turn. A quote found only
       in an assistant turn is a model paraphrase, not evidence — ``confidence`` cannot
       replace it. Whitespace is normalised; wording and order are not.
    2. The platform PII detector must not flag the fact text. Contact, bank and document
       numbers are not memories; storing them would turn recall into a leak path.
    """
    user_turns = _user_turn_texts(transcript_excerpt)
    kept: list[MemoryFactCandidate] = []
    for fact in output.facts:
        quote = _normalize_quote(fact.evidence_quote or "")
        if len(quote) < MIN_EVIDENCE_QUOTE_CHARS or not any(quote in turn for turn in user_turns):
            agent_metrics.record_memory_extract_fact_dropped(reason=FACT_DROP_QUOTE_NOT_IN_USER_TURN)
            continue
        if classify_for_write(text=fact.text):
            agent_metrics.record_memory_extract_fact_dropped(reason=FACT_DROP_SENSITIVE_PII)
            continue
        kept.append(fact)
    if len(kept) == len(output.facts):
        return output
    return output.model_copy(update={"facts": tuple(kept)})


def _normalize_quote(quote: str) -> str:
    """Collapse whitespace and strip wrapping quotes; keep the words themselves exact."""
    return _WHITESPACE.sub(" ", quote.strip(_QUOTE_EDGES)).strip()


def _user_turn_texts(transcript_excerpt: str) -> tuple[str, ...]:
    """Normalised text of every ``user:`` segment in the rendered excerpt."""
    markers = list(_ROLE_SEGMENT.finditer(transcript_excerpt))
    turns: list[str] = []
    for index, marker in enumerate(markers):
        if marker.group(1) != "user":
            continue
        end = markers[index + 1].start() if index + 1 < len(markers) else len(transcript_excerpt)
        turns.append(_WHITESPACE.sub(" ", transcript_excerpt[marker.end() : end]).strip())
    return tuple(turns)


def _clamp_confidence(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return min(max(value, 0.0), 1.0)
