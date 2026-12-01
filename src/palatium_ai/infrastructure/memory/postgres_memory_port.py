# src/palatium_ai/infrastructure/memory/postgres_memory_port.py

"""Postgres-backed MemoryPort against ``memory.entries`` (060)."""

from __future__ import annotations

import json
import re
import time

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog

from sqlalchemy import DateTime, Float, Text, and_, case, cast, delete, func, literal_column, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from palatium_ai.core.observability.error_report import error_code_for
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.types.coerce import coerce_float
from palatium_ai.core.types.embeddings import assert_vector_dim
from palatium_ai.core.types.retrieval import DEFAULT_RRF_K, HybridFusion
from palatium_ai.domain.memory.pii import mask_memory_value
from palatium_ai.domain.memory.promotion import DEFAULT_PROMOTE_CLAIM_SECONDS, PromotionCandidate
from palatium_ai.domain.memory.scoring import merge_hybrid_memory_hits, rank_by_search_importance
from palatium_ai.domain.memory.types import (
    MEMORY_EXPLICIT_WRITE_KEY,
    MEMORY_TRUST_KEY,
    MEMORY_VERIFIED_ANCHOR_KEY,
    MemoryType,
    resolve_memory_trust,
)
from palatium_ai.domain.policies.retention import DEFAULT_RETENTION_WINDOWS, RetentionPolicy, RetentionWindows
from palatium_ai.infrastructure.database.models.memory_entry import MemoryEntryORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from palatium_ai.infrastructure.memory.query_embedding_cache import QueryEmbeddingCache
from palatium_ai.infrastructure.memory.user_scope import resolve_user_id

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from palatium_ai.domain.ports.embeddings import EmbeddingPort

_VALID_MEMORY_TYPES: frozenset[str] = frozenset({"preference", "fact", "incident", "episode"})
logger = structlog.get_logger(__name__)


def merge_hybrid_scores(
    fts_hits: list[tuple[str, float, dict[str, object]]],
    vector_hits: list[tuple[str, float, dict[str, object]]],
    *,
    limit: int,
    fusion: HybridFusion = "rrf",
    rrf_k: int = DEFAULT_RRF_K,
    now: datetime | None = None,
) -> list[dict[str, object]]:
    """Adapter for tests/perf — domain merge + search-time importance (M2)."""
    return merge_hybrid_memory_hits(
        fts_hits,
        vector_hits,
        limit=limit,
        fusion=fusion,
        rrf_k=rrf_k,
        now=now,
    )


def encode_namespace(namespace: tuple[str, ...]) -> str:
    """Stable string key for namespace tuple."""
    return "/".join(part.replace("/", "_") for part in namespace)


def decode_namespace(encoded: str) -> tuple[str, ...]:
    """Inverse of encode_namespace for slash-separated namespaces without embedded ``/``."""
    if not encoded:
        return ()
    return tuple(encoded.split("/"))


def normalize_memory_type(value: dict[str, object]) -> MemoryType:
    """Map stored value kind to canonical MemoryType."""
    raw = str(value.get("kind", "fact")).strip().lower()
    if raw in _VALID_MEMORY_TYPES:
        return raw  # type: ignore[return-value]  # membership не сужает str→MemoryType (017)
    return "fact"


def _active_memory_clause(*, now: datetime) -> Any:
    """Rows with no TTL (legacy) or future expires_at remain searchable."""
    return or_(MemoryEntryORM.expires_at.is_(None), MemoryEntryORM.expires_at > now)


def _claim_available_clause(*, now: datetime, lease_seconds: int = DEFAULT_PROMOTE_CLAIM_SECONDS) -> Any:
    """Unclaimed, or claimed by a promoter whose lease ran out (crashed process)."""
    return or_(
        MemoryEntryORM.promote_claimed_at.is_(None),
        MemoryEntryORM.promote_claimed_at <= now - timedelta(seconds=max(1, lease_seconds)),
    )


def _jsonb_text(value_expr: Any) -> Any:
    """``value->>'text'``; typed so a NULL/missing key compares with ``IS DISTINCT FROM``."""
    return func.jsonb_extract_path_text(value_expr, "text")


def _jsonb_flag_text(value_expr: Any, key: str) -> Any:
    """Lower-cased ``value->>key`` with a ``""`` fallback — comparable without NULLs."""
    return func.lower(func.btrim(func.coalesce(func.jsonb_extract_path_text(value_expr, key), "")))


