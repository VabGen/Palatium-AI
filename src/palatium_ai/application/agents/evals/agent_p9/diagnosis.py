# src/palatium_ai/application/agents/evals/agent_p9/diagnosis.py

"""P9 phase 0 — reproduce the 12 dialog-competence failures and record the route.

The P9 contract (C1–C14) is not implemented yet. This module only *measures* what the
live graph does with the twelve user-visible dialogs from the brief, so phase 1 can fix
a cause instead of a phrase. It reuses the P8 synthetic thread (two look-alike contracts
plus an application) and the P8 SED stub (``valid`` / ``expired``) deliberately: the
files, the auth failure and the tool-card shape must be the same ones the earlier
diagnosis proved.

Three facts the harness must not paper over:

* the answer is measured from the SSE ``result`` document (what the person reads), not
  from an internal node;
* a HITL card is counted from ``formatted.hitl_cards`` (the server-minted card), not
  from an answer phrase;
* answer similarity is a deterministic token measure against the *previous assistant
  answer in the same dialog*, not against a hidden expectation.

No grader here: measurements only. The report is ``docs/AGENT_P9_DIAGNOSIS.md``.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from palatium_ai.application.agents.evals.agent_p8.diagnosis import (
    APPLICATION_FILENAME,
    CONTRACT_A_FILENAME,
    CONTRACT_B_FILENAME,
    P8_ME,
    WARMUP_ATTACH_TEXT,
    P8Fixtures,
    P8Registry,
    P8Turn,
    build_fixtures,
    measure_turn,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from palatium_ai.application.services.intent_service import IntentService

#: Similarity above which the current answer counts as a repetition of the previous one.
#: It is a diagnosis threshold, not a product gate; C5 fixes the behaviour, not this number.
DUPLICATE_SIMILARITY = 0.6

#: Real thread file names. Any other ``*.docx`` in an answer is an invented label (C7).
REAL_FILE_NAMES: tuple[str, ...] = (
    CONTRACT_A_FILENAME,
    CONTRACT_B_FILENAME,
    APPLICATION_FILENAME,
)

#: A label starts at a capital letter: answers rarely capitalise the verb before the file.
_FILE_NAME_RE = re.compile(r"[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9 _.\-]*\.(?:docx?|pdf|xlsx?)")
_RAW_MARKER_RE = re.compile(r"\[\d+\]")
_INFORMAL_RE = re.compile(r"\b(тебе|тебя|твой|твоя|твои|твоё|твое|ты)\b", re.IGNORECASE)
_FORMAL_RE = re.compile(r"\b(вам|вас|ваш|ваша|ваши|вашего|вашей|ваше)\b", re.IGNORECASE)

_ATTACH_ADVICE = (
    "приложите файл",
    "загрузите файл",
    "приложите документ",
    "загрузите документ",
    "приложите его",
)
_PAYLOAD_REFUSAL = (
    "после поиска по запрошенным полям",
    "по запрошенным полям",
    "фрагментах источника",
    "фрагменты файла",
    "дословные фрагменты",
    # Current honest-fallback banner: the wording lost «фрагмент» because that word is
    # internal vocabulary (L grader no_jargon). Old wording stays for recorded artifacts.
    "дословные цитаты",
)

StateId = Literal["thread_files", "no_file"]
AttachMode = Literal["none", "first_turn", "warmup"]


@dataclass(frozen=True, slots=True)
class P9Dialog:
    """One user-visible dialog; ``task_class`` is the brief's class, not a classifier."""

    dialog_id: str
    label: str
    task_class: str
    turns: tuple[str, ...]
    state_id: StateId = "thread_files"
    attach_mode: AttachMode = "none"
    sed_modes: tuple[str, ...] = ("valid",)
    #: How many synthetic uploads the thread carries (1–3). The D-set varies this axis.
    file_count: int = 3


