"""SPEC-004 §6/§7: the policy matrix agrees with the invariants for *every* task kind.

``test_i11_single_writer`` proves the shipped table loads. This file proves the rows say
what I2/I11 require across the whole closed list, and that the table is the only place
the writer/grounding answer lives — a domain constant that disagrees with a row would be
a second source of truth and is asserted against, not tolerated.
"""

from __future__ import annotations

from typing import get_args

import pytest

from palatium_ai.application.orchestration import policy
from palatium_ai.domain.agents.execution import WORKER_STRATEGIES
from palatium_ai.domain.policies.presentation import WORKER_OWNED_TASK_KINDS
from palatium_ai.domain.policies.types import TaskKind

_TABLE = policy.shipped_policy()


def test_every_task_kind_has_exactly_one_row() -> None:
    assert set(_TABLE.intents) == set(get_args(TaskKind))


@pytest.mark.parametrize("kind", sorted(_TABLE.intents))
def test_required_grounding_rows_retrieve_and_the_worker_writes(kind: TaskKind) -> None:
    """I2 + I11 hold per row, not only in the aggregate the validator computes."""
    row = _TABLE.intents[kind]
    if row.grounding != "required":
        return

    assert row.strategy == "retrieve_then_reason"
    assert row.writer == "worker"
    assert row.max_llm_calls >= 1


@pytest.mark.parametrize("kind", sorted(_TABLE.intents))
def test_a_worker_writer_always_has_a_worker_strategy(kind: TaskKind) -> None:
    row = _TABLE.intents[kind]
    if row.writer != "worker":
        return

    assert row.strategy in WORKER_STRATEGIES


def test_deterministic_rows_have_no_writer_and_pay_at_most_the_classifier() -> None:
    """SPEC-004 §10 п.4: the budget unit is the whole turn, not the answer path.

    ``max_llm_calls`` counts every model request of the turn (вариант (b)). A deterministic
    answer still has no prose author, but the label that selected the row came from the
    classifier — so the row may allow that one call and nothing else. ``memory_lookup`` pays
    exactly one: the classifier (S3 — a zero ceiling was unreachable by construction and made
    the guard report ``would_exhaust`` on every profile turn); the validator enforces the same
    bound, so a table edit cannot slip past this test alone.
    """
    for kind, row in _TABLE.intents.items():
        if row.strategy not in policy.DETERMINISTIC_STRATEGIES:
            continue
        assert row.writer is None, f"{kind}: a deterministic answer has no prose author"
        assert row.max_llm_calls <= 1, f"{kind}: a deterministic answer owes no call beyond the classifier"
        if row.strategy == "memory_lookup":
            assert row.max_llm_calls == 1, f"{kind}: the classifier is the one call the row pays (I8)"


def test_no_row_allows_fewer_calls_than_the_classifier_it_always_pays() -> None:
    """S3: a zero ceiling is a lie — the turn cannot reach any row without classifying first."""
    for kind, row in _TABLE.intents.items():
        assert row.max_llm_calls >= 1, f"{kind}: classification is already a call (SPEC-004 §10 п.4)"


def test_the_table_and_the_domain_writer_set_agree() -> None:
    """Two lists of "worker-owned kinds" would drift; the table is the one that routes."""
    table_worker_rows = {kind for kind, row in _TABLE.intents.items() if row.writer == "worker"}

    assert table_worker_rows == set(WORKER_OWNED_TASK_KINDS)


@pytest.mark.parametrize("kind", _TABLE.grounding_overlay.intents)
def test_the_overlay_raises_document_work_to_required(kind: TaskKind) -> None:
    """I2: a resolved attachment makes grounding required regardless of the intent row."""
    assert policy.grounding_floor(kind, resolved_attachment=True) == "required"
    assert policy.grounding_floor(kind, resolved_attachment=False) == _TABLE.intents[kind].grounding


def test_the_overlay_does_not_touch_rows_outside_its_list() -> None:
    for kind in _TABLE.intents:
        if kind in _TABLE.grounding_overlay.intents:
            continue
        assert policy.grounding_floor(kind, resolved_attachment=True) == _TABLE.intents[kind].grounding


def test_identity_is_the_only_memory_lookup_row() -> None:
    """The strategy exists for one question: an extra row would need its own reason."""
    memory_lookup_rows = [kind for kind, row in _TABLE.intents.items() if row.strategy == "memory_lookup"]

    assert memory_lookup_rows == ["identity_question"]
