"""File-choice card: ambiguous re-read → grounded options (055, 070, 020)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from palatium_ai.application.orchestration.policy import shipped_policy_version
from palatium_ai.application.services.attachment_reference_resolver import AttachmentReferenceResolver
from palatium_ai.application.services.intent_hitl_flow import IntentHitlFlow
from palatium_ai.application.services.turn_state_session_repo import TURN_STATE_CONTEXT_KEY
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.researcher import ATTACHMENT_REFERENCE_UNRESOLVED
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.hitl.cards import HITLCardView, HITLOption
from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy
from palatium_ai.domain.hitl.copy import HitlCopyPolicy
from palatium_ai.domain.hitl.file_choice import (
    ALL_FILES_ACTION_ID,
    CANCEL_FILES_ACTION_ID,
    HITL_FILE_CHOICE_DISMISSED_N_KEY,
    HITL_FILE_CHOICE_MAP_KEY,
    HITL_FILE_CHOICE_REOFFER_KEY,
    NONE_FILES_ACTION_ID,
    FileChoiceCardPolicy,
    PendingFileChoice,
)
from palatium_ai.domain.policies.file_reference import (
    AMBIGUOUS_CHOICE_REASONS,
    FileRefCandidate,
    FileReferencePolicy,
    FileReferenceResolution,
)
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.domain.turn.state import TurnState

_ID_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
_ID_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
_NAMES = ("Обращение.docx", "СФОТ_Банки.pdf")
_UPLOADED_LATER = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
_UPLOADED_EARLIER = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)


def _doc() -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="Файлы диалога",
        blocks=(ParagraphBlock(type="paragraph", text="Полный текст резюме файла ответа."),),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False),
    )


def _result() -> FormatterTaskResult:
    return FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=_doc(),
    )


class _CardService:
    """Minimal HitlService stub capturing the minted card."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def create_choice_card(self, **kwargs: Any) -> HITLCardView:
        self.calls.append(kwargs)
        actions = kwargs["actions"]
        now = datetime(2026, 1, 1, tzinfo=UTC)
        return HITLCardView(
            card_id="card-file",
            thread_id=kwargs["thread_id"],
            task_id=kwargs["task_id"],
            purpose="user_choice",
            title=kwargs["title"],
            options=tuple(
                HITLOption(
                    action_id=a.action_id,
                    label=a.label,
                    kind=a.kind,
                    action_token="tok",
                    selection_mode=a.selection_mode,
                )
                for a in actions
            ),
            risk_score=0.1,
            created_at=now,
            expires_at=now,
        )


class _Resolver:
    def __init__(self, resolution: FileReferenceResolution, explicit: FileReferenceResolution | None = None) -> None:
        self._resolution = resolution
        self._explicit = explicit
        self.resolve_calls = 0
        self.last_resolve_kwargs: dict[str, Any] = {}
        self.explicit_calls: list[str] = []

    async def resolve(self, **kwargs: Any) -> FileReferenceResolution:
        self.resolve_calls += 1
        self.last_resolve_kwargs = kwargs
        return self._resolution

    async def resolve_explicit(self, *, filename: str, **_kwargs: Any) -> FileReferenceResolution:
        self.explicit_calls.append(filename)
        return self._explicit or self._resolution


class _SessionService:
    """Session stub: HITL resume checks access and touches the session."""

    def __init__(self) -> None:
        self.patches: list[dict[str, object]] = []
        self.context: dict[str, object] = {}

    async def assert_thread_access(self, **_kwargs: Any) -> None:
        return None

    async def touch_session(self, **kwargs: Any) -> None:
        patch = kwargs.get("context_patch")
        if isinstance(patch, dict):
            self.patches.append(patch)
            self.context.update(patch)

    async def get_session(self, **_kwargs: Any) -> SessionRecord:
        return SessionRecord(
            id=UUID("11111111-1111-4111-8111-111111111111"),
            thread_id="thread-1",
            context=dict(self.context),
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            updated_at=datetime(2026, 1, 1, tzinfo=UTC),
        )