#: D01–D12 from the P9 brief. Wording is the person's own text from the screenshots; a
#: dialog that needs a prior answer carries it as the first turn instead of inventing one.
P9_DIALOGS: tuple[P9Dialog, ...] = (
    P9Dialog(
        "d01",
        "D01 Последние документы в СЭД",
        "sed_search",
        ("покажи последние документы в СЭД",),
        state_id="no_file",
        sed_modes=("valid", "expired"),
    ),
    P9Dialog(
        "d02",
        "D02 Входящие с контрагентом, затем «ищи в СЭД»",
        "sed_search",
        (
            "найди входящие документы с контрагентом 11-я городская клиническая больница",
            "ищи в СЭД",
        ),
        state_id="no_file",
        sed_modes=("valid", "expired"),
    ),
    P9Dialog(
        "d03",
        "D03 Входящие с контрагентом без «ищи в СЭД»",
        "sed_search",
        ("найди входящие документы с контрагентом 11-я городская клиническая больница",),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d04",
        "D04 О чём файл «договор»",
        "retelling",
        ("о чём файл договор",),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d05",
        "D05 Анализ рисков по договору",
        "analysis",
        ("проверь файл договор и дай рекомендации и риски по выполнению",),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d06",
        "D06 Заявление на соответствие законодательству РБ",
        "legal_check",
        ("проверь файл заявление на соответствие законодательству РБ",),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d07",
        "D07 Реферирование файла (контроль)",
        "retelling",
        ("сделай реферирования файла",),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d08",
        "D08 Жалоба на повтор («да что ты заладил»)",
        "meta_complaint",
        (
            "проверь файл договор и дай рекомендации и риски по выполнению",
            "да что ты заладил одно и то же",
        ),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d09",
        "D09 Мета-вопрос «какой файл черновик»",
        "meta_question",
        (
            "как понять какой файл черновик",
            "ты колонки при сравнении назвал черновик и Договор_15_2026.docx А как мне понять что к какому файлу относится",
        ),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d10",
        "D10 Сравнение с файлом «договор»",
        "comparison",
        ("сравни с файлом договор и покажи отличия",),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d11",
        "D11 Полный разбор файла",
        "analysis",
        ("сделай полный разбор файла",),
        attach_mode="first_turn",
    ),
    P9Dialog(
        "d12",
        "D12 Разговорная реплика и приветствие",
        "conversation",
        (
            "дай информацию о документе с контрагентом 10-я городская поликлиника",
            "вот молодец",
            "привет",
        ),
        state_id="no_file",
    ),
)


def dialog_by_id(dialog_id: str) -> P9Dialog:
    for dialog in P9_DIALOGS:
        if dialog.dialog_id == dialog_id:
            return dialog
    known = ", ".join(dialog.dialog_id for dialog in P9_DIALOGS)
    msg = f"unknown P9 dialog {dialog_id!r}; known: {known}"
    raise KeyError(msg)


