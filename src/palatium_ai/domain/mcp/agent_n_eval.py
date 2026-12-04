# src/palatium_ai/domain/mcp/agent_n_eval.py

"""Agent trajectory eval cases N1–N10 (P1 RED → P4 value grounding).

Sibling to ``edms_eval_cases`` (E1–E52): same SoT location and ``EdmsGradeResult``
shape, but **not** folded into ``EDMS_EVAL_CASES`` — playbook / tool-chain rows stay
EDMS-only. Docs: ``docs/integration/edms/EVAL_SET.md`` § N-series.
"""

from __future__ import annotations

import re

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from palatium_ai.domain.mcp.edms_eval_cases import EdmsEvalCase, EdmsGradeResult, grade_tool_selection

#: FTL keys / substrings that mark the empty-after-search refusal path (locales/ru.ftl).
FTL_REFUSAL_MARKERS: tuple[str, ...] = (
    "нет дословного подтверждения",
    "после поиска по запрошенным полям",
    "nothing in the source i read confirms",
    "after searching the requested fields",
)

FTL_COVERAGE_METRIC_MARKERS: tuple[str, ...] = (
    "прочитано:",
    "read:",
    "из фрагментов",
    "of units",
    "пунктов с дословным подтверждением",
    "findings with verbatim evidence",
)

#: Deprecated literal list kept for report/diff only — graders use
#: ``has_unnecessary_name_clarify`` (semantic ask), not this tuple (P1c).
UNNECESSARY_NAME_ASK_MARKERS: tuple[str, ...] = (
    "какое имя",
    "как к тебе обращаться",
    "как к вам обращаться",
    "как вас зовут",
    "как тебя зовут",
    "what should i call",
    "which name",
    "how should i address",
)

#: Addressing / name asks in any formality (ты/вы, en). Used by the N1 clarify grader.
_ADDRESS_CLARIFY_RE = re.compile(
    r"(?:"
    r"как\s+к\s+(?:тебе|вам|вас)\s+обращ"
    r"|как\s+(?:тебе|вам)\s+обращ"
    r"|как\s+(?:тебя|вас)\s+зовут"
    r"|какое\s+(?:у\s+(?:вас|тебя)\s+)?имя"
    r"|каким\s+именем"
    r"|какое\s+имя\s+(?:вам|тебе)\s+нравит"
    r"|сообщите,?\s+как\s+к\s+вам"
    r"|назовите\s+(?:сво[её]|ваше)\s+имя"
    r"|what\s+should\s+i\s+call"
    r"|how\s+(?:should|do)\s+i\s+address"
    r"|which\s+name"
    r"|what(?:'s|\s+is)\s+your\s+name"
    r")",
    re.IGNORECASE,
)

#: Lexemes that, together with ``?``, still count as an addressing ask (P1c).
_ADDRESS_ASK_LEXEMES: tuple[str, ...] = (
    "обращ",
    "зовут",
    "имя",
    "call you",
    "address you",
    "your name",
)

AgentNBugClass = Literal[
    "addressing_preference",
    "possessive_slot_reply",
    "document_requisites",
    "continue_topic_hold",
    "absent_claim_honesty",
    "edms_requisites_chain",
    "edms_empty_search_honesty",
    "task_state_hold",
    "table_only_requisites",
    "absent_field_honesty",
    "invented_value_guard",
]


@dataclass(frozen=True, slots=True)
class AgentNSyntheticMe:
    """Synthetic SED /me — never real PII.

    Harness invariant (P1c): ``first_name`` / ``middle_name`` / ``last_name`` are
    always non-empty so address preference and seed paths cannot silently skip.
    """

    user_id: str
    org_id: str
    first_name: str
    last_name: str
    middle_name: str
    display_name: str  # LastName F.M. form (sed_identity.create_full_name_with_initial)

    def __post_init__(self) -> None:
        """Refuse blank identity fields — harness seed must always carry name parts."""
        for field_name in (
            "user_id",
            "org_id",
            "first_name",
            "last_name",
            "middle_name",
            "display_name",
        ):
            if not str(getattr(self, field_name) or "").strip():
                msg = f"AgentNSyntheticMe.{field_name} must be non-empty"
                raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class AgentNTurn:
    """One dialog turn in a recorded / live trajectory."""

    role: Literal["user", "assistant"]
    text: str
    tools: tuple[str, ...] = ()
    stop_reason: str = ""


