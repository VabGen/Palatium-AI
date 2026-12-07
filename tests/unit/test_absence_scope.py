# tests/unit/test_absence_scope.py

"""H8: honesty about absence is scoped by what was actually read.

The defect this module pins: «Чего не хватило: …» describes **answer coverage**, but the
product printed it where the user asked about a field — so a fully read act without a bank
section never said «поле в документе не указано», and a truncated read had no way to avoid
claiming document-wide absence. Three scopes exist now (``MissingScope``):

* ``coverage`` — the answer is incomplete → the old «Чего не хватило» line;
* ``document`` — the body was read in full and the field is absent → «В документе не указано»;
* ``partial_read`` — truncation marker / unread chunks → «В просмотренной части не найдено».

The copy is catalog data (ru + en symmetric), and a refusal/notice body may never mint an
"absent" finding: our own notice is not evidence about the document.
"""

from __future__ import annotations

from uuid import UUID

import pytest

from palatium_ai.application.agents.formatter.agent import _with_measured_gaps
from palatium_ai.application.agents.formatter.grounded_render import missing_block
from palatium_ai.application.services.evidence_measure import (
    mint_absent_gap_finding,
    worker_result_from_sources,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import MissingScope, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerDecision, GroundedAnswerPolicy

_ATTACHMENT = UUID(int=7)

_ASK = "укажи банковские реквизиты из акта"

#: Full body of a synthetic act: parties, number/date, subject, price — but no bank section.
_BODY_NO_BANK = (
    "АКТ ОКАЗАННЫХ УСЛУГ № АКТ-15/26\n"
    "Дата составления: 19.02.2026\n"
    "Исполнитель: ООО «Меркурий»\n"
    "Заказчик: ООО «Лаванда»\n"
    "Предмет: консультационные услуги по внедрению.\n"
    "Стоимость услуг: 9 300,00 BYN\n"
    "Оплата производится на основании выставленного счёта."
)

#: Same act, cut by our own reader: the marker says the rest of the body was not delivered.
_BODY_TRUNCATED = _BODY_NO_BANK + "\n… [attachment body truncated] …\n"

#: A contract that does carry the requisites the narrow ask looks for.
_BODY_WITH_BANK = (
    "ДОГОВОР № ДГ-7\n"
    "Исполнитель: ООО «Меркурий»\n"
    "Банковские реквизиты: р/с BY13UNBS00000000000000000001, БИК UNBSBY2Y, УНП 190657812"
)

#: What the reader puts in the fence when OCR produced nothing — our notice, not a document.
_NOTICE = "Текст не извлечён: вызови platform.read_attachment, чтобы прочитать вложение."


def _measured(*, body: str, read_complete: bool | None = True) -> WorkerResult:
    return worker_result_from_sources(
        answer=_ASK,
        attachment_id=_ATTACHMENT,
        source_text=body,
        user_text=_ASK,
        read_complete=read_complete,
    )


def _decision(measured: WorkerResult) -> GroundedAnswerDecision:
    return GroundedAnswerPolicy.decide(
        worker_result=measured,
        task_kind="knowledge_request",
        grounding="required",
    )


def _task(*, scope: MissingScope, missing: tuple[str, ...], locale: str = "ru-RU") -> FormatterInput:
    return FormatterInput(
        task_id="t-absence-scope",
        context_packet=ContextPacket(
            task_id="t-absence-scope",
            user_text=_ASK,
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="r",
            ),
            context_summary="s",
        ),
        worker_summary="черновик",
        response_locale=locale,
        worker_missing=missing,
        worker_missing_scope=scope,
    )


def _draft() -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="und",
        title=None,
        blocks=(ParagraphBlock(text="Измеренный черновик."),),
        actions=(),
        meta=DocumentMeta(confidence=0.5),
    )


# --- 1. full read + absent field -------------------------------------------------------


def test_full_read_marks_the_gap_as_document_absence() -> None:
    measured = _measured(body=_BODY_NO_BANK)

    assert measured.status == "partial"
    assert measured.missing_scope == "document"
    assert "Банковские реквизиты" in measured.missing
    assert _decision(measured).missing_scope == "document"


def test_full_read_callout_says_the_field_is_not_in_the_document() -> None:
    measured = _measured(body=_BODY_NO_BANK)
    callout = missing_block(_decision(measured), locale="ru-RU", user_text=_ASK)

    assert callout is not None
    assert callout.title == "Поле в документе не указано"
    assert callout.body is not None
    assert callout.body.startswith("В документе не указано: ")
    assert "Банковские реквизиты" in callout.body
    # The coverage line is for incomplete answers only — it must not appear here.
    assert "Чего не хватило" not in callout.body


# --- 2. truncation + absent field ------------------------------------------------------