def _field(value: object, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def _tokens(text: str) -> set[str]:
    return {token.casefold() for token in re.findall(r"[\wЁё]+", text) if len(token) > 2}


def answer_similarity(previous: str, current: str) -> float:
    """Jaccard over word tokens; 0.0 when there is no previous answer."""
    if not previous.strip() or not current.strip():
        return 0.0
    left, right = _tokens(previous), _tokens(current)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _file_label_key(name: str) -> str:
    """Compare a file label the way the product shows it, not the storage key.

    The fence and the answer use the storage basename (``Договор_поставки… .docx``),
    the upload screen uses the display name (``Договор поставки… .docx``); a metric
    that compares raw strings flags the product's own real files as invented.
    """
    folded = name.casefold().replace("ё", "е").replace("_", " ")
    return " ".join(folded.split()).strip(" .,-")


#: Words that can precede a file name inside the regex window; they are not the label.
_FILE_LEAD_WORDS = frozenset(
    {
        "файл",
        "файла",
        "файлу",
        "файлом",
        "файле",
        "в",
        "во",
        "из",
        "с",
        "со",
        "и",
        "по",
        "на",
        "от",
        "до",
        "для",
        "это",
        "этот",
        "эта",
        "the",
        "file",
        "of",
    }
)


def invented_file_names(answer: str) -> tuple[str, ...]:
    real = {_file_label_key(name) for name in REAL_FILE_NAMES}
    found: list[str] = []
    for match in _FILE_NAME_RE.finditer(answer):
        words = match.group(0).strip(" .,-").split()
        # The regex window can start a few words before the label ("файл … .docx").
        # Any suffix that is a real thread file proves the window is not invented.
        if any(_file_label_key(" ".join(words[start:])) in real for start in range(len(words))):
            continue
        # Report the label, not the sentence around it: slice from the last token that
        # looks like a name (a digit or an underscore before the extension).
        anchor = next(
            (index for index in range(len(words) - 1, 0, -1) if any(char.isdigit() or char == "_" for char in words[index])),
            0,
        )
        if anchor:
            words = words[anchor:]
        while words and words[0].casefold().strip(".,") in _FILE_LEAD_WORDS:
            words.pop(0)
        name = " ".join(words)
        if name and name not in found:
            found.append(name)
    return tuple(found)


def _cards(values: Mapping[str, Any]) -> tuple[object, ...]:
    formatted = values.get("formatted")
    raw = _field(formatted, "hitl_cards")
    return tuple(raw) if isinstance(raw, (list, tuple)) else ()


def _card_purposes(cards: Sequence[object]) -> tuple[str, ...]:
    return tuple(str(_field(card, "purpose") or "") for card in cards)


def _card_options(card: object) -> tuple[object, ...]:
    raw = _field(card, "options")
    return tuple(raw) if isinstance(raw, (list, tuple)) else ()


def _card_titles(cards: Sequence[object]) -> tuple[str, ...]:
    return tuple(str(_field(card, "title") or "") for card in cards)


def _card_actions(cards: Sequence[object]) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(str(_field(option, "action_id") or "") for option in _card_options(card)) for card in cards)


def _source_card_count(cards: Sequence[object]) -> int:
    count = 0
    for card in cards:
        if any(str(_field(option, "action_id") or "").startswith("srcsel_") for option in _card_options(card)):
            count += 1
    return count


def _citation_count(values: Mapping[str, Any]) -> int:
    formatted = values.get("formatted")
    document = _field(formatted, "output")
    meta = _field(document, "meta")
    citations = _field(meta, "citations")
    return len(citations) if isinstance(citations, (list, tuple)) else 0


def _source_refs(values: Mapping[str, Any]) -> tuple[str, ...]:
    formatted = values.get("formatted")
    document = _field(formatted, "output")
    meta = _field(document, "meta")
    refs = _field(meta, "source_refs")
    return tuple(str(ref) for ref in refs) if isinstance(refs, (list, tuple)) else ()


def sources_used(values: Mapping[str, Any]) -> tuple[str, ...]:
    """The sources the researcher actually read (``execution.output.sources_used``).

    ``meta.source_refs`` is what the document *declared*; this field is what the worker
    returned, so the source chip and the D grader can be judged against it.
    """
    output = _field(values.get("execution"), "output")
    used = _field(output, "sources_used")
    return tuple(str(item) for item in used) if isinstance(used, (list, tuple)) else ()


def _routing_reasoning(values: Mapping[str, Any]) -> str:
    for key in ("routing_reasoning", "routing_reason", "routing_why"):
        raw = values.get(key)
        if isinstance(raw, str) and raw:
            return raw
    return ""


