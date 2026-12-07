# src/palatium_ai/application/orchestration/state.py

"""Состояние LangGraph для пайплайна агентов."""

from __future__ import annotations

from typing import TypedDict

from palatium_ai.domain.agents.context_weaver import ContextWeaverTaskResult
from palatium_ai.domain.agents.critic import CriticTaskResult
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.intent import IntentTaskResult
from palatium_ai.domain.agents.researcher import ResearcherTaskResult
from palatium_ai.domain.agents.supervisor import SupervisorTaskResult
from palatium_ai.domain.attachments.context import AttachmentTurnContext
from palatium_ai.domain.llm.models import DocumentPart, ImagePart
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.contextualizer import ContextualizerTaskResult
from palatium_ai.domain.memory.recall import MemoryRecallBundle
from palatium_ai.domain.memory.turns import DialogTurnWindow
from palatium_ai.domain.policies import EffectiveRoutingIntent
from palatium_ai.domain.policies.file_reference import FileReferenceResolution
from palatium_ai.domain.policies.phatic import PhaticOpeningKind
from palatium_ai.domain.policies.turn_budget import BudgetAxis
from palatium_ai.domain.policies.types import ComposerMode, PresentationOwner
from palatium_ai.domain.turn.state import TurnState
from palatium_ai.domain.turn.task_state import TaskState


class AgentGraphState(TypedDict, total=False):
    """Shared state для StateGraph.

    ``total=False`` is required: LangGraph nodes return *partial* updates that merge
    into checkpointed state. Core keys (``task_id``, ``user_text``, …) are always set
    at ``ainvoke`` — read them via ``selectors`` / ``state_access`` helpers, not bare
    ``state["task_id"]`` (basedpyright KeyError risk on TypedDict).
    """

    task_id: str
    user_text: str
    thread_id: str
    user_id: str
    org_id: str
    trace_id: str
    goal: str
    plan: str
    revisions_count: int
    dialog_window: DialogTurnWindow
    #: Does this turn open the thread or continue it? Computed pre-graph from the prior
    #: dialog window: ``prior`` means the assistant has already answered in this thread.
    #: It is a *fact about the thread*, not a wording decision — a greeting is licensed
    #: only when this is ``opening``, so the checkers and the writer read one value
    #: instead of each scanning the answer for greeting words.
    phatic_opening: PhaticOpeningKind
    memory_recall: MemoryRecallBundle
    prompt_budget: MemoryPromptBudget
    #: Состояние хода, прочитанное один раз в начале (SPEC-002 §5). Необязательный канал:
    #: при отсутствии узлы не рисуют блок ``ACTIVE DOCUMENT``, а не угадывают файл.
    turn_state: TurnState
    #: Session-scoped open goal (P3): survives turns / summarization via sessions.context.
    #: Not a TurnState replacement — Continuity continue + topic verifier read this.
    task_state: TaskState
    #: How many times the goal/topic verifier already forced a revision this turn (max 1).
    goal_topic_retries: int
    #: Исход детерминированного резолвера вложений этого хода (SPEC-002 §5): один вызов
    #: на входе, а не пересборка на каждом шаге. Канал нужен диагностике (debug bundle):
    #: статус/причина/кандидаты без повторного чтения реестра. ``None`` — резолвер не
    #: вызывался (нет реестра/владельца) или реестр недоступен: это не «файлов нет».
    file_reference_resolution: FileReferenceResolution | None
    contextualization: ContextualizerTaskResult
    effective_user_text: str
    classification: IntentTaskResult
    routing_intent: EffectiveRoutingIntent
    routing: SupervisorTaskResult
    context_bundle: ContextWeaverTaskResult
    execution: ResearcherTaskResult
    critic: CriticTaskResult
    formatted: FormatterTaskResult
    #: Staged by the memory gate. A mixed ask (command + question) leaves the gate for
    #: the normal pipeline, whose Formatter overwrites ``formatted``; this key keeps the
    #: approval card — the only path to the write — for finalization to re-attach (060).
    memory_mutation_result: FormatterTaskResult
    revision_feedback: str
    requires_clarification: bool
    clarification_question: str
    #: Machine reason for the question this turn asks, when the worker named the gap but
    #: wrote no question of its own (S1). A message key, exactly like ``refusal_reason``: the
    #: copy lives in the formatter's two-locale map, so the node never authors a sentence and
    #: the answer follows the turn's locale instead of a language baked into a literal.
    clarification_reason: str
    #: Machine code for a deterministic honest refusal (SPEC-001 §4). Separate from
    #: ``clarification_question``: "I could not confirm this" is a statement, not a question,
    #: and rendering it as one would ask the user for data we already had.
    refusal_reason: str
    #: Set pre-graph when this user turn is the *value* of the slot the previous assistant
    #: answer asked for («Как к тебе обращаться?» → «гена»). ``{"slot": ..., "value": ...}``.
    #: The value is already stored by the runner; the node only confirms it from the fact.
    profile_slot_answer: dict[str, str]
    #: Bare name without a slot ask: staged as inferred; this turn asks «Тебя зовут X?»
    #: (``{"slot": "user.preferred_name", "value": ...}``). Verified write only after confirm.
    profile_name_hypothesis: dict[str, str]
    # Fenced attachment text for this turn (already wrapped by AttachmentService).
    # Never raw file text: the fence is the contract for the prompt (020, 065).
    untrusted_context: str
    # Typed, immutable attachment state for this turn (Level 0). ``untrusted_context``
    # is the projection handed to prompts; this is the SoT for selection, modality
    # filtering and the "attached but unreadable" guard.
    attachment_context: AttachmentTurnContext
    # Images admitted for this turn at graph entry (`VisionImageService`, ADR 0007).
    # References, not bytes — the blob store owns the payload, and the checkpoint only
    # carries UUIDs + a closed mime (065: state stays serialisable, nothing to leak).
    # Admitted once so every worker sees the same set and no node pays a blob round trip.
    image_parts: tuple[ImagePart, ...]
    #: Citeable text attachments admitted once at entry (W3a document blocks).
    document_parts: tuple[DocumentPart, ...]
    # BCP-47 pin for user-facing replies (ReplyLocalePolicy); sticky across turns via session.
    response_locale: str
    #: The ask deterministically names a file this dialog holds (pre-graph resolution of
    #: the thread attachment registry). Sets the ``thread_file`` axis in ContinuityPolicy.
    thread_file_named: bool
    #: Thread has readable uploads in the attachment registry and/or dialog payloads.
    #: Registry is SoT (dialog payloads age out of the window — Intent must not go blind).
    has_thread_files: bool
    # Single writer for this turn (PresentationOwnershipPolicy); formatter = safe default.
    presentation_owner: PresentationOwner
    presentation_owner_reason: str
    #: Set by ``node_runtime`` when a node's model request was refused by the turn budget
    #: (SPEC-007). The axis is a fact, not a route: routers read it to skip the remaining
    #: pipeline and the Formatter renders the terminal answer owed by
    #: ``budget_exhausted_writer``. Absent = the turn stayed inside its allowance.
    budget_exhausted: BudgetAxis
    #: Explicit composer mode pills (Track P); applied in Continuity before routing.
    composer_mode: ComposerMode
    #: W11: client personalization toggle (default True). False → no durable recall/extract.
    use_memory: bool
    #: Closed label for ``palatium_answer_path_total`` (alive). Set by the emitting node;
    #: finalization records the metric. Absent → structural fallback in the runner (040).
    answer_path: str
