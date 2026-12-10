"""HITL interaction policy: choices become cards, never text menus."""

from __future__ import annotations

from palatium_ai.domain.content import (
    ActionSpec,
    CalloutBlock,
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    KeyValueBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
)
from palatium_ai.domain.content.content_document import KeyValueItem
from palatium_ai.domain.hitl.interaction_policy import HitlInteractionPolicy


def _menu_doc(*, items: list[str], title: str = "Pick one") -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="en-US",
        title=title,
        blocks=(
            HeadingBlock(type="heading", level=2, text=title, icon=None),
            ListBlock(
                type="list",
                style="ordered",
                items=tuple(ListItem(text=item, icon=None, emphasis=None) for item in items),
            ),
        ),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=(), interaction="none"),
    )


def test_plan_promotes_menu_shaped_list_to_choice_actions() -> None:
    doc = _menu_doc(
        items=[
            "Content Analysis – key provisions",
            "Risk Analysis – legal risks",
            "Compliance Analysis – regulations",
        ]
    )
    plan = HitlInteractionPolicy.plan(doc, requires_review=False)
    assert len(plan.choice_actions) == 3
    assert plan.choice_actions[0].label.startswith("Content Analysis")
    assert plan.mint_quality_review is False


def test_plan_uses_explicit_actions_and_interaction() -> None:
    doc = ContentDocument(
        schema_version=1,
        locale="en-US",
        title="Confirm",
        blocks=(ParagraphBlock(type="paragraph", text="Proceed?"),),
        actions=(
            ActionSpec(action_id="yes", label="Yes", kind="confirm", style="primary"),
            ActionSpec(action_id="no", label="No", kind="dismiss", style="danger"),
        ),
        meta=DocumentMeta(
            confidence=0.8,
            requires_review=False,
            source_refs=(),
            interaction="choice",
        ),
    )
    plan = HitlInteractionPolicy.plan(doc, requires_review=True)
    assert len(plan.choice_actions) == 2
    assert plan.mint_quality_review is True


def test_informational_multi_block_doc_not_promoted() -> None:
    doc = ContentDocument(
        schema_version=1,
        locale="en-US",
        title="Guide",
        blocks=(
            ParagraphBlock(type="paragraph", text="How to choose"),
            ListBlock(
                type="list",
                style="unordered",
                items=(
                    ListItem(text="Define the goal", icon=None, emphasis=None),
                    ListItem(text="Match the type", icon=None, emphasis=None),
                ),
            ),
            ParagraphBlock(type="paragraph", text="Then clarify format."),
            ListBlock(
                type="list",
                style="unordered",
                items=(
                    ListItem(text="Summary", icon=None, emphasis=None),
                    ListItem(text="Table", icon=None, emphasis=None),
                ),
            ),
        ),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=()),
    )
    plan = HitlInteractionPolicy.plan(doc, requires_review=False)
    assert plan.choice_actions == ()


def test_document_with_choice_framing_drops_menu_list() -> None:
    doc = _menu_doc(items=["A", "B", "C"], title="Types")
    plan = HitlInteractionPolicy.plan(doc, requires_review=False)
    framed = HitlInteractionPolicy.document_with_choice_framing(doc, choice_count=len(plan.choice_actions))
    assert all(block.type != "list" for block in framed.blocks)
    assert framed.meta.interaction == "choice"
    assert framed.actions == ()
    assert any(block.type in {"heading", "paragraph"} for block in framed.blocks)