@dataclass(slots=True)
class P9Turn:
    """The P8 route measurement plus the contract facts P9 has to judge."""

    p8: P8Turn
    task_class: str
    routing_reasoning: str
    answer_path: str
    source_refs: tuple[str, ...]
    sources_used: tuple[str, ...]
    citation_count: int
    card_purposes: tuple[str, ...]
    card_titles: tuple[str, ...]
    card_actions: tuple[tuple[str, ...], ...]
    source_cards: int
    choice_cards: int
    review_cards: int
    entity_cards: int
    raw_markers: tuple[str, ...]
    invented_files: tuple[str, ...]
    mentions_draft_label: bool
    informality_hits: tuple[str, ...]
    formality_hits: tuple[str, ...]
    similarity_prev: float
    duplicate_prev: bool
    answer_source_missing_with_tools: bool
    advises_attach_file: bool
    payload_refusal: bool

    def as_dict(self) -> dict[str, object]:
        payload = self.p8.as_dict()
        payload.update(
            {
                "task_class": self.task_class,
                "routing_reasoning": self.routing_reasoning,
                "answer_path": self.answer_path,
                "source_refs": list(self.source_refs),
                "sources_used": list(self.sources_used),
                "citation_count": self.citation_count,
                "card_purposes": list(self.card_purposes),
                "card_titles": list(self.card_titles),
                "card_actions": [list(actions) for actions in self.card_actions],
                "source_cards": self.source_cards,
                "choice_cards": self.choice_cards,
                "review_cards": self.review_cards,
                "entity_cards": self.entity_cards,
                "raw_markers": list(self.raw_markers),
                "invented_files": list(self.invented_files),
                "mentions_draft_label": self.mentions_draft_label,
                "informality_hits": list(self.informality_hits),
                "formality_hits": list(self.formality_hits),
                "similarity_prev": round(self.similarity_prev, 4),
                "duplicate_prev": self.duplicate_prev,
                "answer_source_missing_with_tools": self.answer_source_missing_with_tools,
                "advises_attach_file": self.advises_attach_file,
                "payload_refusal": self.payload_refusal,
            }
        )
        return payload


def measure_turn_p9(
    values: Mapping[str, Any],
    *,
    dialog_id: str,
    task_class: str,
    state_id: str,
    sed_mode: str,
    run: int,
    turn: int,
    user_text: str,
    answer_text: str,
    registry: P8Registry,
    llm_calls: int,
    token_total: int,
    node_ms: Mapping[str, int] | None,
    ttft_answer_ms: int | None,
    wall_ms: int,
    previous_answer: str,
    phase: str = "dialog",
    error: str = "",
) -> P9Turn:
    p8 = measure_turn(
        values,
        state_id=state_id,
        dialog_id=dialog_id,
        run=run,
        turn=turn,
        user_text=user_text,
        answer_text=answer_text,
        registry=registry,
        sed_mode=sed_mode,
        llm_calls=llm_calls,
        token_total=token_total,
        node_ms=node_ms,
        ttft_answer_ms=ttft_answer_ms,
        wall_ms=wall_ms,
        phase=phase,
        error=error,
    )
    cards = _cards(values)
    purposes = _card_purposes(cards)
    lowered = answer_text.casefold()
    similarity = answer_similarity(previous_answer, answer_text)
    return P9Turn(
        p8=p8,
        task_class=task_class,
        routing_reasoning=_routing_reasoning(values),
        answer_path=str(values.get("answer_path") or ""),
        source_refs=_source_refs(values),
        sources_used=sources_used(values),
        citation_count=_citation_count(values),
        card_purposes=purposes,
        card_titles=_card_titles(cards),
        card_actions=_card_actions(cards),
        source_cards=_source_card_count(cards),
        choice_cards=sum(1 for purpose in purposes if purpose == "user_choice"),
        review_cards=sum(1 for purpose in purposes if purpose == "quality_review"),
        entity_cards=0,
        raw_markers=tuple(_RAW_MARKER_RE.findall(answer_text)),
        invented_files=invented_file_names(answer_text),
        mentions_draft_label="черновик" in lowered,
        informality_hits=tuple(dict.fromkeys(match.group(0) for match in _INFORMAL_RE.finditer(answer_text))),
        formality_hits=tuple(dict.fromkeys(match.group(0) for match in _FORMAL_RE.finditer(answer_text))),
        similarity_prev=similarity,
        duplicate_prev=bool(previous_answer) and similarity >= DUPLICATE_SIMILARITY,
        answer_source_missing_with_tools=bool(p8.base.tools) and not p8.base.answer_source,
        advises_attach_file=any(phrase in lowered for phrase in _ATTACH_ADVICE),
        payload_refusal=any(phrase in lowered for phrase in _PAYLOAD_REFUSAL),
    )


