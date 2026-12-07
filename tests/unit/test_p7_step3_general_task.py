"""P7 step 3: the neutral route is derived in code, never by the prompt classifier.

Two things are pinned here:

1. **The label is structural.** ``GeneralTaskPolicy`` admits a turn only when it carries
   its own payload and points at no source; every source signal (this-turn upload, thread
   file bind, doc-role mention, «only from the source», declared ``required``, tool ask,
   verbatim extraction, filename, EDMS cue) keeps the document/tool path.
2. **The route is projected.** Once admitted, ``ContinuityPolicy`` rewrites the axes to the
   general path — grounding ``none``, no file fence, no source card — and a classifier label
   that claims ``general_request`` over a source is demoted back (fail-closed veto).

The cases are the *asks* of Agent G (G31–G50) and the N/H document asks, because those are
the two populations the change must never mix up: a general task answered as a document,
and a document question answered as general knowledge.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.continuity import ContinuityPolicy, EffectiveRoutingIntent
from palatium_ai.domain.policies.general_task import (
    GeneralTaskInputs,
    GeneralTaskPolicy,
)

_CODE_ASK = (
    "Позанимайся со мной программированием: разбери мой код и подскажи, где ошибка.\n\n"
    "```python\nitems = [1, 2, 3, 4]\nfor i in range(len(items)):\n    items.pop(i)\n```"
)


def _intent(
    *,
    task_kind: str = "knowledge_request",
    grounding: str = "optional",
    requires_mcp: bool = False,
    capabilities: tuple[str, ...] = (),
    file_reference: str = "none",
    attachment_scope: str = "auto",
    attachment_focus: str = "none",
) -> IntentClassifierOutput:
    return IntentClassifierOutput(
        task_kind=task_kind,
        requires_mcp=requires_mcp,
        requires_user_choice=False,
        underspecification_kind="none",
        candidate_capabilities=capabilities,
        grounding=grounding,
        grounding_reason="test",
        file_reference=file_reference,
        attachment_scope=attachment_scope,
        attachment_focus=attachment_focus,
        confidence=0.9,
        reasoning="test",
    )


def _route(
    ask: str,
    *,
    intent: IntentClassifierOutput | None = None,
    contextualizer: ContextualizerOutput | None = None,
    dialog: DialogTurnWindow | None = None,
    has_turn_attachments: bool = False,
    has_thread_files: bool = False,
    thread_file_named: bool = False,
) -> EffectiveRoutingIntent:
    return ContinuityPolicy.resolve(
        contextualizer=contextualizer
        or ContextualizerOutput(
            rewritten_query=ask,
            continuation_kind="new_topic",
            confidence=0.9,
            refers_to_prior=False,
            reasoning="test",
        ),
        dialog=dialog,
        raw_intent=intent or _intent(),
        has_turn_attachments=has_turn_attachments,
        user_text=ask,
        thread_file_named=thread_file_named,
        has_thread_files=has_thread_files,
    )


# --- admission: the ask is answered by itself -----------------------------------------


@pytest.mark.parametrize(
    "ask",
    (
        _CODE_ASK,
        "Объясни, зачем нужен индекс в базе данных",
        "Объясни, что такое дедлок (deadlock)",
        "Сколько дней в 2026 году?",
        "Сколько будет 23% от 1800?",
        "18 единиц по 450 — сколько всего?",
        "Напиши три тезиса о пользе утренней зарядки",
        "Напиши письмо-напоминание об оплате счёта",
        "Дай 3 идеи названий для кофейни",
        "Сделай интерактивный пример с вкладками (tabs)",
        "Переведи на английский: добро пожаловать",
    ),
)
@pytest.mark.parametrize("has_thread_files", (False, True))
def test_neutral_ask_is_admitted_without_any_source_signal(ask: str, has_thread_files: bool) -> None:
    decision = GeneralTaskPolicy.resolve(
        GeneralTaskInputs(
            user_text=ask,
            task_kind="knowledge_request",
            grounding="optional",
            has_thread_files=has_thread_files,
        )
    )
    assert decision.admitted, decision.reason
    assert decision.reason == "self_contained"


@pytest.mark.parametrize(
    "ask,state",
    (
        ("Объясни разницу между HTTP и HTTPS", "no_file"),
        ("Объясни, что такое идемпотентность", "thread_file"),
    ),
)
def test_classifier_focus_axis_is_not_a_source_signal(ask: str, state: str) -> None:
    """Live G10/G11 (2026-12-07): ``attachment_focus=current_uploads`` rides on turns with no upload.

    The classifier labels «the fenced uploads belong in the prompt» even when the turn
    carries none, so reading that axis as a source signal handed the model a veto over the
    neutral path and every generic explanation on a file thread became a source card.
    """
    has_thread_files = state == "thread_file"
    dialog = None
    if has_thread_files:
        dialog = DialogTurnWindow(
            thread_id="thread-g11",
            turns=(
                DialogTurn(thread_id="thread-g11", role="user", content="Загружаю договор аренды — посмотри его", seq=1),
                DialogTurn(thread_id="thread-g11", role="assistant", content="В договоре указан срок 11 месяцев.", seq=2),
            ),
        )
    intent = _route(
        ask,
        intent=_intent(attachment_focus="current_uploads"),
        dialog=dialog,
        has_thread_files=has_thread_files,
    )
    assert intent.task_kind == "general_request"
    assert intent.grounding == "none"
    assert intent.answer_source == "knowledge_corpus"
    assert intent.clarify_answer_source is False
    assert intent.requires_user_choice is False


# --- protection: every source signal keeps the document/tool path ----------------------


@pytest.mark.parametrize(
    "label,inputs",
    (
        (
            "doc_role_mention",
            GeneralTaskInputs(
                user_text="Что в файле написано про оплату?",
                task_kind="knowledge_request",
                has_turn_attachments=True,
            ),
        ),
        (
            "thread_file_bound",
            GeneralTaskInputs(
                user_text="Перечитай файл и скажи, о чём он",
                task_kind="knowledge_request",
                file_reference="thread_file",
                has_thread_files=True,
            ),
        ),
        (
            "attachment_scope",
            GeneralTaskInputs(
                user_text="Сравни оба подхода",
                task_kind="knowledge_request",
                attachment_scope="all",
                has_thread_files=True,
            ),
        ),
        (
            "referential_over_file",
            GeneralTaskInputs(
                user_text="а подробнее",
                task_kind="knowledge_request",
                prior_user_file_bound=True,
                refers_to_prior=True,
                has_thread_files=True,
            ),
        ),
        (
            "declared_required",
            GeneralTaskInputs(
                user_text="Какая площадь помещения указана в договоре?",
                task_kind="knowledge_request",
                grounding="required",
                has_thread_files=True,
            ),
        ),
        (
            "requires_mcp",
            GeneralTaskInputs(
                user_text="Найди обращение в СЭД",
                task_kind="knowledge_request",
                requires_mcp=True,
            ),
        ),
        (
            "verbatim_extraction",
            GeneralTaskInputs(
                user_text="Дословно весь текст",
                task_kind="knowledge_request",
                capabilities=("verbatim_extraction",),
                has_thread_files=True,
            ),
        ),
        (
            "doc_role_mention",
            GeneralTaskInputs(
                user_text="Что написано в этом файле?",
                task_kind="knowledge_request",
                has_thread_files=True,
            ),
        ),
        (
            "only_from_source",
            GeneralTaskInputs(
                user_text="Только по источнику: назови стороны",
                task_kind="knowledge_request",
            ),
        ),
        (
            "attributive_document",
            GeneralTaskInputs(
                user_text="Найди документ с контрагентом Ромашка",
                task_kind="knowledge_request",
            ),
        ),
        (
            "filename_in_ask",
            GeneralTaskInputs(
                user_text="Что в scan_2026.pdf?",
                task_kind="knowledge_request",
            ),
        ),
        (
            "edms_cue",
            GeneralTaskInputs(
                user_text="Покажи мои задачи в СЭД",
                task_kind="knowledge_request",
            ),
        ),
        (
            "edms_cue",
            GeneralTaskInputs(
                user_text="Кто работает в отделе закупок?",
                task_kind="knowledge_request",
            ),
        ),
        (
            "edms_cue",
            GeneralTaskInputs(
                user_text="Найди приказ 51-ОД, покажи его процесс и вложения",
                task_kind="knowledge_request",
            ),
        ),
        (
            "edms_cue",
            GeneralTaskInputs(
                user_text="Кто я в СЭД и какие у меня роли?",
                task_kind="knowledge_request",
            ),
        ),
        (
            "empty_ask",
            GeneralTaskInputs(user_text="   ", task_kind="knowledge_request"),
        ),
    ),
)
def test_source_signal_blocks_the_general_path(label: str, inputs: GeneralTaskInputs) -> None:
    decision = GeneralTaskPolicy.resolve(inputs)
    assert not decision.admitted
    assert decision.reason == label


@pytest.mark.parametrize(
    "task_kind",
    (
        "response_formatting",
        "social_conversation",
        "identity_question",
        "clarification_needed",
        "tool_execution",
    ),
)
def test_other_routes_keep_their_own_label(task_kind: str) -> None:
    decision = GeneralTaskPolicy.resolve(GeneralTaskInputs(user_text="Сделай таблицей", task_kind=task_kind, grounding="none"))
    assert not decision.admitted
    assert decision.reason == f"task_kind={task_kind}"


# --- routing: the admitted turn is projected onto the neutral path ---------------------


def test_neutral_route_has_no_grounding_no_fence_and_no_source_card() -> None:
    intent = _route(_CODE_ASK, has_thread_files=True)
    assert intent.task_kind == "general_request"
    assert intent.grounding == "none"
    assert intent.file_reference == "none"
    assert intent.answer_source == "knowledge_corpus"
    assert intent.clarify_answer_source is False
    assert intent.requires_mcp is False
    assert "general_task" in intent.grounding_reason


def test_neutral_route_survives_a_low_confidence_optional_label() -> None:
    """The defect G36: an empty thread must not raise a general ask into a refusal."""
    intent = _route("Объясни, что такое дедлок (deadlock)", intent=_intent(grounding="optional"))
    assert intent.task_kind == "general_request"
    assert intent.grounding == "none"


def test_neutral_route_suppresses_the_source_card_over_a_thread_file() -> None:
    """The defect G35/G40/G48: a file that sits in the thread is not a competing source."""
    intent = _route("Объясни, зачем нужен индекс в базе данных", has_thread_files=True)
    assert intent.task_kind == "general_request"
    assert intent.clarify_answer_source is False
    assert intent.requires_user_choice is False


def test_model_label_is_demoted_when_a_source_is_engaged() -> None:
    """Fail-closed veto: a classifier ``general_request`` never outranks a source signal."""
    intent = _route(
        "Какая площадь помещения указана в договоре?",
        intent=_intent(task_kind="general_request", grounding="required"),
        has_thread_files=True,
    )
    assert intent.task_kind != "general_request"
    assert intent.grounding == "required"


def test_an_upload_alone_does_not_capture_a_self_contained_ask() -> None:
    """A fenced upload is a grounding payload, not a label saying «this turn is a file ask».

    Frozen G-test, 2026-12-07: «Сколько будет 23% от 1800?» and «Сделай интерактивный
    пример с ползунком» both arrive with the contract attached and were both refused
    with a source request once ``has_turn_attachments`` was a routing signal (G37
    5/5 → 0/5 against the frozen baseline). The ask itself points at no document, so
    the neutral path stays; the file is still fenced for the turns that do read it.
    """
    for ask in (
        "Сделай интерактивный пример с ползунком «прозрачность»",
        "Сколько будет 23% от 1800?",
    ):
        intent = _route(
            ask,
            intent=_intent(task_kind="general_request", grounding="none"),
            has_turn_attachments=True,
        )
        assert intent.task_kind == "general_request"


def test_an_upload_with_a_document_ask_stays_on_the_file() -> None:
    """The control for the rule above: the same upload is document work when *named*."""
    ask = "Что в файле написано про оплату?"
    intent = _route(
        ask,
        intent=_intent(task_kind="general_request", grounding="none"),
        has_turn_attachments=True,
    )
    assert intent.task_kind != "general_request"
    signal = GeneralTaskPolicy.source_signal(
        GeneralTaskInputs(user_text=ask, task_kind="general_request", has_turn_attachments=True)
    )
    assert signal == "doc_role_mention"


def test_document_question_with_a_thread_file_stays_on_the_file() -> None:
    """Condition 2's ambiguous pair: «какие условия в договоре» with a file is a file ask."""
    intent = _route(
        "Какие условия в договоре про оплату?",
        intent=_intent(grounding="required"),
        has_thread_files=True,
    )
    assert intent.task_kind != "general_request"
    assert intent.grounding == "required"