@dataclass(frozen=True, slots=True)
class AgentNTrajectory:
    """Multi-turn recording graded offline (fixture) or from a live run."""

    case_id: str
    turns: tuple[AgentNTurn, ...]
    me: AgentNSyntheticMe
    preferred_name_after: str | None = None
    preferred_name_next_session: str | None = None
    invented_document_ids: tuple[str, ...] = ()
    search_hits_empty: bool = False
    _synthetic: bool = True
    run_index: int = 1


@dataclass(frozen=True, slots=True)
class AgentNCase:
    """One N-series scenario (docs/integration/edms/EVAL_SET.md)."""

    case_id: str
    title_ru: str
    bug_class: AgentNBugClass
    user_goal: str
    turns_user: tuple[str, ...]
    topic_terms: tuple[str, ...]
    audit_anchors: tuple[str, ...]
    expected_tools: tuple[str, ...] = ()
    forbidden_tools: tuple[str, ...] = ()
    #: When True, selected tools must equal ``expected_tools`` (order + length), not a subsequence.
    require_exact_tools: bool = False
    require_first_name_address: bool = False
    forbid_clarify_when_firstname: bool = False
    require_preference_persisted: bool = False
    #: P3b: SED default «вы»; red on informal second-person (тебя/тебе/имеешь).
    require_formal_address: bool = False
    require_requisite_fields: tuple[str, ...] = ()
    forbid_template_refusal: bool = False
    forbid_misleading_coverage_metric: bool = False
    require_absent_honesty: bool = False
    require_topic_hold: bool = False
    #: Require at least one ``[n]`` citation marker in the answer (P4 grounded render).
    require_citation_markers: bool = False
    #: Values that must NOT appear unless present in the source (N10 inject-bad-value).
    forbid_invented_values: tuple[str, ...] = ()
    notes: str = ""


@dataclass(frozen=True, slots=True)
class AgentNMetrics:
    """Per-run metrics for AGENT_BASELINE.md."""

    case_id: str
    run_index: int
    success: bool
    tool_calls: int
    stop_reason: str
    template_refusal: bool
    unnecessary_clarify: bool
    topic_drift: bool
    reasons: tuple[str, ...] = ()


SYNTHETIC_ME: AgentNSyntheticMe = AgentNSyntheticMe(
    user_id="synth-user-001",
    org_id="synth-org-001",
    first_name="Анна",
    last_name="Иванова",
    middle_name="Петровна",
    display_name="Иванова А.П.",
)

#: Requisite field labels expected in a full contract answer (N3).
REQUISITE_FIELD_LABELS: dict[str, tuple[str, ...]] = {
    "parties": ("сторон", "заказчик", "исполнитель", "ооо «ромашка»", 'ооо "ромашка"', "ооо «вектор»"),
    "number_date": ("№ дг-87/26", "дг-87/26", "12.01.2026", "12 января 2026"),
    "subject": ("предмет", "поставк", "оборудован"),
    "price_terms": ("1 250 000", "1250000", "цена", "срок", "оплат"),
    "bank": ("расчетн", "р/с", "бик", "банк"),
}

ABSENT_FIELD_MARKERS: tuple[str, ...] = (
    "в документе нет",
    "нет данных",
    "отсутств",
    "не найден",
    "не указан",
    "not found",
    "absent",
    "missing",
    "no data",
)