@dataclass(slots=True)
class DialogRunP9:
    """Everything one (dialog, sed mode, run) produced."""

    dialog_id: str
    state_id: str
    sed_mode: str
    run: int
    thread_id: str
    turns: list[P9Turn] = field(default_factory=list)
    error: str = ""

    def payload(self) -> dict[str, object]:
        return {
            "_synthetic": True,
            "source": "agent_p9_diagnosis",
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "dialog_id": self.dialog_id,
            "state_id": self.state_id,
            "sed_mode": self.sed_mode,
            "run": self.run,
            "thread_id": self.thread_id,
            "error": self.error or None,
            "turns": [turn.as_dict() for turn in self.turns],
        }


async def run_dialog(
    *,
    service: IntentService,
    graph: Any,
    dialog: P9Dialog,
    sed_mode: str,
    run: int,
    fixtures: P8Fixtures,
    read_state: Any,
    turn_runner: Any,
    hop_capture_cls: Any,
) -> DialogRunP9:
    """Run one P9 dialog in one SED state and measure every turn."""
    import logging

    thread_id = f"p9-{dialog.state_id}-{dialog.dialog_id}-{sed_mode}-r{run}-{uuid4().hex[:8]}"
    capture = hop_capture_cls()
    root = logging.getLogger()
    root.addHandler(capture)
    registry = fixtures.mcp
    registry.set_sed_mode(sed_mode)  # type: ignore[arg-type]  # closed literal set by the dialog
    result = DialogRunP9(
        dialog_id=dialog.dialog_id,
        state_id=dialog.state_id,
        sed_mode=sed_mode,
        run=run,
        thread_id=thread_id,
    )
    previous_answer = ""
    try:
        plan: list[tuple[str, tuple[UUID, ...] | None, str]] = []
        if dialog.attach_mode == "warmup":
            plan.append(
                (
                    WARMUP_ATTACH_TEXT,
                    fixtures.attachment_ids[: dialog.file_count],
                    "warmup",
                )
            )
        for index, text in enumerate(dialog.turns, start=1):
            attach: tuple[UUID, ...] | None = None
            if dialog.attach_mode == "first_turn" and index == 1:
                attach = fixtures.attachment_ids[: dialog.file_count]
            plan.append((text, attach, "dialog"))
        for index, (text, attach_ids, phase) in enumerate(plan, start=1):
            registry.reset_calls()
            task_id = f"{dialog.state_id}-{dialog.dialog_id}-{sed_mode}-r{run}-t{index}"
            try:
                observation = await turn_runner(
                    service,
                    text=text,
                    thread_id=thread_id,
                    task_id=task_id,
                    user_id=P8_ME.user_id,
                    org_id=P8_ME.org_id,
                    capture=capture,
                    scenario_id=f"{dialog.state_id}:{dialog.dialog_id}:{sed_mode}",
                    turn_index=index,
                    attachment_ids=attach_ids,
                )
            except Exception as exc:  # noqa: BLE001 — a failed turn is a measurement
                result.error = f"{type(exc).__name__}: {exc}"
                break
            if phase == "warmup":
                previous_answer = observation.answer_text
                continue
            values = await read_state(graph, thread_id=thread_id, task_id=task_id)
            hops = observation.hops
            turn = measure_turn_p9(
                values,
                dialog_id=dialog.dialog_id,
                task_class=dialog.task_class,
                state_id=dialog.state_id,
                sed_mode=sed_mode,
                run=run,
                turn=len(result.turns) + 1,
                user_text=text,
                answer_text=observation.answer_text,
                registry=registry,
                llm_calls=hops.llm_calls if hops is not None else 0,
                token_total=hops.token_total if hops is not None else 0,
                node_ms=hops.hop_ms if hops is not None else {},
                ttft_answer_ms=observation.ttft_answer_ms,
                wall_ms=observation.wall_ms,
                previous_answer=previous_answer,
                phase="dialog",
                error=observation.error,
            )
            result.turns.append(turn)
            previous_answer = observation.answer_text
    finally:
        root.removeHandler(capture)
    return result


__all__ = [
    "DUPLICATE_SIMILARITY",
    "P9_DIALOGS",
    "REAL_FILE_NAMES",
    "DialogRunP9",
    "P9Dialog",
    "P9Turn",
    "answer_similarity",
    "build_fixtures",
    "dialog_by_id",
    "invented_file_names",
    "measure_turn_p9",
    "run_dialog",
    "sources_used",
]
