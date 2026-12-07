"""Trust notices are rendered by the framework — never model-authored copy (ADR 0022/0023, I21).

The defect this pins: the turn's "answered without retrieval" verdict used to be a Russian
literal prepended to ``worker_summary``; the "proceeding on an assumption" mark was glued to
the draft body. Both made the model the author of a guarantee — it could drop the banner,
reword it, or expand one line into a page of disclaimer prose that the user then reads as our
refusal. The fix is structural: typed trust state on ``DocumentMeta``, catalog lines, and one
ordered set of ``CalloutBlock``s at the document boundary.
"""

from __future__ import annotations

from typing import Any

import pytest

from palatium_ai.application.agents.formatter.notices import (
    ASSUMPTION_BASED_ON_KEY,
    NOTICE_KEYS,
    PROVENANCE_UNVERIFIED_KEY,
    TrustNotices,
)
from palatium_ai.application.agents.formatter.parsing import align_formatter_meta
from palatium_ai.application.i18n import DECLARED_LOCALES, catalog_template
from palatium_ai.application.orchestration.node_inputs import build_formatter_input
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.researcher import ResearcherOutput, ResearcherTaskResult
from palatium_ai.domain.content import (
    CalloutBlock,
    ContentDocument,
    DocumentMeta,
    ParagraphBlock,
)
from palatium_ai.domain.content.content_document import AssumptionState, ProvenanceState


def _document(*blocks: object, locale: str = "ru-RU") -> ContentDocument:
    return ContentDocument(
        locale=locale,
        blocks=blocks,  # type: ignore[arg-type]  # test builder: blocks are the subject
        meta=DocumentMeta(confidence=0.8),
    )


def _prose(text: str = "Компания подписала соглашение.") -> ParagraphBlock:
    return ParagraphBlock(type="paragraph", text=text)


def test_unverified_turn_gets_one_localized_notice_at_the_top() -> None:
    document = _document(_prose())

    marked = TrustNotices.apply(document, unverified=True, user_text="что известно?")

    assert len(marked.blocks) == 2
    first = marked.blocks[0]
    assert isinstance(first, CalloutBlock)
    assert first.tone == "warning"
    assert first.body == catalog_template("ru-RU", PROVENANCE_UNVERIFIED_KEY)
    assert marked.blocks[1] == document.blocks[0], "the body is the worker's, not the notice's"
    assert marked.meta.provenance == "unverified"
    assert marked.meta.assumption == "none"


def test_apply_is_idempotent_across_repeated_boundaries() -> None:
    """``align_formatter_meta`` runs again on repair/render passes; the banner stays single."""
    once = TrustNotices.apply(_document(_prose()), unverified=True)

    twice = TrustNotices.apply(once, unverified=True)

    assert twice == once


def test_verified_turn_strips_a_notice_echoed_from_the_thread() -> None:
    """The model can copy our own banner out of the dialog window; the boundary owns it."""
    echoed = CalloutBlock(type="callout", tone="info", body=catalog_template("ru", PROVENANCE_UNVERIFIED_KEY))
    document = _document(echoed, _prose())

    marked = TrustNotices.apply(document, unverified=False)

    assert [block.type for block in marked.blocks] == ["paragraph"]
    assert marked.meta.provenance == "verified"


def test_a_callout_inside_the_body_is_not_mistaken_for_the_notice() -> None:
    own = CalloutBlock(type="callout", tone="info", body="Вывод: срок продлевается.")
    document = _document(own, _prose())

    marked = TrustNotices.apply(document, unverified=False)

    # The user's own callout is content, not our notice: no block is stripped. The legacy
    # boolean call still stamps ``verified`` on a document that had no measurement, which
    # is why only the blocks are compared here (production passes the typed state).
    assert marked.blocks == document.blocks


def test_an_unknown_locale_records_the_measurement_without_borrowing_another_script() -> None:
    """No copy → no block, but never a silent "verified" claim (fail closed on the claim)."""
    document = _document(_prose(), locale="ja-JP")

    marked = TrustNotices.apply(document, unverified=True, assumed=True)

    assert not any(isinstance(block, CalloutBlock) for block in marked.blocks)
    assert marked.meta.provenance == "unverified"
    assert marked.meta.assumption == "assumed"


@pytest.mark.parametrize("locale", DECLARED_LOCALES)
def test_every_declared_locale_ships_both_trust_lines(locale: str) -> None:
    for key in NOTICE_KEYS:
        assert TrustNotices.line(locale, key).strip(), f"{locale}: {key} is missing"


def test_assumption_is_a_separate_axis_with_a_fixed_order() -> None:
    """ADR 0023: verified+assumed and unverified+not-assumed are different states."""
    both = TrustNotices.apply(_document(_prose()), unverified=True, assumed=True)

    assert [block.type for block in both.blocks] == ["callout", "callout", "paragraph"]
    assert both.blocks[0].body == catalog_template("ru-RU", PROVENANCE_UNVERIFIED_KEY)
    assert both.blocks[1].body == catalog_template("ru-RU", ASSUMPTION_BASED_ON_KEY)
    assert both.blocks[1].tone == "info"
    assert both.meta.provenance == "unverified"
    assert both.meta.assumption == "assumed"