def _jsonb_anchor(value_expr: Any) -> Any:
    """``value->>'verified_at'`` as timestamptz, or NULL when absent/unreadable.

    The regex guard is deliberate: a hand-edited value must not turn ``put`` into a
    failing cast (the write would abort the turn). Garbage falls through to
    ``created_at``, which can only make the ceiling earlier — fail-closed.
    """
    raw = func.jsonb_extract_path_text(value_expr, MEMORY_VERIFIED_ANCHOR_KEY)
    guarded = case((raw.op("~")(r"^\d{4}-\d{2}-\d{2}T"), raw), else_=None)
    return cast(guarded, DateTime(timezone=True))


def _days_interval(days: int) -> Any:
    """``interval '<n> days'`` without string interpolation of an unchecked value."""
    return func.make_interval(0, 0, 0, int(days))


def _stamp_verified(value_expr: Any, anchor: Any) -> Any:
    """Stamp ``trust='verified'`` and the period anchor on the stored value."""
    anchored = func.jsonb_set(
        value_expr,
        literal_column("'{verified_at}'"),
        func.to_jsonb(cast(anchor, Text)),
        True,
    )
    return func.jsonb_set(
        anchored,
        literal_column("'{trust}'"),
        literal_column("to_jsonb('verified'::text)"),
        True,
    )


def _with_inferred_trust(value_expr: Any) -> Any:
    """Demote the stored value to ``inferred`` — the ceiling's only visible consequence."""
    return func.jsonb_set(
        value_expr,
        literal_column("'{trust}'"),
        literal_column("to_jsonb('inferred'::text)"),
        True,
    )


def _existing_verified_trust() -> Any:
    """SQL predicate: the row being updated resolves to ``verified`` (ADR 0008).

    Mirrors ``domain.memory.types.resolve_memory_trust`` on the *stored* JSON: a valid
    stamp wins; without one, a truthy ``explicit_write`` means ``verified``; anything else
    is ``inferred``. Used by ``put`` to make trust monotone against a plain re-save.
    """
    stamped = _jsonb_flag_text(MemoryEntryORM.value, MEMORY_TRUST_KEY)
    explicit = _jsonb_flag_text(MemoryEntryORM.value, MEMORY_EXPLICIT_WRITE_KEY)
    return or_(
        stamped == "verified",
        and_(
            ~stamped.in_(("verified", "inferred", "quarantined")),
            explicit.in_(("true", "1", "yes")),
        ),
    )


