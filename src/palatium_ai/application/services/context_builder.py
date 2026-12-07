# src/palatium_ai/application/services/context_builder.py

"""JIT context assembly + compact (065) — keys declared by agents, built before run()."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.application.services.turn_attached_skills import current_attached_skills
from palatium_ai.core.context.tokens import count_tokens, record_context_tokens_used
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.domain.dialog.history import history_messages, render_history_block
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.memory.compact import CompactMethod, CompactRequest, CompactResult
from palatium_ai.domain.memory.known_facts import render_fact_blocks
from palatium_ai.domain.memory.namespaces import thread_namespace, user_namespace
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.memory.recent_notes import render_recent_notes
from palatium_ai.domain.policies.compact import CompactPolicy
from palatium_ai.domain.skills.user_skill import user_skill_summary
from palatium_ai.domain.turn.address_block import render_address_formality
from palatium_ai.domain.turn.document_block import render_active_document
from palatium_ai.domain.turn.state import TurnState

if TYPE_CHECKING:
    from palatium_ai.application.services.memory_write_service import MemoryWriteService
    from palatium_ai.domain.memory.ports import DialogTurnStore, MemoryPort
    from palatium_ai.domain.ports.context_compact import DialogSummarizerPort
    from palatium_ai.domain.ports.project_context import ProjectContextPort
    from palatium_ai.domain.skills.port import SkillCatalogPort
    from palatium_ai.domain.skills.types import SkillSummary
    from palatium_ai.domain.skills.user_skill import UserSkillStorePort
    from palatium_ai.domain.skills.workspace import SkillWorkspacePort

logger = get_logger(__name__)

_PRESERVE_KEYS = ("goal", "plan", "last_results")
_PRESERVE_PREFIX = "compact_preserve:"
_COMPACT_SOURCE = "context_compact"
_DEFAULT_SKILL_CATALOG_MAX_CHARS = 4_000

#: Заглушка старого tool-результата (I5). Сообщает только измеренное: имя и длину.
_TOOL_PLACEHOLDER = "[прочитано: {name}, {chars} симв., доступно по запросу]"
#: Имя инструмента неизвестно — не выдумываем ни файл, ни факт (I7-adjacent).
_UNKNOWN_TOOL_NAME = "tool_result"
_TOOL_RESULT_ORIGIN = "tool_result"
#: Компакт-сводка выброшенной истории живёт отдельной репликой (``Message.origin``).
_COMPACTION_ORIGIN = "compaction"


class PromptAssembly(BaseModel):
    """Собранный контекст хода (SPEC-003 §4): целые реплики + объявленный бюджет.

    ``tokens_used > token_budget`` здесь — ошибка сборки, а не приглашение обрезать текст:
    сборщик обязан выбросить целые ходы или заменить tool-результаты заглушкой (I5).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    messages: tuple[Message, ...] = Field(min_length=1)
    tokens_used: int = Field(ge=0)
    token_budget: int = Field(ge=1)
    #: Компакция выполнялась в этом ходу (событие ``context_compacted`` уже записано).
    compacted: bool = False
    #: Сколько tool-результатов заменено заглушкой — для события сборки.
    cleared_tool_results: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _within_budget(self) -> Self:
        if self.tokens_used > self.token_budget:
            msg = (
                f"tokens_used={self.tokens_used} exceeds token_budget={self.token_budget}: "
                "drop whole turns or clear tool results instead of truncating a message (I5)"
            )
            raise ValueError(msg)
        if self.cleared_tool_results > len(self.messages):
            msg = "cleared_tool_results cannot exceed the number of messages"
            raise ValueError(msg)
        return self


