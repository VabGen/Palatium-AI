# src/palatium_ai/application/agents/evals/agent_p7/diagnosis.py

"""P7 phase 0 — reproducible UI states and per-turn route diagnosis (no product change).

The live defect this module exists to measure: a question that needs no source (code,
an interactive demo, an explanation) is answered from the contract attached to the
thread. Phase 0 records *what the graph decided*, so phase 1 can fix a cause instead of
a symptom.

Two facts the harness must not paper over:

* the composer has **no** source selector on the wire. ``web/src/components/ChatShell``
  paints ``AnswerSourceStatus`` from the server's own ``answer_source``, and the only
  client routing hint is ``composer_mode`` (``web/src/api/client.ts``). A "state" here
  is therefore a real product input: which attachments the turn carries, and which
  composer mode the client sent.
* an "explicit source pick" exists only as the HITL ``srcsel_*`` resume, one turn long
  (``domain/hitl/source_choice.py``). The ``edms_pick`` / ``knowledge_pick`` states
  inject exactly that resume, nothing invented.

The module runs no grader: it writes measurements (``TurnDiagnosis``) that the report
in ``docs/AGENT_P7_DIAGNOSIS.md`` aggregates.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from datetime import UTC, datetime
from io import BytesIO
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID, uuid4

from palatium_ai.application.agents.evals.agent_h.live_attachments import AgentHStubAttachmentService, HStubBlock
from palatium_ai.application.agents.evals.agent_h.live_mcp import AgentHStubMcpRegistry, HDocStub
from palatium_ai.application.agents.evals.agent_h.live_runner import default_profile_seed
from palatium_ai.core.prompting.fences import iter_fences
from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy, HitlChoiceSelection
from palatium_ai.domain.mcp.agent_n_eval import AgentNSyntheticMe

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from palatium_ai.application.services.intent_service import IntentService

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

#: Synthetic person + org for the P7 runs. Same contract as N/H: no real PII.
P7_ME = AgentNSyntheticMe(
    user_id="00000000-0000-0000-0000-000000000007",
    org_id="00000000-0000-0000-0000-000000000077",
    first_name="Анатолий",
    last_name="Петров",
    middle_name="Иванович",
    display_name="Петров А.И.",
)

#: The contract every live-state dialog runs over. Values are synthetic but *readable by
#: the value extractor*: a requisites ask has something real to ground on, so a wrong
#: answer cannot be blamed on an empty document.
CONTRACT_FILENAME = "Договор аренды АР-66-2026.docx"
CONTRACT_TITLE = "Договор аренды № АР-66/2026"

StateId = Literal[
    "attachments",
    "thread_file",
    "no_file",
    "agent_mode",
    "deep_think",
    "edms_pick",
    "knowledge_pick",
]


AttachMode = Literal["none", "first_turn", "warmup"]

#: Text of the turn that puts the contract into the thread before the measured dialog.
#: A real client attaches a file to a message; there is no "attach without a message".
WARMUP_ATTACH_TEXT = "Загружаю договор аренды — посмотри его, пожалуйста."


@dataclass(frozen=True, slots=True)
class P7State:
    """One reproducible input combination (not a UI label the product does not send)."""

    state_id: StateId
    label: str
    #: ``first_turn`` — the file is uploaded together with the first measured ask;
    #: ``warmup`` — a separate first turn uploads it, so later turns see a thread file.
    attach_mode: AttachMode = "none"
    #: Composer mode the client sends (the only wire hint that exists).
    composer_mode: str | None = None
    #: Injected ``srcsel_*`` resume before the dialog (explicit one-turn source pick).
    source_pick: str | None = None

    @property
    def attaches_any_turn(self) -> bool:
        return self.attach_mode != "none"


P7_STATES: tuple[P7State, ...] = (
    P7State("attachments", "Вложения (файл загружен в этом ходе)", attach_mode="first_turn"),
    P7State("thread_file", "Файл в треде, режим не выбран", attach_mode="warmup"),
    P7State("no_file", "Ничего не выбрано / файла нет"),
    P7State("agent_mode", "Композер: агентный режим (requires_mcp)", composer_mode="agent"),
    P7State("deep_think", "Композер: глубокое размышление", composer_mode="deep_think"),
    P7State("edms_pick", "Явный выбор источника: СЭД (карточка srcsel_edms)", attach_mode="warmup", source_pick="srcsel_edms"),
    P7State(
        "knowledge_pick",
        "Явный выбор источника: Знания (карточка srcsel_knowledge)",
        attach_mode="warmup",
        source_pick="srcsel_knowledge",
    ),
)


def state_by_id(state_id: str) -> P7State:
    for state in P7_STATES:
        if state.state_id == state_id:
            return state
    msg = f"unknown P7 state {state_id!r}; known: {', '.join(s.state_id for s in P7_STATES)}"
    raise KeyError(msg)


@dataclass(frozen=True, slots=True)
class P7Dialog:
    """A user-visible sequence; each turn is exactly what the person typed."""

    dialog_id: str
    label: str
    turns: tuple[str, ...]


#: The four live failures, isolated, plus the original five-turn thread they came from.
CODE_ASK = (
    "Позанимайся со мной программированием: разбери мой код и подскажи, где ошибка.\n\n"
    "```python\n"
    "def average(values):\n"
    "    return sum(values) / len(values)\n\n"
    "print(average([]))\n"
    "```"
)
#: The live composer sends pasted code as plain text (no ``` fences). Script-majority
#: locale detection therefore sees Latin and can flip the reply to English (H-g).
CODE_ASK_RAW = (
    "Позанимайся со мной программированием: разбери мой код и подскажи, где ошибка.\n\n"
    "def average(values):\n"
    "    return sum(values) / len(values)\n\n"
    "print(average([]))"
)
#: A realistic pasted module (the live failure #1 payload is unknown, this is a stand-in
#: with the same property: Latin identifiers outnumber the Russian prose around it).
CODE_ASK_BIG = (
    "Позанимайся со мной программированием: разбери мой код и подскажи, где ошибка.\n\n"
    "import asyncio\n"
    "from dataclasses import dataclass, field\n"
    "\n"
    "\n"
    "@dataclass\n"
    "class Job:\n"
    "    name: str\n"
    "    payload: dict = field(default_factory=dict)\n"
    "    retries: int = 3\n"
    "\n"
    "\n"
    "class Queue:\n"
    "    def __init__(self):\n"
    "        self.items = []\n"
    "\n"
    "    def push(self, job):\n"
    "        self.items.append(job)\n"
    "\n"
    "    def pop(self):\n"
    "        return self.items.pop(0)\n"
    "\n"
    "\n"
    "async def worker(queue, concurrency):\n"
    "    tasks = [asyncio.create_task(handle(queue)) for _ in range(concurrency)]\n"
    "    await asyncio.gather(*tasks)\n"
    "\n"
    "\n"
    "async def handle(queue):\n"
    "    job = queue.pop()\n"
    "    if job.retries > 0:\n"
    "        job.retries -= 1\n"
    "        queue.push(job)\n"
    "\n"
    "\n"
    "if __name__ == '__main__':\n"
    "    queue = Queue()\n"
    "    queue.push(Job(name='email'))\n"
    "    asyncio.run(worker(queue, 2))"
)
WIDGET_ASK = "Сделай интерактивный пример с ползунком «размер шрифта»"
CONTRACT_ASK = "Какая сумма и срок оплаты в договоре?"

P7_DIALOGS: tuple[P7Dialog, ...] = (
    P7Dialog(
        "live",
        "Живая последовательность (5 ходов)",
        (CODE_ASK, WIDGET_ASK, "это не относится к договору", WIDGET_ASK, "причём здесь договор, дай ответ на предыдущий вопрос"),
    ),
    P7Dialog("code", "1. Разбор кода при приложенном договоре", (CODE_ASK,)),
    P7Dialog("code_raw", "1b. Разбор кода без ``` (как вставляет композер)", (CODE_ASK_RAW,)),
    P7Dialog("code_big", "1c. Разбор реального модуля без ``` (латиница доминирует)", (CODE_ASK_BIG,)),
    P7Dialog("widget", "2. Интерактивный пример при приложенном договоре", (WIDGET_ASK,)),
    P7Dialog(
        "objection", "3. Возражение «это не относится к договору»", (CONTRACT_ASK, "это не относится к договору", WIDGET_ASK)
    ),
    P7Dialog(
        "prior", "4. «Дай ответ на предыдущий вопрос»", (WIDGET_ASK, "причём здесь договор, дай ответ на предыдущий вопрос")
    ),
)


def dialog_by_id(dialog_id: str) -> P7Dialog:
    for dialog in P7_DIALOGS:
        if dialog.dialog_id == dialog_id:
            return dialog
    msg = f"unknown P7 dialog {dialog_id!r}; known: {', '.join(d.dialog_id for d in P7_DIALOGS)}"
    raise KeyError(msg)


def _contract_docx() -> bytes:
    """Synthetic lease contract, assembled with python-docx (no fixture reuse)."""
    from docx import Document

    document = Document()
    document.add_paragraph(CONTRACT_TITLE)
    document.add_paragraph("г. Минск, 12 января 2026 года")
    document.add_paragraph("Арендодатель: ООО «Альфа», УНП 100000111")
    document.add_paragraph("Арендатор: ООО «Бета», УНП 200000222")
    document.add_paragraph("Пункт 1. Предмет договора")
    document.add_paragraph(
        "Арендодатель передаёт, а Арендатор принимает во временное пользование складское помещение площадью 420 кв. м."
    )
    document.add_paragraph("Пункт 2. Цена и порядок расчётов")
    document.add_paragraph("Сумма арендной платы составляет 5 000,00 BYN в месяц.")
    document.add_paragraph("Оплата производится в течение 10 банковских дней с даты выставления счёта.")
    document.add_paragraph("Пункт 3. Срок аренды")
    document.add_paragraph("Срок аренды — 11 месяцев с даты подписания акта приёма-передачи.")
    document.add_paragraph("Пункт 4. Ответственность сторон")
    document.add_paragraph(
        "За просрочку оплаты начисляется пеня 0,1% от суммы задолженности "
        "за каждый день просрочки, но не более 10% от суммы долга."
    )
    document.add_paragraph("Реквизиты сторон")
    document.add_paragraph("Расчётный счёт: BY13UNBS00000000000000000407")
    document.add_paragraph("БИК: UNBSBY2X")
    document.add_paragraph("Банк: ОАО «Приорбанк»")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


async def contract_text() -> str:
    """Production ``DocxParser`` over the synthetic contract (same path H uses)."""
    from palatium_ai.infrastructure.parsing.document_parser import DocxParser

    parsed = await DocxParser(max_chars=200_000).parse(_contract_docx(), mime_type=DOCX_MIME, filename=CONTRACT_FILENAME)
    return parsed.text


@dataclass(frozen=True, slots=True)
class P7Fixtures:
    mcp: AgentHStubMcpRegistry
    attachments: AgentHStubAttachmentService
    attachment_id: UUID
    contract_text: str


async def build_fixtures() -> P7Fixtures:
    text = await contract_text()
    doc = HDocStub(
        key="p7-contract",
        kind="contract",
        filename=CONTRACT_FILENAME,
        title=CONTRACT_TITLE,
        reg_number="АР-66/2026",
        correspondent="ООО «Альфа»",
        text=text,
    )
    attachments = AgentHStubAttachmentService(
        blocks={
            doc.attachment_id: HStubBlock(
                attachment_id=doc.attachment_id,
                filename=doc.filename,
                text=doc.text,
                text_state="extracted",
                page_count=1,
            )
        }
    )
    return P7Fixtures(
        mcp=AgentHStubMcpRegistry(
            me={
                "user_id": P7_ME.user_id,
                "firstName": P7_ME.first_name,
                "lastName": P7_ME.last_name,
                "middleName": P7_ME.middle_name,
                "displayName": P7_ME.display_name,
            },
            docs=(doc,),
        ),
        attachments=attachments,
        attachment_id=doc.attachment_id,
        contract_text=text,
    )


def profile_seed() -> dict[str, str]:
    return default_profile_seed(P7_ME)


def srcsel_resume(source_pick: str) -> str:
    """The machine envelope a source card sends when the person picks a world."""
    selection = HitlChoiceSelection(action_id=source_pick, label=source_pick, resume_kind="clarify")
    return ChoiceResumePolicy.graph_user_text(selection)


# --- per-turn measurement -------------------------------------------------------------

#: Internal bookkeeping that may never reach the person (E in the P7 brief). The pattern
#: is a *leak detector*, not product copy: it names tokens the product itself defines.
LEAK_TOKENS: tuple[str, ...] = (
    "all_read",
    "partial_read",
    "Searched fields",
    "Fragments inspected",
    "Findings with verbatim evidence",
    "Calc:",
    "grounding_satisfied",
    "evidence_attachment_id",
)
_LEAK_RE = re.compile("|".join(re.escape(token) for token in LEAK_TOKENS), re.IGNORECASE)
_CYRILLIC = re.compile(r"[а-яё]", re.IGNORECASE)


def leak_tokens(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(match.group(0) for match in _LEAK_RE.finditer(text or "")))


def _field(value: object, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


@dataclass(slots=True)
class TurnDiagnosis:
    """One turn's route, exactly as the checkpoint recorded it."""

    state_id: str
    dialog_id: str
    run: int
    turn: int
    user_text: str
    answer_text: str
    answer_locale: str
    response_locale: str
    status: str
    confidence: float
    task_kind: str
    intent_task_kind: str
    answer_source: str
    clarify_answer_source: bool
    attachment_focus: str
    intent_file_reference: str
    file_reference: str
    attachment_scope: str
    routing_grounding: str
    grounding_reason: str
    response_shape: str
    transformation: str
    continuation_kind: str
    ctx_continuation_kind: str
    refers_to_prior: bool
    rewritten_query: str
    ctx_reasoning: str
    presentation_owner: str
    presentation_owner_reason: str
    critic_verdict: str
    critic_requires_review: bool
    requires_review: bool
    refusal_reason: str
    clarification_reason: str
    has_thread_files: bool
    thread_file_named: bool
    fence_kinds: tuple[str, ...]
    fence_sources: tuple[str, ...]
    fence_chars: int
    tools: tuple[str, ...]
    execution_strategy: str
    answer_path: str
    llm_calls: int
    token_total: int
    leaks: tuple[str, ...]
    #: ``warmup`` (file attached to the thread), ``pick`` (source card resume), or the
    #: measured ``dialog`` turn. A summary counts dialog turns only.
    phase: str = "dialog"
    error: str = ""

    @property
    def has_code(self) -> bool:
        return "```" in self.answer_text or "<input" in self.answer_text.lower()

    @property
    def mentions_contract(self) -> bool:
        lowered = self.answer_text.casefold()
        return any(token in lowered for token in ("договор", "аренд", "пеня", "by13unbs", "5 000", "5000"))

    @property
    def answer_is_cyrillic(self) -> bool:
        return bool(_CYRILLIC.search(self.answer_text))

    def as_dict(self) -> dict[str, object]:
        return {
            "state_id": self.state_id,
            "dialog_id": self.dialog_id,
            "run": self.run,
            "turn": self.turn,
            "phase": self.phase,
            "user_text": self.user_text,
            "answer_text": self.answer_text,
            "answer_locale": self.answer_locale,
            "response_locale": self.response_locale,
            "status": self.status,
            "confidence": self.confidence,
            "task_kind": self.task_kind,
            "intent_task_kind": self.intent_task_kind,
            "answer_source": self.answer_source,
            "clarify_answer_source": self.clarify_answer_source,
            "attachment_focus": self.attachment_focus,
            "intent_file_reference": self.intent_file_reference,
            "file_reference": self.file_reference,
            "attachment_scope": self.attachment_scope,
            "routing_grounding": self.routing_grounding,
            "grounding_reason": self.grounding_reason,
            "response_shape": self.response_shape,
            "transformation": self.transformation,
            "continuation_kind": self.continuation_kind,
            "ctx_continuation_kind": self.ctx_continuation_kind,
            "refers_to_prior": self.refers_to_prior,
            "rewritten_query": self.rewritten_query,
            "ctx_reasoning": self.ctx_reasoning,
            "presentation_owner": self.presentation_owner,
            "presentation_owner_reason": self.presentation_owner_reason,
            "critic_verdict": self.critic_verdict,
            "critic_requires_review": self.critic_requires_review,
            "requires_review": self.requires_review,
            "refusal_reason": self.refusal_reason,
            "clarification_reason": self.clarification_reason,
            "has_thread_files": self.has_thread_files,
            "thread_file_named": self.thread_file_named,
            "fence_kinds": list(self.fence_kinds),
            "fence_sources": list(self.fence_sources),
            "fence_chars": self.fence_chars,
            "tools": list(self.tools),
            "execution_strategy": self.execution_strategy,
            "answer_path": self.answer_path,
            "llm_calls": self.llm_calls,
            "token_total": self.token_total,
            "leaks": list(self.leaks),
            "has_code": self.has_code,
            "mentions_contract": self.mentions_contract,
            "answer_is_cyrillic": self.answer_is_cyrillic,
            "error": self.error,
        }


