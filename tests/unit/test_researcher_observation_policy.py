"""ResearcherObservationPolicy — truncation → JIT re-read (Context Circulation 2026)."""

from __future__ import annotations

from palatium_ai.domain.policies.researcher_observation import (
    MAX_TOOL_HOPS,
    ResearcherObservationPolicy,
)


def test_truncation_marker_is_incomplete() -> None:
    assert ResearcherObservationPolicy.evidence_incomplete("head\n… [attachment body truncated] …\ntail")
    assert ResearcherObservationPolicy.evidence_incomplete("… [attachment context truncated 12000 chars] …")


def test_empty_ocr_notice_is_incomplete() -> None:
    assert ResearcherObservationPolicy.evidence_incomplete(
        'Текст не извлечён. Вызови platform.read_attachment(attachment_id="…")'
    )


def test_clean_fence_is_complete() -> None:
    assert not ResearcherObservationPolicy.evidence_incomplete("Полный текст договора без маркеров.")


def test_needs_reread_respects_hop_budget() -> None:
    fence = "… [attachment body truncated] …"
    assert ResearcherObservationPolicy.needs_tool_reread(attached_files=fence, completed_hops=0)
    assert ResearcherObservationPolicy.needs_tool_reread(attached_files=fence, completed_hops=1)
    assert not ResearcherObservationPolicy.needs_tool_reread(attached_files=fence, completed_hops=MAX_TOOL_HOPS)


def test_force_read_plan_when_truncated_and_not_already_reading() -> None:
    fence = "… [attachment body truncated] …"
    assert ResearcherObservationPolicy.should_force_read_plan(attached_files=fence, already_direct_read=False)
    assert not ResearcherObservationPolicy.should_force_read_plan(attached_files=fence, already_direct_read=True)


def test_edms_hydrate_single_employee_hit() -> None:
    payload = (
        '{"tool":"search_employees","hits":[{"employee_id":"e-1","display_name":"Иванов Иван"}],'
        '"returned":1}'
    )
    target = ResearcherObservationPolicy.edms_hydrate_target(
        prior_tool="search_employees",
        tool_result=payload,
        completed_hops=1,
    )
    assert target == ("get_employee", {"employee_id": "e-1"})


def test_edms_hydrate_document_requires_detail_ask() -> None:
    payload = '{"hits":[{"document_id":"d-1","title":"Договор"}]}'
    assert (
        ResearcherObservationPolicy.edms_hydrate_target(
            prior_tool="search_documents",
            tool_result=payload,
            completed_hops=1,
            user_text="найди договор с Ромашка",
        )
        is None
    )
    target = ResearcherObservationPolicy.edms_hydrate_target(
        prior_tool="search_documents",
        tool_result=payload,
        completed_hops=1,
        user_text="найди договор с Ромашка и покажи реквизиты",
    )
    assert target == ("get_document", {"document_id": "d-1"})


def test_edms_hydrate_skips_multi_hit() -> None:
    payload = (
        '{"hits":[{"employee_id":"e-1","display_name":"А"},'
        '{"employee_id":"e-2","display_name":"Б"}]}'
    )
    assert (
        ResearcherObservationPolicy.edms_hydrate_target(
            prior_tool="search_employees",
            tool_result=payload,
            completed_hops=1,
        )
        is None
    )


def test_document_hit_labels_for_choice() -> None:
    payload = (
        '{"hits":['
        '{"document_id":"d-1","title":"Договор А","reg_number":"1","correspondent":{"name":"Ромашка"}},'
        '{"document_id":"d-2","title":"Договор Б","reg_number":"2"}'
        "]}"
    )
    labels = ResearcherObservationPolicy.document_hit_labels(payload)
    assert len(labels) == 2
    assert "Ромашка" in labels[0]
    assert "Договор Б" in labels[1]


def test_employee_hit_labels_prefer_display_name_not_file() -> None:
    payload = (
        '{"hits":['
        '{"employee_id":"e-1","display_name":"Вабищевич А.","department":"ИТ","post":{"name":"Инженер"}},'
        '{"employee_id":"e-2","display_name":"Вабищевич Б.","department":"Кадры"}'
        "]}"
    )
    labels = ResearcherObservationPolicy.employee_hit_labels(payload)
    assert len(labels) == 2
    assert "Вабищевич А." in labels[0]
    assert "Инженер" in labels[0]
    assert "файл" not in labels[0].casefold()
    assert "Вабищевич Б." in labels[1]