def test_plan_promotes_redundant_kv_topic_menu_to_choice_cards() -> None:
    """Big Tech 020: exclusive topic kv must become clickable cards, not a static table."""
    doc = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title=None,
        blocks=(
            ParagraphBlock(
                type="paragraph",
                text="Чтобы я мог подобрать подходящий анекдот, уточните желаемую тему:",
            ),
            KeyValueBlock(
                items=(
                    KeyValueItem(label="Технологии", value="Технологии и IT", icon="code"),
                    KeyValueItem(label="Работа", value="Работа и офис", icon="document"),
                    KeyValueItem(label="Жизнь", value="Повседневная жизнь", icon="list"),
                    KeyValueItem(label="Случайная", value="Случайная тема", icon="task"),
                )
            ),
        ),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=(), interaction="none"),
    )
    plan = HitlInteractionPolicy.plan(doc, requires_review=False)
    assert plan.menu_shaped is True
    assert plan.promoted_from == "kv"
    assert [action.label for action in plan.choice_actions] == [
        "Технологии и IT",
        "Работа и офис",
        "Повседневная жизнь",
        "Случайная тема",
    ]
    assert plan.choice_actions[0].icon == "code"
    framed = HitlInteractionPolicy.document_with_choice_framing(doc, choice_count=len(plan.choice_actions))
    assert all(block.type != "kv" for block in framed.blocks)
    assert framed.meta.interaction == "choice"


def test_data_kv_panel_is_not_promoted_as_choice_menu() -> None:
    """Inventory / metadata kv stays prose — not a fake exclusive picker."""
    doc = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="PostgreSQL",
        blocks=(
            KeyValueBlock(
                items=(
                    KeyValueItem(label="Производительность", value="MVCC и параллельные запросы"),
                    KeyValueItem(label="Надёжность", value="ACID и WAL"),
                    KeyValueItem(label="Расширяемость", value="типы и индексы"),
                )
            ),
        ),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=(), interaction="none"),
    )
    plan = HitlInteractionPolicy.plan(doc, requires_review=False)
    assert plan.menu_shaped is False
    assert plan.choice_actions == ()


def test_choice_interaction_without_mintable_actions_downgrades_informational() -> None:
    """Soft interaction=choice without exclusive options → deliver as informational."""
    doc = ContentDocument(
        schema_version=1,
        locale="en-US",
        title="Pick",
        blocks=(ParagraphBlock(type="paragraph", text="Choose somehow"),),
        actions=(),
        meta=DocumentMeta(
            confidence=0.9,
            requires_review=False,
            source_refs=(),
            interaction="choice",
        ),
    )
    plan = HitlInteractionPolicy.plan(doc, requires_review=True)
    assert plan.reason == "interaction_downgraded_informational"
    assert plan.required_choice is False
    assert plan.choice_actions == ()
    assert plan.mint_quality_review is True


def test_compare_report_with_rhetorical_choice_downgrades() -> None:
    """Compare/diff report tagged choice without actions must not fail-closed."""
    from palatium_ai.domain.content import TableBlock

    doc = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="Сравнение версий",
        blocks=(
            ParagraphBlock(type="paragraph", text="Разделы совпадают."),
            TableBlock(
                type="table",
                columns=("Поле", "Версия A", "Версия B"),
                rows=(("Разработчик", "Семёнов .Н.", "Семёнов М.Н."),),
            ),
            CalloutBlock(
                type="callout",
                tone="warning",
                title="Единственное отличие",
                body="Уточните, какая версия корректна.",
                icon="warning",
            ),
        ),
        actions=(),
        meta=DocumentMeta(
            confidence=0.95,
            requires_review=False,
            source_refs=(),
            interaction="choice",
        ),
    )
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        task_kind="knowledge_request",
        selected_strategy="retrieve",
        requires_user_choice=False,
    )
    assert plan.reason == "interaction_downgraded_informational"
    assert plan.required_choice is False
    assert plan.choice_actions == ()


def test_clarification_menu_too_small_awaits_synthesis() -> None:
    # interaction=choice with a single action is not a choice set — soft missing,
    # so option synthesis / open-ask can recover instead of a red failure.
    doc = ContentDocument(
        schema_version=1,
        locale="en-US",
        title="Pick",
        blocks=(ParagraphBlock(type="paragraph", text="One path only"),),
        actions=(ActionSpec(action_id="only", label="Only option", kind="custom", style="primary"),),
        meta=DocumentMeta(
            confidence=0.9,
            requires_review=False,
            source_refs=(),
            interaction="choice",
        ),
    )
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        task_kind="clarification_needed",
        selected_strategy="clarify",
    )
    assert plan.reason == "choice_options_missing"
    assert plan.choice_actions == ()
    assert plan.required_choice is True


