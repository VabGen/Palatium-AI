# tests/unit/test_edms_self_identity_routing.py

"""`get_current_user` выбирается по домену «вопрос о себе + сущность профиля» (шаг 1.11).

Базовая линия (docs/AGENT_P8_DIAGNOSIS.md §3.1, §7): из четырёх вариантов эталона
до инструмента доходил только «кто я в СЭД?»; «мой отдел», «мои роли» и «дай мои
контакты» уходили в `search_documents` или в identity-путь. Правило закрывает домен,
а не фразу: первое лицо + роль/подразделение/контакты/должность → карточка себя.

Негативные кейсы в этом же файле нужны не для полноты: без них правило украло бы
«документы моего отдела» и «кто работает в моём отделе» — это поиск и состав отдела,
а не карточка пользователя.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.domain.mcp.edms_lexicon import (
    prefer_edms_tool_name,
    text_asks_edms_self_profile,
    text_signals_edms_self_identity,
)
from tests.conftest import FakeMCPRegistry

#: Четыре варианта эталона дословно из harness (diagnosis.py:173-176).
_REFERENCE_VARIANTS = ("кто я в СЭД?", "мои роли", "мой отдел", "дай мои контакты")

#: Опечатки: одна заменённая/пропущенная/задвоенная буква в сущности профиля.
_TYPO_VARIANTS = (
    "мой отдле",
    "дай мои кантакты",
    "мои ролли",
    "какое у меня подразделене",
)

#: Разговорные формы — та же просьба другими словами, без «кто я».
_COLLOQUIAL_VARIANTS = (
    "какие у меня роли в системе",
    "в каком я отделе",
    "скажи мою должность",
    "какой у меня телефон",
)


def test_the_four_reference_variants_are_one_domain_rule() -> None:
    for phrase in _REFERENCE_VARIANTS:
        assert text_signals_edms_self_identity(phrase), phrase


@pytest.mark.parametrize("phrase", (*_REFERENCE_VARIANTS, *_TYPO_VARIANTS, *_COLLOQUIAL_VARIANTS))
@pytest.mark.asyncio()
async def test_the_index_binds_the_current_user_card(phrase: str) -> None:
    """Не только предикат: связывание через реальный индекс + реестр инструментов."""
    index = MCPCapabilityIndex(FakeMCPRegistry())
    bound = await index.resolve_best(phrase, ())
    assert bound is not None, phrase
    assert bound.server_name == "edms", phrase
    assert bound.tool_name == "get_current_user", phrase


@pytest.mark.parametrize(
    "phrase",
    (
        # Документный объект в запросе: это поиск по организационному срезу.
        "покажи документы моего отдела",
        "найди поручения моей группы",
        # Состав отдела — про других людей, тул `list_department_employees`.
        "кто работает в моём отделе",
        # Обычный поиск без первого лица.
        "найди сотрудника Иванова",
        # Без сущности профиля «мои» ничего не значит.
        "мои поручения на исполнении",
        "какие у меня пользовательские представления",
    ),
)
def test_document_and_roster_asks_are_not_self_profile(phrase: str) -> None:
    assert text_asks_edms_self_profile(phrase) is False, phrase


def test_a_document_ask_keeps_its_own_tool() -> None:
    """«документы моего отдела» — не карточка себя: инструмент тот же, что и без «моего»."""
    tools = {"get_current_user", "search_documents", "list_department_employees"}
    assert prefer_edms_tool_name("покажи документы моего отдела", tools) is None
    assert prefer_edms_tool_name("покажи документы отдела", tools) is None


@pytest.mark.asyncio()
async def test_a_document_ask_never_binds_the_current_user_card() -> None:
    index = MCPCapabilityIndex(FakeMCPRegistry())
    bound = await index.resolve_best("покажи документы моего отдела", ())
    assert bound is not None
    assert bound.tool_name != "get_current_user"


def test_a_roster_ask_keeps_the_department_roster() -> None:
    tools = {"get_current_user", "list_department_employees", "search_employees"}
    assert prefer_edms_tool_name("кто работает в моём отделе", tools) == "list_department_employees"


def test_dative_mne_is_not_a_self_marker() -> None:
    """«Покажи мне документы отдела» — документный запрос; «мне» не делает его личным."""
    assert text_asks_edms_self_profile("покажи мне документы отдела") is False


def test_a_long_intent_reasoning_cannot_kill_the_self_identity_turn() -> None:
    """P8 d13_contacts: marker append pushed ``reasoning`` over its 2000-char field.

    ``IntentClassifierOutput.reasoning`` carries no cap of its own, while
    ``EffectiveRoutingIntent.reasoning`` is capped at 2000. Continuity appended
    «; edms self-identity→get_current_user» to a ~2000-char classifier rationale, the
    model raised ``string_too_long`` and the *whole turn* died before answering — the
    user never got the card the tool had already returned. The marker is the reason this
    route was taken, so it must survive the trim rather than be the part cut off.
    """
    from palatium_ai.domain.agents.intent import IntentClassifierOutput
    from palatium_ai.domain.policies import ContinuityPolicy

    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        candidate_capabilities=(),
        confidence=0.9,
        reasoning="р" * 1990,
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=raw,
        user_text="дай мои контакты",
    )

    assert effective.task_kind == "knowledge_request"
    assert effective.answer_source == "edms_corpus"
    assert len(effective.reasoning) <= 2000
    assert effective.reasoning.endswith("edms self-identity→get_current_user")


def test_short_reasoning_keeps_the_marker_verbatim() -> None:
    """The cap must not rewrite ordinary diagnostics: prefix intact, marker appended."""
    from palatium_ai.domain.agents.intent import IntentClassifierOutput
    from palatium_ai.domain.policies import ContinuityPolicy

    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        candidate_capabilities=(),
        confidence=0.9,
        reasoning="direct ask for stored profile fact",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=raw,
        user_text="мои роли",
    )

    assert effective.reasoning.endswith("edms self-identity→get_current_user")
    # No truncation happened: the classifier's own rationale is carried whole.
    assert "direct ask for stored profile fact" in effective.reasoning
