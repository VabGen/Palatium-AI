# src/palatium_ai/application/services/memory_recall.py

"""Budgeted search over MemoryPort (+ optional L4 graph) for the hot path."""

from __future__ import annotations

import asyncio

from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.types.coerce import coerce_float
from palatium_ai.domain.memory.namespaces import org_namespace, thread_namespace, user_namespace
from palatium_ai.domain.memory.profile_facts import (
    PROFILE_SLOTS,
    ProfileProjection,
    profile_entry_key,
    project_profile,
)
from palatium_ai.domain.memory.recall import MemoryHit, MemoryRecallBundle
from palatium_ai.domain.memory.scoring import (
    ImportanceInputs,
    compute_importance,
    lexical_relevance,
    recency_score,
)
from palatium_ai.domain.memory.types import MEMORY_EXPLICIT_WRITE_KEY, resolve_memory_trust
from palatium_ai.domain.policies.origin_ceiling import OriginCeilingPolicy

if TYPE_CHECKING:
    from palatium_ai.domain.graph.write_port import GraphFactRecord, GraphWritePort
    from palatium_ai.domain.memory.ports import MemoryPort
    from palatium_ai.domain.memory.scratchpad import SessionScratchpad

logger = get_logger(__name__)

_DEFAULT_LIMIT = 4
_DEFAULT_MAX_CHARS = 800
# Platform confidence gate: low-quality memory is worse than none (LongMemEval).
_DEFAULT_MIN_CONFIDENCE = 0.7
_GRAPH_OVERFETCH = 3
# Preferences shape *how* to answer regardless of the ask; facts must match the ask.
_QUERY_INDEPENDENT_KINDS = frozenset({"preference"})
# Hot-path Select: user_namespace is profile prefs only (060). Cross-thread
# fact/episode/incident bleed (P0-B / A.2d) must not enter memory_hits.
_USER_NS_HOT_PATH_KINDS = frozenset({"preference"})


async def load_profile(
    memory_port: MemoryPort | None,
    *,
    user_id: str,
    locale: str = "ru-RU",
) -> ProfileProjection:
    """Read the user's profile deterministically — by key, no search, no LLM (I8, D4).

    Why a separate read instead of ``recall_for_thread``: recall is a *ranked search*
    over one ask, so it can return an unrelated fact and cannot return a fact whose text
    does not share the ask's words. A profile slot must be found by its key, not by
    similarity — otherwise «как меня зовут?» either misses the name or picks up a name
    from a contract (ADR 0008: a document is not a source of the user's profile).

    Why keyed ``get`` and not ``list_entries``: a namespace listing is a *recency window*
    (newest first, capped). A name written twenty turns ago falls out of it as soon as
    other memories accumulate, and the next turn asks «Как к тебе обращаться?» again
    (traces 18.11–21.11). The entry key is the fact's identity, so the answer cannot
    depend on how much else the user talked about.

    A question about the user is answered from ``memory.entries``; nothing here may call
    a model, which is why the signature has no LLM port — the invariant test pins it.
    """
    owner = (user_id or "").strip()
    _ = locale  # response locale does not change which facts exist
    if memory_port is None or not owner:
        # No store / no user → an empty profile, never a guess from the dialog or persona.
        agent_metrics.record_memory_recall_source(source="profile_empty")
        return ProfileProjection(user_id=owner or "unknown")
    namespace = user_namespace(owner)
    # One read per slot: three keyed lookups in parallel, order preserved by gather.
    rows = await asyncio.gather(
        *(memory_port.get(namespace=namespace, key=profile_entry_key(slot)) for slot in PROFILE_SLOTS),
    )
    projection = project_profile([row for row in rows if row is not None], user_id=owner)
    agent_metrics.record_memory_recall_source(source="profile" if projection.facts else "profile_empty")
    logger.info(
        "memory_recall.profile_loaded",
        # Counts and slots only: a name is user content and stays out of logs (020).
        fact_count=len(projection.facts),
        slot_count=len({fact.slot for fact in projection.facts if fact.slot is not None}),
        skipped=projection.skipped,
        locale=locale,
    )
    return projection


