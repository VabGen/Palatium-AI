# tests/integration/test_turn_state_sticky_clear.py

"""Стики-очистка и состояние хода — одно решение (SPEC-002 §5, 055).

Сценарий, который исторически ломался дважды: после хода с файлом пользователь пишет
не связанный с файлом запрос. `AttachmentStickinessPolicy` очищает сессионный след файла,
но если `turn_state` продолжает называть активный документ, следующий ход снова получает
блок `ACTIVE DOCUMENT` и отвечает про файл, о котором никто не спрашивал.

Тест идёт через настоящий граф (fake LLM/порты, как в P0-изоляции) и проверяет **оба**
следа после второго хода: типизированное состояние и legacy-ключ.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.application.services.turn_state_session_repo import (
    LEGACY_PENDING_ATTACHMENT_IDS_KEY,
    TURN_STATE_CONTEXT_KEY,
)
from palatium_ai.domain.ports.document_parser import ParsedDocument, ParsedPage
from tests.integration import test_p0_attachment_turn_isolation as p0

pytestmark = [pytest.mark.integration(), pytest.mark.asyncio()]

_BODY = "MARKER_TURN_STATE_STICKY_BODY"
_NAME = "otziv_turn_state.pdf"


async def test_unrelated_turn_clears_both_the_state_and_the_session_mirror() -> None:
    parser = p0._FakeParser(ParsedDocument(pages=(ParsedPage(number=1, text=_BODY),)))
    attachment_service, blob, _repo = p0._stack(parser=parser)
    attachment_id = await p0._upload_ready(
        attachment_service,
        blob,
        parser,
        thread_id=p0._T1,
        filename=_NAME,
        body=_BODY,
    )
    sessions = p0._ThreadSessionService()
    intent: IntentService = p0._build_service(
        attachment_service=attachment_service,
        dialog=p0._PayloadDialogStore(),
        sessions=sessions,
        pipeline_responses=[
            p0._intent_knowledge(),
            p0._ctx_new_topic("сводка"),
            p0._intent_knowledge(),
            p0._ctx_new_topic("расскажи шутку"),
        ],
    )

    await intent.process(
        text="сводка",
        thread_id=p0._T1,
        task_id="ts-file-turn",
        user_id=p0._USER,
        attachment_ids=[attachment_id],
    )

    after_file = sessions._ctx[p0._T1]
    stored = after_file[TURN_STATE_CONTEXT_KEY]
    assert isinstance(stored, dict)
    assert stored["active_document_id"] == str(attachment_id)
    assert after_file[LEGACY_PENDING_ATTACHMENT_IDS_KEY] == str(attachment_id)

    await intent.process(
        text="расскажи шутку",
        thread_id=p0._T1,
        task_id="ts-unrelated-turn",
        user_id=p0._USER,
    )

    after_unrelated = sessions._ctx[p0._T1]
    cleared = after_unrelated[TURN_STATE_CONTEXT_KEY]
    assert isinstance(cleared, dict)
    assert cleared["active_document_id"] is None
    assert cleared["resolved_attachments"] == []
    assert after_unrelated[LEGACY_PENDING_ATTACHMENT_IDS_KEY] == ""
    # Версия растёт только записями хода: второй ход прочитал version=1 и записал 2.
    assert cleared["version"] == 2