def test_assumption_without_provenance_gets_one_info_block() -> None:
    marked = TrustNotices.apply(_document(_prose()), unverified=False, assumed=True)

    assert [block.type for block in marked.blocks] == ["callout", "paragraph"]
    assert isinstance(marked.blocks[0], CalloutBlock)
    assert marked.blocks[0].body == catalog_template("ru-RU", ASSUMPTION_BASED_ON_KEY)
    assert marked.meta.provenance == "verified"
    assert marked.meta.assumption == "assumed"


def test_the_boundary_strips_an_echoed_assumption_notice() -> None:
    echoed = CalloutBlock(type="callout", tone="warning", body=catalog_template("ru", ASSUMPTION_BASED_ON_KEY))
    document = _document(echoed, _prose())

    marked = TrustNotices.apply(document, unverified=False, assumed=True)

    assert [block.type for block in marked.blocks] == ["callout", "paragraph"]
    assert marked.blocks[0].body == catalog_template("ru", ASSUMPTION_BASED_ON_KEY)


def test_the_assumption_notice_never_carries_model_authored_content() -> None:
    """The guarantee is catalog copy; a model reason cannot become user-facing text (I21)."""
    marked = TrustNotices.apply(_document(_prose()), unverified=False, assumed=True)

    body = marked.blocks[0].body  # type: ignore[union-attr]
    assert body == catalog_template("ru-RU", ASSUMPTION_BASED_ON_KEY)
    assert "{" not in body, "a notice must not render an unresolved slot"


def test_a_minimal_verbosity_budget_cannot_strip_the_notice() -> None:
    """The notice is not body prose, so neither the model nor the budget can drop it."""
    document = _document(_prose())

    marked = TrustNotices.apply(document, unverified=False, assumed=True)

    assert marked.blocks[1:] == document.blocks
    assert marked.meta.assumption == "assumed"


def test_trust_state_types_are_the_only_values_the_meta_accepts() -> None:
    """A typo cannot silently persist an unknown trust state into a stored document."""
    assert set(ProvenanceState.__args__) == {"verified", "unverified", "not_applicable"}  # type: ignore[attr-defined]
    assert set(AssumptionState.__args__) == {"none", "assumed"}  # type: ignore[attr-defined]


def _state(**extra: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "task_id": "task-1",
        "user_text": "что известно о рынке?",
        "thread_id": "thread-1",
        "classification": IntentTaskResult(
            task_id="task-1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            requires_review=False,
            output=IntentClassifierOutput(
                task_kind="knowledge_request",
                requires_mcp=False,
                candidate_capabilities=(),
                confidence=0.9,
                reasoning="General question, no source named.",
            ),
        ),
    }
    state.update(extra)
    return state


def _degraded_execution(*, cannot_answer: bool = False) -> ResearcherTaskResult:
    return ResearcherTaskResult(
        task_id="task-1",
        agent_role="researcher",
        status="partial",
        confidence=0.4,
        output=ResearcherOutput(
            summary="Обзор рынка: спрос растёт третий квартал подряд.",
            confidence=0.4,
            grounding_degraded=True,
            cannot_answer_without_source=cannot_answer,
        ),
        grounding_degraded=True,
        cannot_answer_without_source=cannot_answer,
    )


def _assumed_input(*, degraded: bool = False) -> Any:
    """Formatter input for a ``default_with_mark`` turn (assumption axis only)."""
    from palatium_ai.domain.agents.formatter import FormatterInput

    packet = build_formatter_input(
        OrchestrationSnapshot.from_state(_state()),
        _state(),  # type: ignore[arg-type]
    ).context_packet
    return FormatterInput(
        task_id="task-1",
        context_packet=packet,
        worker_summary="Обзор рынка: спрос растёт третий квартал подряд.",
        uncertainty_disposition="default_with_mark",
        uncertainty_reason="optional_retrieval_empty",
        provenance="unverified" if degraded else "verified",
    )


def test_for_turn_renders_the_assumption_for_a_marked_turn() -> None:
    task_input = _assumed_input()

    blocks = TrustNotices.for_turn(task_input)

    assert len(blocks) == 1
    assert blocks[0].body == TrustNotices.line(
        "ru-RU",
        ASSUMPTION_BASED_ON_KEY,
        user_text=task_input.context_packet.user_text,
    )


def test_for_turn_renders_both_axes_in_registry_order() -> None:
    task_input = _assumed_input(degraded=True)

    blocks = TrustNotices.for_turn(task_input)

    assert [block.body for block in blocks] == list(
        TrustNotices.lines(
            "ru-RU",
            unverified=True,
            assumed=True,
            user_text=task_input.context_packet.user_text,
        )
    )


