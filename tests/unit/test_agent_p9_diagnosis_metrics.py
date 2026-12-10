"""Diagnosis metrics of the P9 harness (not product gates).

``invented_file_names`` used to compare the answer with the upload *display* names while
the product writes the storage *basename* into the fence and the answer, so the metric
flagged the product's own real files. These tests pin the comparison rules.
"""

from __future__ import annotations

from palatium_ai.application.agents.evals.agent_p9.diagnosis import (
    REAL_FILE_NAMES,
    answer_similarity,
    invented_file_names,
    sources_used,
)


def test_storage_basename_of_a_real_file_is_not_invented() -> None:
    basename = REAL_FILE_NAMES[0].replace(" ", "_")
    assert invented_file_names(f"Файл {basename} разобран.") == ()


def test_display_name_of_a_real_file_is_not_invented() -> None:
    assert invented_file_names(f"В файле {REAL_FILE_NAMES[1]} есть пункт 4.") == ()


def test_leading_words_before_a_real_label_are_not_invented() -> None:
    basename = REAL_FILE_NAMES[2].replace(" ", "_")
    assert invented_file_names(f"Черновик и {basename} — разные вещи") == ()


def test_a_label_absent_from_the_thread_is_reported() -> None:
    assert invented_file_names("Сравнил с Договор_15_2026.docx") == ("Договор_15_2026.docx",)


def test_similarity_is_zero_without_a_previous_answer() -> None:
    assert answer_similarity("", "любой текст") == 0.0
    assert answer_similarity("одни и те же слова", "одни и те же слова") == 1.0


def test_sources_used_reads_the_researcher_output() -> None:
    values = {"execution": {"output": {"sources_used": ("edms.search_documents",)}}}
    assert sources_used(values) == ("edms.search_documents",)


def test_sources_used_is_empty_without_a_researcher_output() -> None:
    assert sources_used({}) == ()
    assert sources_used({"execution": None}) == ()
