"""Step 3 — contact disclosure, internal ids and tool-earned provenance (G12–G14).

Three defects, three rules, one boundary:

* a successful read tool (self-card) produced no quotable prose, so the turn was
  published as ``unverified`` («Ответ без подтверждения…») over an answer that *was*
  read from the SED (G12). Provenance is a measurement, and a non-empty tool payload is
  one; the marker is produced by the tool path, never by the model.
* a bare internal id was rewritten to «файл», so a leaked ``employee_id`` became a claim
  about a file (G13). The reference goes with the id.
* the self-card's phone/email/extension reached answers that never asked for contacts
  (G14). A contact value is disclosed only on the user's own request.
"""

from __future__ import annotations

from palatium_ai.domain.agents.evidence import Coverage, WorkerResult
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.policies.contact_disclosure import ContactDisclosurePolicy
from palatium_ai.domain.policies.internal_vocabulary import InternalVocabularyPolicy
from palatium_ai.domain.policies.provenance import ProvenancePolicy

_UUID = "550e8400-e29b-41d4-a716-446655440000"


def _empty_measurement() -> WorkerResult:
    return WorkerResult(
        status="no_evidence",
        findings=(),
        missing=("evidence_quotes_not_verbatim",),
        coverage=Coverage(
            unit_kind="paragraph",
            units_total=0,
            units_read=0,
            findings_total=0,
            findings_with_evidence=0,
            requirements_total=0,
            requirements_met=0,
        ),
    )


def _document(text: str) -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text=text),),
        meta=DocumentMeta(confidence=0.9),
    )


# ── G12: a successful tool call is measured evidence ──────────────────────────


def test_a_successful_tool_call_is_verified_without_a_fake_finding() -> None:
    """The payload proves the answer; minting a quote from a JSON stub would break I3."""
    state = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="required",
        worker_result=None,
        tool_evidence=True,
    )

    assert state == "verified"


def test_tool_evidence_does_not_lift_a_degraded_or_refused_turn() -> None:
    """A tool that failed gates the turn; only a successful read earns the label."""
    degraded = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="required",
        worker_result=None,
        grounding_degraded=True,
        tool_evidence=True,
    )
    refused = ProvenancePolicy.stamp(
        task_kind="knowledge_request",
        grounding="required",
        worker_result=None,
        policy_refusal=True,
        tool_evidence=True,
    )

    assert degraded == "unverified"
    assert refused == "not_applicable"


def test_tool_evidence_route_answers_instead_of_refusing() -> None:
    """G12: without this exemption the measured record ends the turn in clarify/refusal."""
    from palatium_ai.application.orchestration.selectors import decide_after_worker

    measured = _empty_measurement()

    assert decide_after_worker(measured, grounding="required") == "honest_refusal"
    assert decide_after_worker(measured, grounding="required", tool_evidence=True) == "answer"


def test_no_tool_evidence_keeps_the_old_measurement_rules() -> None:
    assert (
        ProvenancePolicy.stamp(
            task_kind="knowledge_request",
            grounding="required",
            worker_result=_empty_measurement(),
        )
        == "unverified"
    )


def test_tool_evidence_survives_the_bridge_into_provenance() -> None:
    """The marker travels tool → AgentOutput → task result; the model never authors it."""
    from uuid import uuid4

    from palatium_ai.application.orchestration.agent_bridge import researcher_output_to_task_result
    from palatium_ai.domain.agents.messages import AgentOutput
    from palatium_ai.domain.agents.researcher import ResearcherOutput

    parsed = ResearcherOutput(
        summary="В СЭД вы — Ковалёв Алексей Сергеевич.",
        confidence=0.9,
        tool_evidence=("edms.get_current_user",),
    )
    result = researcher_output_to_task_result(
        AgentOutput(task_id=uuid4(), status="success", confidence=0.9, output=parsed),
        task_id="task-1",
        agent_role="researcher",
    )

    assert result.tool_evidence == ("edms.get_current_user",)
    assert (
        ProvenancePolicy.stamp(
            task_kind="knowledge_request",
            grounding="required",
            worker_result=result.worker_result,
            tool_evidence=bool(result.tool_evidence),
        )
        == "verified"
    )


# ── G13: an internal id is not a file ─────────────────────────────────────────


def test_a_bare_uuid_is_removed_not_relabelled_as_a_file() -> None:
    cleaned = InternalVocabularyPolicy.sanitize_text(f"Карточка {_UUID} подтверждена.")

    assert _UUID not in cleaned
    assert "файл" not in cleaned
    assert cleaned == "Карточка подтверждена."


def test_an_id_only_attachment_reference_leaves_no_file_claim() -> None:
    cleaned = InternalVocabularyPolicy.sanitize_text(f"Источник: attachment:{_UUID}.")

    assert "attachment:" not in cleaned
    assert "файл" not in cleaned
    assert cleaned == "Источник:."


def test_a_filename_next_to_an_id_is_still_kept() -> None:
    cleaned = InternalVocabularyPolicy.sanitize_text(f"attachment:{_UUID}:СФУТ.pdf")

    assert cleaned == "СФУТ.pdf"


# ── G14: contacts only on request ─────────────────────────────────────────────


def test_a_contact_question_licenses_the_answer() -> None:
    for ask in (
        "дай мои контакты",
        "какой у меня телефон?",
        "моя рабочая почта",
        "мой внутренний номер",
        "my email, please",
    ):
        assert ContactDisclosurePolicy.asks_for_contacts(ask), ask


