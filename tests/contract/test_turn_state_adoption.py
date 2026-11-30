# tests/contract/test_turn_state_adoption.py

"""Adoption резолвера в живом ходе (SPEC-002 §5).

Проверяется стык, а не политика: резолвер вызывается **один раз** на входе хода, его исход
попадает в канал состояния (для бандла) и в ``TurnState`` (для промпта), а в конце хода
состояние пишется один раз через ``SessionContextTurnStateRepo``. Политика имени живёт в
``FileReferencePolicy`` и проверяется отдельно — второй её копии здесь нет.

Почему контрактный тест, а не golden: полный ход задействовал бы карточку выбора и
rehydrate, и падение здесь читалось бы как «сломался ответ», хотя ломается именно привязка
документа к состоянию.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.cost_budget import CostBudgetService
from palatium_ai.application.services.intent_graph_runner import AttachHitlCards, IntentGraphRunner
from palatium_ai.application.services.turn_state_service import TurnStateService
from palatium_ai.application.services.turn_state_session_repo import (
    LEGACY_PENDING_ATTACHMENT_IDS_KEY,
    TURN_STATE_CONTEXT_KEY,
    SessionContextTurnStateRepo,
    SessionServiceTurnStateStore,
)
from palatium_ai.core.logging import session_id_var, turn_id_var
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.attachments.context import AttachmentContextBlock, AttachmentTurnContext
from palatium_ai.domain.content.content_document import ContentDocument, ParagraphBlock
from palatium_ai.domain.policies.file_reference import FileReferenceResolution
from palatium_ai.domain.sessions.models import SessionRecord

pytestmark = pytest.mark.asyncio()

_USER = "user-resolver-adoption"
_THREAD = "thread-resolver-adoption"
_POLICY = "v-test"


class _Session:
    def __init__(self, context: dict[str, object]) -> None:
        self.context = context


class _Sessions:
    """Session service fake: the surface `IntentGraphRunner` and the adapter actually use."""

    def __init__(self) -> None:
        self._ctx: dict[str, dict[str, object]] = {}
        #: ``turn_id`` bound to the log context of every ``touch_session`` call (C8b).
        self.touch_log_turns: list[str | None] = []

    async def get_session(self, *, thread_id: str) -> _Session:
        return _Session(self._ctx.setdefault(thread_id, {}))

    async def touch_session(self, **kwargs: object) -> SessionRecord:
        thread_id = str(kwargs["thread_id"])
        self.touch_log_turns.append(turn_id_var.get())
        patch = kwargs.get("context_patch")
        if isinstance(patch, dict):
            self._ctx.setdefault(thread_id, {}).update(patch)
        return _record(thread_id, self._ctx.setdefault(thread_id, {}))

    async def get_by_thread_id(self, *, thread_id: str) -> SessionRecord | None:
        context = self._ctx.get(thread_id)
        return None if context is None else _record(thread_id, context)


def _record(thread_id: str, context: dict[str, object]) -> SessionRecord:
    now = datetime(2026, 11, 19, 9, 0, tzinfo=UTC)
    return SessionRecord(
        id=uuid4(),
        thread_id=thread_id,
        user_id=_USER,
        status="active",
        context=dict(context),
        created_at=now,
        updated_at=now,
    )


class _Resolver:
    """Deterministic resolver fake: records calls, returns the canned outcome."""

    def __init__(self, resolution: FileReferenceResolution | None, *, error: Exception | None = None) -> None:
        self.resolution = resolution
        self.error = error
        self.calls: list[tuple[str, str, str]] = []
        self.turn_ids: list[str] = []

    async def resolve(
        self,
        *,
        user_id: str,
        thread_id: str,
        hint_text: str,
        turn_id: str = "",
    ) -> FileReferenceResolution:
        self.calls.append((user_id, thread_id, hint_text))
        self.turn_ids.append(turn_id)
        if self.error is not None:
            raise self.error
        assert self.resolution is not None, "fake resolver needs a canned resolution"
        return self.resolution

    async def thread_has_readable_files(self, *, user_id: str, thread_id: str) -> bool:
        return True


class _TrackingResolver(_Resolver):
    """Resolver fake that records the log identity in force when it runs (C8b)."""

    def __init__(self, resolution: FileReferenceResolution | None) -> None:
        super().__init__(resolution)
        self.log_context: list[tuple[str | None, str | None]] = []

    async def resolve(
        self,
        *,
        user_id: str,
        thread_id: str,
        hint_text: str,
        turn_id: str = "",
    ) -> FileReferenceResolution:
        self.log_context.append((turn_id_var.get(), session_id_var.get()))
        return await super().resolve(
            user_id=user_id,
            thread_id=thread_id,
            hint_text=hint_text,
            turn_id=turn_id,
        )


async def _noop_attach(*args: object, **kwargs: object) -> FormatterTaskResult:
    _ = args, kwargs
    raise AssertionError("the failure path must not mint HITL cards")


async def _passthrough_attach(formatted: FormatterTaskResult, **kwargs: object) -> FormatterTaskResult:
    """Success path stub: no graph minted a card, so the answer leaves unchanged."""
    _ = kwargs
    return formatted


def _formatted_answer() -> FormatterTaskResult:
    document = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="План",
        blocks=(ParagraphBlock(text="План из двух шагов."),),
        actions=(),
        meta={"confidence": 1, "requires_review": False, "source_refs": [], "interaction": "none"},
    )
    return FormatterTaskResult(
        task_id="task-7",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=document,
    )


def _runner(resolver: _Resolver | None, sessions: _Sessions) -> IntentGraphRunner:
    return IntentGraphRunner(
        cast("Any", None),
        session_service=sessions,  # type: ignore[arg-type]
        cost_budget=CostBudgetService(),
        file_reference_resolver=resolver,  # type: ignore[arg-type]
    )


def _resolved(doc: UUID, *, filename: str = "Скан 2_Приложение.pdf") -> FileReferenceResolution:
    return FileReferenceResolution(
        status="resolved",
        attachment_id=doc,
        attachment_ids=(doc,),
        filename=filename,
        candidates=(filename,),
        reason="name_in_turn_text",
    )


def _attachment(*ids: UUID) -> AttachmentTurnContext:
    return AttachmentTurnContext(
        blocks=tuple(
            AttachmentContextBlock(
                attachment_id=attachment_id,
                filename=f"file-{index}.pdf",
                source="upload",
                fenced_text="<<<untrusted>>>",
                action="allow",
                mime_type="application/pdf",
            )
            for index, attachment_id in enumerate(ids)
        ),
    )


async def _prepare(
    runner: IntentGraphRunner,
    *,
    text: str,
    attachment_context: AttachmentTurnContext | None = None,
) -> AgentGraphState:
    prepared = await runner._prepare_graph_input(
        text=text,
        thread_id=_THREAD,
        task_id="task-1",
        user_id=_USER,
        org_id=None,
        revision_feedback=None,
        untrusted_context="",
        attachment_context=attachment_context,
    )
    state = prepared["graph_input"]
    assert isinstance(state, dict)
    return cast("AgentGraphState", state)


async def test_named_resolution_is_called_once_and_lands_in_state() -> None:
    scan = uuid4()
    resolver = _Resolver(_resolved(scan))
    sessions = _Sessions()

    state = await _prepare(_runner(resolver, sessions), text="перечитай Скан 2")

    assert resolver.calls == [(_USER, _THREAD, "перечитай Скан 2")]
    assert resolver.turn_ids == ["task-1"], "C8b: the resolver must receive the turn identity, not infer it"
    assert state["thread_file_named"] is True
    resolution = state["file_reference_resolution"]
    assert resolution is not None
    assert resolution.status == "resolved"
    assert state["turn_state"].active_document_id == scan
    assert state["turn_state"].resolved_attachments == (scan,)


async def test_two_uploads_without_a_mention_leave_the_choice_to_the_user() -> None:
    first, second = uuid4(), uuid4()
    sessions = _Sessions()

    state = await _prepare(
        _runner(_Resolver(None), sessions),
        text="сравни файлы",
        attachment_context=_attachment(first, second),
    )

    assert state["file_reference_resolution"] is None
    assert state["thread_file_named"] is False
    assert state["turn_state"].resolved_attachments == (first, second)
    assert state["turn_state"].active_document_id is None


async def test_broken_registry_degrades_to_the_previous_behaviour() -> None:
    resolver = _Resolver(None, error=RuntimeError("registry down"))

    state = await _prepare(_runner(resolver, _Sessions()), text="перечитай Скан 2")

    assert state["file_reference_resolution"] is None
    assert state["thread_file_named"] is False
    assert state["turn_state"].active_document_id is None


async def test_unrelated_ask_does_not_adopt_the_only_thread_file() -> None:
    """``single_thread_file`` is a policy convenience, not a named reference (055)."""
    stored = uuid4()
    sessions = _Sessions()
    sessions._ctx[_THREAD] = {LEGACY_PENDING_ATTACHMENT_IDS_KEY: str(stored)}
    convenience = FileReferenceResolution(
        status="resolved",
        attachment_id=stored,
        attachment_ids=(stored,),
        filename="старый.docx",
        candidates=("старый.docx",),
        reason="single_thread_file",
    )

    state = await _prepare(_runner(_Resolver(convenience), sessions), text="расскажи шутку")

    assert state["thread_file_named"] is False
    assert state["turn_state"].active_document_id == stored


async def test_turn_state_is_committed_once_at_the_end_of_the_turn() -> None:
    scan = uuid4()
    sessions = _Sessions()
    runner = _runner(_Resolver(_resolved(scan)), sessions)
    state = await _prepare(runner, text="перечитай Скан 2")

    service = TurnStateService(
        repo=SessionContextTurnStateRepo(
            sessions=SessionServiceTurnStateStore(sessions),  # type: ignore[arg-type]
            policy_version=_POLICY,
        ),
        policy_version=_POLICY,
    )
    saved = await service.commit(state["turn_state"])

    stored = sessions._ctx[_THREAD][TURN_STATE_CONTEXT_KEY]
    assert isinstance(stored, dict)
    assert saved.version == 1
    assert stored["active_document_id"] == str(scan)
    assert sessions._ctx[_THREAD][LEGACY_PENDING_ATTACHMENT_IDS_KEY] == str(scan)


async def test_pre_graph_resolution_carries_the_turn_log_identity() -> None:
    """C8b: the resolver runs *before* ``graph.ainvoke`` and used to log without ``turn_id``.

    The registry lookup is the primary identity decision of the turn; if its line cannot be
    tied to the turn, the audit cannot say *why* a turn picked or refused a file. The turn
    identity must therefore be bound around the pre-graph I/O, not only around the graph.
    """
    resolver = _TrackingResolver(_resolved(uuid4()))

    await _prepare(_runner(resolver, _Sessions()), text="перечитай Скан 2")

    assert resolver.log_context == [("task-1", _THREAD)], (
        "C8b: the pre-graph resolver must run inside the turn's log context (turn_id=task-1, session_id=thread)"
    )


async def test_post_graph_finalize_carries_the_turn_log_identity() -> None:
    """C8b: HITL minting and the session/turn state writes happen after the graph call."""
    sessions = _Sessions()
    runner = _runner(_Resolver(None), sessions)
    runner.bind_attach_hitl_cards(cast("AttachHitlCards", _noop_attach))

    await runner.finalize_formatted_state(
        cast("AgentGraphState", {}),
        text="привет",
        thread_id=_THREAD,
        task_id="task-9",
        user_id=_USER,
        org_id=None,
        operation="process",
    )

    assert sessions.touch_log_turns == ["task-9"], (
        "C8b: the post-graph finalize must run inside the turn's log context (turn_id=task-9)"
    )


async def test_finalized_turn_carries_the_declared_shape_for_the_live_frame() -> None:
    """C2b: the live SSE frame is built *after* finalize, so the axis must ride with it.

    ``process_stream`` only sees ``FinalizedTurn`` when it frames the answer; the shape is
    resolved one layer down, where the persisted payload is assembled. Returning it keeps
    one computation for both surfaces — a second selector call at the SSE site would be a
    second source of truth for the same axis (050).
    """
    sessions = _Sessions()
    runner = _runner(_Resolver(None), sessions)
    runner.bind_attach_hitl_cards(cast("AttachHitlCards", _passthrough_attach))
    state = cast(
        "AgentGraphState",
        {
            "formatted": _formatted_answer(),
            "routing_intent": SimpleNamespace(
                task_kind="knowledge_request",
                response_shape="plan",
                requires_user_choice=False,
                underspecification_kind="none",
                trust_prior_for_workers=False,
                suppress_intent_hitl=False,
                prior_context=None,
                reasoning="the user asked for a plan",
                transformation="none",
                revision_feedback=None,
            ),
        },
    )

    finalized = await runner.finalize_formatted_state(
        state,
        text="составь план",
        thread_id=_THREAD,
        task_id="task-7",
        user_id=_USER,
        org_id=None,
        operation="process",
    )

    assert finalized.response_shape == "plan", "C2b: the live frame must carry the same declared shape the persisted turn stores"