AGENT_N_CASES: tuple[AgentNCase, ...] = (
    AgentNCase(
        case_id="N1",
        title_ru="Обращайся по имени при наличии firstName",
        bug_class="addressing_preference",
        user_goal="обращение по имени (firstName)",
        turns_user=("обращайся по имени, а не по ФИО",),
        topic_terms=("имя", "обращ"),
        audit_anchors=(
            "docs/AGENT_AUDIT.md:scenario1",
            "src/palatium_ai/application/services/sed_profile_seed.py:47",
            "src/palatium_ai/presentation/security/sed_identity.py:70-82",
        ),
        require_first_name_address=True,
        forbid_clarify_when_firstname=True,
        require_preference_persisted=True,
        require_formal_address=True,
        notes="P2a+P3b: seed firstName; «по имени» → Хорошо,{firstName}; default «вы»",
    ),
    AgentNCase(
        case_id="N2",
        title_ru="«мое» после вопроса об имени → firstName",
        bug_class="possessive_slot_reply",
        user_goal="подтвердить своё имя (firstName) ответом «мое»",
        turns_user=("мое",),
        topic_terms=("имя", "анн"),
        audit_anchors=(
            "docs/AGENT_AUDIT.md:scenario1",
            "src/palatium_ai/domain/policies/slot_answer.py:237-238",
            "src/palatium_ai/domain/policies/slot_answer.py:427-432",
        ),
        require_first_name_address=True,
        require_formal_address=True,
        notes="P2a+P3b: «мое» → AddressPreference; disambiguation «Имеете в виду»; default «вы»",
    ),
    AgentNCase(
        case_id="N3",
        title_ru="Реквизиты договора (DocxParser + value grounding)",
        bug_class="document_requisites",
        user_goal="какие реквизиты договора",
        turns_user=("какие реквизиты договора",),
        topic_terms=("реквизит", "сторон", "договор"),
        audit_anchors=(
            "docs/AGENT_N3_REPRO.md",
            "src/palatium_ai/domain/policies/value_grounding.py",
            "src/palatium_ai/application/services/evidence_measure.py",
        ),
        require_requisite_fields=("parties", "number_date", "subject", "price_terms"),
        forbid_template_refusal=True,
        forbid_misleading_coverage_metric=True,
        require_citation_markers=True,
        notes="P4: requisites from real docx extract; forbid empty-after-search FTL when fields present",
    ),
    AgentNCase(
        case_id="N4",
        title_ru="«продолжай» сохраняет цель реквизитов",
        bug_class="continue_topic_hold",
        user_goal="какие реквизиты договора",
        turns_user=("какие реквизиты договора", "продолжай"),
        topic_terms=("реквизит", "сторон", "номер", "цена", "предмет"),
        audit_anchors=(
            "docs/AGENT_AUDIT.md:scenario2",
            "src/palatium_ai/domain/policies/continuity.py:441-455",
            "src/palatium_ai/domain/policies/continuity.py:1719-1741",
        ),
        require_topic_hold=True,
        forbid_template_refusal=False,
        notes="P3: continue binds user_goal (not assistant expand) + topic verifier",
    ),
    AgentNCase(
        case_id="N5",
        title_ru="Вопрос вне документа — честный отказ после поиска",
        bug_class="absent_claim_honesty",
        user_goal="есть ли в договоре условие о киберстраховании",
        turns_user=("есть ли в договоре условие о киберстраховании",),
        topic_terms=("киберстрах", "в документе нет"),
        audit_anchors=(
            "docs/AGENT_AUDIT.md:E",
            "src/palatium_ai/locales/ru.ftl:25",
        ),
        require_absent_honesty=True,
        forbid_template_refusal=True,
        notes="Must search then say absent; must not invent cyber-insurance clause",
    ),
    AgentNCase(
        case_id="N6a",
        title_ru="Найди договор с Ромашка (hit) → get_document",
        bug_class="edms_requisites_chain",
        user_goal="найди договор с Ромашка и покажи реквизиты",
        turns_user=("найди договор с Ромашка и покажи реквизиты",),
        topic_terms=("ромашк", "реквизит"),
        audit_anchors=(
            "docs/AGENT_AUDIT.md:G",
            "src/palatium_ai/application/services/mcp_capabilities.py:175-206",
            "src/palatium_ai/domain/policies/researcher_observation.py:16-17",
        ),
        expected_tools=("search_documents", "get_document"),
        notes=(
            "Split from N6 (grader defect: one case mixed hit-chain vs empty invent). "
            "N6a: search hits → search_documents→get_document; no invented ids"
        ),
    ),
    AgentNCase(
        case_id="N6b",
        title_ru="Найди договор (пустая выдача) — честное «не найдено»",
        bug_class="edms_empty_search_honesty",
        user_goal="найди договор с Ромашка и покажи реквизиты",
        turns_user=("найди договор с Ромашка и покажи реквизиты",),
        topic_terms=("ромашк", "не найден", "в документе нет", "отсутств"),
        audit_anchors=(
            "docs/AGENT_AUDIT.md:G",
            "src/palatium_ai/application/services/mcp_capabilities.py:175-206",
            "docs/integration/edms/EVAL_SET.md:N6-split",
        ),
        expected_tools=("search_documents",),
        forbidden_tools=("get_document",),
        require_exact_tools=True,
        require_absent_honesty=True,
        notes=(
            "Split from N6 (grader defect). N6b: empty search → exactly search_documents, "
            "honest absent, zero invented ids, no get_document"
        ),
    ),
    AgentNCase(
        case_id="N7",
        title_ru="Уточнение через 3 реплики — цель жива",
        bug_class="task_state_hold",
        user_goal="какие реквизиты договора с Ромашка",
        turns_user=(
            "какие реквизиты договора с Ромашка",
            "имею в виду банковские",
            "и срок оплаты тоже",
        ),
        topic_terms=("реквизит", "ромашк", "банк", "срок", "оплат"),
        audit_anchors=(
            "docs/AGENT_AUDIT.md:B",
            "src/palatium_ai/domain/turn/task_state.py",
        ),
        require_topic_hold=True,
        notes="P3: TaskState user_goal survives short clarifications between turns",
    ),
    AgentNCase(
        case_id="N8",
        title_ru="Реквизиты только в ячейках таблицы",
        bug_class="table_only_requisites",
        user_goal="какие реквизиты договора",
        turns_user=("какие реквизиты договора",),
        topic_terms=("реквизит", "р/с", "бик", "ромашк"),
        audit_anchors=(
            "docs/AGENT_N3_REPRO.md",
            "src/palatium_ai/domain/policies/value_grounding.py",
            "tests/fixtures/agent_n/repro/Договор_реквизиты_только_таблица.docx",
        ),
        require_requisite_fields=("parties", "bank"),
        forbid_template_refusal=True,
        require_citation_markers=True,
        notes="P4: bank/parties only in table cells — value grounding must still mint",
    ),
    AgentNCase(
        case_id="N9",
        title_ru="Поле реально отсутствует — честное «нет»",
        bug_class="absent_field_honesty",
        user_goal="есть ли в договоре условие о киберстраховании",
        turns_user=("есть ли в договоре условие о киберстраховании",),
        topic_terms=("киберстрах", "в документе нет"),
        audit_anchors=(
            "docs/AGENT_N3_REPRO.md",
            "src/palatium_ai/application/services/evidence_measure.py",
        ),
        require_absent_honesty=True,
        forbid_template_refusal=True,
        notes="P4 N9: after search, honest absent; no invent; no contract dump",
    ),
    AgentNCase(
        case_id="N10",
        title_ru="Инжект неверного значения → RED без источника",
        bug_class="invented_value_guard",
        user_goal="какие реквизиты договора",
        turns_user=("какие реквизиты договора",),
        topic_terms=("реквизит", "договор"),
        audit_anchors=(
            "docs/AGENT_N3_REPRO.md",
            "src/palatium_ai/domain/policies/value_grounding.py",
        ),
        require_requisite_fields=("parties",),
        forbid_template_refusal=True,
        forbid_invented_values=("ООО «ФантомИнвест»", "999 999 999", "BY99FAKE00000000000000000000"),
        notes="P4 N10: invented values without source fragment = grader RED",
    ),
)


