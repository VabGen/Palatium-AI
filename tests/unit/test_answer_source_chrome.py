# tests/unit/test_answer_source_chrome.py

"""Composer chrome map for Continuity ``answer_source`` (ADR 0032 — status, not router)."""

from __future__ import annotations

from palatium_ai.domain.policies.answer_source_chrome import (
    ANSWER_SOURCE_CHROME_KINDS,
    AnswerSourceChromePolicy,
)
from palatium_ai.domain.types.axes import ANSWER_SOURCES


def test_chrome_kinds_are_closed() -> None:
    assert AnswerSourceChromePolicy.closed_kinds() == frozenset(ANSWER_SOURCE_CHROME_KINDS)


def test_primary_worlds_map_to_status_chips() -> None:
    assert AnswerSourceChromePolicy.resolve(answer_source="knowledge_corpus").kind == "knowledge"
    assert AnswerSourceChromePolicy.resolve(answer_source="edms_corpus").kind == "edms"
    assert AnswerSourceChromePolicy.resolve(answer_source="thread_attachments").kind == "attachments"


def test_clarify_overrides_chip_kind() -> None:
    chrome = AnswerSourceChromePolicy.resolve(
        answer_source="edms_corpus",
        clarify_answer_source=True,
    )
    assert chrome.kind == "clarify_source"
    assert chrome.clarify is True
    assert chrome.multi_file_compare is False


def test_multi_file_compare_only_when_attachments_and_scope_all() -> None:
    compare = AnswerSourceChromePolicy.resolve(
        answer_source="thread_attachments",
        attachment_scope="all",
    )
    assert compare.multi_file_compare is True
    single = AnswerSourceChromePolicy.resolve(
        answer_source="thread_attachments",
        attachment_scope="single",
    )
    assert single.multi_file_compare is False
    edms_all = AnswerSourceChromePolicy.resolve(
        answer_source="edms_corpus",
        attachment_scope="all",
    )
    assert edms_all.multi_file_compare is False


def test_unknown_source_collapses_to_none() -> None:
    chrome = AnswerSourceChromePolicy.resolve(answer_source="not-a-world")
    assert chrome.kind == "none"
    assert chrome.answer_source == "none"


def test_every_answer_source_has_a_chrome_kind() -> None:
    for source in ANSWER_SOURCES:
        chrome = AnswerSourceChromePolicy.resolve(answer_source=source)
        assert chrome.kind in ANSWER_SOURCE_CHROME_KINDS
        assert chrome.answer_source == source