def clear_tool_results(messages: Sequence[Message], *, keep_last: int) -> tuple[Message, ...]:
    """Replace every tool result older than the last ``keep_last`` with a placeholder (I5).

    A message is never shortened: it either survives verbatim or is replaced as a whole.
    ``tool_call_id`` and ``tool_name`` are carried over, because the provider pairs a tool
    message with the call that produced it — dropping the id breaks the transcript shape.
    """
    if keep_last < 0:
        msg = f"keep_last must be >= 0, got {keep_last}"
        raise ValueError(msg)

    history = tuple(messages)
    tool_positions = [index for index, message in enumerate(history) if message.origin == _TOOL_RESULT_ORIGIN]
    kept_positions = set(tool_positions[len(tool_positions) - keep_last :]) if keep_last else set()

    cleared: list[Message] = []
    for index, message in enumerate(history):
        if message.origin != _TOOL_RESULT_ORIGIN or index in kept_positions:
            cleared.append(message)
            continue
        cleared.append(_replace_with_placeholder(message))
    return tuple(cleared)


def _replace_with_placeholder(message: Message) -> Message:
    """Rebuild the tool message through the constructor so I4 validation still runs."""
    name = (message.tool_name or "").strip() or _UNKNOWN_TOOL_NAME
    return Message(
        role=message.role,
        content=_TOOL_PLACEHOLDER.format(name=name, chars=len(message.content)),
        origin=message.origin,
        tool_call_id=message.tool_call_id,
        tool_name=message.tool_name,
        turn_id=message.turn_id,
    )


class ContextSourcePort(Protocol):
    """Optional loaders for known JIT context keys."""

    async def load(self, key: str, *, thread_id: str, user_id: str | None, instruction: str) -> str: ...


def build_messages(
    *,
    persona: Message,
    state: TurnState,
    user_text: str,
    token_budget: int,
    facts: Sequence[ProfileFact] = (),
    recent_notes: Sequence[str] = (),
    history: Sequence[Message] = (),
    tool_results: Sequence[Message] = (),
    keep_last_tool_results: int = 2,
) -> PromptAssembly:
    """Собрать контекст хода в фиксированном порядке (SPEC-003 §4).

    Порядок — не стиль, а решение (каждый блок отвечает на свой вопрос):

    1. ``persona`` — кто отвечает и по каким правилам (stable-префикс, кэшируется);
    2. ``KNOWN FACTS`` — что пользователь подтвердил о себе (SPEC-005);
    3. ``PROFILE (UNCONFIRMED)`` — что о нём только выведено (ADR 0008); отдельный блок, чтобы
       догадка не читалась как факт под общим заголовком;
    4. ``ACTIVE DOCUMENT`` — с каким файлом идёт ход (SPEC-002 ``TurnState``);
    5. ``RECENT NOTES`` — что пользователь просил в этом треде (scratchpad, D4b-2);
    6. ``compaction`` — сводка выброшенной истории, если она есть;
    7. последние ходы — живые реплики с реальными ролями (не строка ``user: …``);
    8. результаты инструментов — как ``role=tool`` (не речь пользователя, I4);
    9. ``user`` — слова пользователя и ничего больше.

    Бюджет (I5). Переполнение не лечится обрезкой: сначала старые tool-результаты заменяются
    заглушкой (``clear_tool_results``), затем выбрасываются самые старые целые ходы. Если
    бюджет не сходится и без переменной части — ``ValueError``: молча урезать persona или
    вопрос пользователя нельзя ни при каких настройках.

    ``facts``/``history``/``tool_results`` — данные, а не порты: функция чистая и годится для
    контрактных тестов без хранилища.
    """
    _validate_build_inputs(
        persona=persona,
        tool_results=tool_results,
        history=history,
        user_text=user_text,
        token_budget=token_budget,
    )

    compaction = tuple(message for message in history if message.origin == _COMPACTION_ORIGIN)
    recent = tuple(message for message in history if message.origin != _COMPACTION_ORIGIN)

    prefix = _fixed_prefix(persona=persona, state=state, facts=facts, recent_notes=recent_notes, compaction=compaction)
    user_message = Message(role="user", origin="user_typed", content=user_text)
    fixed_tokens = _tokens(prefix) + _tokens([user_message])
    if fixed_tokens > token_budget:
        msg = (
            f"turn state and ask need {fixed_tokens} tokens, budget is {token_budget}: "
            "raise the budget — persona, facts, the active document and the ask are not droppable (I5)"
        )
        raise ValueError(msg)

    recent_kept, kept_tools, cleared = _fit_variable(
        prefix=(*prefix,),
        recent=recent,
        tool_results=tool_results,
        user_message=user_message,
        token_budget=token_budget,
        keep_last_tool_results=keep_last_tool_results,
    )

    messages = (*prefix, *recent_kept, *kept_tools, user_message)
    tokens_used = _tokens(messages)
    if tokens_used > token_budget:
        msg = (
            f"cannot fit {tokens_used} tokens into {token_budget} without truncating a message: "
            "the turn asks for more than the budget allows (I5)"
        )
        raise ValueError(msg)

    return PromptAssembly(
        messages=messages,
        tokens_used=tokens_used,
        token_budget=token_budget,
        compacted=bool(compaction),
        cleared_tool_results=cleared,
    )


