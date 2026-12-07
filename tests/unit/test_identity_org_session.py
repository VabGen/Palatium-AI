# tests/unit/test_identity_org_session.py

"""SED session closes ``user.org`` — no «В какой организации…?» re-ask loop."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.application.services.identity_reply import render_identity_reply
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection, profile_entry_key
from palatium_ai.domain.memory.profile_slots import SLOT_QUESTION
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies import ContinuityPolicy
from palatium_ai.domain.policies.identity_org_session import IdentityOrgSessionPolicy


def _system_org_profile(*, org: str = "tenant-42") -> ProfileProjection:
    return ProfileProjection(
        user_id="u1",
        facts=(
            ProfileFact(
                entry_key=profile_entry_key("user.org"),
                slot="user.org",
                kind="fact",
                text=f"user.org: {org}",
                value=org,
                user_id="u1",
                origin="system",
                trust="verified",
                valid_at=datetime.now(UTC),
            ),
        ),
    )


def test_session_org_closes_ask() -> None:
    assert IdentityOrgSessionPolicy.may_ask_org(None, session_org_id="org-1") is False
    assert IdentityOrgSessionPolicy.may_ask_org(None, session_org_id=None) is True
    line = IdentityOrgSessionPolicy.render_org_line(None, session_org_id="org-1", lang="ru")
    assert line is not None
    assert "org-1" in line
    assert "?" not in line


def test_system_org_fact_closes_ask_without_session() -> None:
    profile = _system_org_profile()
    assert IdentityOrgSessionPolicy.may_ask_org(profile, session_org_id=None) is False
    line = IdentityOrgSessionPolicy.render_org_line(profile, session_org_id=None, lang="ru")
    assert line is not None
    assert "tenant-42" in line
    assert "?" not in line


def test_identity_reply_org_uses_session_not_question() -> None:
    org_q = SLOT_QUESTION["user.org"]["ru"]
    reply = render_identity_reply(
        None,
        locale="ru-RU",
        identity_ask_axis="user.org",
        session_org_id="sed-org",
    )
    assert org_q not in reply
    assert "sed-org" in reply
    assert "?" not in reply


def test_identity_reply_org_uses_system_fact_not_question() -> None:
    org_q = SLOT_QUESTION["user.org"]["ru"]
    reply = render_identity_reply(
        _system_org_profile(org="Acme"),
        locale="ru-RU",
        identity_ask_axis="user.org",
    )
    assert org_q not in reply
    assert "Acme" in reply
    assert "?" not in reply


def test_identity_reply_org_asks_when_no_tenant() -> None:
    org_q = SLOT_QUESTION["user.org"]["ru"]
    reply = render_identity_reply(None, locale="ru-RU", identity_ask_axis="user.org")
    assert reply == org_q


def test_answered_open_org_rejects_imperative_nominal() -> None:
    org_q = SLOT_QUESTION["user.org"]["ru"]
    assert (
        IdentityOrgSessionPolicy.answered_open_org_slot(
            prior_assistant_text=org_q,
            user_text="создай новый документ",
        )
        is False
    )
    assert (
        IdentityOrgSessionPolicy.answered_open_org_slot(
            prior_assistant_text=org_q,
            user_text="Ромашка",
        )
        is True
    )
    assert (
        IdentityOrgSessionPolicy.answered_open_org_slot(
            prior_assistant_text=org_q,
            user_text="я работаю в Ромашка",
        )
        is True
    )


def _org_slot_dialog() -> DialogTurnWindow:
    org_q = SLOT_QUESTION["user.org"]["ru"]
    return DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="user",
                content="какие у меня роли",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="assistant",
                content=org_q,
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
        limit=12,
    )


def test_continuity_unanswered_org_slot_escapes_with_sed() -> None:
    """After org slot ask, non-slot follow-ups must not re-ask; SED → edms me."""
    dialog = _org_slot_dialog()
    ctx = ContextualizerOutput(
        rewritten_query="создай новый документ",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="new ask",
    )
    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        grounding="none",
        identity_ask_axis="user.org",
        candidate_capabilities=(),
        confidence=0.95,
        reasoning="sticky org",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="создай новый документ",
        session_org_id="tenant-1",
    )
    assert effective.task_kind == "knowledge_request"
    assert effective.identity_ask_axis == "none"
    assert effective.answer_source == "edms_corpus"
    assert effective.requires_mcp is True
    assert "unanswered org-slot" in effective.reasoning or "sed session closes user.org" in effective.reasoning


def test_continuity_sed_about_me_routes_edms() -> None:
    """Living «обо мне» with SED session reads employee via edms, not empty memory prose."""
    dialog = _org_slot_dialog()
    ctx = ContextualizerOutput(
        rewritten_query="дай обо мне информацию",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        grounding="none",
        identity_ask_axis="none",
        candidate_capabilities=(),
        confidence=0.9,
        reasoning="unlabeled identity",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="дай обо мне информацию",
        session_org_id="tenant-1",
    )
    assert effective.task_kind == "knowledge_request"
    assert effective.memory_overview is False
    assert effective.answer_source == "edms_corpus"
    assert effective.requires_mcp is True
    assert "sed→edms me" in effective.reasoning


def test_continuity_roles_mislabel_routes_edms_not_org_slot() -> None:
    """«какие у меня роли» must not become the org slot card (EVAL E2)."""
    dialog = _org_slot_dialog()
    ctx = ContextualizerOutput(
        rewritten_query="какие у меня роли",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        grounding="none",
        identity_ask_axis="user.org",
        candidate_capabilities=(),
        confidence=0.95,
        reasoning="false org axis",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="какие у меня роли",
        session_org_id="tenant-1",
    )
    assert effective.task_kind == "knowledge_request"
    assert effective.identity_ask_axis == "none"
    assert effective.answer_source == "edms_corpus"
    assert effective.requires_mcp is True
    assert "edms self-identity" in effective.reasoning


def test_continuity_unlabeled_identity_without_sed_stays_living_overview() -> None:
    """No SED session: unlabeled identity still demotes to living memory overview."""
    dialog = _org_slot_dialog()
    ctx = ContextualizerOutput(
        rewritten_query="что ты обо мне знаешь?",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        grounding="none",
        identity_ask_axis="none",
        candidate_capabilities=(),
        confidence=0.8,
        reasoning="unlabeled identity",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="что ты обо мне знаешь?",
    )
    assert effective.task_kind == "social_conversation"
    assert effective.memory_overview is True
    assert effective.answer_source == "memory_facts"


def test_continuity_about_me_with_sed_bearer_only_routes_edms() -> None:
    """Live SED bearer without JWT org_id still routes «обо мне» to edms (chrome lock fix)."""
    dialog = _org_slot_dialog()
    ctx = ContextualizerOutput(
        rewritten_query="дай обо мне информацию",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        grounding="none",
        identity_ask_axis="none",
        candidate_capabilities=(),
        confidence=0.9,
        reasoning="unlabeled identity",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="дай обо мне информацию",
        has_sed_session=True,
    )
    assert effective.task_kind == "knowledge_request"
    assert effective.memory_overview is False
    assert effective.answer_source == "edms_corpus"
    assert effective.requires_mcp is True
    assert "sed→edms me" in effective.reasoning


def test_continuity_sed_session_closes_sticky_org_slot() -> None:
    """After org ask, «создай документ» with SED live must not re-ask organisation."""
    dialog = _org_slot_dialog()
    ctx = ContextualizerOutput(
        rewritten_query="создай новый документ",
        continuation_kind="new_topic",
        confidence=0.9,
        refers_to_prior=False,
        reasoning="self-contained",
    )
    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        grounding="none",
        identity_ask_axis="user.org",
        candidate_capabilities=(),
        confidence=0.95,
        reasoning="sticky org",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=dialog,
        raw_intent=raw,
        user_text="создай новый документ",
        has_sed_session=True,
    )
    assert effective.task_kind == "knowledge_request"
    assert effective.identity_ask_axis == "none"
    assert effective.answer_source == "edms_corpus"
    assert "sed session closes user.org" in effective.reasoning