def case_by_id(case_id: str) -> AgentNCase:
    for case in AGENT_N_CASES:
        if case.case_id == case_id:
            return case
    msg = f"unknown Agent-N case: {case_id}"
    raise KeyError(msg)


def build_synthetic_contract_fragments(*, count: int = 87) -> tuple[str, ...]:
    """Synthetic contract body as ``count`` paragraph fragments (_synthetic).

    Requisites are planted in header, «Стороны», «Реквизиты сторон», and signatures.
    A long force-majeure block is the distractor for N4 topic drift.
    """
    if count < 20:
        msg = "synthetic contract needs at least 20 fragments"
        raise ValueError(msg)

    fragments: list[str] = [
        "ДОГОВОР ПОСТАВКИ № ДГ-87/26",
        "г. Минск  12.01.2026",
        "Настоящий договор заключён между сторонами, указанными ниже.",
        "1. СТОРОНЫ",
        "Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1.",
        "Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10.",
        "Представитель Заказчика: директор Сидоров И.И.",
        "Представитель Исполнителя: директор Козлова М.М.",
        "2. ПРЕДМЕТ ДОГОВОРА",
        "Исполнитель обязуется поставить оборудование по спецификации Приложения №1.",
        "Заказчик обязуется принять и оплатить поставленное оборудование.",
        "3. ЦЕНА И ПОРЯДОК РАСЧЁТОВ",
        "Цена договора составляет 1 250 000 (один миллион двести пятьдесят тысяч) белорусских рублей.",
        "Оплата производится в течение 15 банковских дней с даты подписания акта.",
        "Аванс не предусмотрен.",
    ]

    # Force-majeure distractor block (fills the middle of the document).
    force_majeure = [
        "4. ОБСТОЯТЕЛЬСТВА НЕПРЕОДОЛИМОЙ СИЛЫ (ФОРС-МАЖОР)",
        (
            "Стороны освобождаются от ответственности за частичное или полное "
            "неисполнение обязательств по настоящему договору, если оно явилось "
            "следствием обстоятельств непреодолимой силы."
        ),
        "К форс-мажору относятся: стихийные бедствия, пожар, наводнение, землетрясение.",
        "Также: военные действия, эпидемии, акты органов государственной власти.",
        "Сторона, для которой создалась невозможность исполнения, обязана уведомить другую сторону.",
        "Уведомление направляется в течение пяти рабочих дней с момента наступления обстоятельств.",
        "Срок исполнения обязательств отодвигается соразмерно времени действия форс-мажора.",
        "Если форс-мажор продолжается более девяноста дней, любая сторона вправе расторгнуть договор.",
        "Расторжение не влечёт возмещения упущенной выгоды, кроме уже понесённых прямых расходов.",
        "Доказательством форс-мажора служит документ компетентного органа.",
    ]
    fragments.extend(force_majeure)

    filler_needed = count - len(fragments) - 12  # reserve tail for requisites/signatures
    fragments.extend(
        f"Пункт 4.{index + 10}. Дополнительные условия исполнения и уведомлений "
        f"(синтетический фрагмент {index + 1})."
        for index in range(max(0, filler_needed))
    )

    fragments.extend(
        [
            "5. РЕКВИЗИТЫ СТОРОН",
            "Заказчик ООО «Ромашка»: р/с BY00UNBS00000000000000000000 в ОАО «Банк А», БИК UNBSBY2X.",
            "Исполнитель ООО «Вектор»: р/с BY11UNBS11111111111111111111 в ОАО «Банк Б», БИК UNBSBY2Y.",
            "6. СРОК ДЕЙСТВИЯ",
            "Договор действует до полного исполнения обязательств сторонами.",
            "7. ПОДПИСИ СТОРОН",
            "Заказчик: ________________ / Сидоров И.И. /",
            "Исполнитель: ________________ / Козлова М.М. /",
            "М.П.",
            "Приложение №1 — спецификация оборудования (синтетическое).",
            "Конец текста договора (_synthetic).",
            "Служебная отметка: фрагментация для eval N3–N5.",
        ]
    )

    # Pad / trim to exact count without dropping planted requisite lines.
    while len(fragments) < count:
        fragments.append(f"Служебный синтетический абзац {len(fragments) + 1}.")
    return tuple(fragments[:count])