def _validate_build_inputs(
    *,
    persona: Message,
    tool_results: Sequence[Message],
    history: Sequence[Message],
    user_text: str,
    token_budget: int,
) -> None:
    """Fail-closed на входе: подмена персоны, пустой вопрос и два источника tool-результатов."""
    if persona.role != "system" or persona.origin != "persona":
        msg = f"persona must be system/persona, got {persona.role}/{persona.origin}"
        raise ValueError(msg)
    if token_budget < 1:
        msg = f"token_budget must be >= 1, got {token_budget}"
        raise ValueError(msg)
    if not user_text.strip():
        msg = "user_text must not be empty: the turn has no ask"
        raise ValueError(msg)
    for message in tool_results:
        if message.origin != _TOOL_RESULT_ORIGIN:
            msg = f"tool_results must have origin={_TOOL_RESULT_ORIGIN}, got {message.origin}"
            raise ValueError(msg)
    for message in history:
        if message.origin == _TOOL_RESULT_ORIGIN:
            # Два источника tool-результатов = удвоенные тела файлов в промпте.
            msg = "tool results come via tool_results, not history"
            raise ValueError(msg)


def _fixed_prefix(
    *,
    persona: Message,
    state: TurnState,
    facts: Sequence[ProfileFact],
    recent_notes: Sequence[str],
    compaction: Sequence[Message],
) -> list[Message]:
    """Неудаляемая часть: персона → факты → документ хода → заметки → компакция.

    Фактов два банка (D4b): подтверждённые (``memory_facts``) и догадки (``memory_inferred``).
    Это две реплики, а не один список строк: статус факта держит заголовок блока, поэтому
    обрезка или чтение одной строки не превращает догадку в утверждение.

    Заметки треда (D4b-2) — отдельная реплика после документа: пин («сравни файлы A и B»)
    это просьба пользователя, а не свойство человека, и жить он должен рядом с задачей хода.
    """
    prefix: list[Message] = [persona]
    prefix.extend(render_fact_blocks(facts, locale=state.locale))
    document_block = render_active_document(state)
    if document_block is not None:
        prefix.append(document_block)
    address_block = render_address_formality(state)
    if address_block is not None:
        prefix.append(address_block)
    notes_block = render_recent_notes(recent_notes)
    if notes_block is not None:
        prefix.append(notes_block)
    prefix.extend(compaction)
    return prefix