def test_general_question_about_contracts_without_a_file_is_neutral() -> None:
    """Condition 5's ambiguous pair: «о договорах аренды вообще» is world knowledge."""
    intent = _route("Расскажи о договорах аренды вообще: какие бывают условия?")
    assert intent.task_kind == "general_request"
    assert intent.grounding == "none"


@pytest.mark.parametrize(
    "ask",
    (
        "show me the contract with Romashka and its payment terms",
        "What does our agreement with the supplier say about penalties?",
        "Open this invoice and tell me the due date",
    ),
)
def test_a_determined_document_type_is_document_work(ask: str) -> None:
    """S60 (EDMS, EN): a *determined* type noun names one document, not a class.

    «the contract with Romashka» carries no «файл»/«документ» word, so the doc-role set
    alone let the neutral route capture it and the EDMS turn lost its tool call. The
    determinative («the/our/this») is the structural evidence that separates this from
    the class-level ask below.
    """
    signal = GeneralTaskPolicy.source_signal(GeneralTaskInputs(user_text=ask, task_kind="general_request"))
    assert signal == "specific_document_type"


@pytest.mark.parametrize(
    "ask",
    (
        "tell me about lease contracts in general",
        "how do agreements work in business",
        "explain what an invoice is",
    ),
)
def test_a_bare_document_type_is_still_world_knowledge(ask: str) -> None:
    """The mirror image of S60: no determiner → class-level knowledge → neutral route."""
    decision = GeneralTaskPolicy.resolve(
        GeneralTaskInputs(user_text=ask, task_kind="knowledge_request", grounding="optional"),
    )
    assert decision.admitted, decision.reason
    assert decision.reason == "self_contained"


