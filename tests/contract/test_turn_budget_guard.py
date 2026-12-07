"""SPEC-007 — the turn budget guard, checked as a contract (no network, no model).

The guard has three roles and each one is asserted here from the outside:

* the **stop** — a request the turn cannot afford is refused *before* it is counted;
* the **cap** — one request may not cross the wall by itself (``min(per_call, remainder)``);
* the **terminal writer** — the answer owed on exhaustion is a template, never one more call.

Every number is synthetic: the point is the arithmetic and the wiring, not a live turn.
The invariant module (``tests/invariants/test_i13_turn_budget.py``) proves the same seams on
the production path and turns red when the guard is removed.
"""

from __future__ import annotations

from time import monotonic
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from palatium_ai.application.agents.harness import Harness, _is_retryable_llm_call
from palatium_ai.application.orchestration import policy
from palatium_ai.application.orchestration.turn_budget import build_turn_budget
from palatium_ai.application.orchestration.writer import render_budget_exhausted
from palatium_ai.application.services.turn_budget_guard import (
    current_headroom,
    current_turn_budget_slot,
    meter_from_collector,
    pre_send_gate,
    turn_budget_slot,
)
from palatium_ai.core.observability.turn_tokens import turn_token_usage
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage
from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from palatium_ai.domain.policies.llm_retry import is_transient_llm_error
from palatium_ai.domain.policies.turn_budget import (
    BudgetExhaustedError,
    TurnBudget,
    TurnMeter,
    headroom,
    request_timeout_cap_seconds,
)

_CONFIG = AgentConfig(
    name="intent_classifier",
    role="intent_classifier",
    model_tier="mid",
    allowed_tools=(),
    confidence_threshold=0.7,
)


def _budget(*, calls: int = 6, latency_ms: int = 25_000, cost: float = 0.5, started: float | None = None) -> TurnBudget:
    return TurnBudget(
        max_llm_calls=calls,
        latency_budget_ms=latency_ms,
        max_cost_usd=cost,
        started_at_monotonic=monotonic() if started is None else started,
    )


class _CountingLLM:
    """A provider that records being called — the request that must never leave."""

    def __init__(self) -> None:
        self.calls = 0

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        **_controls: object,
    ) -> LLMCompletion:
        _ = messages, model, _controls
        self.calls += 1
        return LLMCompletion(
            content="{}",
            model="tier-mid",
            usage=LLMUsage(prompt_tokens=5, completion_tokens=1, total_tokens=6),
        )


# ── the stop ────────────────────────────────────────────────────────────────────────────


def test_the_guard_is_inactive_outside_a_turn() -> None:
    """A script or a unit test has no turn to bound — inactive, never guessed from a row."""
    assert pre_send_gate() is None
    assert current_headroom() is None


def test_a_turn_with_no_calls_left_refuses_before_it_counts() -> None:
    """The boundary, stated as the owner asked: the 6th request leaves, the 7th does not."""
    with turn_token_usage() as tokens, turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=6), enforcement="enforce", task_kind="knowledge_request")
        for used in range(6):
            assert pre_send_gate() is not None, f"request {used + 1} of 6 is still inside the budget"
            tokens.note_attempt()

        with pytest.raises(BudgetExhaustedError) as raised:
            pre_send_gate()

        assert raised.value.axis == "calls"
        assert raised.value.limit == 6.0
        assert raised.value.actual == 6.0
        # The refusal is not an attempt: a request that never left is not spend.
        assert tokens.attempts == 6
        assert len(tokens.usages) <= tokens.attempts


def test_embeddings_are_not_blocked_by_the_chat_call_budget() -> None:
    """Embeddings have their own counter (SPEC-004 §10 п.4) and no ceiling yet.

    The guard reads ``attempts``/``usages`` only; an embedding request neither consumes a
    chat call nor is refused when the chat allowance is gone.
    """
    with turn_token_usage() as tokens, turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=0), enforcement="enforce")
        for _ in range(50):
            tokens.note_embedding_call()

        meter = meter_from_collector(tokens)
        assert meter.llm_calls == 0, "embedding traffic must not be charged to the chat budget"
        assert tokens.embedding_calls == 50
        with pytest.raises(BudgetExhaustedError):
            pre_send_gate()