@pytest.mark.parametrize(
    "body, read_complete, expected_scope",
    (
        (_BODY_NO_BANK, True, "document"),
        (_BODY_TRUNCATED, None, "partial_read"),
        (_BODY_NO_BANK, None, "partial_read"),
    ),
    ids=("full-read", "truncated", "unknown"),
)
def test_read_completeness_alone_decides_the_scope(
    body: str,
    read_complete: bool | None,
    expected_scope: MissingScope,
) -> None:
    """Only an explicit full read licenses «в документе не указано» (three cases).

    An unknown read completeness used to fall through to ``document`` while the docstring
    promised the opposite; a caller that omits the flag would then claim absence from a
    body it never proved it read. The fallback is now the honest one.
    """
    measured = _measured(body=body, read_complete=read_complete)

    assert measured.missing_scope == expected_scope
    assert _decision(measured).missing_scope == expected_scope


def test_truncated_read_is_reported_as_partial_read() -> None:
    measured = _measured(body=_BODY_TRUNCATED, read_complete=None)

    assert measured.status == "partial"
    assert measured.missing_scope == "partial_read"
    assert _decision(measured).missing_scope == "partial_read"


def test_truncated_read_never_claims_document_absence() -> None:
    measured = _measured(body=_BODY_TRUNCATED, read_complete=None)
    callout = missing_block(_decision(measured), locale="ru-RU", user_text=_ASK)

    assert callout is not None
    assert callout.title == "В просмотренной части не найдено"
    assert callout.body is not None
    assert callout.body.startswith("В просмотренной части документа не найдено: ")
    assert "В документе не указано" not in callout.body
    assert "Банковские реквизиты" in callout.body


def test_unread_chunks_also_downgrade_the_scope() -> None:
    """``read_complete=False`` is the chunked reader saying «not every slice was read»."""
    measured = _measured(body=_BODY_NO_BANK, read_complete=False)

    assert measured.missing_scope == "partial_read"


# --- 3. field present ------------------------------------------------------------------


def test_a_present_field_produces_no_absence_copy() -> None:
    present = worker_result_from_sources(
        answer="какой банк у исполнителя",
        attachment_id=_ATTACHMENT,
        source_text=_BODY_WITH_BANK,
        user_text="какой банк у исполнителя",
        read_complete=True,
    )

    assert present.status == "success"
    assert present.missing == ()
    assert present.findings, "the requisites are in the body — the answer must cite them"
    decision = GroundedAnswerPolicy.decide(
        worker_result=present,
        task_kind="knowledge_request",
        grounding="required",
    )
    assert decision.outcome == "grounded"
    assert missing_block(decision, locale="ru-RU", user_text=_ASK) is None


# --- 4. locale symmetry ----------------------------------------------------------------


@pytest.mark.parametrize(
    "body, read_complete, expected_title, expected_prefix",
    (
        (_BODY_NO_BANK, True, "Field not stated in the document", "Not stated in the document: "),
        (
            _BODY_TRUNCATED,
            None,
            "Not found in the part reviewed",
            "Not found in the part of the document reviewed: ",
        ),
    ),
)
def test_english_copy_mirrors_the_russian_scopes(
    body: str,
    read_complete: bool | None,
    expected_title: str,
    expected_prefix: str,
) -> None:
    measured = _measured(body=body, read_complete=read_complete)
    callout = missing_block(_decision(measured), locale="en-US", user_text=_ASK)

    assert callout is not None
    assert callout.title == expected_title
    assert callout.body is not None
    assert callout.body.startswith(expected_prefix)


# --- 5. notices and refusals never mint absence ----------------------------------------


def test_an_empty_extraction_notice_mints_no_findings_and_no_gap() -> None:
    measured = _measured(body=_NOTICE)

    assert measured.findings == (), "our own notice text is not evidence about the document"
    assert (
        mint_absent_gap_finding(
            attachment_id=_ATTACHMENT,
            source_text=_NOTICE,
            user_text="есть ли в договоре условие о киберстраховании",
            topic="условие о киберстраховании",
        )
        is None
    )


# --- 6. the deterministic draft uses the same scope ------------------------------------


def test_deterministic_gap_callout_names_document_absence() -> None:
    task = _task(scope="document", missing=("Банковские реквизиты",))

    document = _with_measured_gaps(_draft(), task_input=task)

    callouts = [block for block in document.blocks if block.type == "callout"]
    assert len(callouts) == 1
    assert callouts[0].title == "Поле в документе не указано"
    assert callouts[0].body == "В документе не указано: Банковские реквизиты"
    assert document.meta.requires_review is True


def test_deterministic_gap_callout_keeps_the_coverage_line_by_default() -> None:
    task = _task(scope="coverage", missing=("pages_3_4_unread",))

    document = _with_measured_gaps(_draft(), task_input=task)

    callouts = [block for block in document.blocks if block.type == "callout"]
    assert len(callouts) == 1
    assert callouts[0].title == "Ответ неполный: проверено частично"
    assert callouts[0].body == "Чего не хватило: pages_3_4_unread"