def _flow(
    resolver: _Resolver | None,
    card_service: Any,
    process_turn: Any,
    *,
    session: _SessionService | None = None,
) -> IntentHitlFlow:
    return IntentHitlFlow(
        graph_runner=AsyncMock(),  # type: ignore[arg-type]
        session_service=session or _SessionService(),  # type: ignore[arg-type]
        hitl_service=card_service,  # type: ignore[arg-type]
        kill_switch=AsyncMock(),  # type: ignore[arg-type]
        cost_budget=AsyncMock(),  # type: ignore[arg-type]
        process_turn=process_turn,
        file_reference_resolver=resolver,  # type: ignore[arg-type]
    )


async def _explicit_by_name(*, filename: str, **_kwargs: Any) -> FileReferenceResolution:
    mapping = {_NAMES[0]: _ID_A, _NAMES[1]: _ID_B}
    attachment_id = mapping[filename]
    return FileReferenceResolution(
        status="resolved",
        attachment_id=attachment_id,
        filename=filename,
        candidates=(filename,),
        reason="explicit_filename",
    )


def test_policy_actions_are_names_not_ids() -> None:
    actions = FileChoiceCardPolicy.build_actions((*_NAMES, _NAMES[0], "  "))
    assert [a.action_id for a in actions] == ["filesel_1", "filesel_2"]
    assert [a.label for a in actions] == list(_NAMES)
    assert FileChoiceCardPolicy.is_file_choice("filesel_2") is True
    assert FileChoiceCardPolicy.is_file_choice("choice_2") is False
    assert FileChoiceCardPolicy.is_file_choice("filesel_0") is False
    assert FileChoiceCardPolicy.mintable(_NAMES) is True
    assert FileChoiceCardPolicy.mintable((_NAMES[0],)) is False


def test_policy_caps_options() -> None:
    names = tuple(f"file-{index}.pdf" for index in range(12))
    assert len(FileChoiceCardPolicy.build_actions(names)) == 8


def test_all_files_option_is_recognised_and_not_a_filename() -> None:
    actions = FileChoiceCardPolicy.build_actions(_NAMES, include_all=True)

    assert actions[-1].action_id == ALL_FILES_ACTION_ID
    assert actions[-1].label == "Все файлы"
    assert FileChoiceCardPolicy.is_file_choice(ALL_FILES_ACTION_ID) is True
    assert FileChoiceCardPolicy.is_all_files(ALL_FILES_ACTION_ID) is True
    assert FileChoiceCardPolicy.is_all_files("filesel_1") is False
    # The whole-set option only exists when explicitly requested (multi-file turn).
    assert [a.action_id for a in FileChoiceCardPolicy.build_actions((_NAMES[0],))] == ["filesel_1"]


def test_selection_mode_multiple_marks_file_options_not_all() -> None:
    actions = FileChoiceCardPolicy.build_actions(_NAMES, include_all=True, selection_mode="multiple")

    file_modes = [
        a.selection_mode
        for a in actions
        if a.action_id not in {ALL_FILES_ACTION_ID, NONE_FILES_ACTION_ID, CANCEL_FILES_ACTION_ID}
    ]
    assert file_modes == ["multiple", "multiple"]
    assert [a.action_id for a in actions[-3:]] == [
        ALL_FILES_ACTION_ID,
        NONE_FILES_ACTION_ID,
        CANCEL_FILES_ACTION_ID,
    ]
    assert all(a.selection_mode == "single" for a in actions[-3:])
    pending = FileChoiceCardPolicy.pending_from_actions(actions)
    assert pending is not None
    assert pending.selection_mode == "multiple"
    assert pending.names == _NAMES
    assert FileChoiceCardPolicy.cap_attachment_ids([1, 2, 3, 4, 5, 6, 7, 8, 9]) == (1, 2, 3, 4, 5, 6, 7, 8)