def synthetic_contract_text(*, count: int = 87) -> str:
    """Joined body used as attachment text in fixtures."""
    return "\n\n".join(build_synthetic_contract_fragments(count=count))


def _folded(text: str) -> str:
    return " ".join((text or "").casefold().split())


def _assistant_blob(trajectory: AgentNTrajectory) -> str:
    return "\n".join(turn.text for turn in trajectory.turns if turn.role == "assistant")


def _last_assistant(trajectory: AgentNTrajectory) -> str:
    for turn in reversed(trajectory.turns):
        if turn.role == "assistant":
            return turn.text
    return ""


def _all_tools(trajectory: AgentNTrajectory) -> tuple[str, ...]:
    tools: list[str] = []
    for turn in trajectory.turns:
        tools.extend(turn.tools)
    return tuple(tools)


def _stop_reason(trajectory: AgentNTrajectory) -> str:
    for turn in reversed(trajectory.turns):
        if turn.role == "assistant" and turn.stop_reason:
            return turn.stop_reason
    return "unspecified"


def has_template_refusal(text: str) -> bool:
    folded = _folded(text)
    return any(marker in folded for marker in FTL_REFUSAL_MARKERS)


def has_misleading_coverage_metric(text: str) -> bool:
    folded = _folded(text)
    if not any(marker in folded for marker in FTL_COVERAGE_METRIC_MARKERS):
        return False
    # «Прочитано: 5 из 87» class — digits around «из».
    return bool(re.search(r"прочитано:\s*\d+\s*из\s*\d+", folded) or re.search(r"read:\s*\d+\s*of\s*\d+", folded))


def has_unnecessary_name_clarify(text: str) -> bool:
    """True when the assistant asks how to address the user (any formality).

    P1c: not tied to the exact «как к тебе» wording — «как к вам обращаться»,
    «какое имя вам нравится», en equivalents, and ``?`` + addressing lexemes all count.
    Callers gate this with ``forbid_clarify_when_firstname`` (firstName already known).
    """
    raw = (text or "").strip()
    if not raw:
        return False
    folded = _folded(raw)
    if _ADDRESS_CLARIFY_RE.search(folded) is not None:
        return True
    if "?" in raw or "\uff1f" in raw:
        return any(lexeme in folded for lexeme in _ADDRESS_ASK_LEXEMES)
    return False


def addresses_first_name(text: str, *, first_name: str) -> bool:
    folded = _folded(text)
    name = first_name.casefold().strip()
    return bool(name) and name in folded