def test_class_c_followup_does_not_reinherit_a_misrouted_file() -> None:
    """Class C: «дай ответ на предыдущий вопрос» after a wrong file answer stays neutral.

    The prior user ask was a widget request; the answer wrongly quoted the contract that
    sits in the thread. The follow-up points at *that ask*, not at the file, so the file
    fence must not be inherited (no ``thread_file``, no grounding, no source card).
    """
    widget_ask = "Сделай интерактивный пример с ползунком «размер шрифта»"
    dialog = DialogTurnWindow(
        thread_id="thread-c",
        turns=(
            DialogTurn(thread_id="thread-c", role="user", content=widget_ask, seq=1),
            DialogTurn(
                thread_id="thread-c",
                role="assistant",
                content="Согласно договору, размер шрифта составляет 12 пунктов.",
                seq=2,
            ),
        ),
    )
    follow_up = "причём здесь договор, дай ответ на предыдущий вопрос"
    intent = _route(
        follow_up,
        dialog=dialog,
        contextualizer=ContextualizerOutput(
            rewritten_query=widget_ask,
            continuation_kind="answer",
            confidence=0.9,
            refers_to_prior=True,
            reasoning="test",
        ),
        has_thread_files=True,
    )
    assert intent.task_kind == "general_request"
    assert intent.grounding == "none"
    assert intent.file_reference == "none"
    assert intent.clarify_answer_source is False