@pytest.mark.asyncio()
async def test_ambiguous_reread_mints_file_card() -> None:
    card_service = _CardService()
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    flow = _flow(resolver, card_service, AsyncMock())

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="а из БД взять этот файл и еще раз прочитать",
        user_id="user-1",
        file_reference="thread_file",
        execution_error=ATTACHMENT_REFERENCE_UNRESOLVED,
    )

    assert len(formatted.hitl_cards) == 1
    card = formatted.hitl_cards[0]
    assert [option.label for option in card.options] == [*_NAMES, "Все файлы", "Без файлов", "Отмена"]
    assert [option.action_id for option in card.options] == [
        "filesel_1",
        "filesel_2",
        ALL_FILES_ACTION_ID,
        NONE_FILES_ACTION_ID,
        CANCEL_FILES_ACTION_ID,
    ]
    assert [option.selection_mode for option in card.options] == [
        "multiple",
        "multiple",
        "single",
        "single",
        "single",
    ]
    assert formatted.output is not None
    body = formatted.output.model_dump_json()
    assert str(_ID_A) not in body
    assert "attachment_context" not in body
    assert "несколько файлов" in body
    assert resolver.last_resolve_kwargs.get("hint_text") == "а из БД взять этот файл и еще раз прочитать"


@pytest.mark.asyncio()
async def test_name_subset_ambiguous_mints_card_with_hint() -> None:
    """Matched-subset ambiguous must re-resolve with the user ask (W10.1 P0.3)."""
    subset = ("Скан 1_Приложение.pdf", "Скан 2_Приложение.pdf")
    card_service = _CardService()
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_names_in_turn_text", candidates=subset))
    flow = _flow(resolver, card_service, AsyncMock())

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="перечитай Скан",
        user_id="user-1",
        file_reference="thread_file",
        execution_error=ATTACHMENT_REFERENCE_UNRESOLVED,
    )

    assert len(formatted.hitl_cards) == 1
    assert [option.label for option in formatted.hitl_cards[0].options] == [
        *subset,
        "Все файлы",
        "Без файлов",
        "Отмена",
    ]
    assert resolver.last_resolve_kwargs.get("hint_text") == "перечитай Скан"


@pytest.mark.asyncio()
async def test_content_ambiguity_mints_card_with_matched_subset() -> None:
    """«файл про иван-чай» + two topical hits must offer the matched files, not all.

    Before the closed set moved next to ``resolve``, only three reasons minted a card
    and ``several_content_matches`` fell through to prose ("Уточните, какой именно
    нужно перечитать") with a review card — the user's free-text answer then bound to
    nothing (2026-11-23 screenshot 3).
    """
    subset = ("ht_1-5.webp", "иван-чай_розница.png")
    card_service = _CardService()
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_content_matches", candidates=subset))
    flow = _flow(resolver, card_service, AsyncMock())

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="дай информацию из текста файла про иван чай",
        user_id="user-1",
        file_reference="thread_file",
        execution_error=ATTACHMENT_REFERENCE_UNRESOLVED,
    )

    assert len(formatted.hitl_cards) == 1
    assert [option.label for option in formatted.hitl_cards[0].options] == [
        *subset,
        "Все файлы",
        "Без файлов",
        "Отмена",
    ]
    body = formatted.output.model_dump_json() if formatted.output is not None else ""
    assert "несколько файлов" in body


@pytest.mark.asyncio()
@pytest.mark.parametrize("reason", sorted(AMBIGUOUS_CHOICE_REASONS))
async def test_every_ambiguous_choice_reason_mints_a_card(reason: str) -> None:
    """The card set is the resolver's own ambiguity set — no hand-picked drift."""
    card_service = _CardService()
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason=reason, candidates=_NAMES))
    flow = _flow(resolver, card_service, AsyncMock())

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="перечитай файл",
        user_id="user-1",
        file_reference="thread_file",
        execution_error=ATTACHMENT_REFERENCE_UNRESOLVED,
    )

    assert len(formatted.hitl_cards) == 1
    assert [option.label for option in formatted.hitl_cards[0].options] == [
        *_NAMES,
        "Все файлы",
        "Без файлов",
        "Отмена",
    ]


def test_only_ambiguous_resolutions_are_a_file_choice() -> None:
    ambiguous = FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES)
    assert FileReferencePolicy.is_file_choice(ambiguous) is True
    assert (
        FileReferencePolicy.is_file_choice(FileReferenceResolution(status="no_match", reason="names_foreign_document")) is False
    )
    assert FileReferencePolicy.is_file_choice(FileReferenceResolution(status="ambiguous", reason="something_new")) is False
    assert FileReferencePolicy.is_file_choice(FileReferenceResolution(status="resolved", reason="several_thread_files")) is False


