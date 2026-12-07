# tests/unit/test_edms_self_identity_lexicon.py

"""EDMS self-identity cues (EVAL E1/E2) — not profile ``user.org``."""

from __future__ import annotations

from palatium_ai.domain.mcp.edms_lexicon import text_signals_edms_self_identity
from palatium_ai.domain.policies.answer_source import AnswerSourceInputs, AnswerSourcePolicy
from palatium_ai.domain.policies.identity_ask import IdentityAskPolicy


def test_roles_and_department_signal_self_identity() -> None:
    assert text_signals_edms_self_identity("какие у меня роли") is True
    assert text_signals_edms_self_identity("Мои роли и подразделение") is True
    assert text_signals_edms_self_identity("Кто я в СЭД?") is True


def test_name_ask_is_not_edms_self_identity() -> None:
    assert text_signals_edms_self_identity("как меня зовут?") is False
    assert text_signals_edms_self_identity("что ты знаешь обо мне") is False
    assert text_signals_edms_self_identity("кто написал этот файл") is False


def test_admits_memory_lookup_rejects_org_for_roles_ask() -> None:
    assert (
        IdentityAskPolicy.admits_memory_lookup(
            task_kind="identity_question",
            identity_ask_axis="user.org",
            confidence=0.95,
            user_text="какие у меня роли",
        )
        is False
    )
    assert (
        IdentityAskPolicy.admits_memory_lookup(
            task_kind="identity_question",
            identity_ask_axis="user.org",
            confidence=0.95,
            user_text="в какой компании ты меня записал",
        )
        is True
    )


def test_answer_source_roles_is_edms_not_memory() -> None:
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="какие у меня роли",
            task_kind="identity_question",
            has_thread_files=True,
        )
    )
    assert decision.source == "edms_corpus"
    assert decision.reason == "edms_self_identity"