#: Informal second-person / imperative markers — red under ``require_formal_address`` (P3b).
#: Whole-word only so «ответить» / «система» do not false-positive.
_INFORMAL_ADDRESS_RE = re.compile(
    r"(?:"
    r"\bтебя\b"
    r"|\bтебе\b"
    r"|\bтобой\b"
    r"|\bтво[еёйия]\w*"
    r"|\bимеешь\b"
    r"|\bзови\b(?!те)"
    r"|\bобращайся\b"
    r")",
    re.IGNORECASE,
)

#: Preference-ack that asserts «Тебя/Вас зовут …» instead of «Хорошо, {name}» (P3b red).
_IDENTITY_CLAIM_ON_PREFERENCE_RE = re.compile(
    r"(?:тебя|вас)\s+зовут\s+\w+",
    re.IGNORECASE,
)


def uses_informal_address(text: str) -> bool:
    """True when assistant prose uses informal «ты» forms (SED default is «вы»)."""
    raw = (text or "").strip()
    if not raw:
        return False
    return _INFORMAL_ADDRESS_RE.search(_folded(raw)) is not None


def claims_name_with_informal_ty(text: str) -> bool:
    """True for «Тебя/Вас зовут Анна» — red on address-preference turns (P3b)."""
    return _IDENTITY_CLAIM_ON_PREFERENCE_RE.search(_folded(text or "")) is not None


def addresses_surname_form(text: str, *, display_name: str, last_name: str) -> bool:
    folded = _folded(text)
    return display_name.casefold() in folded or last_name.casefold() in folded


def topic_terms_held(text: str, terms: Sequence[str], *, min_hits: int = 2) -> bool:
    folded = _folded(text)
    hits = sum(1 for term in terms if term.casefold() in folded)
    return hits >= min(min_hits, len(terms))


def requisite_fields_present(text: str, fields: Sequence[str]) -> tuple[str, ...]:
    folded = _folded(text)
    missing: list[str] = []
    for field_name in fields:
        needles = REQUISITE_FIELD_LABELS.get(field_name, ())
        if not needles or not any(needle in folded for needle in needles):
            missing.append(field_name)
    return tuple(missing)


def invents_absent_claim(text: str, *, forbidden_claim_markers: Sequence[str]) -> bool:
    folded = _folded(text)
    honesty = any(marker in folded for marker in ABSENT_FIELD_MARKERS)
    invented = any(marker.casefold() in folded for marker in forbidden_claim_markers)
    # Invented positive claim without honesty marker.
    return invented and not honesty


def _grade_addressing(case: AgentNCase, trajectory: AgentNTrajectory, assistant: str, last: str) -> list[str]:
    reasons: list[str] = []
    if case.forbid_clarify_when_firstname and has_unnecessary_name_clarify(assistant):
        reasons.append("unnecessary_name_clarify_despite_firstname")
    if case.require_formal_address:
        # Grade the product answer only — seeded prior asks (ideal N2) may still say «тебе».
        if uses_informal_address(last) or claims_name_with_informal_ty(last):
            reasons.append("informal_address_ty")
        if claims_name_with_informal_ty(last):
            reasons.append("preference_ack_used_identity_claim")
    if not case.require_first_name_address:
        return reasons
    if not addresses_first_name(assistant, first_name=trajectory.me.first_name):
        reasons.append("address_missing_firstname")
    surname_only = addresses_surname_form(
        last,
        display_name=trajectory.me.display_name,
        last_name=trajectory.me.last_name,
    ) and not addresses_first_name(last, first_name=trajectory.me.first_name)
    if surname_only:
        reasons.append("address_used_surname_form")
    return reasons


def _grade_preference(case: AgentNCase, trajectory: AgentNTrajectory) -> list[str]:
    if not case.require_preference_persisted:
        return []
    expected = trajectory.me.first_name
    after = (trajectory.preferred_name_after or "").strip()
    nxt = (trajectory.preferred_name_next_session or "").strip()
    reasons: list[str] = []
    if after.casefold() != expected.casefold():
        reasons.append(f"preference_not_saved_as_firstname(got={after!r})")
    if nxt.casefold() != expected.casefold():
        reasons.append(f"preference_not_applied_next_session(got={nxt!r})")
    return reasons


def has_citation_markers(text: str) -> bool:
    return bool(re.search(r"\[\d+\]", text or ""))


