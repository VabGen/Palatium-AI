# tests/unit/test_compare_column_filenames.py

"""Comparison side columns must show upload basenames, not draft/docx labels."""

from __future__ import annotations

from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock, TableBlock
from palatium_ai.domain.content.compare_columns import (
    apply_compare_column_filenames,
    label_compare_side_columns,
)


def test_label_compare_side_columns_replaces_generic_headers() -> None:
    labeled = label_compare_side_columns(
        ("Параметр", "Черновик (draft)", "Файл (docx)"),
        filenames=("Договор_оказания_услуг.docx", "Договор оказания услуг_2.docx"),
    )
    assert labeled == (
        "Параметр",
        "Договор_оказания_услуг.docx",
        "Договор оказания услуг_2.docx",
    )


def test_label_compare_side_columns_noop_when_width_mismatch() -> None:
    cols = ("Параметр", "A", "B", "C")
    assert label_compare_side_columns(cols, filenames=("a.docx", "b.docx")) == cols


def test_apply_compare_column_filenames_rewrites_table_block() -> None:
    doc = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        blocks=(
            TableBlock(
                columns=("Параметр", "Черновик (draft)", "Файл (docx)"),
                rows=(("Сумма", "5000", "3000"),),
            ),
            ParagraphBlock(text="Итог."),
        ),
        actions=(),
        meta=DocumentMeta(
            confidence=0.9,
            requires_review=False,
            source_refs=("Договор_1.docx", "Договор_2.docx"),
        ),
    )
    cleaned = apply_compare_column_filenames(
        doc,
        filenames=("Договор_1.docx", "Договор_2.docx"),
    )
    table = cleaned.blocks[0]
    assert isinstance(table, TableBlock)
    assert table.columns == ("Параметр", "Договор_1.docx", "Договор_2.docx")
    assert table.rows[0] == ("Сумма", "5000", "3000")


def test_requisites_followup_prefers_thread_over_knowledge() -> None:
    """Alive: after file compare, «реквизиты» must not default to empty «Знания»."""
    from palatium_ai.domain.policies.answer_source import AnswerSourceInputs, AnswerSourcePolicy

    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="какие реквизиты договора",
            has_thread_files=True,
            prior_user_file_bound=True,
            # P7-A2: «после сравнения» is a follow-up — referential by construction.
            refers_to_prior=True,
        )
    )
    assert decision.source == "thread_attachments"
    assert decision.source != "knowledge_corpus"
