# tests/unit/test_answer_source_chrome_plan.py

"""P2: chrome multi_file must match an enforceable plural storage plan."""

from __future__ import annotations

from palatium_ai.domain.policies.answer_source_chrome import AnswerSourceChromePolicy


def test_chrome_multi_when_scope_all_attachments() -> None:
    chrome = AnswerSourceChromePolicy.resolve(
        answer_source="thread_attachments",
        attachment_scope="all",
    )
    assert chrome.multi_file_compare is True
    assert chrome.kind == "attachments"


def test_plan_honors_multi_requires_read_attachment() -> None:
    assert AnswerSourceChromePolicy.plan_honors_multi(
        multi_file_compare=True,
        attachment_scope="all",
        tool_name="read_attachment",
    )
    assert not AnswerSourceChromePolicy.plan_honors_multi(
        multi_file_compare=True,
        attachment_scope="all",
        tool_name="search_knowledge",
    )
    assert not AnswerSourceChromePolicy.plan_honors_multi(
        multi_file_compare=True,
        attachment_scope="auto",
        tool_name="read_attachment",
    )
    assert AnswerSourceChromePolicy.plan_honors_multi(
        multi_file_compare=False,
        attachment_scope="auto",
        tool_name="search_knowledge",
    )