def test_requires_user_choice_promotes_callout_topics() -> None:
    doc = ContentDocument(
        schema_version=1,
        locale="en-US",
        title="Topics",
        blocks=(
            HeadingBlock(type="heading", level=2, text="Topics", icon=None),
            CalloutBlock(type="callout", tone="info", title="Artificial Intelligence", body="AI topic", icon="info"),
            CalloutBlock(type="callout", tone="warning", title="Climate Change", body="Climate topic", icon="warning"),
            CalloutBlock(type="callout", tone="info", title="Space Exploration", body="Space topic", icon="chart"),
            CalloutBlock(type="callout", tone="info", title="Mental Health", body="Health topic", icon="shield"),
            CalloutBlock(type="callout", tone="info", title="Blockchain Technology", body="Chain topic", icon="link"),
        ),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=(), interaction="none"),
    )
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        task_kind="clarification_needed",
        selected_strategy="clarify",
        requires_user_choice=True,
    )
    assert len(plan.choice_actions) == 5
    assert plan.choice_actions[0].label == "Artificial Intelligence"
    framed = HitlInteractionPolicy.document_with_choice_framing(doc, choice_count=5)
    assert all(block.type != "callout" for block in framed.blocks)
    assert framed.meta.interaction == "choice"


def test_requires_user_choice_without_options_is_soft_missing_not_invalid() -> None:
    """Prose clarify without options awaits synthesis — not a red formatter failure."""
    doc = ContentDocument(
        schema_version=1,
        locale="en-US",
        title="Topics",
        blocks=(ParagraphBlock(type="paragraph", text="Pick a topic somehow"),),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=(), interaction="none"),
    )
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        requires_user_choice=True,
    )
    assert plan.reason == "choice_options_missing"
    assert plan.required_choice is True
    assert plan.choice_actions == ()


def test_clarify_actions_without_interaction_tag_still_mint() -> None:
    """Formatter ActionSpec alone is enough on a clarify turn (no meta.interaction)."""
    doc = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="Запрос уточнения",
        blocks=(ParagraphBlock(type="paragraph", text="Как только вы предоставите данные…"),),
        actions=(
            ActionSpec(action_id="attach", label="Прикрепить файл", kind="custom", style="primary"),
            ActionSpec(action_id="topic", label="Указать тему", kind="custom", style="secondary"),
        ),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=(), interaction="none"),
    )
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        task_kind="clarification_needed",
        selected_strategy="clarify",
        requires_user_choice=True,
    )
    assert plan.reason != "formatter_output_invalid"
    assert len(plan.choice_actions) == 2
    assert plan.choice_actions[0].label == "Прикрепить файл"


def test_answered_read_only_turn_ignores_over_flagged_choice() -> None:
    """E2E-07: an over-tagged choice on a delivered fact answer is not a card.

    The turn answered a read-only ask (``knowledge_request`` + ``direct``), so a
    write-style confirmation menu would stop a delivered answer. The flag is
    recorded, not minted; quality review still fires on its own axis (020).
    """
    doc = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="Порт QA-базы",
        blocks=(ParagraphBlock(type="paragraph", text="QA-база слушает порт 5433."),),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=(), interaction="choice"),
    )
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=True,
        requires_user_choice=True,
        task_kind="knowledge_request",
        selected_strategy="direct",
    )
    assert plan.choice_actions == ()
    assert plan.required_choice is False
    assert plan.ignored_user_choice is True
    assert plan.mint_quality_review is True


def test_menu_shaped_choice_still_mints_on_answered_turn() -> None:
    """Structural menus stay fail-closed: only the LLM *flag* is ignored (020)."""
    doc = _menu_doc(items=["A", "B", "C"])
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        requires_user_choice=True,
        task_kind="knowledge_request",
        selected_strategy="direct",
    )
    assert len(plan.choice_actions) == 3
    assert plan.required_choice is True
    assert plan.ignored_user_choice is True


