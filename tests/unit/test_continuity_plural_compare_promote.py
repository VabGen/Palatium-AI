# tests/unit/test_continuity_plural_compare_promote.py

"""Living multi-file compare: Continuity promotes scope=all → MinIO plural read."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies import ContinuityPolicy
from palatium_ai.domain.policies.file_reference import FileReferencePolicy


def _dialog() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="user",
                content="сделай полный разбор файла",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="assistant",
                content="Паспорт договора…",
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
        limit=12,
    )


def test_ask_targets_plural_uploads() -> None:
    assert FileReferencePolicy.ask_targets_plural_uploads("сравни файлы договор") is True
    assert FileReferencePolicy.ask_targets_plural_uploads("сравни оба файла") is True
    assert FileReferencePolicy.ask_targets_plural_uploads("сделай полный разбор файла") is False


def test_continuity_promotes_plural_compare_to_all_thread_files() -> None:
    """«сравни файлы договор» with two thread uploads must re-read every file."""
    dialog = _dialog()
    ctx = ContextualizerOutput(
        rewritten_query="сравни файлы договор",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding="required",
        grounding_reason="files",
        file_reference="thread_file",
        attachment_scope="auto",
        response_shape="auto",
        candidate_capabilities=("summarize",),
        confidence=0.9,
        reasoning="compare files but scope left auto",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="сравни файлы договор",
        has_thread_files=True,
    )
    assert effective.file_reference == "thread_file"
    assert effective.attachment_scope == "all"
    assert effective.answer_source == "thread_attachments"
    assert effective.requires_mcp is True


def test_singular_file_ask_does_not_force_all() -> None:
    dialog = _dialog()
    ctx = ContextualizerOutput(
        rewritten_query="сделай полный разбор файла",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=True,
        grounding="required",
        file_reference="thread_file",
        attachment_scope="single",
        response_shape="document_analysis",
        candidate_capabilities=("summarize",),
        confidence=0.9,
        reasoning="one file",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="сделай полный разбор файла",
        has_thread_files=True,
        thread_file_named=True,
    )
    assert effective.attachment_scope != "all"


def test_upload_compare_rereads_all_thread_files_not_prior_summary() -> None:
    """New upload + «сравни с файлом…» must MinIO-read every file; prior stays off.

    Alive screenshot: table column «Текст в запросе» came from the previous summary
    because attachment turn cleared ``thread_file`` and left only the new fence.
    """
    dialog = _dialog()
    ctx = ContextualizerOutput(
        rewritten_query="сравни с файлом договор и покажи отличия",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained compare",
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding="required",
        grounding_reason="files",
        file_reference="none",
        attachment_scope="auto",
        response_shape="comparison_table",
        candidate_capabilities=("summarize",),
        confidence=0.9,
        reasoning="compare upload vs named thread file; scope left auto",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="сравни с файлом договор и покажи отличия",
        has_thread_files=True,
        has_turn_attachments=True,
    )
    assert effective.file_reference == "thread_file"
    assert effective.attachment_scope == "all"
    assert effective.answer_source == "thread_attachments"
    assert effective.requires_mcp is True
    assert effective.trust_prior_for_workers is False
    assert effective.prior_context is None


def test_full_read_and_compare_promotes_all_not_knowledge() -> None:
    """«прочитай полностью файлы и дай полное сравнение» → MinIO all, not «Знания»."""
    dialog = _dialog()
    ctx = ContextualizerOutput(
        rewritten_query="прочитай полностью файлы и дай полное сравнение",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding="required",
        file_reference="none",
        attachment_scope="auto",
        response_shape="auto",
        candidate_capabilities=("summarize",),
        confidence=0.9,
        reasoning="plural files compare; scope left auto",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="прочитай полностью файлы и дай полное сравнение",
        has_thread_files=True,
    )
    assert effective.answer_source == "thread_attachments"
    assert effective.file_reference == "thread_file"
    assert effective.attachment_scope == "all"
    assert effective.requires_mcp is True


def test_continue_after_file_compare_stays_on_attachments() -> None:
    """«продолжай» after plural-files ask must not flip to knowledge_corpus."""
    dialog = _dialog()
    # Prior user ask was the plural compare (file-bound).
    dialog = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="user",
                content="прочитай полностью файлы и дай полное сравнение",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="assistant",
                content="В этом диалоге несколько файлов…",
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
        limit=12,
    )
    ctx = ContextualizerOutput(
        rewritten_query="продолжай",
        continuation_kind="format",
        confidence=0.9,
        refers_to_prior=True,
        transformation="expand",
        reasoning="continue",
        prior_assistant_excerpt="В этом диалоге несколько файлов…",
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding="optional",
        file_reference="none",
        attachment_scope="auto",
        candidate_capabilities=("summarize",),
        confidence=0.9,
        reasoning="continue",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="продолжай",
        has_thread_files=True,
    )
    assert effective.answer_source == "thread_attachments"
    assert effective.answer_source != "knowledge_corpus"


def test_named_thread_file_plus_upload_promotes_all_without_comparison_shape() -> None:
    """P1 structural two-referent: this-turn upload + named prior file → scope=all.

    Alive gap: Intent left ``response_shape=auto`` / singular «файлом»; named
    early-return used to bind only the prior file and drop the upload side.
    """
    dialog = _dialog()
    ctx = ContextualizerOutput(
        rewritten_query="сравни с файлом договор и покажи отличия",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding="required",
        file_reference="none",
        attachment_scope="auto",
        response_shape="auto",
        candidate_capabilities=("summarize",),
        confidence=0.9,
        reasoning="compare upload vs named file; shape left auto",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="сравни с файлом договор и покажи отличия",
        has_thread_files=True,
        has_turn_attachments=True,
        thread_file_named=True,
    )
    assert effective.file_reference == "thread_file"
    assert effective.attachment_scope == "all"
    assert effective.answer_source == "thread_attachments"
    assert effective.requires_mcp is True


def test_upload_without_compare_does_not_force_all() -> None:
    """This-turn fence alone owns a singular file ask — no plural MinIO promote."""
    dialog = _dialog()
    ctx = ContextualizerOutput(
        rewritten_query="сделай полный разбор файла",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=True,
        grounding="required",
        file_reference="none",
        attachment_scope="auto",
        response_shape="document_analysis",
        candidate_capabilities=("summarize",),
        confidence=0.9,
        reasoning="analyze this upload",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="сделай полный разбор файла",
        has_thread_files=True,
        has_turn_attachments=True,
    )
    assert effective.attachment_scope != "all"
    assert effective.file_reference != "thread_file"
    assert effective.trust_prior_for_workers is False
    assert effective.prior_context is None