def test_exactly_at_the_ceiling_is_inside_the_budget_and_the_next_call_is_not() -> None:
    """The boundary is shared with ``judge_turn``: at the ceiling = 0 left, not "over"."""
    budget = _budget(calls=2)
    room = headroom(budget, TurnMeter(llm_calls=2, cost_usd=0.0), now=budget.started_at_monotonic)
    assert room.calls_left == 0
    assert room.exhausted == "calls"


def test_the_profile_row_agrees_with_the_meter_that_grades_the_turn() -> None:
    """S3: the classifier is one request, so ``identity_question`` must allow one.

    The unit is the whole turn (SPEC-004 §10 п.4, вариант b): a profile turn logs
    ``llm_calls=1`` because the classifier ran, and the shipped row used to declare ``0``.
    The table and the measurement then disagreed by construction — every profile turn was
    "over budget" in the baseline report and a second request was indistinguishable from
    the first. One is inside; two is the wall.
    """
    from palatium_ai.application.orchestration.turn_budget import ceilings_for
    from palatium_ai.domain.policies.turn_budget import judge_turn

    ceilings = ceilings_for("identity_question")

    inside = judge_turn(ceilings, llm_calls=1, total_ms=10, cost_usd=0.0)
    assert inside.passed, "the classifier's own request is not an overspend"

    second = judge_turn(ceilings, llm_calls=2, total_ms=10, cost_usd=0.0)
    assert second.failed == ("calls",), "a second request on a facts answer has no allowance"


def test_an_affordable_request_gets_the_cap_and_is_still_counted_once() -> None:
    with turn_token_usage() as tokens, turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=1), enforcement="enforce")
        cap = pre_send_gate()
        assert cap is not None
        assert cap > 0.0
        tokens.note_attempt()
        with pytest.raises(BudgetExhaustedError):
            pre_send_gate()
        assert tokens.attempts == 1


def test_the_dial_off_keeps_the_guard_inactive_even_with_a_row_bound() -> None:
    with turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=0), enforcement="off")
        assert slot.active is False
        assert pre_send_gate() is None


def test_shadow_reports_once_per_axis_and_never_refuses() -> None:
    from structlog.testing import capture_logs

    with turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=0), enforcement="shadow")
        with capture_logs() as logs:
            assert pre_send_gate() is None
            assert pre_send_gate() is None

        would_exhaust = [entry for entry in logs if entry.get("event") == "turn.budget.would_exhaust"]
        assert len(would_exhaust) == 1, "shadow must not write one event per request"
        assert would_exhaust[0]["axis"] == "calls"
        assert slot.reported == {"calls"}


# ── the cap ────────────────────────────────────────────────────────────────────────────


def test_the_cap_is_the_turn_remainder_not_the_per_call_ceiling() -> None:
    """Remaining 1.2 s of a 5 s turn ⇒ this request may live 1.2 s, not 5 s."""
    started = monotonic() - 3.8
    with turn_budget_slot(started_at_monotonic=started) as slot:
        slot.bind(_budget(latency_ms=5_000, started=started), enforcement="enforce")
        cap = pre_send_gate()

    assert cap is not None
    assert 1.1 <= cap <= 1.3


def test_a_request_at_the_latency_wall_is_never_sent() -> None:
    budget = _budget(latency_ms=1_500, started=monotonic() - 2.0)
    room = headroom(budget, TurnMeter(llm_calls=0, cost_usd=0.0), now=monotonic())
    assert room.exhausted == "latency"
    assert request_timeout_cap_seconds(room) == 0.0


def test_the_cost_axis_stops_the_turn_too() -> None:
    budget = _budget(cost=0.01)
    room = headroom(budget, TurnMeter(llm_calls=0, cost_usd=0.02), now=budget.started_at_monotonic)
    assert room.exhausted == "cost"
    assert room.cost_usd_left < 0, "over-spend is reported as measured, not clamped"


# ── non-retryable ──────────────────────────────────────────────────────────────────────


def test_a_budget_stop_is_not_a_transient_llm_error() -> None:
    stop = BudgetExhaustedError(axis="calls", limit=6.0, actual=6.0)
    assert _is_retryable_llm_call(stop) is False
    assert is_transient_llm_error(stop) is False