def test_plan_promotes_menu_reports_promoted_from_list() -> None:
    doc = _menu_doc(items=["A", "B", "C"])
    plan = HitlInteractionPolicy.plan(doc, requires_review=False)
    assert plan.promoted_from == "list"
    assert plan.menu_shaped is True
    assert plan.force_structural is True
    assert plan.required_choice is True


def test_plan_skips_menu_promote_when_turn_has_attachments() -> None:
    """Upload-grounded summarize must not mint prior-topic exclusive menus (055)."""
    doc = _menu_doc(items=["Снижение объёмов", "Рост затрат", "Спрос", "Климат"])
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        requires_user_choice=False,
        has_turn_attachments=True,
    )
    assert plan.reason == "attachment_grounds_ask"
    assert plan.choice_actions == ()
    assert plan.required_choice is False
    assert plan.force_structural is False


def test_no_document_is_not_a_human_review_wait() -> None:
    """Empty draft must not mint quality review (client used to hang on a spinner)."""
    plan = HitlInteractionPolicy.plan(None, requires_review=True)
    assert plan.mint_quality_review is False
    assert plan.choice_actions == ()
    assert plan.reason == "no_document"


def test_capability_answer_list_is_delivered_not_minted() -> None:
    """«Что ты умеешь?» asks to be told: capability bullets are the answer body.

    Live UI regression: the formatter's heading + capability list was promoted to
    a required "choose one" card, so the answer the user asked for never appeared.
    """
    doc = _menu_doc(
        items=[
            "Работа с документами: отвечаю на вопросы по загруженным файлам",
            "Анализ данных: считаю метрики и строю сводки по таблицам",
            "Память: помню ваши предпочтения между диалогами",
        ],
        title="О Palatium AI",
    )
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        task_kind="capability_discovery",
        selected_strategy="reason_only",
    )
    assert plan.menu_shaped is True
    assert plan.reason == "informational_answer"
    assert plan.choice_actions == ()
    assert plan.required_choice is False
    assert plan.force_structural is False
    assert plan.promoted_from == "none"


def test_social_turn_menu_shape_is_not_a_selector() -> None:
    doc = _menu_doc(items=["Отлично, спасибо!", "Помочь с документами?"])
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        task_kind="social_conversation",
        selected_strategy="format_only",
    )
    assert plan.reason == "informational_answer"
    assert plan.choice_actions == ()
    assert plan.required_choice is False


def test_a_read_tool_answer_keeps_its_list_as_the_body() -> None:
    """«мои роли» answered by ``get_current_user``: the roles are the answer.

    Live P8 d13_roles (5/5): a four-item role list became a required choice card and
    the answer text shrank to «Ваши роли в системе» plus a placeholder, so the user
    never saw the roles the tool had just returned.
    """
    doc = _menu_doc(
        items=[
            "Ведущий специалист Отдела документооборота",
            "Специалист по договорной работе",
            "Пользователь СЭД",
            "Член экспертного совета",
        ],
        title="Ваши роли в системе",
    )
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        task_kind="knowledge_request",
        selected_strategy="direct_tool_call",
    )
    assert plan.menu_shaped is True
    assert plan.reason == "tool_read_answer"
    assert plan.choice_actions == ()
    assert plan.required_choice is False
    assert plan.force_structural is False
    assert plan.promoted_from == "none"


def test_a_clarify_turn_still_mints_the_choice_cards() -> None:
    """A genuine «which document?» keeps its cards: the read guard is not a blanket."""
    doc = _menu_doc(items=["ДП-12/2026.pdf", "АР-66/2026.pdf", "Заявление.docx"])
    plan = HitlInteractionPolicy.plan(
        doc,
        requires_review=False,
        task_kind="knowledge_request",
        selected_strategy="clarify",
        requires_user_choice=True,
    )
    assert len(plan.choice_actions) == 3
    assert plan.required_choice is True
    assert plan.reason != "tool_read_answer"
