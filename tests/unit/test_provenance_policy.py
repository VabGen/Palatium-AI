# tests/unit/test_provenance_policy.py

"""Provenance is a measurement, not a field default (ADR 0022, R2.1).

Three defects this module pins, in the order they reached the user:

* a greeting / identity / social turn carried ``provenance="unverified"`` and therefore
  painted «Ответ без подтверждения» over a sentence that never needed a source;
* a document built without any measurement defaulted to ``verified`` — a claim nobody
  made;
* our own empty-extraction notice could be quoted back as "evidence", turning a
  notice into a finding (the H9 shape).

The notice definition is structural: only the machine marker on a whole line counts.
A document that merely *contains* the marker inside a sentence is the user's text.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from palatium_ai.application.agents.formatter.notices import TrustNotices
from palatium_ai.application.orchestration.node_inputs import build_formatter_input
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.application.services.evidence_measure import (
    findings_from_answer,
    findings_from_claims,
    merge_value_grounded_findings,
    worker_result_from_multi_sources,
    worker_result_from_sources,
)
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.content.content_document import ProvenanceState
from palatium_ai.domain.policies.provenance import ProvenancePolicy
from palatium_ai.domain.policies.researcher_observation import (
    EXTRACTION_NOTICE_MARK,
    ResearcherObservationPolicy,
)


def _finding() -> Finding:
    return Finding(
        claim="Компания подписала соглашение.",
        kind="fact",
        evidence=(Evidence(attachment_id=uuid4(), quote="Компания подписала соглашение."),),
    )


def _result(*findings: Finding) -> WorkerResult:
    return WorkerResult(
        status="success" if findings else "no_evidence",
        findings=findings,
        missing=() if findings else ("evidence_quotes_not_verbatim",),
        coverage=Coverage(
            unit_kind="paragraph",
            units_total=0,
            units_read=0,
            findings_total=len(findings),
            findings_with_evidence=len(findings),
            requirements_total=0,
            requirements_met=0,
        ),
    )


@pytest.mark.parametrize("task_kind", ("social_conversation", "identity_question", "clarification_needed"))
def test_a_turn_that_never_needed_a_source_is_not_applicable(task_kind: str) -> None:
    state = ProvenancePolicy.stamp(
        task_kind=task_kind,
        grounding="required",
        worker_result=_result(),
    )

    assert state == "not_applicable"


def test_a_policy_refusal_is_not_labelled_unverified() -> None:
    """A refusal is honest no-answer, not a failed answer: the banner would repeat it."""
    state = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="required",
        worker_result=_result(),
        policy_refusal=True,
    )

    assert state == "not_applicable"


def test_degraded_grounding_is_unverified() -> None:
    state = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="optional",
        worker_result=_result(),
        grounding_degraded=True,
    )

    assert state == "unverified"


def test_required_grounding_without_a_measurement_is_unverified() -> None:
    """Silence is not a guarantee: a required turn with no measurement owes the notice."""
    state = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="required",
        worker_result=None,
    )

    assert state == "unverified"


def test_optional_grounding_without_a_measurement_is_not_applicable() -> None:
    """A general answer was not failed by a check it never had to pass."""
    state = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="optional",
        worker_result=None,
    )

    assert state == "not_applicable"


def test_an_empty_measurement_is_unverified_and_real_findings_are_verified() -> None:
    empty = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="required",
        worker_result=_result(),
    )
    backed = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="required",
        worker_result=_result(_finding()),
    )

    assert empty == "unverified"
    assert backed == "verified"


def test_not_applicable_never_paints_the_banner() -> None:
    document = ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="Здравствуйте!"),),
        meta=DocumentMeta(confidence=0.9),
    )

    marked = TrustNotices.apply(document, provenance="not_applicable")

    assert [block.type for block in marked.blocks] == ["paragraph"]
    assert marked.meta.provenance == "not_applicable"


def test_the_typed_state_cannot_be_downgraded_by_the_legacy_boolean() -> None:
    document = ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="тело"),),
        meta=DocumentMeta(confidence=0.9),
    )

    marked = TrustNotices.apply(document, unverified=False, provenance="unverified")

    assert marked.blocks[0].type == "callout"
    assert marked.meta.provenance == "unverified"


def test_a_document_without_a_measurement_does_not_default_to_verified() -> None:
    assert DocumentMeta(confidence=0.8).provenance == "not_applicable"


def _social_state() -> dict[str, object]:
    from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult

    return {
        "task_id": "task-1",
        "user_text": "привет",
        "thread_id": "thread-1",
        "classification": IntentTaskResult(
            task_id="task-1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            requires_review=False,
            output=IntentClassifierOutput(
                task_kind="social_conversation",
                requires_mcp=False,
                candidate_capabilities=(),
                confidence=0.9,
                reasoning="Greeting.",
            ),
        ),
    }


def test_a_greeting_reaches_the_formatter_as_not_applicable() -> None:
    state = _social_state()
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]

    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]

    assert task_input.provenance == "not_applicable"


# ── the notice is a machine marker, not a phrase ───────────────────────────────


@pytest.mark.parametrize(
    "body",
    (
        EXTRACTION_NOTICE_MARK,
        f"{EXTRACTION_NOTICE_MARK}\nТекст не извлечён: OCR недоступен.",
        f"> [!CAUTION]\n{EXTRACTION_NOTICE_MARK}\nТекст не извлечён.",
    ),
)
def test_our_service_notice_is_recognised(body: str) -> None:
    assert ResearcherObservationPolicy.is_extraction_notice(body)


@pytest.mark.parametrize(
    "body",
    (
        'В документе написано: "[attachment: no text extracted]" — это пример.',
        f"Первая строка.\nВторая строка.\nТретья строка.\n{EXTRACTION_NOTICE_MARK}",
        "Текст не извлечён: это предложение пользователя, а не наше уведомление.",
    ),
)
def test_user_text_that_mentions_the_marker_is_not_a_notice(body: str) -> None:
    """The defect the structural rule prevents: a document quoting our marker is content."""
    assert not ResearcherObservationPolicy.is_extraction_notice(body)


def test_a_notice_body_cannot_mint_a_finding() -> None:
    body = f"{EXTRACTION_NOTICE_MARK}\nТекст не извлечён: OCR недоступен."
    attachment_id = uuid4()

    by_answer = findings_from_answer(body, attachment_id=attachment_id, source_text=body)
    by_claim = findings_from_claims(
        [(EXTRACTION_NOTICE_MARK, EXTRACTION_NOTICE_MARK)],
        attachment_id=attachment_id,
        source_text=body,
    )
    measured = worker_result_from_sources(answer=body, attachment_id=attachment_id, source_text=body)

    assert by_answer == ()
    assert by_claim == ()
    assert measured.findings == ()
    assert measured.status == "no_evidence"
    assert measured.missing_scope == "partial_read"


def test_a_notice_contributes_no_values() -> None:
    body = f"{EXTRACTION_NOTICE_MARK}\nСумма: 5 000,00"
    base = (_finding(),)

    merged = merge_value_grounded_findings(
        answer="Сумма: 5 000,00",
        attachment_id=uuid4(),
        source_text=body,
        base=base,
        user_text="какая сумма?",
    )

    assert merged == base


def test_a_plural_compare_drops_only_the_notice_body() -> None:
    notice_id, real_id = uuid4(), uuid4()
    real = "Договор № 15/2026 подписан 1 марта."

    measured = worker_result_from_multi_sources(
        answer=real,
        sources=((notice_id, f"{EXTRACTION_NOTICE_MARK}\nТекст не извлечён."), (real_id, real)),
        claims=[(real, real)],
    )

    assert measured.status == "success"
    assert {f.evidence[0].attachment_id for f in measured.findings} == {real_id}


def test_all_notices_are_an_empty_multi_source_result() -> None:
    notice = f"{EXTRACTION_NOTICE_MARK}\nТекст не извлечён."

    measured = worker_result_from_multi_sources(
        answer="Ответ.",
        sources=((uuid4(), notice), (uuid4(), notice)),
    )

    assert measured.status == "no_evidence"
    assert measured.findings == ()


def test_the_meta_accepts_the_third_state() -> None:
    assert "not_applicable" in ProvenanceState.__args__  # type: ignore[attr-defined]