@pytest.mark.asyncio()
async def test_the_harness_does_not_call_the_provider_with_no_budget_left() -> None:
    """The stop is on the request boundary: retries would spend what the turn no longer has."""
    llm = _CountingLLM()
    harness = Harness(llm=llm)  # type: ignore[arg-type]
    with turn_token_usage() as tokens, turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=0), enforcement="enforce")

        with pytest.raises(BudgetExhaustedError):
            await harness.call_llm(_CONFIG, [ChatMessage(role="user", content="привет")])

    assert llm.calls == 0, "a refused request must never reach the provider"
    assert tokens.attempts == 0


# ── the terminal writer ────────────────────────────────────────────────────────────────


def _intent(task_kind: str, *, answer_source: str = "none") -> EffectiveRoutingIntent:
    return EffectiveRoutingIntent(
        task_kind=task_kind,  # type: ignore[arg-type]
        requires_mcp=False,
        grounding="none",
        grounding_reason="test",
        # P7-A4: the axis must name the world the answer draws on. A source-backed turn
        # (a worker measured pages) that left the default ``none`` would describe itself
        # as sourceless and lose its coverage line — the fixture, not the gate, is wrong.
        answer_source=answer_source,  # type: ignore[arg-type]
        reasoning="test",
        identity_ask_axis="user.preferred_name" if task_kind == "identity_question" else "none",
    )


def _worker(*, findings: int) -> WorkerResult:
    finding = Finding(
        claim="Срок хранения не указан",
        kind="gap",
        evidence=(Evidence(attachment_id=uuid4(), quote="Срок хранения в договоре не указан."),),
    )
    coverage = Coverage(
        unit_kind="page",
        units_total=4,
        units_read=3,
        findings_total=findings,
        findings_with_evidence=findings,
        requirements_total=0,
        requirements_met=0,
    )
    if not findings:
        return WorkerResult(status="no_evidence", missing=("evidence_quotes_not_verbatim",), coverage=coverage)
    return WorkerResult(
        status="success",
        findings=(finding,),
        # P7-1E: a *human* gap label. A job code here would be dropped from the answer
        # (``_human_missing_items``), so the fixture names the gap the person can read.
        missing=("Часть страниц не прочитана",),
        coverage=coverage,
    )


def _verified_profile(name: str) -> ProfileProjection:
    """A profile whose name is a verified human-provided fact (not an inference)."""
    return ProfileProjection(
        user_id="user-1",
        facts=(
            ProfileFact(
                entry_key="profile-name",
                slot="user.preferred_name",
                kind="fact",
                text=f"Имя: {name}",
                value=name,
                user_id="user-1",
                origin="user_hitl",
                trust="verified",
            ),
        ),
    )


def _state(task_kind: str, *, answer_source: str = "none", **extra: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "что в моём файле?",
        "response_locale": "ru-RU",
        "routing_intent": _intent(task_kind, answer_source=answer_source),
        "budget_exhausted": "calls",
    }
    state.update(extra)
    return state


def _unclassified_state() -> dict[str, Any]:
    """A turn the budget stopped before classification: no intent, so no policy row."""
    return {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "привет",
        "response_locale": "ru-RU",
        "budget_exhausted": "calls",
    }


def test_honest_exit_is_a_partial_answer_from_findings_and_missing() -> None:
    state = _state(
        "knowledge_request",
        execution=SimpleNamespace(worker_result=_worker(findings=1)),
    )
    rendered = render_budget_exhausted(state)

    assert rendered is not None
    assert rendered.status == "partial", "an unfinished answer never claims success"
    # Defect ③: 1 of 1 finding evidenced, 3 of 4 pages read, weights 0.5/0.3/0.2, and no
    # requirement list in this fixture (its axis is excluded, not scored as 0) ⇒
    # (0.5*1 + 0.3*0.75) / 0.8 = 0.9062. A literal ``0.0`` here would have published a
    # proven finding as zero confidence.
    assert rendered.confidence == pytest.approx(0.9062)
    assert rendered.error == "budget_exhausted:calls"
    text = rendered.output.plain_text()
    assert "чего не хватило" in text.lower()
    assert "Часть страниц не прочитана" in text


