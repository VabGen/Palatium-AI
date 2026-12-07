"""SPEC-004 §4 contract: the table is the ceiling on who may write the answer.

``writer.resolve_presentation_owner`` is the seam that turns a policy row into a writer,
and a seam that is only exercised in production is a seam nobody has checked. The three
cases below are exactly the ones a row can express:

* ``writer: null`` — a deterministic turn has **no** prose author (clarify, profile read);
* ``writer: formatter`` — the row forbids handing the answer to a worker even when the
  worker-rollout says otherwise;
* ``writer: worker`` — the row permits a worker, and the request-shape policy may still
  keep the renderer (it decides *what* the answer looks like, not *who may* write).

The seam reads the **effective** task kind (after ContinuityPolicy), not the raw label:
``clarification_needed`` on a bare turn is remapped to the ask it is clarifying, so the
row that governs the writer is that ask's row. Asserting against the raw row would make
this test pass while the live turn used a different row.

The rollout switch is checked first on purpose: ``ANSWER_WRITER_MODE=formatter`` is the
rollback lever, so it must win over any row — that is asserted, not assumed.

Each test walks every row instead of parameterizing over them: ``Settings()`` is an
expensive object to build, and one rollout switch per test file is enough to read it.
"""

from __future__ import annotations

import os

from collections.abc import Iterator
from typing import Any

import pytest

from palatium_ai.application.orchestration import policy, selectors, writer
from palatium_ai.core.config.settings import get_settings
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.policies.types import TaskKind

_TABLE = policy.shipped_policy()
_ROLLOUT_KEYS = ("ANSWER_WRITER_MODE", "ANSWER_WRITER_ROLLOUT_PCT")


def _state(
    task_kind: TaskKind,
    *,
    transformation: str = "none",
    identity_ask_axis: str | None = None,
) -> dict[str, Any]:
    """Minimal turn state: classification + identity is all the writer seam reads."""
    fields: dict[str, Any] = {
        "task_kind": task_kind,
        "requires_mcp": False,
        "confidence": 0.9,
        "reasoning": "contract test",
        "transformation": transformation,
    }
    if identity_ask_axis is not None:
        fields["identity_ask_axis"] = identity_ask_axis
    output = IntentClassifierOutput(**fields)
    classification = IntentTaskResult(
        task_id="task-writer",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=output,
    )
    return {
        "task_id": "task-writer",
        "thread_id": "thread-writer",
        "user_id": "user-writer",
        "user_text": "текст хода",
        "classification": classification,
    }


def _effective_row(task_kind: TaskKind, *, identity_ask_axis: str | None = None) -> policy.TurnPolicy:
    """The row the writer seam actually reads for this raw classifier label."""
    return _TABLE.intents[selectors.resolved_task_kind(_state(task_kind, identity_ask_axis=identity_ask_axis))]


def _decide(task_kind: TaskKind, *, transformation: str = "none", identity_ask_axis: str | None = None) -> object:
    return writer.resolve_presentation_owner(
        _state(task_kind, transformation=transformation, identity_ask_axis=identity_ask_axis)
    )


@pytest.fixture(scope="module")
def worker_rollout() -> Iterator[None]:
    """Answer-writer rollout fully on, so the row (not the rollout) is what decides."""
    previous = {key: os.environ.get(key) for key in _ROLLOUT_KEYS}
    os.environ["ANSWER_WRITER_MODE"] = "worker"
    os.environ["ANSWER_WRITER_ROLLOUT_PCT"] = "100"
    get_settings.cache_clear()
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_settings.cache_clear()


@pytest.mark.usefixtures("worker_rollout")
def test_the_row_governs_the_writer_not_the_rollout() -> None:
    """Ceiling property over every row: the owner is never above what the row allows."""
    for kind in sorted(_TABLE.intents):
        row = _effective_row(kind)
        decision: Any = _decide(kind)
        if decision.owner == "worker":
            assert row.writer == "worker", f"{kind}: worker wrote a row that says writer={row.writer}"
            continue
        assert decision.owner == "formatter", kind
        if decision.reason in {"policy_deterministic", "policy_formatter"}:
            expected = "policy_deterministic" if row.writer is None else "policy_formatter"
            assert row.writer in {None, "formatter"}, f"{kind}: {decision.reason} on a worker row"
            assert decision.reason == expected, kind
        else:
            # The table permits a worker; the request shape (or the rollout) chose the renderer.
            assert decision.reason in {"shape_requested", "rollout_excluded"}, f"{kind}: {decision.reason}"


@pytest.mark.usefixtures("worker_rollout")
def test_a_row_without_a_writer_never_gets_one() -> None:
    """Explicit ProfileSlot → deterministic answer (``writer: null``), not Continuity's remap.

    Product intent: when Intent names a closed slot with enough confidence, the turn
    stays on ``identity_question`` / ``memory_lookup`` and ``resolve_presentation_owner``
    returns ``policy_deterministic``. Unlabeled identity is Continuity's living remap
    (social) and is **out of scope** here — asserting against that output would pin a
    Continuity side-effect, not the writer ceiling. The table must still ship
    ``writer: null`` rows so deterministic kinds cannot silently disappear.
    """
    null_kinds = sorted(kind for kind, row in _TABLE.intents.items() if row.writer is None)
    assert null_kinds, "no row has writer: null — the deterministic rows disappeared from policy.yaml"

    # Explicit slot keeps memory_lookup / writer null (IdentityAskPolicy.admits_memory_lookup).
    decision: Any = _decide("identity_question", identity_ask_axis="user.preferred_name")
    row = _effective_row("identity_question", identity_ask_axis="user.preferred_name")
    assert row.writer is None, "explicit slot must keep the writer:null row"
    assert decision.owner == "formatter"
    assert decision.reason == "policy_deterministic", (
        f"explicit slot → deterministic answer; got {decision.reason!r} (do not pin Continuity's unlabeled→social remap here)"
    )
    assert "identity_question" in null_kinds
    assert "clarification_needed" in null_kinds


@pytest.mark.usefixtures("worker_rollout")
def test_a_formatter_row_cannot_reach_the_worker() -> None:
    """A row that says ``formatter`` is a ceiling: rollout coverage must not lift it."""
    checked = 0
    for kind in sorted(_TABLE.intents):
        if _effective_row(kind).writer != "formatter":
            continue
        decision: Any = _decide(kind)
        assert decision.owner == "formatter", kind
        assert decision.reason == "policy_formatter", kind
        checked += 1
    assert checked >= 1, "no row has writer: formatter — the formatter rows disappeared"


@pytest.mark.usefixtures("worker_rollout")
def test_a_plain_worker_row_reaches_the_worker() -> None:
    """Sanity for the ceiling test: without a shape request the worker really is the owner."""
    decision: Any = _decide("knowledge_request")

    assert decision.owner == "worker"


def test_the_rollout_switch_wins_over_every_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """``ANSWER_WRITER_MODE=formatter`` is the rollback lever: one env var, every row."""
    monkeypatch.setenv("ANSWER_WRITER_MODE", "formatter")
    get_settings.cache_clear()
    try:
        for kind in sorted(_TABLE.intents):
            decision: Any = _decide(kind)
            assert decision.owner == "formatter", kind
            assert decision.reason == "mode_formatter", kind
    finally:
        get_settings.cache_clear()