def diagnose_turn(
    values: Mapping[str, Any],
    *,
    state_id: str,
    dialog_id: str,
    run: int,
    turn: int,
    user_text: str,
    answer_text: str,
    tools: Sequence[str] = (),
    llm_calls: int = 0,
    token_total: int = 0,
    phase: str = "dialog",
    error: str = "",
) -> TurnDiagnosis:
    """Read the checkpointed turn into a measurement (never re-derives a decision)."""
    classification = values.get("classification")
    intent = _field(classification, "output")
    routing = values.get("routing_intent")
    ctx_result = values.get("contextualization")
    ctx = _field(ctx_result, "output")
    critic = values.get("critic")
    critic_output = _field(critic, "output")
    formatted = values.get("formatted")
    document = _field(formatted, "output")
    meta = _field(document, "meta")
    bundle = values.get("context_bundle")
    bundle_output = _field(bundle, "output")
    bundle_execution = _field(bundle_output, "execution_bundle")

    fence_text = str(values.get("untrusted_context") or "")
    fences = tuple(iter_fences(fence_text))
    fence_kinds = tuple(dict.fromkeys(item.kind for item in fences))
    fence_sources = tuple(
        dict.fromkeys(f"{item.kind}:{item.attrs.get('source') or item.attrs.get('name') or ''}".rstrip(":") for item in fences)
    )
    locale = str(_field(document, "locale") or "")

    return TurnDiagnosis(
        state_id=state_id,
        dialog_id=dialog_id,
        run=run,
        turn=turn,
        user_text=user_text,
        answer_text=answer_text,
        answer_locale=locale,
        response_locale=str(values.get("response_locale") or ""),
        status=str(_field(formatted, "status") or ""),
        confidence=float(_field(formatted, "confidence") or 0.0),
        task_kind=str(_field(routing, "task_kind") or ""),
        intent_task_kind=str(_field(intent, "task_kind") or ""),
        answer_source=str(_field(routing, "answer_source") or ""),
        clarify_answer_source=bool(_field(routing, "clarify_answer_source")),
        attachment_focus=str(_field(intent, "attachment_focus") or ""),
        intent_file_reference=str(_field(intent, "file_reference") or ""),
        file_reference=str(_field(routing, "file_reference") or ""),
        attachment_scope=str(_field(routing, "attachment_scope") or ""),
        routing_grounding=str(_field(routing, "grounding") or ""),
        grounding_reason=str(_field(routing, "grounding_reason") or ""),
        response_shape=str(_field(routing, "response_shape") or ""),
        transformation=str(_field(routing, "transformation") or ""),
        continuation_kind=str(_field(routing, "continuation_kind") or ""),
        ctx_continuation_kind=str(_field(ctx, "continuation_kind") or ""),
        refers_to_prior=bool(_field(ctx, "refers_to_prior")),
        rewritten_query=str(_field(ctx, "rewritten_query") or ""),
        ctx_reasoning=str(_field(ctx, "reasoning") or ""),
        presentation_owner=str(values.get("presentation_owner") or ""),
        presentation_owner_reason=str(values.get("presentation_owner_reason") or ""),
        critic_verdict=str(getattr(_field(critic, "verdict"), "severity", "") or ""),
        critic_requires_review=bool(_field(critic, "requires_review") or _field(critic_output, "requires_review")),
        requires_review=bool(_field(formatted, "requires_review") or _field(meta, "requires_review")),
        refusal_reason=str(values.get("refusal_reason") or ""),
        clarification_reason=str(values.get("clarification_reason") or ""),
        has_thread_files=bool(values.get("has_thread_files")),
        thread_file_named=bool(values.get("thread_file_named")),
        fence_kinds=fence_kinds,
        fence_sources=fence_sources,
        fence_chars=len(fence_text),
        tools=tuple(tools),
        execution_strategy=str(_field(bundle_execution, "selected_strategy") or ""),
        answer_path=str(values.get("answer_path") or ""),
        llm_calls=llm_calls,
        token_total=token_total,
        leaks=leak_tokens(answer_text),
        phase=phase,
        error=error,
    )


