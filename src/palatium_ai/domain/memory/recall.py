# src/palatium_ai/domain/memory/recall.py

"""Budgeted long-term memory recall (anti context-dumping)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from palatium_ai.domain.memory.types import MemoryTrust


class MemoryHit(BaseModel):
    """One recalled durable memory item."""

    model_config = {"frozen": True}

    text: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="fact", max_length=32)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    score: int = Field(default=0, ge=0)
    # Select tier: scratchpad | medium | graph (Super Brain SB0/SB3).
    source: str = Field(default="medium", max_length=32)
    #: Provenance (ADR 0008). Defaults to the *lowest* trust on purpose: a caller that does
    #: not know where a hit came from must not be able to make it rewrite the user's ask
    #: (fail-closed, see ``MemoryRecallBundle.rewrite_hint_texts``).
    trust: MemoryTrust = "inferred"


class MemoryHint(BaseModel):
    """One budgeted hint with its origin (D4b-2).

    Источник нужен потребителю, чтобы разложить подсказки по блокам промпта: пин
    scratchpad («сравни файлы») — не то же самое, что долгосрочное предпочтение, и
    склеенные в один блок они читаются моделью одинаково. ``trust`` отделяет
    подтверждённый факт от выведенного: только первый может участвовать в
    перефразировании запроса.
    """

    model_config = {"frozen": True}

    text: str = Field(min_length=1, max_length=4000)
    kind: str = Field(default="fact", max_length=32)
    #: ``scratchpad`` | ``medium`` | ``graph`` — как у ``MemoryHit.source``.
    source: str = Field(default="medium", max_length=32)
    #: ``verified`` | ``inferred`` | ``quarantined`` — как у ``MemoryHit.trust``.
    trust: MemoryTrust = "inferred"


class MemoryRecallBundle(BaseModel):
    """Bounded memory packet for Contextualizer / Intent (not full dump)."""

    model_config = {"frozen": True}

    thread_id: str = Field(min_length=1, max_length=128)
    hits: tuple[MemoryHit, ...] = ()
    max_items: int = Field(default=4, ge=1, le=8)
    max_chars: int = Field(default=800, ge=100, le=4000)

    def as_prompt_block(self) -> str:
        """Compact memory block under char/item budget."""
        if not self.hits:
            return "(no durable memory)"
        lines: list[str] = []
        used = 0
        for hit in self.hits[: self.max_items]:
            line = f"- [{hit.kind}] {hit.text.strip()}"
            if used + len(line) + 1 > self.max_chars:
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines) if lines else "(no durable memory)"

    @property
    def hint_texts(self) -> tuple[str, ...]:
        """Texts only (for ContextualizerInput), under the same char budget."""
        return tuple(record.text for record in self.hint_records())

    @property
    def rewrite_hint_texts(self) -> tuple[str, ...]:
        """Texts allowed to shape a *rewritten* query (ADR 0008, 055).

        Two kinds qualify and nothing else:

        * a scratchpad pin — the user's own words in this thread («сравни эти файлы»),
          which are the referent an anaphoric follow-up points back to;
        * a ``verified`` fact — a human approved it (HITL «запомни…», explicit write).

        An ``inferred`` fact is a hypothesis of extract: letting it fill a slot of the
        rewritten ask turns a guess into the user's own request (the same class as the
        assistant answering its own summary). ``quarantined`` never qualifies either.
        A graph fact qualifies only when its node carries ``verified`` provenance: an
        unlabelled node reads as ``inferred`` (``GraphFactRecord`` default), so the rule
        does not depend on which backend produced the hit.
        """
        return tuple(record.text for record in self.hint_records() if record.source == "scratchpad" or record.trust == "verified")

    @property
    def rewrite_dropped_hint_sources(self) -> tuple[str, ...]:
        """Sources of the budgeted hints that ``rewrite_hint_texts`` withheld.

        Same selection as :attr:`rewrite_hint_texts`, read the other way: one entry per
        dropped hint, so a caller can count them by source. Kept as data (not a metric
        call) because ``domain`` has no I/O; the composition layer turns it into
        ``palatium_memory_rewrite_hints_dropped_total{source=...}``. The debt is now mostly
        ``medium`` rows whose trust is ``inferred``; a graph node with recorded provenance
        is counted here only when that provenance is not ``verified``.
        """
        return tuple(
            record.source for record in self.hint_records() if record.source != "scratchpad" and record.trust != "verified"
        )

    def hint_records(self) -> tuple[MemoryHint, ...]:
        """Budgeted hints with ``kind`` and ``source`` — the one place the budget is spent.

        Built once so every view (``hint_texts``, kinds, note channel) sees the same
        clipped strings and cannot drift on a truncated hit (065, 010).
        """
        if not self.hits:
            return ()
        items: list[MemoryHint] = []
        used = 0
        for hit in self.hits[: self.max_items]:
            text = hit.text.strip()
            if not text:
                continue
            if used + len(text) + 1 > self.max_chars and items:
                break
            if used + len(text) + 1 > self.max_chars and not items:
                text = text[: max(0, self.max_chars - 1)]
            items.append(MemoryHint(text=text, kind=hit.kind, source=hit.source, trust=hit.trust))
            used += len(text) + 1
        return tuple(items)

    def restrict_kinds(
        self,
        *,
        kinds: tuple[str, ...] | None = None,
        pin_kinds: tuple[str, ...] | None = None,
    ) -> MemoryRecallBundle:
        """Drop hits outside ``kinds`` (durable) / ``pin_kinds`` (scratchpad pins).

        Used when a later policy step narrows the recall axis: a content transform
        must not keep task facts or pinned asks recalled under an earlier
        ``knowledge_request`` label (055). ``None`` leaves that source unrestricted.
        """
        durable = {kind.strip().lower() for kind in kinds} if kinds is not None else None
        pinned = {kind.strip().lower() for kind in pin_kinds} if pin_kinds is not None else None
        if durable is None and pinned is None:
            return self
        kept: list[MemoryHit] = []
        for hit in self.hits:
            allowed = pinned if hit.source == "scratchpad" else durable
            if allowed is None or hit.kind.strip().lower() in allowed:
                kept.append(hit)
        if len(kept) == len(self.hits):
            return self
        return self.model_copy(update={"hits": tuple(kept)})
