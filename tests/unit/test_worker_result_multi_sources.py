# tests/unit/test_worker_result_multi_sources.py

"""P0: plural compare measures quotes against the owning attachment (I1/I3)."""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.services.evidence_measure import worker_result_from_multi_sources
from palatium_ai.domain.policies.researcher_observation import ResearcherObservationPolicy


def test_multi_source_attributes_quotes_per_file() -> None:
    left = uuid4()
    right = uuid4()
    result = worker_result_from_multi_sources(
        answer="В первом файле сумма 3000, во втором 5000.",
        sources=(
            (left, "Сумма договора составляет 3000 белорусских рублей."),
            (right, "Сумма договора составляет 5000 белорусских рублей."),
        ),
        claims=(
            ("Сумма слева", "Сумма договора составляет 3000 белорусских рублей.", "fact"),
            ("Сумма справа", "Сумма договора составляет 5000 белорусских рублей.", "fact"),
        ),
    )
    assert result.status == "success"
    assert result.coverage.findings_with_evidence == 2
    owners = {f.evidence[0].attachment_id for f in result.findings}
    assert owners == {left, right}


def test_multi_source_no_verbatim_is_no_evidence() -> None:
    result = worker_result_from_multi_sources(
        answer="Файлы отличаются по сумме.",
        sources=(
            (uuid4(), "Стороны обязуются исполнить договор."),
            (uuid4(), "Договор действует до конца года."),
        ),
        claims=(("Разница", "сумма отличается на две тысячи", "fact"),),
    )
    assert result.status == "no_evidence"
    assert result.missing


def test_evidence_repair_gate() -> None:
    assert ResearcherObservationPolicy.should_evidence_repair(
        measured_status="no_evidence",
        has_source_body=True,
        completed_synthesis_passes=1,
    )
    assert not ResearcherObservationPolicy.should_evidence_repair(
        measured_status="success",
        has_source_body=True,
        completed_synthesis_passes=1,
    )
    assert not ResearcherObservationPolicy.should_evidence_repair(
        measured_status="no_evidence",
        has_source_body=True,
        completed_synthesis_passes=2,
    )


def test_multi_source_one_sided_fails_outcome_checklist() -> None:
    """P1: quotes on only one attachment → no_evidence (missing side), not success."""
    from palatium_ai.application.services.evidence_verifier import MISSING_COMPARE_SIDE

    left = uuid4()
    right = uuid4()
    result = worker_result_from_multi_sources(
        answer="В первом файле сумма 3000.",
        sources=(
            (left, "Сумма договора составляет 3000 белорусских рублей."),
            (right, "Сумма договора составляет 5000 белорусских рублей."),
        ),
        claims=(("Сумма слева", "Сумма договора составляет 3000 белорусских рублей.", "fact"),),
    )
    assert result.status == "no_evidence"
    assert MISSING_COMPARE_SIDE in result.missing
    assert result.findings == ()


def test_attachment_world_fallback_gate() -> None:
    assert ResearcherObservationPolicy.should_attachment_world_fallback(
        answer_source="thread_attachments",
        prior_tool="search_knowledge",
        empty_mcp=True,
        completed_hops=1,
    )
    assert not ResearcherObservationPolicy.should_attachment_world_fallback(
        answer_source="knowledge_corpus",
        prior_tool="search_knowledge",
        empty_mcp=True,
        completed_hops=1,
    )
    assert not ResearcherObservationPolicy.should_attachment_world_fallback(
        answer_source="thread_attachments",
        prior_tool="read_attachment",
        empty_mcp=True,
        completed_hops=1,
    )
    # P3 raised the default hop budget to 4 (policy.yaml per intent). Two hops is still
    # below the ceiling, so the fallback remains available; the gate closes only at the
    # ceiling, or earlier when the intent pins a tighter budget (max_tool_hops=2).
    assert ResearcherObservationPolicy.should_attachment_world_fallback(
        answer_source="thread_attachments",
        prior_tool="search_knowledge",
        empty_mcp=True,
        completed_hops=2,
    )
    assert not ResearcherObservationPolicy.should_attachment_world_fallback(
        answer_source="thread_attachments",
        prior_tool="search_knowledge",
        empty_mcp=True,
        completed_hops=2,
        max_tool_hops=2,
    )
    assert not ResearcherObservationPolicy.should_attachment_world_fallback(
        answer_source="thread_attachments",
        prior_tool="search_knowledge",
        empty_mcp=True,
        completed_hops=4,
    )
