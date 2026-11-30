# src/palatium_ai/domain/policies/retention.py

"""Pure retention schedule: class → window → disposition (plans/global-retention)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.memory.types import (
    MEMORY_EXPLICIT_WRITE_KEY,
    MEMORY_VERIFIED_ANCHOR_KEY,
    MemoryType,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

RetentionAction = Literal["delete", "archive", "anonymize", "report_only"]

RetentionClass = Literal[
    "session_transcript",
    "sanitation_backup",
    "memory_medium",
    "memory_episode",
    "memory_pii",
    "attachment_attach",
    "attachment_index",
    "attachment_pii",
    "knowledge_orphan",
    "mcp_tool_call",
    "neo4j_memory_fact",
    "audit_chain",
    "checkpointer",
    "redis_ephemeral",
    "observability_ops",
    "observability_llm",
    "backup_snapshots",
    "processor_external",
    "report_only",
]

# Classes backed by ``memory.entries`` (PII wins on row classification, 060).
MEMORY_RETENTION_CLASSES: tuple[RetentionClass, ...] = (
    "memory_medium",
    "memory_episode",
    "memory_pii",
)

ALL_RETENTION_CLASSES: tuple[RetentionClass, ...] = (
    "session_transcript",
    "sanitation_backup",
    *MEMORY_RETENTION_CLASSES,
    "attachment_attach",
    "attachment_index",
    "attachment_pii",
    "knowledge_orphan",
    "mcp_tool_call",
    "neo4j_memory_fact",
    "audit_chain",
    "checkpointer",
    "redis_ephemeral",
    "observability_ops",
    "observability_llm",
    "backup_snapshots",
    "processor_external",
    "report_only",
)


class RetentionWindows(BaseModel, frozen=True):
    """Numeric schedule injected from RetentionConfig (core → wiring → domain)."""

    session_days: int = Field(default=30, ge=1, le=3650)
    memory_medium_days: int = Field(default=30, ge=1, le=3650)
    memory_episode_days: int = Field(default=365, ge=1, le=3650)
    memory_pii_days: int = Field(default=90, ge=1, le=3650)
    #: ADR 0008 / ASI-06 O3: extract/compact ``inferred`` facts expire sooner than HITL-verified.
    memory_inferred_days: int = Field(default=7, ge=1, le=3650)
    #: Absolute ceiling on one verification period of a ``verified`` fact. Activity and
    #: plain re-saves may slide ``expires_at`` inside it; only a human confirmation starts
    #: a new period. 365 keeps a long-lived preference across a year of re-saves while
    #: forcing one deliberate "yes" per year (data minimisation, DSGVO Art. 5(1)(e)).
    memory_verified_max_days: int = Field(default=365, ge=1, le=3650)
    #: Report lead window, not a retention rule: the nightly job counts verified facts
    #: whose verification period ends within this many days (0 = already past the ceiling).
    #: It neither extends a deadline nor deletes anything — a measurement, so the
    #: re-confirmation UX can be sized before it is built (memory-max-pro §16).
    memory_verified_lead_days: int = Field(default=30, ge=0, le=365)
    attachment_pii_days: int = Field(default=90, ge=1, le=3650)
    knowledge_orphan_days: int = Field(default=7, ge=1, le=3650)
    graph_pii_days: int = Field(default=90, ge=1, le=3650)
    audit_hot_days: int = Field(default=90, ge=1, le=3650)
    checkpoint_days: int = Field(default=30, ge=1, le=3650)
    session_ttl_seconds: int = Field(default=1800, ge=60, le=30 * 24 * 3600)
    langfuse_days: int = Field(default=30, ge=1, le=3650)
    mcp_archive_days: int = Field(default=90, ge=1, le=3650)
    mcp_purge_years: int = Field(default=3, ge=1, le=50)
    batch_size: int = Field(default=200, ge=1, le=5000)
    anonymize_grace_days: int = Field(default=7, ge=0, le=90)


DEFAULT_RETENTION_WINDOWS = RetentionWindows()

#: k-anonymity floor for the re-confirmation report. The count is cross-tenant and carries no
#: user, key or text — but a cohort of 1..4 verified facts can still single out one person to
#: whoever reads the dashboard. Below this floor the RPC returns ``NULL`` instead of a number,
#: and the job publishes "suppressed", never a small value (memory-max-pro §18).
VERIFIED_RECONFIRM_MIN_COHORT = 5


class RetentionDecision(BaseModel, frozen=True):
    """Outcome of evaluating one candidate against policy."""

    retention_class: RetentionClass
    action: RetentionAction
    held: bool = False
    reason: str = ""


class RetentionPolicy:
    """Deterministic retention rules; clock injected (050)."""

    @staticmethod
    def effective_days(class_days: int, *, contains_pii: bool, pii_days: int) -> int:
        """PII never extends retention: min(class, pii) when flagged."""
        if class_days < 1 or pii_days < 1:
            msg = "retention days must be >= 1"
            raise ValueError(msg)
        if contains_pii:
            return min(class_days, pii_days)
        return class_days

    @staticmethod
    def memory_class(*, memory_type: MemoryType | str, contains_pii: bool) -> RetentionClass:
        """Map memory row axes to a retention class (PII wins)."""
        if contains_pii:
            return "memory_pii"
        if str(memory_type).strip().lower() == "episode":
            return "memory_episode"
        return "memory_medium"

    @staticmethod
    def memory_ttl_days(
        *,
        memory_type: MemoryType | str,
        contains_pii: bool,
        windows: RetentionWindows = DEFAULT_RETENTION_WINDOWS,
        trust: str | None = None,
    ) -> int:
        """Days until medium-term memory row expires (access does not extend PII).

        ``trust=inferred`` (ADR 0008) never exceeds ``memory_inferred_days`` and never
        exceeds the class window — unverified extract must not linger like HITL facts.
        """
        kind = RetentionPolicy.memory_class(memory_type=memory_type, contains_pii=contains_pii)
        if kind == "memory_pii":
            base = windows.memory_episode_days if str(memory_type).strip().lower() == "episode" else windows.memory_medium_days
            days = RetentionPolicy.effective_days(
                base,
                contains_pii=True,
                pii_days=windows.memory_pii_days,
            )
        elif kind == "memory_episode":
            days = windows.memory_episode_days
        else:
            days = windows.memory_medium_days
        if (trust or "").strip().lower() == "inferred":
            return min(days, windows.memory_inferred_days)
        return days

    @staticmethod
    def memory_expires_at(
        *,
        memory_type: MemoryType | str,
        contains_pii: bool,
        created_at: datetime,
        windows: RetentionWindows = DEFAULT_RETENTION_WINDOWS,
        trust: str | None = None,
    ) -> datetime:
        """Timezone-aware expiry from created_at + TTL (PII clock = created_at only)."""
        _require_aware(created_at)
        days = RetentionPolicy.memory_ttl_days(
            memory_type=memory_type,
            contains_pii=contains_pii,
            windows=windows,
            trust=trust,
        )
        return created_at + timedelta(days=days)

    @staticmethod
    def verified_ceiling(
        *,
        anchor: datetime,
        windows: RetentionWindows = DEFAULT_RETENTION_WINDOWS,
    ) -> datetime:
        """Last instant one verification period may reach (``anchor + ceiling``).

        This is a *hard* bound on how far a re-save can slide ``expires_at``, not a TTL:
        the row still expires by its class/PII clock first when that is earlier.
        """
        _require_aware(anchor)
        return anchor + timedelta(days=windows.memory_verified_max_days)

    @staticmethod
    def verified_anchor(
        *,
        created_at: datetime,
        stored: Mapping[str, object] | None = None,
        incoming: Mapping[str, object] | None = None,
        now: datetime,
    ) -> datetime:
        """Start of the current verification period, in precedence order.

        1. An **explicit human confirmation** in this write (``explicit_write`` truthy)
           starts a new period at ``now``: the cap binds automatic extension, not a person.
        2. An anchor already stored on the row survives a plain re-save — otherwise every
           extract retry would silently grant a fresh year and the cap would be decorative.
        3. An anchor carried *in* the incoming value (migration / explicit backfill) wins
           over the stored one.
        4. A row written before the field existed falls back to ``created_at``.
        """
        _require_aware(created_at)
        _require_aware(now)
        if _is_truthy_axis((incoming or {}).get(MEMORY_EXPLICIT_WRITE_KEY)):
            return now
        for candidate in (
            _coerce_aware((incoming or {}).get(MEMORY_VERIFIED_ANCHOR_KEY)),
            _coerce_aware((stored or {}).get(MEMORY_VERIFIED_ANCHOR_KEY)),
        ):
            if candidate is not None:
                return candidate
        return created_at

    @staticmethod
    def past_verified_ceiling(
        *,
        anchor: datetime,
        now: datetime,
        windows: RetentionWindows = DEFAULT_RETENTION_WINDOWS,
    ) -> bool:
        """True when this verification period is over: the fact must be re-confirmed.

        Reaching the ceiling **demotes** the row to ``inferred`` instead of deleting it:
        the fact stays visible for a short re-confirmation window (``memory_inferred_days``)
        and immediately stops rewriting the user's ask (I22), which is the part that must
        not happen on a guess. Deletion is the outcome only if nobody re-confirms and the
        short clock runs out — the same sweep that already reclaims inferred rows.
        """
        _require_aware(now)
        return now >= RetentionPolicy.verified_ceiling(anchor=anchor, windows=windows)

    @staticmethod
    def is_due(*, expires_at: datetime | None, now: datetime, held: bool = False) -> bool:
        """True when a row with expires_at may be reclaimed (hold vetoes)."""
        _require_aware(now)
        if held:
            return False
        if expires_at is None:
            return False
        aware = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
        return aware <= now

    @staticmethod
    def session_inactivity_cutoff(
        *,
        now: datetime,
        windows: RetentionWindows = DEFAULT_RETENTION_WINDOWS,
    ) -> datetime:
        """Sessions with updated_at strictly before this UTC instant are reclaimable."""
        _require_aware(now)
        return now - timedelta(days=windows.session_days)

    @staticmethod
    def checkpoint_inactivity_cutoff(
        *,
        now: datetime,
        windows: RetentionWindows = DEFAULT_RETENTION_WINDOWS,
    ) -> datetime:
        """Dual TTL: earlier of hot ``session_ttl_seconds`` and cold ``checkpoint_days``.

        Sessions with ``updated_at`` strictly before this UTC instant are reclaimable
        (inactive > hot **or** age > cold — equivalent to ``now - min(hot, cold)``).

        Reclaim runs on the retention CronJob cadence (ADR 0002), not as a native
        EXPIRE at ``T+session_ttl``; document ops accordingly (ADR 0003).
        """
        _require_aware(now)
        hot = timedelta(seconds=windows.session_ttl_seconds)
        cold = timedelta(days=windows.checkpoint_days)
        return now - min(hot, cold)

    @staticmethod
    def decide(
        retention_class: RetentionClass,
        *,
        held: bool = False,
        anonymized: bool = False,
    ) -> RetentionDecision:
        """Default disposition for a class (execute path still re-checks hold)."""
        if held:
            return RetentionDecision(
                retention_class=retention_class,
                action="report_only",
                held=True,
                reason="legal_hold",
            )
        if retention_class == "report_only":
            return RetentionDecision(retention_class=retention_class, action="report_only", reason="noop")
        if retention_class in {"audit_chain", "backup_snapshots", "processor_external"}:
            return RetentionDecision(
                retention_class=retention_class,
                action="report_only",
                reason="ops_documented_rotation",
            )
        if retention_class in {"memory_pii", "attachment_pii", "neo4j_memory_fact"} and not anonymized:
            return RetentionDecision(
                retention_class=retention_class,
                action="anonymize",
                reason="pii_then_grace_delete",
            )
        if retention_class == "mcp_tool_call":
            return RetentionDecision(
                retention_class=retention_class,
                action="archive",
                reason="archive_then_purge",
            )
        if retention_class in {
            "redis_ephemeral",
            "observability_ops",
            "observability_llm",
        }:
            return RetentionDecision(
                retention_class=retention_class,
                action="report_only",
                reason="platform_native_ttl",
            )
        return RetentionDecision(retention_class=retention_class, action="delete", reason="ttl_elapsed")

    @staticmethod
    def resolve_conflict_days(*windows: int) -> int:
        """When obligations overlap and selective purge is impossible: keep longest."""
        if not windows:
            msg = "at least one window required"
            raise ValueError(msg)
        if any(day < 1 for day in windows):
            msg = "retention days must be >= 1"
            raise ValueError(msg)
        return max(windows)


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        msg = "retention datetime must be timezone-aware (UTC)"
        raise ValueError(msg)


def _coerce_aware(raw: object) -> datetime | None:
    """Parse a stored anchor (ISO-8601 str or datetime); garbage is ignored, not raised.

    Fail-closed by construction: an unreadable anchor falls through to ``created_at``,
    which can only make the ceiling *earlier*, never later.
    """
    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.strip())
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _is_truthy_axis(raw: object) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() in {"1", "true", "yes"}
    return raw == 1