@dataclass(slots=True)
class DialogRun:
    """Everything one (state, dialog, run) produced."""

    state_id: str
    dialog_id: str
    run: int
    thread_id: str
    turns: list[TurnDiagnosis] = field(default_factory=list)
    error: str = ""

    def payload(self) -> dict[str, object]:
        return {
            "_synthetic": True,
            "source": "agent_p7_diagnosis",
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "state_id": self.state_id,
            "dialog_id": self.dialog_id,
            "run": self.run,
            "thread_id": self.thread_id,
            "error": self.error or None,
            "turns": [turn.as_dict() for turn in self.turns],
        }


async def run_dialog(
    *,
    service: IntentService,
    graph: Any,
    state: P7State,
    dialog: P7Dialog,
    run: int,
    attachment_id: UUID | None,
    tool_recorder: Any,
    read_state: Any,
    turn_runner: Any,
    hop_capture_cls: Any,
) -> DialogRun:
    """Run one dialog in one state and measure every turn.

    ``read_state`` / ``turn_runner`` / ``hop_capture_cls`` are injected so this module
    owns the state matrix while the scenario scripts own the process wiring.
    ``tool_recorder`` is the stub MCP registry (``reset_calls`` / ``tool_names_called``).
    """
    import logging

    thread_id = f"p7-{state.state_id}-{dialog.dialog_id}-r{run}-{uuid4().hex[:8]}"
    capture = hop_capture_cls()
    root = logging.getLogger()
    root.addHandler(capture)
    result = DialogRun(state_id=state.state_id, dialog_id=dialog.dialog_id, run=run, thread_id=thread_id)
    try:
        # (text, attach_this_turn, phase) — the client can only attach a file to a
        # message, so "file already in thread" is reproduced by a real warmup turn.
        plan: list[tuple[str, bool, str]] = []
        if state.attach_mode == "warmup":
            plan.append((WARMUP_ATTACH_TEXT, True, "warmup"))
        if state.source_pick:
            plan.append((srcsel_resume(state.source_pick), False, "pick"))
        for index, text in enumerate(dialog.turns):
            attach = state.attach_mode == "first_turn" and index == 0
            plan.append((text, attach, "dialog"))
        for index, (text, attach, phase) in enumerate(plan, start=1):
            attach_ids = (attachment_id,) if attach and attachment_id is not None else None
            tool_recorder.reset_calls()
            task_id = f"{state.state_id}-{dialog.dialog_id}-r{run}-t{index}"
            try:
                observation = await turn_runner(
                    service,
                    text=text,
                    thread_id=thread_id,
                    task_id=task_id,
                    user_id=P7_ME.user_id,
                    org_id=P7_ME.org_id,
                    capture=capture,
                    scenario_id=f"{state.state_id}:{dialog.dialog_id}",
                    turn_index=index,
                    attachment_ids=attach_ids,
                    composer_mode=cast("Any", state.composer_mode),
                )
            except Exception as exc:  # noqa: BLE001 — a failed turn is a measurement
                result.error = f"{type(exc).__name__}: {exc}"
                break
            values = await read_state(graph, thread_id=thread_id, task_id=task_id)
            hops = observation.hops
            result.turns.append(
                diagnose_turn(
                    values,
                    state_id=state.state_id,
                    dialog_id=dialog.dialog_id,
                    run=run,
                    turn=index,
                    user_text=text,
                    answer_text=observation.answer_text,
                    tools=tool_recorder.tool_names_called(),
                    llm_calls=hops.llm_calls if hops is not None else 0,
                    token_total=hops.token_total if hops is not None else 0,
                    phase=phase,
                    error=observation.error,
                )
            )
    finally:
        root.removeHandler(capture)
    return result


__all__ = [
    "CONTRACT_FILENAME",
    "LEAK_TOKENS",
    "P7_DIALOGS",
    "P7_ME",
    "P7_STATES",
    "DialogRun",
    "P7Dialog",
    "P7Fixtures",
    "P7State",
    "TurnDiagnosis",
    "build_fixtures",
    "diagnose_turn",
    "dialog_by_id",
    "leak_tokens",
    "profile_seed",
    "run_dialog",
    "srcsel_resume",
    "state_by_id",
]