def _fit_variable(
    *,
    prefix: tuple[Message, ...],
    recent: tuple[Message, ...],
    tool_results: Sequence[Message],
    user_message: Message,
    token_budget: int,
    keep_last_tool_results: int,
) -> tuple[list[Message], tuple[Message, ...], int]:
    """Уложить переменную часть в бюджет без обрезки: заглушки, затем целые ходы.

    Возвращает ``(оставленные ходы, tool-результаты, сколько заменено заглушкой)``. Порядок
    шагов важен: замена тела инструмента заглушкой сохраняет структуру транскрипта, а выброс
    хода теряет сказанное — поэтому заглушки идут первыми.
    """

    def used(recent_kept: Sequence[Message], tools: Sequence[Message]) -> int:
        return _tokens([*prefix, *recent_kept, *tools, user_message])

    cleared_tools = clear_tool_results(tool_results, keep_last=keep_last_tool_results) if tool_results else ()
    cleared = _count_cleared(tool_results, cleared_tools)
    recent_kept = list(recent)

    while used(recent_kept, cleared_tools) > token_budget and recent_kept:
        recent_kept.pop(0)

    if used(recent_kept, cleared_tools) > token_budget and cleared_tools:
        fully_cleared = clear_tool_results(cleared_tools, keep_last=0)
        cleared += _count_cleared(cleared_tools, fully_cleared)
        cleared_tools = fully_cleared

    return recent_kept, cleared_tools, cleared


def _tokens(messages: Sequence[Message]) -> int:
    """Единый счётчик контекста (065): не ``len(words)`` и не байты."""
    return sum(count_tokens(message.content) for message in messages)


def _count_cleared(before: Sequence[Message], after: Sequence[Message]) -> int:
    """Сколько сообщений заменено заглушкой: сравнение по индексу, без угадывания по тексту."""
    return sum(1 for old, new in zip(before, after, strict=True) if old.content != new.content)


