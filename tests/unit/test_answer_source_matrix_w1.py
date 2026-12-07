"""W1 shadow: AnswerSourcePolicy.resolve covers SPEC-008 matrix S1–S10.

Continuity/Planner not wired yet — policy-only contract.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.policies.answer_source import AnswerSourceInputs, AnswerSourcePolicy
from palatium_ai.domain.types.axes import AnswerSource


def _dec(
    text: str,
    *,
    has_thread_files: bool = False,
    has_turn_attachments: bool = False,
    thread_file_named: bool = False,
    prior_user_file_bound: bool = False,
    refers_to_prior: bool = False,
    attachment_scope: str = "auto",
    edms_capability_available: bool = True,
    task_kind: str = "knowledge_request",
) -> AnswerSource:
    return AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text=text,
            has_thread_files=has_thread_files,
            has_turn_attachments=has_turn_attachments,
            thread_file_named=thread_file_named,
            prior_user_file_bound=prior_user_file_bound,
            refers_to_prior=refers_to_prior,
            attachment_scope=attachment_scope,
            edms_capability_available=edms_capability_available,
            task_kind=task_kind,
        )
    ).source


def test_s1_attributive_counterparty_is_edms_not_thread() -> None:
    source = _dec(
        "найди документ с контрагентом 10 гор",
        has_thread_files=True,
    )
    assert source == "edms_corpus"
    assert source != "thread_attachments"


def test_s2_explicit_sed_cue_over_prior_file_miss() -> None:
    source = _dec(
        "ищи в СЭД",
        has_thread_files=True,
        prior_user_file_bound=True,
        thread_file_named=True,
    )
    assert source == "edms_corpus"


def test_s3_reject_local_sed() -> None:
    source = _dec(
        "да не файлы а в СЭД",
        has_thread_files=True,
        prior_user_file_bound=True,
    )
    assert source == "edms_corpus"


def test_s4_true_local_name_miss_is_thread() -> None:
    source = _dec(
        "перечитай файл заявление",
        has_thread_files=True,
        thread_file_named=True,
    )
    assert source == "thread_attachments"


def test_s5_elliptical_deepen_over_file_prior() -> None:
    # P7-A2: a deepen is referential — the fixture states the axis it always assumed.
    source = _dec(
        "а подробнее",
        has_thread_files=True,
        prior_user_file_bound=True,
        refers_to_prior=True,
    )
    assert source == "thread_attachments"


def test_s6_identity_is_memory_not_thread() -> None:
    source = _dec(
        "что ты знаешь обо мне",
        has_thread_files=True,
        task_kind="identity_question",
    )
    assert source == "memory_facts"


def test_s7_dialog_meta_is_transcript() -> None:
    source = _dec(
        "о чем я тебя спрашивал?",
        has_thread_files=True,
        prior_user_file_bound=True,
    )
    assert source == "dialog_transcript"


def test_s8_this_turn_upload() -> None:
    source = _dec(
        "что в этом файле?",
        has_turn_attachments=True,
        has_thread_files=True,
    )
    assert source == "thread_attachments"


def test_s9_compare_scope_all() -> None:
    source = _dec(
        "сравни файлы",
        has_thread_files=True,
        attachment_scope="all",
    )
    assert source == "thread_attachments"


def test_plural_files_and_compare_is_thread_not_knowledge() -> None:
    """Alive: «файлы и …» must not look like «документ с …» → «Знания»."""
    source = _dec(
        "прочитай полностью файлы и дай полное сравнение",
        has_thread_files=True,
    )
    assert source == "thread_attachments"
    assert source != "knowledge_corpus"
    assert source != "edms_corpus"


def test_continue_over_file_prior_is_thread_not_knowledge() -> None:
    """Alive: «продолжай» after file-compare clarify must stay on uploads.

    P7-A2: a continue shell is referential; the fixture states ``refers_to_prior``
    instead of relying on the absent axis being read as consent.
    """
    source = _dec(
        "продолжай",
        has_thread_files=True,
        prior_user_file_bound=True,
        refers_to_prior=True,
    )
    assert source == "thread_attachments"


def test_s10_edms_eval_document_pro() -> None:
    source = _dec(
        "Найди документ про акт сверки",
        has_thread_files=True,
    )
    assert source == "edms_corpus"


def test_employee_lookup_is_edms_not_knowledge() -> None:
    """Alive: «найди сотрудника» must light СЭД chrome, not Знания."""
    source = _dec("найди сотрудника вабищевич", has_thread_files=False)
    assert source == "edms_corpus"


def test_s1_without_edms_capability_falls_to_knowledge() -> None:
    source = _dec(
        "найди документ с контрагентом 10 гор",
        has_thread_files=True,
        edms_capability_available=False,
    )
    assert source == "knowledge_corpus"


@pytest.mark.parametrize(
    "text,expected",
    (
        ("спасибо", "none"),
        ("", "none"),
    ),
)
def test_phatic_and_empty(text: str, expected: AnswerSource) -> None:
    assert _dec(text, has_thread_files=True) == expected