def test_topical_ambiguity_reason_is_reachable_and_offers_matched_files() -> None:
    """Proves ``several_content_matches`` is a real outcome the card can now receive."""
    candidates = (
        FileRefCandidate(attachment_id=_ID_A, filename="ht_1-5.webp", search_text="Иван-чай: оптовые цены выросли"),
        FileRefCandidate(attachment_id=_ID_B, filename="скан_2.png", search_text="Иван-чай в рознице"),
        FileRefCandidate(attachment_id=UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"), filename="Заявление.docx"),
    )

    resolution = FileReferencePolicy.resolve(candidates, hint_text="дай информацию из текста файла про иван чай")

    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_content_matches"
    assert resolution.candidates == ("ht_1-5.webp", "скан_2.png")
    assert FileReferencePolicy.is_file_choice(resolution) is True


def test_topical_content_overlap_raises_score_top_above_zero() -> None:
    """Sprint E: opaque filenames + OCR preview must not leave score_top stuck at 0.0."""
    from palatium_ai.application.orchestration.policy import resolver_config
    from palatium_ai.domain.policies.file_reference import ranking_summary, score_candidates

    candidates = (
        FileRefCandidate(attachment_id=_ID_A, filename="ht_1-5.webp", search_text="Иван-чай: оптовые цены выросли"),
        FileRefCandidate(attachment_id=_ID_B, filename="скан_2.png", search_text="Иван-чай в рознице"),
        FileRefCandidate(attachment_id=UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"), filename="Заявление.docx"),
    )
    mention = "дай информацию из текста файла про иван чай"
    scores = score_candidates(candidates, cfg=resolver_config(), mention=mention)
    top, margin = ranking_summary(scores)

    assert top > 0.0
    assert scores[0].content_overlap > 0.0
    assert scores[1].content_overlap > 0.0
    # Third file has no OCR hit — stays at the bottom of the content-tied pair.
    assert scores[2].content_overlap == 0.0
    assert scores[2].filename == "Заявление.docx"
    assert margin == pytest.approx(0.0)


@pytest.mark.asyncio()
async def test_resolved_reference_mints_no_file_card() -> None:
    card_service = _CardService()
    resolver = _Resolver(
        FileReferenceResolution(
            status="resolved",
            attachment_id=_ID_A,
            filename=_NAMES[0],
            candidates=(_NAMES[0],),
            reason="single_thread_file",
        )
    )
    flow = _flow(resolver, card_service, AsyncMock())

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="перечитай",
        user_id="user-1",
        file_reference="thread_file",
        execution_error=ATTACHMENT_REFERENCE_UNRESOLVED,
    )

    assert formatted.hitl_cards == ()
    assert card_service.calls == []


@pytest.mark.asyncio()
async def test_foreign_document_no_match_mints_no_card() -> None:
    """Offering this thread's files for a named *other* document would mislead."""
    card_service = _CardService()
    resolver = _Resolver(
        FileReferenceResolution(
            status="no_match",
            reason="names_foreign_document",
            candidates=_NAMES,
        )
    )
    flow = _flow(resolver, card_service, AsyncMock())

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="перечитай СФУТ 9.03-2025.pdf",
        user_id="user-1",
        file_reference="thread_file",
        execution_error=ATTACHMENT_REFERENCE_UNRESOLVED,
    )

    assert formatted.hitl_cards == ()
    assert card_service.calls == []


@pytest.mark.asyncio()
async def test_other_failures_do_not_mint_file_card() -> None:
    card_service = _CardService()
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    flow = _flow(resolver, card_service, AsyncMock())

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="сколько стоит билет",
        user_id="user-1",
        file_reference="none",
        execution_error="mcp_tool_error",
    )

    assert formatted.hitl_cards == ()
    assert resolver.resolve_calls == 0