def test_a_general_ask_does_not_license_contacts() -> None:
    for ask in (
        "кто я в СЭД?",
        "мои роли",
        "почти всё готово, что дальше?",
        "внутренние документы за март",
    ):
        assert not ContactDisclosurePolicy.asks_for_contacts(ask), ask


def test_unrequested_contact_lines_are_removed_with_their_labels() -> None:
    document = _document(
        "В СЭД вы — Ковалёв Алексей Сергеевич, ведущий специалист.\n"
        "Телефон: +375 29 111 11 44\n"
        "Email: a.kovalev@example.by\n"
        "Внутренний номер: 123"
    )

    cleaned = ContactDisclosurePolicy.sanitize_document(document, asked=False)

    text = cleaned.blocks[0].text  # type: ignore[attr-defined]
    assert "Ковалёв Алексей Сергеевич" in text
    assert "+375" not in text
    assert "@" not in text
    assert "123" not in text
    assert "Телефон" not in text


def test_a_contact_section_left_empty_by_redaction_is_dropped() -> None:
    """Live d13: values went away, but «Контактные данные:» and «• ()» stayed.

    The heading promised content that the policy had just removed, and the bracket
    pair was the shell of a phone — both read as a leak of the card's shape.
    """
    document = _document(
        "В СЭД вы — Ковалёв Алексей Сергеевич.\n"
        "Ваши роли в системе:\n"
        "• Делопроизводитель\n"
        "Контактные данные:\n"
        "• Телефон (+375 29 111 11 44)"
    )

    cleaned = ContactDisclosurePolicy.sanitize_document(document, asked=False)

    text = cleaned.blocks[0].text  # type: ignore[attr-defined]
    assert "Делопроизводитель" in text
    assert "Контактные данные" not in text
    assert "Телефон" not in text
    assert "()" not in text
    assert "+375" not in text


def test_a_contact_heading_in_its_own_block_is_dropped() -> None:
    """The title may be one block and the value another; the title still promises data."""
    document = ContentDocument(
        locale="ru-RU",
        blocks=(
            ParagraphBlock(text="Ваши роли в системе:\n• Делопроизводитель"),
            ParagraphBlock(text="Контактные данные:"),
            ParagraphBlock(text="• Телефон (+375 29 111 11 44)"),
        ),
        meta=DocumentMeta(confidence=0.9),
    )

    cleaned = ContactDisclosurePolicy.sanitize_document(document, asked=False)

    texts = [str(getattr(block, "text", "")) for block in cleaned.blocks]
    assert any("Делопроизводитель" in text for text in texts)
    assert all("Контактные" not in text for text in texts)
    assert all("+375" not in text for text in texts)


def test_a_dangling_contact_heading_without_any_value_is_dropped() -> None:
    """Live d13: the model ended its answer with «Контактные данные:» and no values."""
    document = _document("Ваши роли в системе:\n• Делопроизводитель\n• Согласующий\n\nКонтактные данные:")

    cleaned = ContactDisclosurePolicy.sanitize_document(document, asked=False)

    text = cleaned.blocks[0].text  # type: ignore[attr-defined]
    assert "Делопроизводитель" in text
    assert "Контактные данные" not in text
    assert not text.endswith("\n")


def test_a_contact_heading_next_to_real_values_is_kept() -> None:
    """The heading is only dropped with the values; a requested answer keeps both."""
    document = _document("Контактные данные:\n• Телефон (+375 29 111 11 44)")

    cleaned = ContactDisclosurePolicy.sanitize_document(document, asked=True)

    text = cleaned.blocks[0].text  # type: ignore[attr-defined]
    assert "Контактные данные" in text
    assert "+375" in text


def test_a_requested_contact_answer_is_untouched() -> None:
    document = _document("Телефон: +375 29 111 11 44")

    cleaned = ContactDisclosurePolicy.sanitize_document(document, asked=True)

    assert cleaned is document or cleaned == document


def test_a_contact_inside_a_code_block_is_not_a_card_field() -> None:
    from palatium_ai.domain.content import CodeBlock

    document = ContentDocument(
        locale="ru-RU",
        blocks=(CodeBlock(type="code", language="bash", content="export PHONE=+375291111144"),),
        meta=DocumentMeta(confidence=0.9),
    )

    cleaned = ContactDisclosurePolicy.sanitize_document(document, asked=False)

    assert cleaned == document


def test_an_invented_phone_is_detected_but_a_grounded_one_is_not() -> None:
    source = '{"phone": "+375 29 111 11 44"}'

    grounded = ContactDisclosurePolicy.ungrounded_values(
        answer="Телефон: +375 29 111 11 44",
        source_text=source,
    )
    invented = ContactDisclosurePolicy.ungrounded_values(
        answer="Телефон: +375 29 999 99 99",
        source_text=source,
    )

    assert grounded == ()
    assert invented == ("+375 29 999 99 99",)


def test_dropping_an_invented_value_keeps_the_prose() -> None:
    text = "В СЭД вы — Ковалёв Алексей Сергеевич.\nТелефон: +375 29 999 99 99"

    cleaned = ContactDisclosurePolicy.drop_values(text, ("+375 29 999 99 99",))

    assert "Ковалёв Алексей Сергеевич." in cleaned
    assert "+375" not in cleaned
    assert "Телефон" not in cleaned