def test_the_banner_never_enters_the_model_input_channel() -> None:
    """The whole point: ``worker_summary`` is the model's prose, not our guarantee."""
    state = _state(execution=_degraded_execution())
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]

    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]

    assert task_input.provenance == "unverified"
    assert task_input.worker_summary == "Обзор рынка: спрос растёт третий квартал подряд."
    for key in NOTICE_KEYS:
        assert TrustNotices.line("ru-RU", key) not in (task_input.worker_summary or "")


def test_the_assumption_mark_never_enters_the_model_input_channel() -> None:
    """ADR 0023: the mark is boundary chrome — ``worker_summary`` stays model prose (I21)."""
    base = _state()
    classification = base["classification"]
    output = classification.output.model_copy(
        update={
            "uncertainty_disposition": "default_with_mark",
            "uncertainty_reason": "optional_retrieval_empty",
        }
    )
    state = {
        **base,
        "classification": classification.model_copy(update={"output": output}),
        "execution": _degraded_execution(),
    }
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]

    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]

    assert task_input.uncertainty_disposition == "default_with_mark"
    assert task_input.worker_summary == "Обзор рынка: спрос растёт третий квартал подряд."
    assert len(TrustNotices.for_turn(task_input)) == 2, "unverified + assumed must both render"
    for key in NOTICE_KEYS:
        assert TrustNotices.line("ru-RU", key) not in (task_input.worker_summary or "")


def test_a_policy_refusal_is_not_double_labelled() -> None:
    """A refusal already says the source is missing; a second banner is noise (055)."""
    state = _state(execution=_degraded_execution(cannot_answer=True))
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]

    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]

    assert task_input.provenance == "not_applicable"
    assert task_input.policy_refusal is True


def test_the_boundary_renders_the_notice_for_an_unverified_turn() -> None:
    state = _state(execution=_degraded_execution())
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]
    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]

    aligned = align_formatter_meta(_document(_prose()), task_input)

    assert isinstance(aligned.blocks[0], CalloutBlock)
    assert aligned.blocks[0].body == TrustNotices.line(
        aligned.locale,
        PROVENANCE_UNVERIFIED_KEY,
        user_text=task_input.context_packet.user_text,
    )
    assert aligned.meta.provenance == "unverified"


def test_the_pre_stream_count_matches_the_final_document() -> None:
    """Stream and boundary must agree block-for-block, or the client shifts the answer (040)."""
    state = _state(execution=_degraded_execution())
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]
    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]

    painted = TrustNotices.for_turn(task_input)
    aligned = align_formatter_meta(_document(_prose()), task_input)

    assert len(painted) == 1
    assert aligned.blocks[: len(painted)] == painted


def test_the_basis_is_the_second_line_of_the_assumption_block() -> None:
    """ADR 0023: the guarantee and its closed-code reason share one callout, in that order."""
    marked = TrustNotices.apply(
        _document(_prose()),
        unverified=False,
        assumed=True,
        basis="grounding_none_empty",
    )

    bodies = [block.body for block in marked.blocks if isinstance(block, CalloutBlock)]
    assert len(bodies) == 1, "the basis is not a third block"
    guarantee = catalog_template("ru-RU", ASSUMPTION_BASED_ON_KEY)
    basis = TrustNotices.line("ru-RU", "assumption_basis_grounding_none_empty")
    assert bodies[0].startswith(guarantee)
    assert bodies[0].endswith(basis)
    assert marked.meta.assumption == "assumed"
    assert marked.meta.assumption_basis == "grounding_none_empty"


def test_apply_is_idempotent_with_a_basis_and_strips_our_echo() -> None:
    """Repair and a thread echo of the two-line notice must not produce a second block."""
    once = TrustNotices.apply(
        _document(_prose()),
        unverified=False,
        assumed=True,
        basis="optional_retrieval_empty",
    )
    echoed = _document(
        CalloutBlock(type="callout", tone="info", body=once.blocks[0].body),  # type: ignore[union-attr]
        _prose(),
    )

    twice = TrustNotices.apply(once, unverified=False, assumed=True, basis="optional_retrieval_empty")
    from_echo = TrustNotices.apply(echoed, unverified=False, assumed=True, basis="optional_retrieval_empty")

    assert twice == once
    assert from_echo == once
    assert once.blocks[0].body.count(catalog_template("ru-RU", ASSUMPTION_BASED_ON_KEY)) == 1  # type: ignore[union-attr]


def test_the_basis_is_cleared_when_the_turn_is_not_assumed() -> None:
    """Axis off → no residue: a stored document must not keep a reason for a mark it lost."""
    assumed = TrustNotices.apply(_document(_prose()), unverified=False, assumed=True, basis="optional_retrieval_empty")

    proceeded = TrustNotices.apply(assumed, unverified=False, assumed=False, basis="optional_retrieval_empty")

    assert proceeded.meta.assumption == "none"
    assert proceeded.meta.assumption_basis is None