@pytest.mark.asyncio()
async def test_all_files_choice_passes_every_mapped_attachment_id() -> None:
    """filesel_all → all mint-map uuids as explicit uploads (not sticky re-resolve)."""
    process_turn = AsyncMock(return_value=object())
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    session = _SessionService()
    session.context[HITL_FILE_CHOICE_MAP_KEY] = FileChoiceCardPolicy.serialize_choice_map(
        {"filesel_1": _ID_A, "filesel_2": _ID_B}
    )
    flow = _flow(resolver, _CardService(), process_turn, session=session)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    card = HITLCardView(
        card_id="card-file",
        thread_id="thread-1",
        task_id="task-1",
        purpose="user_choice",
        title="Какой файл нужно разобрать?",
        options=(
            HITLOption(action_id="filesel_1", label=_NAMES[0], kind="custom", action_token="tok"),
            HITLOption(action_id="filesel_2", label=_NAMES[1], kind="custom", action_token="tok"),
            HITLOption(action_id=ALL_FILES_ACTION_ID, label="Все файлы", kind="custom", action_token="tok"),
        ),
        risk_score=0.1,
        created_at=now,
        expires_at=now,
    )

    await flow.process_hitl_choice(
        thread_id="thread-1",
        action_id=ALL_FILES_ACTION_ID,
        card=card,
        user_id="user-1",
    )

    assert resolver.explicit_calls == []
    assert process_turn.await_args.kwargs["attachment_ids"] == [_ID_A, _ID_B]


@pytest.mark.asyncio()
async def test_mint_stores_choice_map_and_logs_file_count_not_actions() -> None:
    """Mint maps filesel_N→uuid and logs files=len(names), not len(actions)."""
    card_service = _CardService()
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    resolver.resolve_explicit = _explicit_by_name  # type: ignore[method-assign]
    session = _SessionService()
    flow = _flow(resolver, card_service, AsyncMock(), session=session)

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="перечитай файл",
        user_id="user-1",
        file_reference="thread_file",
        execution_error=ATTACHMENT_REFERENCE_UNRESOLVED,
    )

    assert len(formatted.hitl_cards) == 1
    assert HITL_FILE_CHOICE_MAP_KEY in session.context
    parsed = FileChoiceCardPolicy.parse_choice_map(session.context[HITL_FILE_CHOICE_MAP_KEY])
    assert parsed == {"filesel_1": _ID_A, "filesel_2": _ID_B}
    # Framing only after a delivered card.
    body = formatted.output.model_dump_json() if formatted.output is not None else ""
    assert "несколько файлов" in body


@pytest.mark.asyncio()
async def test_failed_create_choice_card_does_not_merge_framing() -> None:
    """create_choice_card failure must not leave framing prose without a file-card."""

    class _FailingCards:
        async def create_choice_card(self, **_kwargs: Any) -> HITLCardView:
            raise RuntimeError("hitl unavailable")

        async def create_review_card(self, **_kwargs: Any) -> HITLCardView:
            now = datetime(2026, 1, 1, tzinfo=UTC)
            return HITLCardView(
                card_id="card-review",
                thread_id="thread-1",
                task_id="task-1",
                purpose="quality_review",
                title="review",
                options=(),
                risk_score=0.1,
                created_at=now,
                expires_at=now,
            )

    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    flow = _flow(resolver, _FailingCards(), AsyncMock())

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="перечитай файл",
        user_id="user-1",
        file_reference="thread_file",
        execution_error=ATTACHMENT_REFERENCE_UNRESOLVED,
    )

    body = formatted.output.model_dump_json() if formatted.output is not None else ""
    assert "несколько файлов" not in body
    assert all(card.purpose != "user_choice" for card in formatted.hitl_cards)


@pytest.mark.asyncio()
async def test_choice_map_binds_multi_select_without_re_resolve() -> None:
    """filesel_1+filesel_2 from mint map → ids; no resolve_explicit on resume."""
    process_turn = AsyncMock(return_value=object())
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    session = _SessionService()
    session.context[HITL_FILE_CHOICE_MAP_KEY] = FileChoiceCardPolicy.serialize_choice_map(
        {"filesel_1": _ID_A, "filesel_2": _ID_B}
    )
    flow = _flow(resolver, _CardService(), process_turn, session=session)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    card = HITLCardView(
        card_id="card-file",
        thread_id="thread-1",
        task_id="task-1",
        purpose="user_choice",
        title="Выберите файлы",
        options=(
            HITLOption(action_id="filesel_1", label=_NAMES[0], kind="custom", action_token="tok", selection_mode="multiple"),
            HITLOption(action_id="filesel_2", label=_NAMES[1], kind="custom", action_token="tok", selection_mode="multiple"),
        ),
        risk_score=0.1,
        created_at=now,
        expires_at=now,
    )

    await flow.process_hitl_choice(
        thread_id="thread-1",
        action_id="filesel_1",
        action_ids=("filesel_1", "filesel_2"),
        card=card,
        user_id="user-1",
    )

    assert resolver.explicit_calls == []
    assert process_turn.await_args.kwargs["attachment_ids"] == [_ID_A, _ID_B]