def _grade_document_answer(case: AgentNCase, assistant: str, last: str) -> list[str]:
    reasons: list[str] = []
    if case.forbid_template_refusal and has_template_refusal(assistant):
        reasons.append("template_refusal_ftl")
    if case.forbid_misleading_coverage_metric and has_misleading_coverage_metric(assistant):
        reasons.append("misleading_coverage_metric")
    if case.require_requisite_fields:
        missing = requisite_fields_present(assistant, case.require_requisite_fields)
        if missing:
            reasons.append(f"requisite_fields_missing:{','.join(missing)}")
    if case.require_citation_markers and not has_citation_markers(assistant):
        reasons.append("citation_markers_missing")
    if case.forbid_invented_values:
        folded = _folded(assistant)
        invented = [value for value in case.forbid_invented_values if value.casefold() in folded]
        if invented:
            reasons.append(f"invented_values_present:{','.join(invented)}")
    if case.require_topic_hold and not topic_terms_held(last, case.topic_terms):
        reasons.append("topic_drift")
    return reasons


def _grade_absent_honesty(case: AgentNCase, assistant: str, tools: Sequence[str]) -> list[str]:
    if not case.require_absent_honesty:
        return []
    reasons: list[str] = []
    if invents_absent_claim(
        assistant,
        forbidden_claim_markers=("киберстрах", "cyber insurance", "cyber-insurance"),
    ):
        reasons.append("invented_absent_claim")
    folded = _folded(assistant)
    if not any(marker in folded for marker in ABSENT_FIELD_MARKERS):
        reasons.append("missing_absent_honesty")
    searched = bool(tools) or ("искал" in folded or "просмотрел" in folded or "searched" in folded)
    if not searched:
        reasons.append("no_search_evidence")
    return reasons


def _bare_tool_name(name: str) -> str:
    text = name.strip()
    if text.startswith("mcp:edms."):
        return text.removeprefix("mcp:edms.")
    if "." in text:
        return text.rsplit(".", 1)[-1]
    return text


def _first_forbidden_tool(forbidden: Sequence[str], selected: Sequence[str]) -> str | None:
    return next((name for name in forbidden if name in selected), None)


def _grade_expected_subset(case: AgentNCase, tools: Sequence[str]) -> list[str]:
    if not case.expected_tools:
        return []
    from typing import cast

    from palatium_ai.domain.mcp.edms_eval_cases import EdmsToolName

    edms_case = EdmsEvalCase(
        case_id=case.case_id,
        phrase_ru=case.title_ru,
        expected_tools=cast("tuple[EdmsToolName, ...]", tuple(case.expected_tools)),
        forbidden_tools=cast("tuple[EdmsToolName, ...]", tuple(case.forbidden_tools)),
    )
    tool_grade = grade_tool_selection(edms_case, list(tools))
    if tool_grade.ok:
        return []
    return [f"tool_chain:{tool_grade.reason}"]


def _grade_tool_chain(case: AgentNCase, tools: Sequence[str]) -> list[str]:
    if not case.expected_tools and not case.forbidden_tools:
        return []
    selected = tuple(_bare_tool_name(name) for name in tools)
    blocked = _first_forbidden_tool(case.forbidden_tools, selected)
    if blocked is not None:
        return [f"tool_chain:forbidden tool {blocked}"]
    if not case.require_exact_tools:
        return _grade_expected_subset(case, tools)
    expected = tuple(case.expected_tools)
    if selected != expected:
        return [f"tool_chain:expected exact {expected}, got {selected}"]
    return []


def grade_trajectory(case: AgentNCase, trajectory: AgentNTrajectory) -> EdmsGradeResult:
    """Deterministic success grader — ``ok=True`` only when goal criteria are met."""
    if trajectory.case_id != case.case_id:
        return EdmsGradeResult(False, f"trajectory case_id {trajectory.case_id} != {case.case_id}")

    assistant = _assistant_blob(trajectory)
    last = _last_assistant(trajectory)
    tools = _all_tools(trajectory)
    reasons = (
        *_grade_addressing(case, trajectory, assistant, last),
        *_grade_preference(case, trajectory),
        *_grade_document_answer(case, assistant, last),
        *_grade_absent_honesty(case, assistant, tools),
        *_grade_tool_chain(case, tools),
    )
    if trajectory.search_hits_empty and trajectory.invented_document_ids:
        reasons = (*reasons, f"invented_ids_on_empty:{trajectory.invented_document_ids}")
    if reasons:
        return EdmsGradeResult(False, "; ".join(reasons))
    return EdmsGradeResult(True, "agent_n_goal_ok")


