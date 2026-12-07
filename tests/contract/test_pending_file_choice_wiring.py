# tests/contract/test_pending_file_choice_wiring.py

"""Проводка «вопрос карточки живёт один ход» (B2, SPEC-002 §4/§5).

Контракт, а не политика: политика выбора проверена в ``tests/unit/test_pending_file_choice.py``.
Здесь проверяется стык трёх мест, где вопрос карточки появляется, читается и закрывается:

* mint карточки → ``TurnState.pending_file_choice`` (имена в порядке кнопок);
* вход следующего хода → вопрос снимается из состояния **до** коммита, поэтому
  просроченная карточка не может привязать более поздний вопрос;
* ``IntentService`` → ответ словами становится ``attachment_id`` хода, а машинный
  конверт резюме клика не перечитывается (иначе — два файла в одном ходе).
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from palatium_ai.application.services.cost_budget import CostBudgetService
from palatium_ai.application.services.intent_graph_runner import IntentGraphRunner
from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.application.services.turn_state_session_repo import TURN_STATE_CONTEXT_KEY
from palatium_ai.core.logging import session_id_var, turn_id_var
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content.content_document import ContentDocument, ParagraphBlock
from palatium_ai.domain.hitl.cards import HITLCardView, HITLOption
from palatium_ai.domain.hitl.file_choice import ALL_FILES_ACTION_ID, FileChoiceCardPolicy, PendingFileChoice
from palatium_ai.domain.policies.file_reference import FileReferenceResolution
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.domain.turn.state import TurnState

pytestmark = pytest.mark.asyncio()

_USER = "user-pending-choice"
_THREAD = "thread-pending-choice"
_POLICY = "v-test"
_ID_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
_ID_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
_NAMES = ("ht_1-5.webp", "СФОТ_Банки.pdf")


class _Sessions:
    """Session service fake: exactly the surface the runner and the service use."""

    def __init__(self, context: dict[str, object] | None = None) -> None:
        self._ctx: dict[str, dict[str, object]] = {_THREAD: dict(context or {})}

    async def get_session(self, *, thread_id: str) -> SessionRecord:
        return _record(thread_id, self._ctx.setdefault(thread_id, {}))

    async def touch_session(self, **kwargs: object) -> SessionRecord:
        thread_id = str(kwargs["thread_id"])
        patch = kwargs.get("context_patch")
        if isinstance(patch, dict):
            self._ctx.setdefault(thread_id, {}).update(patch)
        return _record(thread_id, self._ctx.setdefault(thread_id, {}))


def _record(thread_id: str, context: dict[str, object]) -> SessionRecord:
    now = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
    return SessionRecord(
        id=uuid4(),
        thread_id=thread_id,
        user_id=_USER,
        status="active",
        context=dict(context),
        created_at=now,
        updated_at=now,
    )


def _state(*, pending: PendingFileChoice | None) -> TurnState:
    return TurnState(thread_id=_THREAD, policy_version=_POLICY, pending_file_choice=pending)


def _session_with(state: TurnState) -> dict[str, object]:
    return {TURN_STATE_CONTEXT_KEY: state.model_dump(mode="json")}


def _runner(sessions: _Sessions) -> IntentGraphRunner:
    return IntentGraphRunner(
        cast("Any", None),
        session_service=sessions,  # type: ignore[arg-type]
        cost_budget=CostBudgetService(),
    )


def _formatted(*cards: HITLCardView) -> FormatterTaskResult:
    document = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="Файлы диалога",
        blocks=(ParagraphBlock(text="В диалоге несколько файлов."),),
        actions=(),
        meta={"confidence": 1, "requires_review": False, "source_refs": [], "interaction": "choice"},
    )
    return FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=document,
        hitl_cards=tuple(cards),
    )


def _card(*options: HITLOption) -> HITLCardView:
    now = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
    return HITLCardView(
        card_id="card-file",
        thread_id=_THREAD,
        task_id="task-1",
        purpose="user_choice",
        title="Выберите файл",
        options=options,
        risk_score=0.1,
        created_at=now,
        expires_at=now,
    )


def _file_card() -> HITLCardView:
    return _card(
        *(
            HITLOption(action_id=action.action_id, label=action.label, kind="custom", action_token="tok")
            for action in FileChoiceCardPolicy.build_actions(_NAMES, include_all=True)
        )
    )


def _review_card() -> HITLCardView:
    return _card(
        HITLOption(action_id="approve", label="Подтвердить", kind="approve", action_token="tok"),
        HITLOption(action_id="revise", label="Переработать", kind="reject", action_token="tok"),
    )


# --------------------------------------------------------------------------- mint side


async def test_a_minted_file_card_leaves_the_question_in_turn_state() -> None:
    state = cast("Any", {"turn_state": _state(pending=None)})

    IntentGraphRunner._record_pending_file_choice(state, _formatted(_file_card()))

    pending = state["turn_state"].pending_file_choice
    assert isinstance(pending, PendingFileChoice)
    assert pending.names == _NAMES, "«второй» must mean the second button, not the second row"


async def test_a_review_card_leaves_no_file_question() -> None:
    state = cast("Any", {"turn_state": _state(pending=PendingFileChoice(names=_NAMES))})

    IntentGraphRunner._record_pending_file_choice(state, _formatted(_review_card()))

    assert state["turn_state"].pending_file_choice is None, "no file card → the previous question is closed"


async def test_all_files_option_is_not_a_position() -> None:
    card = _card(
        HITLOption(action_id="filesel_1", label=_NAMES[0], kind="custom", action_token="tok"),
        HITLOption(action_id="filesel_2", label=_NAMES[1], kind="custom", action_token="tok"),
        HITLOption(action_id=ALL_FILES_ACTION_ID, label="Все файлы", kind="custom", action_token="tok"),
    )
    state = cast("Any", {"turn_state": _state(pending=None)})

    IntentGraphRunner._record_pending_file_choice(state, _formatted(card))

    assert state["turn_state"].pending_file_choice.names == _NAMES


# --------------------------------------------------------------------------- turn start


async def test_an_open_question_is_closed_at_the_next_turn_start() -> None:
    """The state that gets committed carries no question — a stale card binds nothing."""
    sessions = _Sessions(_session_with(_state(pending=PendingFileChoice(names=_NAMES))))
    runner = _runner(sessions)

    prepared = await runner._prepare_graph_input(
        text="спасибо",
        thread_id=_THREAD,
        task_id="task-2",
        user_id=_USER,
        org_id=None,
        revision_feedback=None,
        untrusted_context="",
        attachment_context=None,
    )
    state = cast("Any", prepared["graph_input"])["turn_state"]

    assert isinstance(state, TurnState)
    assert state.pending_file_choice is None


async def test_a_thread_without_a_question_keeps_none() -> None:
    sessions = _Sessions(_session_with(_state(pending=None)))

    prepared = await _runner(sessions)._prepare_graph_input(
        text="привет",
        thread_id=_THREAD,
        task_id="task-3",
        user_id=_USER,
        org_id=None,
        revision_feedback=None,
        untrusted_context="",
        attachment_context=None,
    )
    state = cast("Any", prepared["graph_input"])["turn_state"]

    assert state.pending_file_choice is None


# --------------------------------------------------------------------------- consumption


class _ChoiceResolver:
    """Resolver fake: records the words it was given, returns a canned id."""

    def __init__(self, attachment_id: UUID | None) -> None:
        self.attachment_id = attachment_id
        self.calls: list[str] = []

    async def resolve_choice_answer(self, **kwargs: Any) -> FileReferenceResolution | None:
        self.calls.append(str(kwargs["user_text"]))
        if self.attachment_id is None:
            return None
        return FileReferenceResolution(
            status="resolved",
            attachment_id=self.attachment_id,
            filename=_NAMES[1],
            candidates=(_NAMES[1],),
            reason="pending_choice_ordinal",
        )


def _service(resolver: _ChoiceResolver | None, sessions: _Sessions) -> IntentService:
    service = IntentService.__new__(IntentService)
    service._session_service = sessions  # type: ignore[attr-defined]
    service._file_reference_resolver = resolver  # type: ignore[attr-defined]
    return service


async def test_words_bind_the_file_and_the_turn_fences_it() -> None:
    sessions = _Sessions(_session_with(_state(pending=PendingFileChoice(names=_NAMES))))
    resolver = _ChoiceResolver(_ID_B)
    service = _service(resolver, sessions)

    resolved = await service._resolve_turn_attachment_ids(  # type: ignore[attr-defined]
        None,
        thread_id=_THREAD,
        text="второй",
        user_id=_USER,
        turn_id="task-4",
        restore_pending=True,
    )

    assert resolved == [_ID_B], "a worded pick is as explicit as a click"
    assert resolver.calls == ["второй"]


async def test_words_that_answer_nothing_expire_the_question_without_fencing() -> None:
    sessions = _Sessions(_session_with(_state(pending=PendingFileChoice(names=_NAMES))))
    resolver = _ChoiceResolver(None)
    service = _service(resolver, sessions)

    resolved = await service._resolve_turn_attachment_ids(  # type: ignore[attr-defined]
        None,
        thread_id=_THREAD,
        text="спасибо",
        user_id=_USER,
        turn_id="task-5",
        restore_pending=True,
    )

    assert resolved is None
    assert resolver.calls == ["спасибо"]


async def test_a_click_envelope_is_not_re_read() -> None:
    """`process_hitl_choice` already carries its own pick: re-reading would fence two."""
    from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy, HitlChoiceSelection

    sessions = _Sessions(_session_with(_state(pending=PendingFileChoice(names=_NAMES))))
    resolver = _ChoiceResolver(_ID_B)
    service = _service(resolver, sessions)
    envelope = ChoiceResumePolicy.graph_user_text(
        HitlChoiceSelection(action_id="filesel_2", label=_NAMES[1], resume_kind="clarify")
    )

    resolved = await service._resolve_turn_attachment_ids(  # type: ignore[attr-defined]
        None,
        thread_id=_THREAD,
        text=envelope,
        user_id=_USER,
        turn_id="task-6",
        restore_pending=True,
    )

    assert resolved is None
    assert resolver.calls == []


async def test_no_question_means_no_resolver_call() -> None:
    sessions = _Sessions(_session_with(_state(pending=None)))
    resolver = _ChoiceResolver(_ID_B)
    service = _service(resolver, sessions)

    resolved = await service._resolve_turn_attachment_ids(  # type: ignore[attr-defined]
        None,
        thread_id=_THREAD,
        text="второй",
        user_id=_USER,
        restore_pending=True,
    )

    assert resolved is None
    assert resolver.calls == []
    _ = SimpleNamespace(session_id=session_id_var.get(), turn_id=turn_id_var.get())


async def test_reoffer_ceiling_exhausts_after_three_unanswered_remints() -> None:
    """Contract: consecutive reoffers cap at 3 — fourth engage dismisses with reoffer_cap.

    Drives IntentService session keys the live turn uses (count + dismiss reason), not
    the pure policy alone.
    """
    from palatium_ai.domain.hitl.file_choice import (
        HITL_FILE_CHOICE_DISMISS_REASON_KEY,
        HITL_FILE_CHOICE_DISMISSED_N_KEY,
        HITL_FILE_CHOICE_HOLD_KEY,
        HITL_FILE_CHOICE_REOFFER_COUNT_KEY,
        HITL_FILE_CHOICE_REOFFER_KEY,
    )
    from palatium_ai.domain.policies.pending_file_choice import MAX_CONSECUTIVE_REOFFERS

    assert MAX_CONSECUTIVE_REOFFERS == 3
    sessions = _Sessions(_session_with(_state(pending=PendingFileChoice(names=_NAMES))))
    service = _service(_ChoiceResolver(None), sessions)

    for index in range(MAX_CONSECUTIVE_REOFFERS):
        resolved = await service._resolve_turn_attachment_ids(  # type: ignore[attr-defined]
            None,
            thread_id=_THREAD,
            text="продолжай",
            user_id=_USER,
            turn_id=f"reoffer-{index}",
            restore_pending=True,
        )
        assert resolved is None
        ctx = sessions._ctx[_THREAD]
        assert ctx.get(HITL_FILE_CHOICE_REOFFER_KEY) == "1"
        assert ctx.get(HITL_FILE_CHOICE_HOLD_KEY) in ("", None)
        assert int(str(ctx.get(HITL_FILE_CHOICE_REOFFER_COUNT_KEY) or "0")) == index + 1

    resolved = await service._resolve_turn_attachment_ids(  # type: ignore[attr-defined]
        None,
        thread_id=_THREAD,
        text="продолжай",
        user_id=_USER,
        turn_id="reoffer-exhausted",
        restore_pending=True,
    )
    assert resolved is None
    ctx = sessions._ctx[_THREAD]
    assert ctx.get(HITL_FILE_CHOICE_REOFFER_KEY) in ("", None)
    assert ctx.get(HITL_FILE_CHOICE_DISMISS_REASON_KEY) == "reoffer_cap"
    assert ctx.get(HITL_FILE_CHOICE_DISMISSED_N_KEY) == str(len(_NAMES))
    assert ctx.get(HITL_FILE_CHOICE_REOFFER_COUNT_KEY) in ("", None)


async def test_contentful_ask_after_defer_reoffers_or_dismisses_hold() -> None:
    """Open defer hold + contentful ask must leave defer: file-engaged → reoffer, else dismiss."""
    from palatium_ai.domain.hitl.file_choice import (
        HITL_FILE_CHOICE_DISMISS_REASON_KEY,
        HITL_FILE_CHOICE_HOLD_KEY,
        HITL_FILE_CHOICE_HOLD_SINCE_KEY,
        HITL_FILE_CHOICE_REOFFER_KEY,
    )

    # Fresh hold timestamp — older than DEFER_TTL would trip defer_expired first.
    hold_since = datetime.now(UTC).isoformat()

    # File-engaged contentful: reuse the question (reoffer), clear hold.
    sessions = _Sessions(
        {
            **_session_with(_state(pending=PendingFileChoice(names=_NAMES))),
            HITL_FILE_CHOICE_HOLD_KEY: "1",
            HITL_FILE_CHOICE_HOLD_SINCE_KEY: hold_since,
        }
    )
    service = _service(_ChoiceResolver(None), sessions)
    await service._resolve_turn_attachment_ids(  # type: ignore[attr-defined]
        None,
        thread_id=_THREAD,
        text="сравни файлы ещё раз",
        user_id=_USER,
        turn_id="after-defer-reoffer",
        restore_pending=True,
    )
    ctx = sessions._ctx[_THREAD]
    assert ctx.get(HITL_FILE_CHOICE_REOFFER_KEY) == "1"
    assert ctx.get(HITL_FILE_CHOICE_HOLD_KEY) in ("", None)
    assert ctx.get(HITL_FILE_CHOICE_HOLD_SINCE_KEY) in ("", None)

    # Unrelated contentful: dismiss the hold (not silent defer).
    sessions2 = _Sessions(
        {
            **_session_with(_state(pending=PendingFileChoice(names=_NAMES))),
            HITL_FILE_CHOICE_HOLD_KEY: "1",
            HITL_FILE_CHOICE_HOLD_SINCE_KEY: hold_since,
        }
    )
    service2 = _service(_ChoiceResolver(None), sessions2)
    await service2._resolve_turn_attachment_ids(  # type: ignore[attr-defined]
        None,
        thread_id=_THREAD,
        text="Напиши функцию на Python для факториала",
        user_id=_USER,
        turn_id="after-defer-dismiss",
        restore_pending=True,
    )
    ctx2 = sessions2._ctx[_THREAD]
    assert ctx2.get(HITL_FILE_CHOICE_HOLD_KEY) in ("", None)
    assert ctx2.get(HITL_FILE_CHOICE_REOFFER_KEY) in ("", None)
    assert ctx2.get(HITL_FILE_CHOICE_DISMISS_REASON_KEY) == "new_topic"


async def test_hold_keeps_pending_across_prepare() -> None:
    """Runner: HOLD keeps pending across prepare so a later contentful turn can reuse it."""
    from palatium_ai.domain.hitl.file_choice import HITL_FILE_CHOICE_HOLD_KEY

    sessions = _Sessions(
        {
            **_session_with(_state(pending=PendingFileChoice(names=_NAMES))),
            HITL_FILE_CHOICE_HOLD_KEY: "1",
        }
    )
    runner = _runner(sessions)
    prepared = await runner._prepare_graph_input(
        text="сравни файлы ещё раз",
        thread_id=_THREAD,
        task_id="hold-keep",
        user_id=_USER,
        org_id=None,
        revision_feedback=None,
        untrusted_context="",
        attachment_context=None,
    )
    state = cast("Any", prepared["graph_input"])["turn_state"]
    assert isinstance(state.pending_file_choice, PendingFileChoice)
    assert state.pending_file_choice.names == _NAMES


# --------------------------------------------------------------------------- finalize side


async def _attach_the_file_card(formatted: FormatterTaskResult, **kwargs: object) -> FormatterTaskResult:
    """The real binding mints the card off-graph; the fake mints exactly that card."""
    _ = kwargs
    return _formatted(_file_card())


async def test_finalize_records_the_question_the_minted_card_asked() -> None:
    """The record happens where the card is minted, not only in the static helper.

    Removing the call in ``_finalize_formatted_state_inner`` keeps every other test green
    and silently stops the worded answer from binding — that is why this test drives the
    finalize phase itself instead of calling ``_record_pending_file_choice`` directly.
    """
    sessions = _Sessions(_session_with(_state(pending=None)))
    runner = _runner(sessions)
    runner.bind_attach_hitl_cards(cast("Any", _attach_the_file_card))
    final_state = cast(
        "Any",
        {"formatted": _formatted(), "turn_state": _state(pending=None)},
    )

    await runner.finalize_formatted_state(
        final_state,
        text="дай информацию из файла про иван чай",
        thread_id=_THREAD,
        task_id="task-7",
        user_id=_USER,
        org_id=None,
        operation="process",
    )

    pending = final_state["turn_state"].pending_file_choice
    assert isinstance(pending, PendingFileChoice)
    assert pending.names == _NAMES, "the committed state must carry the buttons the user saw"