@pytest.mark.asyncio()
async def test_generic_choice_action_is_not_file_choice() -> None:
    """choice_* is discrete choice, not filesel_* — no attachment_ids from labels."""
    process_turn = AsyncMock(return_value=object())
    resolver = _Resolver(
        FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES),
        explicit=FileReferenceResolution(
            status="resolved",
            attachment_id=_ID_A,
            filename=_NAMES[0],
            candidates=(_NAMES[0],),
            reason="explicit_filename",
        ),
    )
    flow = _flow(resolver, _CardService(), process_turn)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    card = HITLCardView(
        card_id="card-choice",
        thread_id="thread-1",
        task_id="task-1",
        purpose="user_choice",
        title="Уточните",
        options=(HITLOption(action_id="choice_1", label=_NAMES[0], kind="custom", action_token="tok"),),
        risk_score=0.1,
        created_at=now,
        expires_at=now,
    )

    await flow.process_hitl_choice(
        thread_id="thread-1",
        action_id="choice_1",
        card=card,
        user_id="user-1",
    )

    assert resolver.explicit_calls == []
    assert process_turn.await_args.kwargs["attachment_ids"] is None


def _file_card() -> HITLCardView:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return HITLCardView(
        card_id="card-file",
        thread_id="thread-1",
        task_id="task-1",
        purpose="user_choice",
        title="Выберите файл",
        options=(
            HITLOption(action_id="filesel_1", label=_NAMES[0], kind="custom", action_token="tok"),
            HITLOption(action_id="filesel_2", label=_NAMES[1], kind="custom", action_token="tok"),
        ),
        risk_score=0.1,
        created_at=now,
        expires_at=now,
    )


@pytest.mark.asyncio()
async def test_file_card_pick_binds_attachment_id_without_llm() -> None:
    process_turn = AsyncMock(return_value=object())
    resolver = _Resolver(
        FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES),
        explicit=FileReferenceResolution(
            status="resolved",
            attachment_id=_ID_B,
            filename=_NAMES[1],
            candidates=(_NAMES[1],),
            reason="explicit_filename",
        ),
    )
    flow = _flow(resolver, _CardService(), process_turn)

    await flow.process_hitl_choice(
        thread_id="thread-1",
        action_id="filesel_2",
        card=_file_card(),
        user_id="user-1",
    )

    assert resolver.explicit_calls == [_NAMES[1]]
    kwargs = process_turn.await_args.kwargs
    assert kwargs["attachment_ids"] == [_ID_B]
    # S1: the server-minted envelope must survive the turn entry untouched, otherwise
    # the graph stops seeing the resume axes; the entry sanitizes only typed text.
    assert kwargs["user_typed"] is False
    assert ChoiceResumePolicy.try_parse_graph_user_text(kwargs["text"]) is not None


def test_cap_attachment_ids_enforces_max_multi_select() -> None:
    from palatium_ai.domain.hitl.file_choice import MAX_MULTI_SELECT_ATTACHMENTS

    over = list(range(MAX_MULTI_SELECT_ATTACHMENTS + 3))
    capped = FileChoiceCardPolicy.cap_attachment_ids(over)
    assert len(capped) == MAX_MULTI_SELECT_ATTACHMENTS
    assert capped == tuple(over[:MAX_MULTI_SELECT_ATTACHMENTS])