class PostgresMemoryPort:
    """Implements MemoryPort against ``memory.entries`` with user_id scope + hybrid search."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        embeddings: EmbeddingPort | None = None,
        retention_windows: RetentionWindows | None = None,
        hybrid_fusion: HybridFusion = "rrf",
        rrf_k: int = DEFAULT_RRF_K,
        half_life_days: float = 7.0,
    ) -> None:
        self._session_factory = session_factory
        self._embeddings = embeddings
        self._windows = retention_windows or DEFAULT_RETENTION_WINDOWS
        self._hybrid_fusion: HybridFusion = hybrid_fusion
        self._rrf_k = rrf_k
        self._half_life_days = float(half_life_days)
        # One embed per (user, question) per turn — the three namespaces share it (2026-11-30).
        self._query_vectors = QueryEmbeddingCache()

    async def put(self, *, namespace: tuple[str, ...], key: str, value: dict[str, object]) -> None:
        """Upsert a memory item under namespace/key.

        Rewriting an existing row must not buy it more life than policy allows (060.8,
        ``RetentionPolicy.memory_expires_at``: "PII clock = created_at only"). Two
        invariants are enforced *in the conflict branch*, atomically:

        * ``contains_pii`` is **sticky** (existing OR incoming). Clearing it through a
          plain re-save would reclassify the row as medium and silently extend PII
          retention — declassification has to be an explicit retention/anonymise action,
          not a side effect of the next write.
        * ``trust`` is sticky in the safe direction (ADR 0008): a ``verified`` row is never
          downgraded by a re-save that carries no stamp or ``inferred`` — the write is
          applied, the provenance is not. Promotion ``inferred → verified`` still needs the
          explicit axis, and an incoming ``quarantined`` is never washed off. A blocked
          downgrade is counted (``palatium_memory_trust_downgrade_blocked_total``) rather
          than raised: raising would let a benign re-save fail the whole turn.
        * for a PII row (before or after the write) the expiry is ``LEAST(old, new)``:
          a re-save never pushes an existing deadline out. A verified row slides with
          ``GREATEST(old, new)`` — activity extends it, a plain re-save cannot shorten it.
          An ``inferred`` row keeps the short clock (``LEAST``).

        Deliberate consequence: an expired-but-not-yet-swept PII row does not come back to
        life through a re-save (search already hides it past ``expires_at``). A genuinely new
        PII statement is a *new* row: extract derives the key from the text digest, so a
        different text already gets a different key.

        Promotion marker follows the *content*, not the write (M5 audit F5): replacing the
        text (or kind) clears ``promoted_at``, so the next promote batch can carry the new
        value to the graph. Without it the graph keeps the first statement forever —
        ``list_promotion_candidates`` filters ``promoted_at IS NULL`` and never sees the row
        again. Provenance-only churn (``source_task_id``, confidence) deliberately does not
        reset the marker: a retried extract of the same sentence must not re-run promote.
        """
        user_id = resolve_user_id(namespace, value)
        ns = encode_namespace(namespace)
        search_blob = _search_blob(value)
        memory_type = normalize_memory_type(value)
        importance = max(0.0, min(1.0, coerce_float(value.get("importance", value.get("confidence", 0.0)))))
        contains_pii = bool(value.get("contains_pii", False))
        trust = resolve_memory_trust(value)
        incoming_verified = trust == "verified"
        incoming_inferred = trust == "inferred"
        now = datetime.now(UTC)
        expires_at = RetentionPolicy.memory_expires_at(
            memory_type=memory_type,
            contains_pii=contains_pii,
            created_at=now,
            windows=self._windows,
            trust=trust,
        )
        if incoming_verified:
            # The first write of a verification period starts it, and the row can never be
            # born past the ceiling. The stamp is overwritten by the conflict branch, which
            # reads the *existing* anchor: a plain re-save must not restart the year.
            anchor = RetentionPolicy.verified_anchor(created_at=now, incoming=value, now=now)
            value = {**value, MEMORY_VERIFIED_ANCHOR_KEY: anchor.isoformat()}
            expires_at = min(
                expires_at,
                RetentionPolicy.verified_ceiling(anchor=anchor, windows=self._windows),
            )
        embedding: list[float] | None = None
        if self._embeddings is not None and search_blob.strip():
            try:
                vectors = await self._embeddings.embed([search_blob])
            except Exception as exc:  # noqa: BLE001  # provider boundary: the write must land, recall degrades to FTS
                # An unreachable embedding provider does not fail the write: the row is
                # stored below with ``embedding = NULL`` and ``_search_fts`` still returns
                # it, so the user's fact is not lost. The trade is silent — recall quality
                # drops — which is why the failure is counted rather than only logged.
                # The log carries the class name; the metric carries the closed
                # ``ErrorCode`` (``str(exc)`` may embed a key or a user quote).
                logger.warning(
                    "memory.put.embedding_failed",
                    error_type=type(exc).__name__,
                )
                agent_metrics.record_memory_embedding_failed(stage="put", error_type=error_code_for(exc))
                vectors = []
            if vectors:
                # Deliberately outside the ``except``: a wrong dimension is a schema
                # breach (060), not a provider outage — it must stay loud instead of
                # silently storing ``NULL`` forever.
                embedding = vectors[0]
                assert_vector_dim(schema="memory", vector_len=len(embedding))

        agent_metrics.record_memory_entry_size(
            memory_type=memory_type,
            size_bytes=len(json.dumps(value, ensure_ascii=False).encode("utf-8")),
        )

        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            stmt = insert(MemoryEntryORM).values(
                user_id=user_id,
                namespace=ns,
                entry_key=key,
                memory_type=memory_type,
                value=value,
                search_text=search_blob,
                importance=importance,
                contains_pii=contains_pii,
                embedding=embedding,
                expires_at=expires_at,
            )
            excluded = stmt.excluded
            # Unqualified columns in DO UPDATE SET are the *existing* row (Postgres
            # semantics); ``least`` ignores NULL, so legacy rows without a deadline take
            # the incoming one.
            pii_after_write = or_(MemoryEntryORM.contains_pii, excluded.contains_pii)
            # Trust is monotone in one direction only (ADR 0008): a row a human confirmed
            # never degrades because the next extract re-saved it without a stamp or with
            # ``inferred``. Promotion still requires the explicit axis — only an incoming
            # ``verified`` stamps/keeps ``verified``. Quarantine is *not* overridden here:
            # an incoming quarantine must not be washed off by a verified re-write.
            existing_verified = _existing_verified_trust()
            # Content identity = the promoted payload (text + kind). Comparing the whole
            # ``value`` would reset the marker on provenance fields that change between
            # extract retries, turning every retry into a fresh graph write.
            content_changed = or_(
                _jsonb_text(excluded.value).is_distinct_from(_jsonb_text(MemoryEntryORM.value)),
                excluded.memory_type.is_distinct_from(MemoryEntryORM.memory_type),
            )
            strict_expiry = func.least(MemoryEntryORM.expires_at, excluded.expires_at)
            # Sliding: activity extends the window, but a write can never *shorten* a row
            # that is (or is becoming) verified — a plain re-save computes a 7-day
            # ``inferred`` deadline, and GREATEST keeps the longer of the two.
            sliding_expiry = func.greatest(MemoryEntryORM.expires_at, excluded.expires_at)
            # --- absolute ceiling of one verification period (ADR 0008 / I22) -----------
            # The anchor is the *existing* row's ``verified_at`` (falling back to its
            # ``created_at``). An explicit human confirmation starts a new period; the
            # anchor stamped into ``excluded.value`` by the insert path is deliberately not
            # consulted here, otherwise every re-save would restart the year and the cap
            # would be decorative.
            anchor_after: Any = case(
                (
                    _jsonb_flag_text(excluded.value, MEMORY_EXPLICIT_WRITE_KEY).in_(("true", "1", "yes")),
                    func.now(),
                ),
                (_jsonb_anchor(MemoryEntryORM.value).is_not(None), _jsonb_anchor(MemoryEntryORM.value)),
                else_=MemoryEntryORM.created_at,
            )
            ceiling = anchor_after + _days_interval(self._windows.memory_verified_max_days)
            past_ceiling = func.now() >= ceiling
            inferred_expiry = func.now() + _days_interval(self._windows.memory_inferred_days)
            capped_slide = func.least(sliding_expiry, ceiling)
            # A verified row survives an inferred re-save only while its period is open.
            stays_verified = and_(existing_verified, ~past_ceiling)
            if incoming_inferred:
                # A verified row holds its stamp and its window; an inferred one keeps the
                # short clock (PII still wins over both). Past the ceiling the stamp is not
                # held: the fact continues as a guess for the re-confirmation window.
                value_after: Any = case(
                    (stays_verified, _stamp_verified(excluded.value, anchor_after)),
                    else_=excluded.value,
                )
                expires_after: Any = case(
                    (pii_after_write, strict_expiry),
                    (stays_verified, capped_slide),
                    (existing_verified, inferred_expiry),
                    else_=strict_expiry,
                )
            elif incoming_verified:
                value_after = case(
                    (past_ceiling, _with_inferred_trust(excluded.value)),
                    else_=_stamp_verified(excluded.value, anchor_after),
                )
                expires_after = case(
                    (pii_after_write, strict_expiry),
                    (past_ceiling, inferred_expiry),
                    else_=capped_slide,
                )
            else:
                # Quarantined (or any future axis): no stickiness, pre-existing clock rules.
                value_after = excluded.value
                expires_after = case((pii_after_write, strict_expiry), else_=excluded.expires_at)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_memory_entries_user_ns_key",
                set_={
                    "value": value_after,
                    "search_text": excluded.search_text,
                    "memory_type": excluded.memory_type,
                    "importance": excluded.importance,
                    "contains_pii": pii_after_write,
                    "embedding": excluded.embedding,
                    "expires_at": expires_after,
                    # F5: new content is not promoted yet, even when the row was promoted
                    # before; the claim is dropped too, or a stale claim would block the
                    # re-promote for the rest of its lease.
                    "promoted_at": case(
                        (content_changed, None),
                        else_=MemoryEntryORM.promoted_at,
                    ),
                    "promote_claimed_at": case(
                        (content_changed, None),
                        else_=MemoryEntryORM.promote_claimed_at,
                    ),
                },
            )
            # RETURNING lets the write report the *effective* provenance instead of
            # guessing: a blocked downgrade is a visible event, not a silent rewrite.
            stored_value = (await session.execute(stmt.returning(MemoryEntryORM.value))).scalar_one_or_none()
            await session.commit()
        if incoming_inferred and isinstance(stored_value, dict) and resolve_memory_trust(stored_value) == "verified":
            agent_metrics.record_memory_trust_downgrade_blocked()
            logger.info(
                "memory.trust_downgrade_blocked",
                namespace=ns,
                entry_key=key,
                # Names only: a memory value is user content and stays out of logs (020).
            )
        if incoming_verified and isinstance(stored_value, dict) and resolve_memory_trust(stored_value) == "inferred":
            # The only path that can turn a verified write into ``inferred`` is the ceiling.
            # The mirror case (an inferred re-save of an already-verified row past the
            # ceiling) demotes silently: after the write it is byte-identical to a normal
            # inferred row, so counting it would need a second read. The next explicit
            # confirmation of that row is counted here, and the row expires on the short
            # clock if nobody gives one.
            agent_metrics.record_memory_verified_ceiling()
            logger.info("memory.verified_ceiling_demoted", namespace=ns, entry_key=key)

    async def get(self, *, namespace: tuple[str, ...], key: str) -> dict[str, object] | None:
        """Fetch one item or None (expired rows are invisible)."""
        user_id = resolve_user_id(namespace)
        ns = encode_namespace(namespace)
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            result = await session.execute(
                select(MemoryEntryORM).where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == ns,
                    MemoryEntryORM.entry_key == key,
                    _active_memory_clause(now=now),
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            return _payload_from_row(row, score=0.0)

    async def list_entries(
        self,
        *,
        namespace: tuple[str, ...],
        limit: int = 32,
    ) -> list[dict[str, object]]:
        """List active entries in a namespace (newest first; owner-scoped via RLS)."""
        user_id = resolve_user_id(namespace)
        ns = encode_namespace(namespace)
        safe_limit = max(1, min(limit, 128))
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            result = await session.execute(
                select(MemoryEntryORM)
                .where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == ns,
                    _active_memory_clause(now=now),
                )
                .order_by(MemoryEntryORM.created_at.desc())
                .limit(safe_limit)
            )
            rows = result.scalars().all()
            return [_payload_from_row(row, score=0.0) for row in rows]

    async def search(
        self,
        *,
        namespace: tuple[str, ...],
        query: str,
        limit: int = 8,
    ) -> list[dict[str, object]]:
        """Hybrid retrieve: pgvector + FTS → fusion → search-time importance (060.2)."""
        user_id = resolve_user_id(namespace)
        ns = encode_namespace(namespace)
        safe_limit = max(1, min(limit, 32))
        cleaned = query.strip()
        if not cleaned:
            return []

        started = time.perf_counter()
        try:
            now = datetime.now(UTC)
            fts_hits = await self._search_fts(user_id=user_id, namespace=ns, query=cleaned, limit=safe_limit)
            vector_hits: list[tuple[str, float, dict[str, object]]] = []
            if self._embeddings is not None:
                try:
                    vector = await self._query_vectors.vector_for(
                        user_id=user_id,
                        query=cleaned,
                        embedder=self._embeddings,
                    )
                    if vector is not None:
                        vector_hits = await self._search_vector(
                            user_id=user_id,
                            namespace=ns,
                            query=cleaned,
                            limit=safe_limit,
                            vector=vector,
                        )
                except Exception as exc:  # noqa: BLE001  # optional vector recall degrades to lexical search
                    logger.warning(
                        "memory.search.embedding_failed",
                        error_type=type(exc).__name__,
                    )
            if fts_hits or vector_hits:
                return merge_hybrid_memory_hits(
                    fts_hits,
                    vector_hits,
                    limit=safe_limit,
                    fusion=self._hybrid_fusion,
                    rrf_k=self._rrf_k,
                    now=now,
                    half_life_days=self._half_life_days,
                )
            token_hits = await self._search_token_overlap(
                user_id=user_id,
                namespace=ns,
                query=cleaned,
                limit=max(safe_limit * 2, safe_limit),
            )
            return rank_by_search_importance(
                token_hits,
                limit=safe_limit,
                now=now,
                half_life_days=self._half_life_days,
            )
        finally:
            agent_metrics.record_memory_query_duration(time.perf_counter() - started)

    async def forget(self, *, namespace: tuple[str, ...], key: str) -> bool:
        """Delete one memory entry scoped by user_id + namespace + key."""
        user_id = resolve_user_id(namespace)
        ns = encode_namespace(namespace)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            result = await session.execute(
                delete(MemoryEntryORM).where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == ns,
                    MemoryEntryORM.entry_key == key,
                )
            )
            await session.commit()
            return bool(getattr(result, "rowcount", 0))

    async def clear_namespace(
        self,
        *,
        user_id: str,
        namespaces: tuple[tuple[str, ...], ...] | None = None,
    ) -> int:
        """Bulk-delete medium rows for ``user_id`` (RLS); optional namespace filter."""
        uid = user_id.strip()
        if not uid:
            return 0
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            clause = [MemoryEntryORM.user_id == uid]
            if namespaces is not None:
                encoded = [encode_namespace(ns) for ns in namespaces]
                if not encoded:
                    return 0
                clause.append(MemoryEntryORM.namespace.in_(encoded))
            result = await session.execute(delete(MemoryEntryORM).where(*clause))
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    async def bump_access(self, *, namespace: tuple[str, ...], key: str) -> int:
        """Increment access_frequency; return new count (0 if missing)."""
        user_id = resolve_user_id(namespace)
        ns = encode_namespace(namespace)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            stmt = (
                update(MemoryEntryORM)
                .where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == ns,
                    MemoryEntryORM.entry_key == key,
                )
                .values(
                    access_frequency=MemoryEntryORM.access_frequency + 1,
                    last_accessed=datetime.now(UTC),
                )
                .returning(MemoryEntryORM.access_frequency)
            )
            result = await session.execute(stmt)
            await session.commit()
            count = result.scalar_one_or_none()
            return int(count or 0)

    async def list_promotion_candidates(
        self,
        *,
        user_id: str,
        min_access_frequency: int,
        min_importance: float,
        limit: int = 32,
    ) -> list[PromotionCandidate]:
        """Rows for one RLS user_id not yet promoted that meet hard floors."""
        uid = user_id.strip()
        if not uid:
            return []
        safe_limit = max(1, min(limit, 128))
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            result = await session.execute(
                select(MemoryEntryORM)
                .where(
                    MemoryEntryORM.user_id == uid,
                    MemoryEntryORM.promoted_at.is_(None),
                    # A row another promoter is working on is not a candidate *now*; an
                    # expired lease is (its owner died) — same rule as claim_promotion.
                    _claim_available_clause(now=now),
                    MemoryEntryORM.access_frequency >= min_access_frequency,
                    MemoryEntryORM.importance >= min_importance,
                    _active_memory_clause(now=now),
                )
                .order_by(MemoryEntryORM.access_frequency.desc(), MemoryEntryORM.importance.desc())
                .limit(safe_limit)
            )
            rows = list(result.scalars().all())
        candidates: list[PromotionCandidate] = []
        for row in rows:
            text = str(row.value.get("text", "")).strip() if isinstance(row.value, dict) else ""
            if not text:
                text = (row.search_text or "").strip()[:2000]
            if not text:
                continue
            confidence = _value_confidence(row.value if isinstance(row.value, dict) else {})
            value_dict = row.value if isinstance(row.value, dict) else {}
            contains_pii = bool(row.contains_pii or value_dict.get("contains_pii", False))
            candidates.append(
                PromotionCandidate(
                    namespace=decode_namespace(row.namespace),
                    entry_key=row.entry_key,
                    text=text[:2000],
                    kind=str(row.memory_type or "fact")[:32],
                    importance=float(row.importance or 0.0),
                    access_frequency=int(row.access_frequency or 0),
                    user_id=row.user_id,
                    confidence=confidence,
                    contains_pii=contains_pii,
                    last_accessed=row.last_accessed,
                    promoted_at=row.promoted_at,
                    trust=resolve_memory_trust(value_dict),
                )
            )
        return candidates

    async def list_corroboration_entries(
        self,
        *,
        user_id: str,
        limit: int = 256,
    ) -> list[tuple[tuple[str, ...], str, dict[str, object]]]:
        """Active rows for one RLS owner (newest first) — batch trust upgrades (ADR 0008).

        Returns ``(namespace, entry_key, value)`` triples for
        :meth:`MemoryCorroborationService.entries_from_items`. Cross-namespace
        peers are filtered inside ``propose_trust_upgrades``.
        """
        uid = user_id.strip()
        if not uid:
            return []
        safe_limit = max(1, min(int(limit), 512))
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            result = await session.execute(
                select(MemoryEntryORM)
                .where(
                    MemoryEntryORM.user_id == uid,
                    _active_memory_clause(now=now),
                )
                .order_by(MemoryEntryORM.created_at.desc())
                .limit(safe_limit)
            )
            rows = list(result.scalars().all())
        out: list[tuple[tuple[str, ...], str, dict[str, object]]] = []
        for row in rows:
            value = row.value if isinstance(row.value, dict) else {}
            out.append((decode_namespace(row.namespace), row.entry_key, dict(value)))
        return out

    async def claim_promotion(
        self,
        *,
        namespace: tuple[str, ...],
        key: str,
        lease_seconds: int = DEFAULT_PROMOTE_CLAIM_SECONDS,
    ) -> bool:
        """Reserve the row for this promoter (compare-and-set in one UPDATE)."""
        user_id = resolve_user_id(namespace)
        ns = encode_namespace(namespace)
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            stmt = (
                update(MemoryEntryORM)
                .where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == ns,
                    MemoryEntryORM.entry_key == key,
                    MemoryEntryORM.promoted_at.is_(None),
                    _claim_available_clause(now=now, lease_seconds=lease_seconds),
                )
                .values(promote_claimed_at=now)
            )
            result = await session.execute(stmt)
            await session.commit()
            return bool(getattr(result, "rowcount", 0))

    async def release_promotion(self, *, namespace: tuple[str, ...], key: str) -> bool:
        """Drop this promoter's reservation after a non-promoting outcome."""
        user_id = resolve_user_id(namespace)
        ns = encode_namespace(namespace)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            stmt = (
                update(MemoryEntryORM)
                .where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == ns,
                    MemoryEntryORM.entry_key == key,
                    MemoryEntryORM.promoted_at.is_(None),
                    MemoryEntryORM.promote_claimed_at.is_not(None),
                )
                .values(promote_claimed_at=None)
            )
            result = await session.execute(stmt)
            await session.commit()
            return bool(getattr(result, "rowcount", 0))

    async def mark_promoted(self, *, namespace: tuple[str, ...], key: str) -> bool:
        """Stamp promoted_at and drop the claim; True when a row was updated."""
        user_id = resolve_user_id(namespace)
        ns = encode_namespace(namespace)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            stmt = (
                update(MemoryEntryORM)
                .where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == ns,
                    MemoryEntryORM.entry_key == key,
                    MemoryEntryORM.promoted_at.is_(None),
                )
                .values(promoted_at=datetime.now(UTC), promote_claimed_at=None)
            )
            result = await session.execute(stmt)
            await session.commit()
            return bool(getattr(result, "rowcount", 0))

    async def sweep_expired_for_user(
        self,
        *,
        user_id: str,
        limit: int | None = None,
        now: datetime | None = None,
    ) -> int:
        """Hard-delete expired medium-term rows for one owner (RLS-scoped)."""
        uid = user_id.strip()
        if not uid:
            return 0
        cutoff = now or datetime.now(UTC)
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            msg = "sweep cutoff must be timezone-aware (UTC)"
            raise ValueError(msg)
        batch = self._windows.batch_size if limit is None else max(1, min(limit, 5000))
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            candidate_ids = (
                (
                    await session.execute(
                        select(MemoryEntryORM.id)
                        .where(
                            MemoryEntryORM.user_id == uid,
                            MemoryEntryORM.expires_at.is_not(None),
                            MemoryEntryORM.expires_at <= cutoff,
                        )
                        .order_by(MemoryEntryORM.expires_at.asc())
                        .limit(batch)
                    )
                )
                .scalars()
                .all()
            )
            if not candidate_ids:
                return 0
            result = await session.execute(
                delete(MemoryEntryORM).where(
                    MemoryEntryORM.user_id == uid,
                    MemoryEntryORM.id.in_(list(candidate_ids)),
                )
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    async def _search_fts(
        self,
        *,
        user_id: str,
        namespace: str,
        query: str,
        limit: int,
    ) -> list[tuple[str, float, dict[str, object]]]:
        ts_vector = func.to_tsvector("simple", MemoryEntryORM.search_text)
        ts_query = func.plainto_tsquery("simple", query)
        rank = cast(func.ts_rank_cd(ts_vector, ts_query), Float)
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            result = await session.execute(
                select(MemoryEntryORM, rank.label("rank"))
                .where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == namespace,
                    ts_vector.op("@@")(ts_query),
                    _active_memory_clause(now=now),
                )
                .order_by(rank.desc(), MemoryEntryORM.importance.desc())
                .limit(limit)
            )
            rows = result.all()
        return [
            (
                row.entry_key,
                float(score or 0.0),
                _payload_from_row(row, float(score or 0.0)),
            )
            for row, score in rows
        ]

    async def _search_vector(
        self,
        *,
        user_id: str,
        namespace: str,
        query: str,
        limit: int,
        vector: list[float] | None = None,
    ) -> list[tuple[str, float, dict[str, object]]]:
        if self._embeddings is None:
            msg = "vector search requires embeddings client"
            raise RuntimeError(msg)
        if vector is None:
            vectors = await self._embeddings.embed([query])
            if not vectors:
                return []
            vector = vectors[0]
        query_vec = vector
        assert_vector_dim(schema="memory", vector_len=len(query_vec))
        distance = MemoryEntryORM.embedding.cosine_distance(query_vec)
        similarity = (1.0 - distance).label("similarity")
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            result = await session.execute(
                select(MemoryEntryORM, similarity)
                .where(
                    MemoryEntryORM.user_id == user_id,
                    MemoryEntryORM.namespace == namespace,
                    MemoryEntryORM.embedding.is_not(None),
                    _active_memory_clause(now=now),
                )
                .order_by(distance.asc(), MemoryEntryORM.importance.desc())
                .limit(limit)
            )
            rows = result.all()
        return [
            (
                row.entry_key,
                max(0.0, float(score or 0.0)),
                _payload_from_row(row, max(0.0, float(score or 0.0))),
            )
            for row, score in rows
        ]

    async def _search_token_overlap(
        self,
        *,
        user_id: str,
        namespace: str,
        query: str,
        limit: int,
    ) -> list[dict[str, object]]:
        tokens = {t for t in re.findall(r"[a-zA-Zа-яА-Я0-9_]{2,}", query.lower())}
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, user_id)
            filters = [
                MemoryEntryORM.user_id == user_id,
                MemoryEntryORM.namespace == namespace,
                _active_memory_clause(now=now),
            ]
            if tokens:
                filters.append(or_(*[MemoryEntryORM.search_text.ilike(f"%{token}%") for token in list(tokens)[:8]]))
            result = await session.execute(select(MemoryEntryORM).where(*filters).limit(200))
            rows = list(result.scalars().all())
        scored: list[tuple[float, dict[str, object]]] = []
        for row in rows:
            blob = row.search_text.lower()
            overlap = float(sum(1 for token in tokens if token in blob)) if tokens else 1.0
            confidence = _value_confidence(row.value)
            score = overlap * (0.5 + 0.5 * confidence)
            if score > 0:
                scored.append((score, _payload_from_row(row, score)))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item for _, item in scored[:limit]]


def _search_blob(value: dict[str, object]) -> str:
    parts: list[str] = []
    for key, item in value.items():
        parts.append(str(key))
        parts.append(str(item))
    return " ".join(parts)


def _value_confidence(value: dict[str, Any]) -> float:
    return max(0.0, min(1.0, coerce_float(value.get("confidence", 0.0))))


def _payload_from_row(row: MemoryEntryORM, score: float) -> dict[str, object]:
    payload = mask_memory_value(dict(row.value), contains_pii=row.contains_pii)
    enriched = _with_score(payload, score, entry_key=row.entry_key)
    enriched["_access_frequency"] = int(row.access_frequency or 0)
    if row.last_accessed is not None:
        enriched["_last_accessed"] = row.last_accessed.isoformat()
    if row.created_at is not None:
        enriched["_created_at"] = row.created_at.isoformat()
    return enriched


def _with_score(value: dict[str, object], score: float, *, entry_key: str = "") -> dict[str, object]:
    enriched = dict(value)
    enriched["_score"] = round(score, 4)
    key = entry_key or str(value.get("_entry_key", "")).strip()
    if key:
        enriched["_entry_key"] = key
    return enriched
