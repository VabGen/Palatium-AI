"""Golden: the «not found» callout names what was actually read (H8).

The user-visible difference this pins: a field absent from a *fully read* act must be
reported as absent **in the document**, while a truncated/partial read may only say the
field was not found **in the part reviewed**. The old line («Чего не хватило: …») keeps
its meaning — incomplete answer coverage — and must not be reused for document absence.

No model, no harness: the callout is deterministic catalog copy driven by the measured
``MissingScope``, so the golden case is exactly what the reader sees.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.grounded_render import missing_block
from palatium_ai.domain.agents.evidence import MissingScope
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerDecision

_ASK = "укажи банковские реквизиты из акта"
_GAPS = ("банк", "БИК")


def _decision(scope: MissingScope) -> GroundedAnswerDecision:
    return GroundedAnswerDecision(
        renderable=True,
        outcome="partial",
        reason="measured_gap",
        missing=_GAPS,
        missing_scope=scope,
    )


def test_full_read_absence_says_the_field_is_not_in_the_document() -> None:
    block = missing_block(_decision("document"), locale="ru-RU", user_text=_ASK)

    assert block is not None
    assert block.title == "Поле в документе не указано"
    assert block.body == "В документе не указано: банк; БИК"


def test_partial_read_absence_says_not_found_in_the_part_reviewed() -> None:
    block = missing_block(_decision("partial_read"), locale="ru-RU", user_text=_ASK)

    assert block is not None
    assert block.title == "В просмотренной части не найдено"
    assert block.body == "В просмотренной части документа не найдено: банк; БИК"


def test_coverage_gap_keeps_the_incomplete_answer_line() -> None:
    block = missing_block(_decision("coverage"), locale="ru-RU", user_text=_ASK)

    assert block is not None
    assert block.title == "Ответ неполный: проверено частично"
    assert block.body == "Чего не хватило: банк; БИК"


def test_english_copy_carries_the_same_scope_distinction() -> None:
    full = missing_block(_decision("document"), locale="en-US", user_text=_ASK)
    partial = missing_block(_decision("partial_read"), locale="en-US", user_text=_ASK)

    assert full is not None
    assert partial is not None
    assert full.title == "Field not stated in the document"
    assert full.body == "Not stated in the document: банк; БИК"
    assert partial.title == "Not found in the part reviewed"
    assert partial.body == "Not found in the part of the document reviewed: банк; БИК"