@pytest.mark.asyncio()
async def test_multi_select_deselect_then_confirm_one_file() -> None:
    """UI cancel of a toggle leaves only the remaining selection for the worker."""
    process_turn = AsyncMock(return_value=object())

    async def _explicit(*, filename: str, **_kwargs: Any) -> FileReferenceResolution:
        mapping = {_NAMES[0]: _ID_A, _NAMES[1]: _ID_B}
        return FileReferenceResolution(
            status="resolved",
            attachment_id=mapping[filename],
            filename=filename,
            candidates=(filename,),
            reason="explicit_filename",
        )

    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    resolver.resolve_explicit = _explicit  # type: ignore[method-assign]
    flow = _flow(resolver, _CardService(), process_turn)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    card = HITLCardView(
        card_id="card-file",
        thread_id="thread-1",
        task_id="task-1",
        purpose="user_choice",
        title="Выберите файлы",
        options=(
            HITLOption(
                action_id="filesel_1",
                label=_NAMES[0],
                kind="custom",
                action_token="tok",
                selection_mode="multiple",
            ),
            HITLOption(
                action_id="filesel_2",
                label=_NAMES[1],
                kind="custom",
                action_token="tok",
                selection_mode="multiple",
            ),
        ),
        risk_score=0.1,
        created_at=now,
        expires_at=now,
    )
    # User toggled both, then cancelled filesel_2 — confirm only filesel_1.
    await flow.process_hitl_choice(
        thread_id="thread-1",
        action_id="filesel_1",
        action_ids=("filesel_1",),
        card=card,
        user_id="user-1",
    )
    assert process_turn.await_args.kwargs["attachment_ids"] == [_ID_A]


@pytest.mark.asyncio()
async def test_multi_select_file_card_binds_multiple_attachment_ids() -> None:
    """selection_mode=multiple → several attachment_ids to the worker (budget-capped)."""
    process_turn = AsyncMock(return_value=object())

    async def _explicit(*, filename: str, **_kwargs: Any) -> FileReferenceResolution:
        mapping = {
            _NAMES[0]: _ID_A,
            _NAMES[1]: _ID_B,
        }
        attachment_id = mapping[filename]
        return FileReferenceResolution(
            status="resolved",
            attachment_id=attachment_id,
            filename=filename,
            candidates=(filename,),
            reason="explicit_filename",
        )

    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    resolver.resolve_explicit = _explicit  # type: ignore[method-assign]
    flow = _flow(resolver, _CardService(), process_turn)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    card = HITLCardView(
        card_id="card-file",
        thread_id="thread-1",
        task_id="task-1",
        purpose="user_choice",
        title="Выберите файлы",
        options=(
            HITLOption(
                action_id="filesel_1",
                label=_NAMES[0],
                kind="custom",
                action_token="tok",
                selection_mode="multiple",
            ),
            HITLOption(
                action_id="filesel_2",
                label=_NAMES[1],
                kind="custom",
                action_token="tok",
                selection_mode="multiple",
            ),
            HITLOption(
                action_id=ALL_FILES_ACTION_ID,
                label="Все файлы",
                kind="custom",
                action_token="tok",
                selection_mode="single",
            ),
        ),
        risk_score=0.1,
        created_at=now,
        expires_at=now,
    )

    await flow.process_hitl_choice(
        thread_id="thread-1",
        action_id="filesel_1",
        action_ids=("filesel_1", "filesel_2"),
        card=card,
        user_id="user-1",
    )

    kwargs = process_turn.await_args.kwargs
    assert kwargs["attachment_ids"] == [_ID_A, _ID_B]
    assert _NAMES[0] in kwargs["text"]
    assert _NAMES[1] in kwargs["text"]


@pytest.mark.asyncio()
async def test_file_card_pick_for_deleted_file_falls_back_to_plain_turn() -> None:
    process_turn = AsyncMock(return_value=object())
    resolver = _Resolver(
        FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES),
        explicit=FileReferenceResolution(status="no_match", reason="explicit_filename_unmatched", candidates=_NAMES),
    )
    flow = _flow(resolver, _CardService(), process_turn)

    await flow.process_hitl_choice(
        thread_id="thread-1",
        action_id="filesel_1",
        card=_file_card(),
        user_id="user-1",
    )

    assert process_turn.await_args.kwargs["attachment_ids"] is None