class ContextBuilder:
    """Build ``dict[str, str]`` for AgentInput.context; compact dialog at 80% budget (065)."""

    def __init__(
        self,
        *,
        dialog_store: DialogTurnStore | None = None,
        memory_port: MemoryPort | None = None,
        memory_writer: MemoryWriteService | None = None,
        summarizer: DialogSummarizerPort | None = None,
        skill_catalog: SkillCatalogPort | None = None,
        skill_catalog_max_chars: int = _DEFAULT_SKILL_CATALOG_MAX_CHARS,
        skill_workspace: SkillWorkspacePort | None = None,
        user_skill_store: UserSkillStorePort | None = None,
        project_context: ProjectContextPort | None = None,
    ) -> None:
        self._dialog_store = dialog_store
        self._memory_port = memory_port
        self._memory_writer = memory_writer
        self._summarizer = summarizer
        self._skill_catalog = skill_catalog
        self._skill_catalog_max_chars = max(200, int(skill_catalog_max_chars))
        self._skill_workspace = skill_workspace
        self._user_skill_store = user_skill_store
        self._project_context = project_context

    async def build(
        self,
        keys: list[str],
        *,
        thread_id: str,
        user_id: str | None = None,
        instruction: str = "",
    ) -> dict[str, str]:
        """Load only requested keys; missing loader → KeyError (no silent skip)."""
        if not keys:
            return {}
        context: dict[str, str] = {}
        for key in keys:
            context[key] = await self._load_key(
                key,
                thread_id=thread_id,
                user_id=user_id,
                instruction=instruction,
            )
        return context

    @traceable(name="context_builder.compact")
    async def compact(self, request: CompactRequest) -> CompactResult:
        """Summarize dialog when over threshold; persist goal/plan/last_results first (060/065)."""
        dialog = CompactPolicy.dedupe_exact_lines(request.dialog)
        goal = request.goal.strip()
        plan = request.plan.strip()
        last_results = request.last_results.strip()
        tokens_before = CompactPolicy.package_tokens(
            dialog=dialog,
            goal=goal,
            plan=plan,
            last_results=last_results,
        )
        limit = CompactPolicy.limit_tokens(model_tier=request.model_tier)

        if not CompactPolicy.needs_compact(tokens=tokens_before, model_tier=request.model_tier):
            return CompactResult(
                dialog=dialog,
                goal=goal,
                plan=plan,
                last_results=last_results,
                did_compact=False,
                method="none",
                tokens_before=tokens_before,
                tokens_after=tokens_before,
                limit_tokens=limit,
            )

        persisted = await self._persist_preserved(
            thread_id=request.thread_id,
            user_id=request.user_id,
            goal=goal,
            plan=plan,
            last_results=last_results,
        )

        method: CompactMethod
        if self._summarizer is not None and dialog.strip():
            try:
                summarized = (await self._summarizer.summarize_dialog(dialog)).strip()
                if not summarized:
                    raise ValueError("empty summary")
                compact_dialog = f"[context_compacted method=llm tokens_before={tokens_before}]\n{summarized}"
                method = "llm"
            except Exception as exc:  # noqa: BLE001  # summarizer failure degrades to extractive compaction (065)
                logger.warning(
                    "context_builder.summarizer_failed",
                    thread_id=request.thread_id,
                    error=str(exc)[:300],
                )
                compact_dialog = CompactPolicy.extractive_summary(dialog, tokens_before=tokens_before)
                method = "extractive"
        else:
            compact_dialog = CompactPolicy.extractive_summary(dialog, tokens_before=tokens_before)
            method = "extractive"

        tokens_after = CompactPolicy.package_tokens(
            dialog=compact_dialog,
            goal=goal,
            plan=plan,
            last_results=last_results,
        )
        logger.info(
            "context_compacted",
            thread_id=request.thread_id,
            method=method,
            tokens_before=tokens_before,
            tokens_after=tokens_after,
            limit_tokens=limit,
            persisted_keys=list(persisted),
        )
        record_context_tokens_used(agent_type="context_builder", tokens=tokens_after)

        return CompactResult(
            dialog=compact_dialog,
            goal=goal,
            plan=plan,
            last_results=last_results,
            did_compact=True,
            method=method,
            tokens_before=tokens_before,
            tokens_after=tokens_after,
            limit_tokens=limit,
            persisted_keys=persisted,
        )

    async def _persist_preserved(
        self,
        *,
        thread_id: str,
        user_id: str | None,
        goal: str,
        plan: str,
        last_results: str,
    ) -> tuple[str, ...]:
        """Gated write of goal/plan/last_results before dialog compact (060.9 / M4)."""
        if self._memory_writer is None:
            logger.warning(
                "context_builder.compact_persist_skipped",
                thread_id=thread_id,
                reason="memory_writer_unavailable",
            )
            return ()

        values = {"goal": goal, "plan": plan, "last_results": last_results}
        persisted: list[str] = []
        for key, text in values.items():
            if not text:
                continue
            ok = await self._memory_writer.put_system(
                namespace_kind="thread",
                scope_id=thread_id,
                entry_key=f"{_PRESERVE_PREFIX}{key}",
                text=text,
                source=_COMPACT_SOURCE,
                thread_id=thread_id,
                user_id=user_id,
                kind="fact",
                confidence=1.0,
                scan_field="context_compact_preserve",
            )
            if ok:
                persisted.append(key)
            else:
                logger.warning(
                    "context_builder.compact_persist_rejected",
                    thread_id=thread_id,
                    key=key,
                )

        # Cross-session durability for goal when user is known (preference-like anchor).
        if goal and user_id and user_id.strip():
            await self._memory_writer.put_system(
                namespace_kind="user",
                scope_id=user_id.strip(),
                entry_key=f"{_PRESERVE_PREFIX}goal",
                text=goal,
                source=_COMPACT_SOURCE,
                thread_id=thread_id,
                user_id=user_id.strip(),
                kind="fact",
                confidence=1.0,
                scan_field="context_compact_preserve",
            )
        return tuple(persisted)

    async def _load_key(
        self,
        key: str,
        *,
        thread_id: str,
        user_id: str | None,
        instruction: str,
    ) -> str:
        if key == "history" and self._dialog_store is not None:
            window = await self._dialog_store.list_recent_turns(thread_id=thread_id, limit=12)
            # Один путь окна в промпт: роли выводятся из реплик, протокольные маркеры не
            # проходят (I4), текст не режется (I5). Строка собирается из готовых Message.
            return render_history_block(history_messages(window))
        if key in _PRESERVE_KEYS:
            return await self._load_preserved(key, thread_id=thread_id, user_id=user_id)
        if key == "long_term_memory" and self._memory_port is not None and user_id:
            hits = await self._memory_port.search(
                namespace=user_namespace(user_id),
                query=instruction,
                limit=5,
            )
            if not hits:
                return ""
            return "\n".join(str(h.get("text", h)) for h in hits)
        if key == "skill_catalog":
            # Unwired catalog → empty card (tests / minimal harness); production wires FilesystemSkillCatalog.
            if self._skill_catalog is None:
                return "(no procedural skills)"
            # The user's opt-outs leave the catalog entirely: a skill removed from the page
            # must not be routable either (stage 2 of the Skills surface).
            excluded: frozenset[str] = frozenset()
            if self._skill_workspace is not None and user_id and user_id.strip():
                excluded = await self._skill_workspace.disabled_names(user_id=user_id.strip())
            # Stage 3b: skills the user authored live in Postgres, not on disk. They enter
            # the same string under the same budget, so the selector can reach them; the
            # store is optional and an unwired one simply contributes nothing.
            extra = await self._user_skill_summaries(user_id)
            # Stage 4: skills the user attached to THIS turn. The pin is read from the
            # per-turn ContextVar (not the dialog, not the session): it must not survive
            # into the next ask, and a HITL resume must not replay it.
            pinned = current_attached_skills()
            # The turn's ask spends the prompt budget relevance-first (ADR-0015): the
            # skills this ask can actually reach keep a rich description, the rest keep a
            # recognizable stub. No entry is dropped, so nothing becomes unreachable.
            return self._skill_catalog.format_catalog(
                max_chars=self._skill_catalog_max_chars,
                query=instruction,
                exclude=excluded,
                extra_summaries=extra,
                pinned=pinned,
            )
        if key == "project_agents_md":
            # Missing AGENTS.md or unwired loader → empty stable section (CMD2); never KeyError.
            if self._project_context is None:
                return ""
            return self._project_context.load_agents_md()
        msg = f"Unknown or unavailable context key: {key}"
        raise KeyError(msg)

    async def _user_skill_summaries(self, user_id: str | None) -> tuple[SkillSummary, ...]:
        """The caller's authored skills as cards; empty when nothing is wired or owned."""
        store = self._user_skill_store
        uid = (user_id or "").strip()
        if store is None or not uid:
            return ()
        try:
            records = await store.list_skills(user_id=uid)
        except Exception as exc:  # noqa: BLE001  # catalog read must not fail a turn
            logger.warning("skill_catalog.user_store_unavailable", error=str(exc))
            return ()
        return tuple(user_skill_summary(record) for record in records)

    async def _load_preserved(self, key: str, *, thread_id: str, user_id: str | None) -> str:
        if self._memory_port is None:
            msg = f"Unknown or unavailable context key: {key}"
            raise KeyError(msg)
        item = await self._memory_port.get(
            namespace=thread_namespace(thread_id),
            key=f"{_PRESERVE_PREFIX}{key}",
        )
        if item is None and key == "goal" and user_id and user_id.strip():
            item = await self._memory_port.get(
                namespace=user_namespace(user_id.strip()),
                key=f"{_PRESERVE_PREFIX}goal",
            )
        if item is None:
            return ""
        return str(item.get("text", "")).strip()


__all__ = [
    "ContextBuilder",
    "ContextSourcePort",
    "PromptAssembly",
    "build_messages",
    "clear_tool_results",
]