async def recall_for_thread(
    memory_port: MemoryPort | None,
    *,
    thread_id: str,
    query: str,
    user_id: str | None = None,
    org_id: str | None = None,
    limit: int = _DEFAULT_LIMIT,
    max_chars: int = _DEFAULT_MAX_CHARS,
    min_confidence: float = _DEFAULT_MIN_CONFIDENCE,
    scratchpad: SessionScratchpad | None = None,
    kinds: tuple[str, ...] | None = None,
    pin_kinds: tuple[str, ...] | None = None,
    graph_write: GraphWritePort | None = None,
    as_of: datetime | None = None,
    origin_ceiling: bool = True,
) -> MemoryRecallBundle:
    """Pin scratchpad slots first, then durable medium + active L4 facts.

    ``kinds`` optionally restricts durable hits to MemoryType values (e.g. preference
    for capability_discovery). Pins are usually kept regardless of kind — they are
    query-independent thread notes. ``pin_kinds`` narrows them too, for a content
    transform whose source is the prior answer, not a pinned earlier ask (055).
    ``as_of`` pins the bi-temporal view of L4 (default: now, UTC) so every recall in
    one turn sees the same graph snapshot.
    ``origin_ceiling`` (ADR 0008): exclude quarantined and demote inferred scores.
    """
    allowed_pin_kinds = {kind.strip().lower() for kind in pin_kinds} if pin_kinds is not None else None
    pinned = [
        MemoryHit(
            text=h.text,
            kind=h.kind,
            confidence=h.confidence,
            score=h.score,
            source="scratchpad",
        )
        for h in (scratchpad.as_memory_hits() if scratchpad is not None else [])
        if allowed_pin_kinds is None or h.kind.strip().lower() in allowed_pin_kinds
    ]
    if not query.strip():
        if pinned:
            agent_metrics.record_memory_recall_source(source="scratchpad")
        else:
            agent_metrics.record_memory_recall_source(source="empty")
        return _bundle(thread_id, pinned, limit=limit, max_chars=max_chars)

    durable: list[MemoryHit] = []
    if memory_port is not None:
        raw = await _search_namespaces(
            memory_port,
            namespaces=_recall_namespaces(thread_id, user_id=user_id, org_id=org_id),
            query=query,
            overfetch=max(limit * 3, 8),
        )
        durable = await _select_durable_hits(
            memory_port,
            raw,
            query=query,
            pinned=pinned,
            limit=limit,
            min_confidence=min_confidence,
            kinds=kinds,
            origin_ceiling=origin_ceiling,
        )
    graph_hits = await _select_graph_hits(
        graph_write,
        user_id=user_id,
        thread_id=thread_id,
        query=query,
        pinned=pinned,
        durable=durable,
        limit=limit,
        min_confidence=min_confidence,
        kinds=kinds,
        as_of=as_of,
    )
    merged = pinned + durable + graph_hits
    _record_recall_sources(pinned=pinned, durable=durable, graph_hits=graph_hits)
    return _bundle(thread_id, merged, limit=limit, max_chars=max_chars)


def _record_recall_sources(
    *,
    pinned: list[MemoryHit],
    durable: list[MemoryHit],
    graph_hits: list[MemoryHit],
) -> None:
    if pinned:
        agent_metrics.record_memory_recall_source(source="scratchpad")
    if durable:
        agent_metrics.record_memory_recall_source(source="medium")
    if graph_hits:
        agent_metrics.record_memory_recall_source(source="graph")
    if not pinned and not durable and not graph_hits:
        agent_metrics.record_memory_recall_source(source="empty")


def _recall_namespaces(
    thread_id: str,
    *,
    user_id: str | None,
    org_id: str | None,
) -> list[tuple[str, ...]]:
    namespaces: list[tuple[str, ...]] = [thread_namespace(thread_id)]
    if user_id and user_id.strip():
        namespaces.append(user_namespace(user_id.strip()))
    if org_id and org_id.strip():
        namespaces.append(org_namespace(org_id.strip()))
    return namespaces


async def _search_namespaces(
    memory_port: MemoryPort,
    *,
    namespaces: list[tuple[str, ...]],
    query: str,
    overfetch: int,
) -> list[tuple[tuple[str, ...], dict[str, object]]]:
    async def _one(namespace: tuple[str, ...]) -> list[tuple[tuple[str, ...], dict[str, object]]]:
        items = await memory_port.search(namespace=namespace, query=query, limit=overfetch)
        return [(namespace, item) for item in items]

    batches = await asyncio.gather(*(_one(ns) for ns in namespaces))
    raw: list[tuple[tuple[str, ...], dict[str, object]]] = []
    for batch in batches:
        raw.extend(batch)
    return raw


