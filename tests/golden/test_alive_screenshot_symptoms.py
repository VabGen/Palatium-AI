"""Golden: each alive 2026-12-03 screenshot symptom as one end-to-end policy chain.

No LLM. Pins Continuity + FileReference + Expand + Grounding + Stickiness seams that
produced the unrelated answers in the holdout dialog.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from palatium_ai.application.orchestration.policy import resolver_config
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.hitl.file_choice import FileChoiceCardPolicy
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow, attachment_ids_payload
from palatium_ai.domain.policies.attachment_stickiness import AttachmentStickinessPolicy
from palatium_ai.domain.policies.continuity import ContinuityPolicy
from palatium_ai.domain.policies.dialog_meta import DialogMetaPolicy
from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy, clause_ordinal_from_ask
from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy
from palatium_ai.domain.policies.file_reference import FileRefCandidate, FileReferencePolicy, last_mentioned_attachment_id
from palatium_ai.domain.policies.grounding import GroundingPolicy

_NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _cand(name: str, *, days: int = 0) -> FileRefCandidate:
    return FileRefCandidate(
        attachment_id=uuid4(),
        filename=name,
        created_at=_NOW - timedelta(days=days),
    )


def test_symptom_compare_contracts_keeps_plural_thread_file() -> None:
    """Screenshot: compare → sparse retrieve / grounding refusal without «файл»."""
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=True,
        file_reference="thread_file",
        attachment_scope="all",
        grounding="required",
        candidate_capabilities=("retrieve",),
        confidence=0.9,
        reasoning="compare",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=raw,
        user_text="сравни с файлом договор и покажи отличия",
        has_thread_files=True,
    )
    assert effective.file_reference == "thread_file"
    assert raw.attachment_scope == "all"


def test_symptom_plural_files_compare_not_knowledge_chrome() -> None:
    """Screenshot: «прочитай файлы и сравнение» → «Знания» instead of Вложения.

    Attributive probe treated «файлы и …» like «документ с …» → edms/knowledge.
    """
    ask = "прочитай полностью файлы и дай полное сравнение"
    assert not FileReferencePolicy.ask_is_attributive_document_probe(ask)
    assert FileReferencePolicy.ask_targets_plural_uploads(ask)
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=False,
            grounding="required",
            file_reference="none",
            attachment_scope="auto",
            candidate_capabilities=("summarize",),
            confidence=0.9,
            reasoning="plural compare",
        ),
        user_text=ask,
        has_thread_files=True,
    )
    assert effective.answer_source == "thread_attachments"
    assert effective.attachment_scope == "all"
    assert effective.file_reference == "thread_file"


def test_symptom_upload_compare_rereads_thread_not_prior_summary() -> None:
    """Screenshot: new upload + compare → «Текст в запросе» from prior summary.

    Attachment turn used to clear ``thread_file`` so only the new fence reached
    Researcher; the other side was invented from the previous сводка.
    """
    window = DialogTurnWindow(
        thread_id="th",
        turns=(
            DialogTurn(
                thread_id="th",
                role="user",
                content="сделай сводку файла",
                payload=attachment_ids_payload((uuid4(),)),
                seq=0,
                created_at=_NOW,
            ),
            DialogTurn(
                thread_id="th",
                role="assistant",
                content="Сводка: сумма 5000…",
                seq=1,
                created_at=_NOW,
            ),
        ),
        limit=12,
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding="required",
        file_reference="none",
        attachment_scope="auto",
        response_shape="comparison_table",
        candidate_capabilities=("summarize",),
        confidence=0.9,
        reasoning="compare upload vs named thread file",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ContextualizerOutput(
            rewritten_query="сравни с файлом договор и покажи отличия",
            continuation_kind="new_topic",
            confidence=0.9,
            refers_to_prior=False,
            reasoning="self-contained",
        ),
        dialog=window,
        raw_intent=raw,
        user_text="сравни с файлом договор и покажи отличия",
        has_thread_files=True,
        has_turn_attachments=True,
    )
    assert effective.file_reference == "thread_file"
    assert effective.attachment_scope == "all"
    assert effective.answer_source == "thread_attachments"
    assert effective.trust_prior_for_workers is False
    assert effective.prior_context is None


def test_symptom_thanks_does_not_dump_expand_fragments() -> None:
    """Screenshot: «да то что надо спасибо» → «Углубление недоступно» dump."""
    assert ExtractAdmissionPolicy.is_phatic_only("да то что надо спасибо")
    window = DialogTurnWindow(
        thread_id="th",
        turns=(
            DialogTurn(
                thread_id="th",
                role="user",
                content="сравни",
                payload=attachment_ids_payload((uuid4(),)),
                seq=0,
                created_at=_NOW,
            ),
            DialogTurn(thread_id="th", role="assistant", content="Сравнение", seq=1, created_at=_NOW),
        ),
        limit=12,
    )
    ctx = ContextualizerOutput(
        rewritten_query="да то что надо спасибо",
        continuation_kind="format",
        refers_to_prior=True,
        confidence=0.9,
        prior_assistant_excerpt="Сравнение",
        transformation="expand",
        reasoning="false expand",
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        transformation="expand",
        confidence=0.9,
        reasoning="mislabeled",
        candidate_capabilities=(),
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=window,
        raw_intent=raw,
        user_text="да то что надо спасибо",
        has_thread_files=True,
    )
    assert effective.continuation_kind == "new_topic"
    assert effective.transformation in (None, "none", "")


def test_symptom_file_zayavlenie_not_sticky_contract() -> None:
    """Screenshot: ask about заявление → contract Supplier/Customer clauses."""
    contract = _cand("Договор оказания услуг.docx")
    claim = _cand("Заявление об увеличении размера исковых требований.docx", days=1)
    resolution = FileReferencePolicy.resolve(
        [contract, claim],
        hint_text="а что там с ответом на файл заявление",
        active_document_id=contract.attachment_id,
        cfg=resolver_config(),
        now=_NOW,
    )
    assert resolution.attachment_id == claim.attachment_id


def test_symptom_razdel_5_ordinal_not_section_2() -> None:
    """Screenshot: «раздел 5» answered with раздел 2 snippets."""
    assert clause_ordinal_from_ask("что конкретно отличается в разделе 5") == 5
    body = "Раздел 2: предмет договора.\nРаздел 5: гарантии и эскроу.\nРаздел 5.5: непрерывность поддержки.\n"
    text = ExpandAnswerPolicy.extractive_expand(body, locale="ru-RU", ask="что конкретно отличается в разделе 5")
    assert "5" in text
    assert "эскроу" in text.casefold() or "гарант" in text.casefold() or "Раздел 5" in text


def test_symptom_selected_option_not_echoed_in_empty_knowledge() -> None:
    """Screenshot: `[selected_option action_id=choice_3]` inside empty-corpus refusal."""
    ask = "не понял покажи в одном файле и что в другом [selected_option action_id=choice_3] Два отдельных блока"
    text = GroundingPolicy.empty_corpus_clarification(ask)
    assert "selected_option" not in text
    assert "choice_3" not in text


def test_symptom_identity_not_scan_section() -> None:
    """Screenshot: «что ты знаешь обо мне» → Scan §5 dump."""
    doc = uuid4()
    window = DialogTurnWindow(
        thread_id="th",
        turns=(
            DialogTurn(
                thread_id="th",
                role="user",
                content="скан",
                payload=attachment_ids_payload((doc,), attachment_names=("Скан 1.docx",)),
                seq=0,
                created_at=_NOW,
            ),
            DialogTurn(thread_id="th", role="assistant", content="Раздел 5: Скан 1", seq=1, created_at=_NOW),
        ),
        limit=12,
    )
    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        identity_ask_axis="none",
        grounding="none",
        confidence=0.9,
        reasoning="about me",
        candidate_capabilities=(),
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ContextualizerOutput(
            rewritten_query="что ты знаешь обо мне",
            continuation_kind="answer",
            refers_to_prior=True,
            confidence=0.9,
            prior_assistant_excerpt="Раздел 5: Скан 1",
            reasoning="false bind",
        ),
        dialog=window,
        raw_intent=raw,
        user_text="что ты знаешь обо мне",
        has_thread_files=True,
    )
    assert effective.file_reference != "thread_file"
    sticky = AttachmentStickinessPolicy.decide_rehydrate(
        continuation_kind=effective.continuation_kind,
        refers_to_prior=False,
        has_turn_attachments=False,
        dialog=window,
        prior_context=None,
        file_reference=effective.file_reference,
        user_text="что ты знаешь обо мне",
    )
    assert sticky.attachment_ids == ()


def test_symptom_dialog_meta_lists_user_asks_not_document() -> None:
    """Screenshot: «о чем я тебя спрашивал?» → Scan §5 instead of dialog."""
    assert DialogMetaPolicy.is_dialog_meta_ask("о чем я тебя спрашивал?")
    window = DialogTurnWindow(
        thread_id="th",
        turns=(
            DialogTurn(thread_id="th", role="user", content="сравни файлы договор", seq=0, created_at=_NOW),
            DialogTurn(thread_id="th", role="assistant", content="Таблица сравнения", seq=1, created_at=_NOW),
            DialogTurn(thread_id="th", role="user", content="какой Основной долг", seq=2, created_at=_NOW),
            DialogTurn(thread_id="th", role="assistant", content="Долг …", seq=3, created_at=_NOW),
        ),
        limit=12,
    )
    text = DialogMetaPolicy.extractive_answer(window)
    assert "сравни файлы договор" in text
    assert "какой Основной долг" in text
    assert "Раздел 5" not in text


def test_symptom_elliptical_srok_stays_on_named_contract_b() -> None:
    """Two contracts → ask B → «а срок?» stays on B (no remint card)."""
    a = _cand("Договор_А.docx", days=1)
    b = _cand("Договор_Б.docx")
    sticky = last_mentioned_attachment_id((a, b), ("сравни оба", "что в Договор_Б.docx по сторонам"))
    follow = FileReferencePolicy.resolve(
        (a, b),
        hint_text="а срок?",
        active_document_id=sticky,
        cfg=resolver_config(),
        now=_NOW,
    )
    assert follow.status == "resolved"
    assert follow.attachment_id == b.attachment_id
    assert not FileChoiceCardPolicy.mintable(follow.candidates)