def test_the_writer_takes_weights_from_the_table_not_from_literals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Weights are injected from ``policy.yaml``; the writer only carries the measurement.

    Changing the row must change the answer, otherwise the number was written in code and
    the table only pretends to own it (055).
    """
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    from palatium_ai.application.orchestration import writer as writer_module
    from palatium_ai.domain.agents.evidence import CoverageWeights

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    shipped = policy.shipped_policy()
    state = _state("knowledge_request", execution=SimpleNamespace(worker_result=_worker(findings=1)))

    baseline = render_budget_exhausted(state)
    assert baseline is not None
    assert baseline.confidence == pytest.approx(0.9062)

    patched = shipped.model_copy(update={"confidence": CoverageWeights(evidence=0.9, coverage=0.1, requirements=0.0)})
    monkeypatch.setattr(policy, "shipped_policy", lambda: patched)
    from_table = render_budget_exhausted(state)

    assert from_table is not None
    assert from_table.confidence == pytest.approx(0.975), "0.9*1 + 0.1*0.75 over the same measurement"
    # And the weights object is the table's own row, not a copy with different numbers.
    assert writer_module._coverage_weights() is policy.shipped_policy().confidence


def test_no_weights_or_confidence_literals_at_the_call_site() -> None:
    """A literal ``CoverageWeights(...)`` in the writer would be the second source of truth."""
    from tests.support.invariants import REPO_ROOT, read_source

    source = read_source(REPO_ROOT / "src" / "palatium_ai" / "application" / "orchestration" / "writer.py")

    assert "CoverageWeights(" not in source, "weights are injected, never constructed at the call site"
    assert "0.5, 0.3, 0.2" not in source
    assert "confidence=0.0" not in source, "the zero comes from Coverage.confidence, not from here"


def test_honest_exit_without_a_measurement_is_the_zero_of_the_rule() -> None:
    """No worker result = nothing was proven; the zero comes from the domain, not a literal."""
    rendered = render_budget_exhausted(_state("knowledge_request"))

    assert rendered is not None
    assert rendered.confidence == 0.0


def test_exhausted_social_exits_honestly_not_with_a_greeting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Alive 2026-12-01: social voice is composed; exhaustion is honest_exit (ADR 0020)."""
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    rendered = render_budget_exhausted(_state("social_conversation"), profile=_verified_profile("Анна"))

    assert rendered is not None
    text = rendered.output.plain_text()
    assert "лимит" in text.lower()
    assert "Анна" not in text
    assert "Я на связи." not in text
    assert rendered.status == "partial"


def test_a_formatting_request_is_never_answered_with_a_greeting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Defect ①: «переформатируй в таблицу» owed an answer, not «Здравствуйте! Чем помочь?»."""
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    rendered = render_budget_exhausted(
        _state("response_formatting", user_text="переформатируй мой ответ в таблицу"),
    )

    assert rendered is not None
    text = rendered.output.plain_text().lower()
    assert rendered.status == "partial"
    assert "здравствуйте" not in text
    assert "лимит" in text, "the answer must name the budget limit it hit"


def test_an_identity_question_is_answered_from_facts_not_with_a_greeting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    rendered = render_budget_exhausted(_state("identity_question"), profile=_verified_profile("Геннадий"))

    assert rendered is not None
    text = rendered.output.plain_text()
    assert "Геннадий" in text
    assert "зовут" in text.lower()
    assert "чем помочь" not in text.lower()


def _correction_window() -> DialogTurnWindow:
    """The same structural correction the graph redacts with (C5)."""
    return DialogTurnWindow(
        thread_id="thread-1",
        turns=(
            DialogTurn(thread_id="thread-1", role="user", content="меня зовут геннадий"),
            DialogTurn(thread_id="thread-1", role="user", content="меня зовут геннадий петров"),
        ),
    )


def test_the_writer_acknowledges_a_correction_with_the_held_fact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C5: the deterministic writer card is the same entry as the node — apology + fact."""
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    state = _state("identity_question", dialog_window=_correction_window())

    rendered = render_budget_exhausted(state, profile=_verified_profile("Геннадий"))

    assert rendered is not None
    text = rendered.output.plain_text()
    assert text.startswith("Извини")
    assert "Геннадий" in text
    assert "?" not in text