async def _select_durable_hits(
    memory_port: MemoryPort,
    raw: list[tuple[tuple[str, ...], dict[str, object]]],
    *,
    query: str,
    pinned: list[MemoryHit],
    limit: int,
    min_confidence: float,
    kinds: tuple[str, ...] | None = None,
    origin_ceiling: bool = True,
) -> list[MemoryHit]:
    durable: list[MemoryHit] = []
    seen_texts: set[str] = {hit.text.strip().lower() for hit in pinned if hit.text.strip()}
    allowed_kinds = {k.strip().lower() for k in kinds} if kinds else None
    bump = getattr(memory_port, "bump_access", None)
    ask = query.strip()

    def _rank_key(pair: tuple[tuple[str, ...], dict[str, object]]) -> float:
        score = _item_score(pair[1])
        if not origin_ceiling:
            return score
        trust = resolve_memory_trust(pair[1])
        return OriginCeilingPolicy.adjust_score(score, trust)

    ranked = sorted(raw, key=_rank_key, reverse=True)
    for idx, (namespace, item) in enumerate(ranked):
        if _is_user_namespace(namespace):
            kind = str(item.get("kind", "fact")).strip().lower() or "fact"
            # Preference-shaped user memory always applies; a fact is recallable
            # cross-thread only when a human explicitly approved the write (R2.1) —
            # extract-inferred facts stay thread-scoped (P0-B bleed).
            if kind not in _USER_NS_HOT_PATH_KINDS and not _is_explicit_write(item):
                continue
            # Cross-thread HITL facts still need lexical overlap with the ask —
            # otherwise an unrelated approved fact rides into every turn (W10 §5).
            if kind not in _USER_NS_HOT_PATH_KINDS:
                text = str(item.get("text", "")).strip()
                if ask and text and lexical_relevance(ask, text) <= 0.0:
                    continue
        hit = _durable_hit_from_item(
            item,
            idx=idx,
            limit=limit,
            min_confidence=min_confidence,
            seen=seen_texts,
            allowed_kinds=allowed_kinds,
            origin_ceiling=origin_ceiling,
        )
        if hit is None:
            continue
        seen_texts.add(hit.text.lower())
        durable.append(hit)
        # Reconsolidation on recall (060): bump access_frequency + last_accessed.
        await _maybe_bump_access(bump, namespace=namespace, item=item)
        if len(pinned) + len(durable) >= limit:
            break
    return durable


def _is_user_namespace(namespace: tuple[str, ...]) -> bool:
    return bool(namespace) and namespace[0] == "user"


def _is_explicit_write(item: dict[str, object]) -> bool:
    """True for entries a human approved via HITL (never inferred by extract)."""
    raw = item.get(MEMORY_EXPLICIT_WRITE_KEY)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() in {"1", "true", "yes"}
    return raw == 1


async def _select_graph_hits(
    graph_write: GraphWritePort | None,
    *,
    user_id: str | None,
    thread_id: str,
    query: str,
    pinned: list[MemoryHit],
    durable: list[MemoryHit],
    limit: int,
    min_confidence: float,
    kinds: tuple[str, ...] | None,
    as_of: datetime | None,
) -> list[MemoryHit]:
    """Budgeted L4 facts active at ``as_of`` (bi-temporal), fused after medium (SB3)."""
    if graph_write is None or not user_id or not user_id.strip():
        return []
    remaining = max(0, limit - len(pinned) - len(durable))
    if remaining <= 0:
        return []
    try:
        records = await graph_write.list_active_facts(
            user_id=user_id.strip(),
            limit=max(remaining * _GRAPH_OVERFETCH, remaining),
            as_of=as_of,
            thread_id=thread_id,
        )
    except Exception as exc:  # noqa: BLE001  # graph select failure degrades to medium-only recall (060)
        logger.warning("memory_recall.graph_select_failed", error=str(exc))
        return []
    seen = {h.text.strip().lower() for h in pinned + durable if h.text.strip()}
    allowed_kinds = {k.strip().lower() for k in kinds} if kinds else None
    moment = _aware(as_of) if as_of is not None else datetime.now(UTC)
    candidates: list[MemoryHit] = []
    for rec in records:
        hit = _graph_hit(
            rec,
            query=query,
            as_of=moment,
            seen=seen,
            allowed_kinds=allowed_kinds,
            min_confidence=min_confidence,
        )
        if hit is not None:
            seen.add(hit.text.lower())
            candidates.append(hit)
    candidates.sort(key=lambda hit: hit.score, reverse=True)
    return candidates[:remaining]