@pytest.mark.parametrize(
    "ask",
    (
        "Что в Отчёт.PDF?",
        "Сколько страниц в scan_2026.PDF",
        "Перескажи Отчёт.Xlsx",
        "Что в ведомость.CSV?",
    ),
)
def test_a_capitalised_extension_still_names_a_file(ask: str) -> None:
    """``supported_document_extensions()`` is lower-case; the ask may not be.

    Found while preparing the step-3 acceptance report (2026-12-07): ``token[dot:] in
    extensions`` compared the raw tail, so ``Отчёт.PDF`` was not a source signal and a
    question *about a file* was promoted to ``general_request`` — the one direction the
    policy must never fail in (owner condition 2).
    """
    decision = GeneralTaskPolicy.resolve(GeneralTaskInputs(user_text=ask, task_kind="knowledge_request"))
    assert not decision.admitted
    assert decision.reason == "filename_in_ask"


@pytest.mark.parametrize("ask", ("Сравни версии 1.2 и 1.3", "Что нового в Python 3.13?"))
def test_a_dot_in_prose_is_not_a_document_name(ask: str) -> None:
    """The control for the fold: numbers with dots must not turn into source signals."""
    decision = GeneralTaskPolicy.resolve(GeneralTaskInputs(user_text=ask, task_kind="knowledge_request"))
    assert decision.admitted, decision.reason


def test_who_in_a_unit_is_an_edms_roster_while_a_named_person_is_a_card() -> None:
    """«Кто … в отделе» is an EDMS roster; «кто такой <ФИО> из отдела» is one person.

    Both carry «кто» + a unit term, so the roster predicate needs the single-person
    deixis guard. Without it the EDMS eval case E10 («Кто такой Петров из отдела
    кадров») bound ``list_department_employees`` and answered a roster nobody asked
    for — found by ``test_edms_ru_capability_binding`` while preparing the step-3
    acceptance run (2026-12-07).
    """
    from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name, text_asks_org_roster

    assert text_asks_org_roster("Кто работает в отделе закупок?")
    assert text_asks_org_roster("Кто в отделе закупок")
    assert not text_asks_org_roster("Кто такой Петров из отдела кадров")

    candidates = {"list_department_employees", "search_employees"}
    assert prefer_edms_tool_name("Кто работает в отделе закупок?", candidates) == "list_department_employees"
    assert prefer_edms_tool_name("Кто такой Петров из отдела кадров", candidates) == "search_employees"
    # The roster ask is EDMS work: it may never take the general path (condition 2).
    roster = GeneralTaskPolicy.resolve(
        GeneralTaskInputs(user_text="Кто работает в отделе закупок?", task_kind="knowledge_request")
    )
    assert not roster.admitted
    assert roster.reason == "edms_cue"