def test_the_writer_never_wraps_a_question_in_an_apology(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C5: without a stored fact the correction falls back to the shipped question alone."""
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    state = _state("identity_question", dialog_window=_correction_window())

    rendered = render_budget_exhausted(state, profile=ProfileProjection(user_id="user-1"))

    assert rendered is not None
    text = rendered.output.plain_text()
    assert "Извини" not in text
    assert text.count("?") == 1


def test_capability_discovery_gets_a_capability_card(monkeypatch: pytest.MonkeyPatch) -> None:
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    rendered = render_budget_exhausted(_state("capability_discovery"))

    assert rendered is not None
    text = rendered.output.plain_text().lower()
    assert "могу помочь" in text
    assert "документ" in text, "the card lists shipped capability rows, not a greeting"
    assert "здравствуйте" not in text


def test_clarification_gets_the_question_card(monkeypatch: pytest.MonkeyPatch) -> None:
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    rendered = render_budget_exhausted(
        _state("clarification_needed", clarification_question="Какой файл сравнить?"),
    )

    assert rendered is not None
    assert rendered.output.plain_text() == "Какой файл сравнить?"


def test_an_unclassified_turn_exits_honestly_and_reads_no_policy_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Defect ②: the budget may end before the ask is classified — never guess the intent.

    ``ContinuityPolicy`` falls back to ``clarification_needed`` for an unclassified turn.
    Reading the row here would turn that fallback into an invented intent (a clarification
    card the user never asked for, or a greeting), so the writer must not even look: the
    selector is patched to fail if it is consulted.
    """
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    from palatium_ai.application.orchestration import selectors

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)

    def _no_row(_state: dict[str, Any]) -> None:
        raise AssertionError("an unclassified turn has no policy row to read")

    monkeypatch.setattr(selectors, "turn_policy", _no_row)
    state: dict[str, Any] = {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "привет",
        "response_locale": "ru-RU",
        "budget_exhausted": "calls",
    }
    rendered = render_budget_exhausted(state)

    assert rendered is not None
    text = rendered.output.plain_text().lower()
    assert rendered.status == "partial"
    assert "определить" in text, "the answer names the missing classification"
    assert "здравствуйте" not in text
    assert "чем помочь" not in text