def _graph_hit(
    rec: GraphFactRecord,
    *,
    query: str,
    as_of: datetime,
    seen: set[str],
    allowed_kinds: set[str] | None,
    min_confidence: float,
) -> MemoryHit | None:
    """Graph fact → hit, ranked by the 060.2 importance formula at ``as_of``.

    Query-independent preferences always qualify; other facts need lexical overlap
    with the current ask so a promoted fact from an unrelated task does not ride
    into this turn on stored importance alone.
    """
    text = (rec.text or "").strip()
    if not text or text.lower() in seen:
        return None
    kind = (rec.kind or "fact").strip().lower() or "fact"
    if allowed_kinds is not None and kind not in allowed_kinds:
        return None
    confidence = max(0.0, min(1.0, float(rec.confidence)))
    if confidence < min_confidence:
        return None
    # Origin ceiling on the graph path (ADR 0008 §3): ``quarantined`` never enters the
    # prompt. Until the graph carried provenance there was nothing to check here; now the
    # adapter stamps it, so the rule applies to L4 the same way it applies to medium.
    if not OriginCeilingPolicy.allow_in_recall(rec.trust):
        agent_metrics.record_memory_origin_ceiling(action="excluded")
        return None
    relevance = lexical_relevance(query, text)
    if relevance <= 0.0 and kind not in _QUERY_INDEPENDENT_KINDS:
        return None
    activity = rec.valid_at or rec.created_at or as_of
    importance = compute_importance(
        ImportanceInputs(
            recency_score=recency_score(last_accessed=_aware(activity), now=as_of),
            relevance_score=relevance,
        )
    )
    return MemoryHit(
        text=text[:2000],
        kind=kind[:32],
        confidence=confidence,
        score=max(0, int(importance * 100)),
        source="graph",
        # Provenance travels with the hit: the durable node now records trust (ADR 0008 /
        # plan §16), so a graph fact a human confirmed may shape a rewritten ask, while an
        # unlabelled node arrives as ``inferred`` through the record's fail-closed default.
        trust=rec.trust,
    )


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _durable_hit_from_item(
    item: dict[str, object],
    *,
    idx: int,
    limit: int,
    min_confidence: float,
    seen: set[str],
    allowed_kinds: set[str] | None = None,
    origin_ceiling: bool = True,
) -> MemoryHit | None:
    if str(item.get("kind", "")).strip().lower() == "scratchpad":
        return None
    kind = str(item.get("kind", "fact")).strip().lower() or "fact"
    if allowed_kinds is not None and kind not in allowed_kinds:
        return None
    text = str(item.get("text", "")).strip()
    if not text or text.lower() in seen:
        return None
    trust = resolve_memory_trust(item)
    if origin_ceiling and not OriginCeilingPolicy.allow_in_recall(trust):
        agent_metrics.record_memory_origin_ceiling(action="excluded")
        return None
    # Stored confidence wins; else search-time `_score` (M2 importance) so Write
    # paths that omit confidence are not silently dropped by the Select gate.
    if "confidence" in item:
        confidence = max(0.0, min(1.0, coerce_float(item.get("confidence", 0.0))))
    else:
        confidence = max(0.0, min(1.0, coerce_float(item.get("_score", 0.0))))
    if confidence < min_confidence:
        return None
    score_f = _item_score(item)
    if origin_ceiling:
        adjusted = OriginCeilingPolicy.adjust_score(score_f or 1.0, trust)
        if trust == "inferred" and adjusted < (score_f or 1.0):
            agent_metrics.record_memory_origin_ceiling(action="demoted")
        score_f = adjusted
    score = max(0, int(score_f * 100) if score_f else max(0, limit - idx))
    return MemoryHit(
        text=text[:2000],
        kind=kind[:32],
        confidence=confidence,
        score=score,
        source="medium",
        # Provenance travels with the hit: the Contextualizer distinguishes a confirmed
        # fact from an extract hypothesis when deciding what may fill a rewritten ask.
        trust=trust,
    )


async def _maybe_bump_access(
    bump: Callable[..., object] | None,
    *,
    namespace: tuple[str, ...],
    item: dict[str, object],
) -> None:
    entry_key = str(item.get("_entry_key", "")).strip()
    if not entry_key or not callable(bump):
        return
    try:
        await bump(namespace=namespace, key=entry_key)  # type: ignore[misc]  # bump — inspect-вызов, точный тип недоступен (017)
    except Exception as exc:  # noqa: BLE001  # bump_access is telemetry; recall itself must succeed (060)
        logger.warning(
            "memory_recall.bump_access_failed",
            entry_key=entry_key,
            error=str(exc),
        )


def _bundle(
    thread_id: str,
    hits: list[MemoryHit],
    *,
    limit: int,
    max_chars: int,
) -> MemoryRecallBundle:
    return MemoryRecallBundle(
        thread_id=thread_id,
        hits=tuple(hits[:limit]),
        max_items=limit,
        max_chars=max_chars,
    )


def _item_score(item: dict[str, object]) -> float:
    return coerce_float(item.get("_score", 0.0) or 0.0)
