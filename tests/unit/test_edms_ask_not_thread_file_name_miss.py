"""EDMS / corpus asks must not invent local filename stems or sticky thread_file.

Alive 2026-12-03: «найди документ с контрагентом…» + «ищи в СЭД» looped on
named_file_absent / Select-files instead of edms.search_documents.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.mcp.edms_lexicon import text_signals_edms_corpus
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.continuity import ContinuityPolicy
from palatium_ai.domain.policies.file_reference import FileRefCandidate, FileReferencePolicy

_NOW = datetime(2026, 12, 3, 19, 0, tzinfo=UTC)


def _cands() -> list[FileRefCandidate]:
    return [
        FileRefCandidate(attachment_id=uuid4(), filename="Договор оказания услуг.docx"),
        FileRefCandidate(attachment_id=uuid4(), filename="Договор оказания услуг_2.docx"),
        FileRefCandidate(
            attachment_id=uuid4(),
            filename="Заявление об увеличении размера исковых требований.docx",
        ),
    ]


def test_counterparty_document_search_is_not_named_file_absent() -> None:
    r = FileReferencePolicy.resolve(
        _cands(),
        hint_text="найди документ с контрагентом 10 гор",
    )
    assert r.reason != "named_file_absent"
    assert FileReferencePolicy.promotes_thread_file_reread(r) is False


def test_edms_eval_document_pro_is_not_named_file_absent() -> None:
    """E5-style attribute («документ про …») is corpus search, not a local title."""
    r = FileReferencePolicy.resolve(_cands(), hint_text="Найди документ про акт сверки")
    assert r.reason != "named_file_absent"
    assert FileReferencePolicy.promotes_thread_file_reread(r) is False


def test_true_local_name_miss_still_promotes() -> None:
    contracts_only = [
        FileRefCandidate(attachment_id=uuid4(), filename="Договор оказания услуг.docx"),
        FileRefCandidate(attachment_id=uuid4(), filename="Договор оказания услуг_2.docx"),
    ]
    r = FileReferencePolicy.resolve(contracts_only, hint_text="перечитай файл заявление")
    assert r.status == "no_match"
    assert r.reason == "named_file_absent"
    assert FileReferencePolicy.promotes_thread_file_reread(r) is True


def test_ne_faily_sed_does_not_name_miss_sed() -> None:
    r = FileReferencePolicy.resolve(_cands(), hint_text="да не файлы а в СЭД")
    assert (r.requested_name or "").casefold() != "сэд"
    assert FileReferencePolicy.promotes_thread_file_reread(r) is False
    assert text_signals_edms_corpus("да не файлы а в СЭД") is True


def test_counterparty_ask_does_not_promote_thread_file_with_uploads() -> None:
    """First turn: attributive «документ с …» must not sticky-fence local uploads."""
    intent = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=True,
        grounding="optional",
        confidence=0.9,
        reasoning="edms",
    )
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=intent,
        has_turn_attachments=False,
        user_text="найди документ с контрагентом 10 гор",
        thread_file_named=False,
        has_thread_files=True,
    )
    assert FileReferencePolicy.ask_is_attributive_document_probe("найди документ с контрагентом 10 гор")
    # Conjunction after plural uploads is NOT an attributive corpus probe.
    assert not FileReferencePolicy.ask_is_attributive_document_probe("прочитай полностью файлы и дай полное сравнение")
    assert FileReferencePolicy.ask_binds_thread_storage("прочитай полностью файлы и дай полное сравнение")
    assert eff.file_reference != "thread_file"
    assert eff.answer_source == "edms_corpus"
    assert eff.clarify_answer_source is True


def test_sed_correction_does_not_keep_thread_file() -> None:
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                thread_id="t1",
                role="user",
                content="найди документ с контрагентом 10 гор",
                seq=0,
                created_at=_NOW,
            ),
            DialogTurn(
                thread_id="t1",
                role="assistant",
                content="Файл с именем «контрагентом» не найден",
                seq=1,
                created_at=_NOW,
            ),
        ),
        limit=12,
    )
    intent = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=True,
        grounding="optional",
        confidence=0.9,
        reasoning="edms",
    )
    ctx = ContextualizerOutput(
        rewritten_query="ищи в СЭД",
        continuation_kind="answer",
        refers_to_prior=True,
        confidence=0.9,
        reasoning="corr",
    )
    eff = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=window,
        raw_intent=intent,
        has_turn_attachments=False,
        user_text="ищи в СЭД",
        thread_file_named=False,
        has_thread_files=True,
    )
    assert eff.file_reference != "thread_file"
    assert eff.answer_source == "edms_corpus"
    assert text_signals_edms_corpus("ищи в СЭД") is True