def test_the_terminal_writer_makes_no_llm_call(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("the terminal writer must not request a completion")

    monkeypatch.setattr(Harness, "call_llm", _boom)
    monkeypatch.setattr(Harness, "call_llm_stream", _boom)

    rendered = render_budget_exhausted(_state("knowledge_request"))
    assert rendered is not None


def test_no_flag_means_no_terminal_answer() -> None:
    assert render_budget_exhausted(_state("knowledge_request", budget_exhausted=None)) is None


# ── the renderer's fail-closed half ──────────────────────────────────────────────────────


def test_a_locale_without_copy_is_not_painted(monkeypatch: pytest.MonkeyPatch) -> None:
    """No copy is a defect, not an empty answer: an empty card is unreadable (I7)."""
    import palatium_ai.application.agents.formatter.messages as messages

    monkeypatch.setattr(messages, "localized_message", lambda *_args, **_kwargs: "")

    assert render_budget_exhausted(_state("knowledge_request")) is None


def test_a_row_the_validator_would_refuse_exits_honestly(monkeypatch: pytest.MonkeyPatch) -> None:
    """The renderer and the table disagreeing is a bug: the safe side is the honest exit."""
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    from palatium_ai.application.orchestration import writer as writer_module

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    monkeypatch.setattr(writer_module, "DETERMINISTIC_EXHAUSTION_KINDS", frozenset())

    rendered = render_budget_exhausted(_state("social_conversation"))

    assert rendered is not None
    assert rendered.status == "partial", "an unmapped deterministic row must not be greeted"
    assert "здравствуйте" not in rendered.output.plain_text().lower()


def test_an_open_coverage_does_not_invent_a_total(monkeypatch: pytest.MonkeyPatch) -> None:
    """``units_total=None`` means "the source did not say how long it is" — never zero."""
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    worker = _worker(findings=1)
    open_coverage = worker.coverage.model_copy(update={"units_total": None})
    partial = worker.model_copy(update={"coverage": open_coverage, "read_complete": False})
    state = _state(
        "knowledge_request",
        answer_source="thread_attachments",
        execution=SimpleNamespace(worker_result=partial),
    )

    rendered = render_budget_exhausted(state)

    assert rendered is not None
    text = rendered.output.plain_text()
    # P7 (owner 2026-12-06): without a measured total there is no ratio to paint, only
    # the qualitative statement — and never the reader's own count dressed as a total.
    assert "Просмотрена часть документа." in text
    assert "3 из 3" not in text, "the reader's own count must not be dressed as a denominator"
    assert "Прочитано" not in text


def test_a_capability_card_without_items_is_not_painted(monkeypatch: pytest.MonkeyPatch) -> None:
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta
    import palatium_ai.application.agents.formatter.messages as messages

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    real = messages.localized_message
    monkeypatch.setattr(
        messages,
        "localized_message",
        lambda locale, key, **kwargs: "" if key.startswith("budget_exhausted_capability") else real(locale, key, **kwargs),
    )

    assert render_budget_exhausted(_state("capability_discovery")) is None


def test_a_clarification_without_a_question_is_not_painted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """X5: the deterministic card renders the question the turn asked, or nothing.

    A fallback sentence here is a question nobody wrote — the «?» placeholder this path used
    to paint. There is no data to render, so the honest side is to fail closed and let the
    caller report the missing question (I7), not to invent a template.
    """
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    rendered = render_budget_exhausted(_state("clarification_needed", clarification_question="   "))

    assert rendered is None


def test_an_unclassified_turn_without_the_intro_copy_still_names_the_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Copy is localization, not logic: one missing key must not erase the whole answer."""
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta
    import palatium_ai.application.agents.formatter.messages as messages

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    real = messages.localized_message
    monkeypatch.setattr(
        messages,
        "localized_message",
        lambda locale, key, **kwargs: "" if key == "budget_exhausted_intent_unknown" else real(locale, key, **kwargs),
    )

    rendered = render_budget_exhausted(_unclassified_state())

    assert rendered is not None
    assert "понимания задачи" in rendered.output.plain_text()


def test_an_unclassified_turn_without_the_missing_copy_still_says_what_happened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta
    import palatium_ai.application.agents.formatter.messages as messages

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    real = messages.localized_message
    monkeypatch.setattr(
        messages,
        "localized_message",
        lambda locale, key, **kwargs: "" if key == "budget_exhausted_missing" else real(locale, key, **kwargs),
    )

    rendered = render_budget_exhausted(_unclassified_state())

    assert rendered is not None
    assert "определить" in rendered.output.plain_text().lower()


def test_an_honest_exit_with_findings_but_no_coverage_copy_still_names_what_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta
    import palatium_ai.application.agents.formatter.messages as messages

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    real = messages.localized_message
    monkeypatch.setattr(
        messages,
        "localized_message",
        lambda locale, key, **kwargs: "" if key.startswith("coverage_") else real(locale, key, **kwargs),
    )
    state = _state("knowledge_request", execution=SimpleNamespace(worker_result=_worker(findings=1)))

    rendered = render_budget_exhausted(state)

    assert rendered is not None
    text = rendered.output.plain_text()
    assert "Прочитано" not in text
    assert "Часть страниц не прочитана" in text


def test_an_honest_exit_without_the_missing_copy_still_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta
    import palatium_ai.application.agents.formatter.messages as messages

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    real = messages.localized_message
    monkeypatch.setattr(
        messages,
        "localized_message",
        lambda locale, key, **kwargs: "" if key == "budget_exhausted_missing" else real(locale, key, **kwargs),
    )
    state = _state("knowledge_request", execution=SimpleNamespace(worker_result=_worker(findings=1)))

    rendered = render_budget_exhausted(state)

    assert rendered is not None
    text = rendered.output.plain_text()
    assert "по лимиту вызовов" in text
    assert "Часть страниц не прочитана" not in text


def test_a_deterministic_row_without_a_card_is_not_greeted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Defence in depth: if the table and the card map ever disagree, paint nothing."""
    import palatium_ai.application.agents.formatter.answer_delta as answer_delta

    from palatium_ai.application.orchestration import (
        selectors,
        writer as writer_module,
    )

    monkeypatch.setattr(answer_delta, "emit_content_document", lambda document: None)
    monkeypatch.setattr(writer_module, "DETERMINISTIC_EXHAUSTION_KINDS", frozenset({"knowledge_request"}))
    row = policy.TurnPolicy(
        strategy="retrieve_then_reason",
        grounding="optional",
        writer="worker",
        tier="frontier",
        max_llm_calls=6,
        latency_budget_ms=25_000,
        budget_exhausted_writer="deterministic",
    )
    monkeypatch.setattr(selectors, "turn_policy", lambda _state: row)

    assert render_budget_exhausted(_state("knowledge_request")) is None


# ── the guard's own state transitions ───────────────────────────────────────────────────


def test_rebinding_a_turn_keeps_the_first_ceiling() -> None:
    """Two bindings would let a later node raise the ceiling of the same turn (I12)."""
    from structlog.testing import capture_logs

    with turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        assert slot.bind(_budget(calls=2), enforcement="enforce", task_kind="social_conversation") is True
        with capture_logs() as logs:
            assert slot.bind(_budget(calls=99), enforcement="shadow", task_kind="document_analysis") is False

        assert slot.budget is not None
        assert slot.budget.max_llm_calls == 2
        assert slot.enforcement == "enforce"
        assert slot.task_kind == "social_conversation"

    assert [entry["event"] for entry in logs] == ["turn.budget.rebound"]
    assert "turn.budget.bound" not in [entry["event"] for entry in logs]


def test_raise_ceilings_lifts_expand_overlay_without_rebind() -> None:
    """F4: Continuity expand overlay may raise call/latency; never via a second bind."""
    from structlog.testing import capture_logs

    with turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=4, latency_ms=15_000), enforcement="enforce", task_kind="knowledge_request")
        with capture_logs() as logs:
            assert slot.raise_ceilings(_budget(calls=6, latency_ms=25_000)) is True

        assert slot.budget is not None
        assert slot.budget.max_llm_calls == 6
        assert slot.budget.latency_budget_ms == 25_000
        assert slot.raise_ceilings(_budget(calls=4, latency_ms=10_000)) is False
        assert slot.budget.max_llm_calls == 6

    assert [entry["event"] for entry in logs] == ["turn.budget.raised"]
    raised = logs[0]
    assert raised["previous_max_llm_calls"] == 4
    assert raised["max_llm_calls"] == 6