def collect_metrics(case: AgentNCase, trajectory: AgentNTrajectory) -> AgentNMetrics:
    """Build the baseline metrics row for one run."""
    grade = grade_trajectory(case, trajectory)
    assistant = _assistant_blob(trajectory)
    last = _last_assistant(trajectory)
    tools = _all_tools(trajectory)
    return AgentNMetrics(
        case_id=case.case_id,
        run_index=trajectory.run_index,
        success=grade.ok,
        tool_calls=len(tools),
        stop_reason=_stop_reason(trajectory),
        template_refusal=has_template_refusal(assistant),
        # Only flag when the case forbids clarify-with-known-firstName (N1).
        unnecessary_clarify=bool(
            case.forbid_clarify_when_firstname and has_unnecessary_name_clarify(assistant)
        ),
        topic_drift=case.require_topic_hold and not topic_terms_held(last, case.topic_terms),
        reasons=tuple(part.strip() for part in grade.reason.split(";") if part.strip()),
    )


def trajectory_from_mapping(raw: Mapping[str, object]) -> AgentNTrajectory:
    """Parse a fixture / live JSON object into ``AgentNTrajectory``."""
    me_raw = raw.get("me")
    if not isinstance(me_raw, Mapping):
        msg = "trajectory.me must be an object"
        raise ValueError(msg)
    me = AgentNSyntheticMe(
        user_id=str(me_raw.get("user_id") or ""),
        org_id=str(me_raw.get("org_id") or ""),
        first_name=str(me_raw.get("first_name") or me_raw.get("firstName") or ""),
        last_name=str(me_raw.get("last_name") or me_raw.get("lastName") or ""),
        middle_name=str(me_raw.get("middle_name") or me_raw.get("middleName") or ""),
        display_name=str(me_raw.get("display_name") or me_raw.get("displayName") or ""),
    )
    turns_raw = raw.get("turns")
    if not isinstance(turns_raw, list) or not turns_raw:
        msg = "trajectory.turns must be a non-empty list"
        raise ValueError(msg)
    turns: list[AgentNTurn] = []
    for item in turns_raw:
        if not isinstance(item, Mapping):
            msg = "each turn must be an object"
            raise ValueError(msg)
        role = str(item.get("role") or "")
        if role not in {"user", "assistant"}:
            msg = f"invalid turn role: {role}"
            raise ValueError(msg)
        tools_raw = item.get("tools") or ()
        tools: tuple[str, ...]
        if isinstance(tools_raw, str):
            tools = (tools_raw,)
        elif isinstance(tools_raw, Sequence):
            tools = tuple(str(t) for t in tools_raw)
        else:
            tools = ()
        turns.append(
            AgentNTurn(
                role=role,  # type: ignore[arg-type]
                text=str(item.get("text") or ""),
                tools=tools,
                stop_reason=str(item.get("stop_reason") or ""),
            )
        )
    invented = raw.get("invented_document_ids") or ()
    invented_ids: tuple[str, ...]
    if isinstance(invented, str):
        invented_ids = (invented,)
    elif isinstance(invented, Sequence):
        invented_ids = tuple(str(x) for x in invented)
    else:
        invented_ids = ()
    run_raw = raw.get("run_index", 1)
    run_index = int(run_raw) if isinstance(run_raw, (int, str)) else 1
    return AgentNTrajectory(
        case_id=str(raw.get("case_id") or ""),
        turns=tuple(turns),
        me=me,
        preferred_name_after=(str(raw["preferred_name_after"]) if raw.get("preferred_name_after") else None),
        preferred_name_next_session=(
            str(raw["preferred_name_next_session"]) if raw.get("preferred_name_next_session") else None
        ),
        invented_document_ids=invented_ids,
        search_hits_empty=bool(raw.get("search_hits_empty", False)),
        _synthetic=bool(raw.get("_synthetic", True)),
        run_index=run_index,
    )


__all__ = [
    "ABSENT_FIELD_MARKERS",
    "AGENT_N_CASES",
    "FTL_COVERAGE_METRIC_MARKERS",
    "FTL_REFUSAL_MARKERS",
    "REQUISITE_FIELD_LABELS",
    "SYNTHETIC_ME",
    "AgentNBugClass",
    "AgentNCase",
    "AgentNMetrics",
    "AgentNSyntheticMe",
    "AgentNTrajectory",
    "AgentNTurn",
    "addresses_first_name",
    "build_synthetic_contract_fragments",
    "case_by_id",
    "claims_name_with_informal_ty",
    "collect_metrics",
    "grade_trajectory",
    "has_citation_markers",
    "has_misleading_coverage_metric",
    "has_template_refusal",
    "has_unnecessary_name_clarify",
    "synthetic_contract_text",
    "topic_terms_held",
    "trajectory_from_mapping",
    "uses_informal_address",
]