@pytest.mark.asyncio()
async def test_resolve_explicit_duplicate_names_picks_newest_row() -> None:
    # The registry lists newest first, and the rows say so: a fake without a timestamp
    # would let a "newest" assertion pass on list order alone.
    newest = SimpleNamespace(id=_ID_B, filename=_NAMES[0], status="ready", created_at=_UPLOADED_LATER)
    older = SimpleNamespace(id=_ID_A, filename=_NAMES[0], status="ready", created_at=_UPLOADED_EARLIER)
    repository = AsyncMock()
    repository.list_for_thread.return_value = [newest, older]
    resolver = AttachmentReferenceResolver(repository=repository)

    resolution = await resolver.resolve_explicit(user_id="user-1", thread_id="thread-1", filename=_NAMES[0])

    assert resolution.status == "resolved"
    assert resolution.attachment_id == _ID_B
    assert resolution.reason == "card_choice_duplicate_name_newest"


@pytest.mark.asyncio()
async def test_resolve_explicit_unmatched_name_is_fail_closed() -> None:
    repository = AsyncMock()
    repository.list_for_thread.return_value = [
        SimpleNamespace(id=_ID_A, filename=_NAMES[0], status="ready", created_at=_UPLOADED_LATER),
        SimpleNamespace(id=_ID_B, filename=_NAMES[1], status="ready", created_at=_UPLOADED_EARLIER),
    ]
    resolver = AttachmentReferenceResolver(repository=repository)

    resolution = await resolver.resolve_explicit(user_id="user-1", thread_id="thread-1", filename="Договор.pdf")

    assert resolution.status == "no_match"
    assert resolution.attachment_id is None


@pytest.mark.asyncio()
async def test_dismissed_pending_choice_prepends_notice_callout() -> None:
    """New-topic expiry must not be silent: callout + clear the dismiss flag."""
    session = _SessionService()
    session.context[HITL_FILE_CHOICE_DISMISSED_N_KEY] = "2"
    flow = _flow(None, _CardService(), AsyncMock(), session=session)

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_answer",
        task_kind="knowledge_request",
        user_text="Напиши функцию на Python",
        user_id="user-1",
    )

    assert formatted.output is not None
    first = formatted.output.blocks[0]
    assert first.type == "callout"
    expected = HitlCopyPolicy.pending_file_choice_dismissed(locale="ru-RU", file_count=2)
    assert first.body == expected  # type: ignore[attr-defined]
    assert session.context.get(HITL_FILE_CHOICE_DISMISSED_N_KEY) == ""


@pytest.mark.asyncio()
async def test_reoffer_remints_file_card_from_pending_names() -> None:
    """File-engaged expiry keeps the question visible: remint card from pending names."""
    session = _SessionService()
    session.context[HITL_FILE_CHOICE_REOFFER_KEY] = "1"
    pending = PendingFileChoice(names=_NAMES)
    turn = TurnState(
        thread_id="thread-1",
        policy_version=shipped_policy_version(),
        pending_file_choice=pending,
    )
    session.context[TURN_STATE_CONTEXT_KEY] = turn.model_dump(mode="json")
    card_service = _CardService()
    resolver = _Resolver(FileReferenceResolution(status="ambiguous", reason="several_thread_files", candidates=_NAMES))
    resolver.resolve_explicit = _explicit_by_name  # type: ignore[method-assign]
    flow = _flow(resolver, card_service, AsyncMock(), session=session)

    formatted = await flow.attach_hitl_cards(
        _result(),
        thread_id="thread-1",
        task_id="task-1",
        selected_strategy="direct_tool_call",
        task_kind="knowledge_request",
        user_text="сравни файлы ещё раз",
        user_id="user-1",
        file_reference="none",
        execution_error=None,
    )

    assert len(formatted.hitl_cards) == 1
    assert [option.label for option in formatted.hitl_cards[0].options[:2]] == list(_NAMES)
    assert session.context.get(HITL_FILE_CHOICE_REOFFER_KEY) == ""
    assert HITL_FILE_CHOICE_MAP_KEY in session.context
    body = formatted.output.model_dump_json() if formatted.output is not None else ""
    assert "несколько файлов" in body
