# tests/contract/test_memory_trust_wire.py

"""Wire contract for recall provenance (ADR 0008).

``trust`` was already the axis every memory consumer writes and reads, but the recall
models — the only shape the Contextualizer sees — did not carry it. The field is now part of
those models, so it is pinned here: a rename, a lost default or a silent switch of the
fail-closed default would reopen the "guess rewrites the ask" hole without any test failing
downstream.

The default is part of the contract, not an implementation detail: a hit built by a caller
that has no provenance must arrive as ``inferred``, i.e. unable to rewrite the user's ask.
"""

from __future__ import annotations

from typing import get_args

from palatium_ai.domain.memory.recall import MemoryHint, MemoryHit, MemoryRecallBundle
from palatium_ai.domain.memory.types import MemoryTrust

_FIELDS = {"text", "kind", "confidence", "score", "source", "trust"}


def test_memory_hit_wire_fields_are_pinned() -> None:
    assert set(MemoryHit.model_fields) == _FIELDS


def test_memory_hint_wire_fields_are_pinned() -> None:
    assert set(MemoryHint.model_fields) == {"text", "kind", "source", "trust"}


def test_trust_annotation_is_the_domain_axis() -> None:
    assert get_args(MemoryHit.model_fields["trust"].annotation) == get_args(MemoryTrust)
    assert get_args(MemoryHint.model_fields["trust"].annotation) == get_args(MemoryTrust)


def test_trust_default_is_the_lowest_trust_on_both_models() -> None:
    assert MemoryHit.model_fields["trust"].default == "inferred"
    assert MemoryHint.model_fields["trust"].default == "inferred"
    assert MemoryHit(text="x").trust == "inferred"
    assert MemoryHint(text="x").trust == "inferred"


def test_bundle_exposes_the_two_views_and_they_are_not_the_same() -> None:
    """``hint_texts`` is everything; ``rewrite_hint_texts`` is pins + verified."""
    bundle = MemoryRecallBundle(
        thread_id="th-contract",
        hits=(
            MemoryHit(text="pin", kind="instruction", source="scratchpad", score=2),
            MemoryHit(text="confirmed", kind="fact", trust="verified", score=1),
            MemoryHit(text="guess", kind="fact", trust="inferred", score=0),
        ),
    )

    assert bundle.hint_texts == ("pin", "confirmed", "guess")
    assert bundle.rewrite_hint_texts == ("pin", "confirmed")


def test_hint_records_preserve_provenance_for_every_text() -> None:
    """The two views must not be able to disagree about a hit's trust."""
    bundle = MemoryRecallBundle(
        thread_id="th-contract",
        hits=(MemoryHit(text="confirmed", kind="fact", trust="verified"),),
    )

    record = bundle.hint_records()[0]
    assert record.trust == "verified"
    assert record.text in bundle.rewrite_hint_texts