def test_the_active_turn_is_visible_to_the_call_site() -> None:
    """``current_*`` are what nodes read; outside a turn they must say "nothing bound"."""
    assert current_headroom() is None
    assert current_turn_budget_slot() is None

    with turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=6), enforcement="enforce")
        assert current_turn_budget_slot() is slot
        room = current_headroom()
        assert room is not None
        assert room.calls_left == 6


def test_the_latency_wall_quotes_turn_latency_in_the_refusal() -> None:
    started = monotonic() - 2.0
    with turn_budget_slot(started_at_monotonic=started) as slot:
        slot.bind(_budget(latency_ms=1_500, started=started), enforcement="enforce")
        with pytest.raises(BudgetExhaustedError) as raised:
            pre_send_gate()

    assert raised.value.axis == "latency"
    assert raised.value.limit == 1_500.0
    assert raised.value.actual >= 2_000.0


def test_the_cost_wall_quotes_spent_usd_in_the_refusal() -> None:
    with turn_token_usage() as tokens, turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(cost=0.01), enforcement="enforce")
        tokens.record(agent="researcher", model="tier-mid", prompt_tokens=10, completion_tokens=5, cost_usd=0.02)

        with pytest.raises(BudgetExhaustedError) as raised:
            pre_send_gate()

    assert raised.value.axis == "cost"
    assert raised.value.limit == 0.01
    assert raised.value.actual == pytest.approx(0.02)


# ── the rollout dial is a scheduled state, not a permanent stub ─────────────────────────


def test_the_shipped_dial_starts_in_shadow() -> None:
    assert policy.shipped_policy().budgets.enforcement == "shadow"


def test_shadow_has_a_recorded_death_date() -> None:
    from tests.support.invariants import REPO_ROOT, read_source

    spec = read_source(REPO_ROOT / "docs" / "specs" / "SPEC-007.md")
    assert "2026-12-03" in spec, "shadow without a cutover date is a stub (SPEC-007 §5)"
    assert "enforcement" in spec


def test_a_row_is_bound_to_the_turns_own_clock_origin() -> None:
    row = policy.turn_policy("knowledge_request")
    budget = build_turn_budget(row, turn_started_at=42.0)
    assert budget.started_at_monotonic == 42.0
    assert budget.max_llm_calls == row.max_llm_calls
    assert budget.latency_budget_ms == row.latency_budget_ms
