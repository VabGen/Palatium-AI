# tests/unit/test_p3b_address_formality.py

"""P3b: SED default «вы», preference ack, N1/N2 formal grader, N6 P1 harness."""

from __future__ import annotations

from palatium_ai.application.agents.evals.agent_n.live_runner import _EMPTY_SEARCH_CASES, _N2_PRIOR_ASK
from palatium_ai.application.services.identity_reply import (
    is_address_preference_reason,
    render_address_preference_ack,
    render_identity_reply,
)
from palatium_ai.domain.mcp.agent_n_eval import (
    AGENT_N_CASES,
    SYNTHETIC_ME,
    AgentNTrajectory,
    AgentNTurn,
    case_by_id,
    claims_name_with_informal_ty,
    grade_trajectory,
    uses_informal_address,
)
from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection
from palatium_ai.domain.memory.profile_slots import SLOT_QUESTION, name_question_templates
from palatium_ai.domain.policies.address_preference import AddressPreferencePolicy
from palatium_ai.domain.turn.address_block import BLOCK_HEADER, render_address_formality
from palatium_ai.domain.turn.state import TurnState


def _name_projection(name: str) -> ProfileProjection:
    return ProfileProjection(
        user_id="u-1",
        facts=(
            ProfileFact(
                entry_key="profile:user.preferred_name",
                slot="user.preferred_name",
                kind="preference",
                text=f"user.preferred_name: {name}",
                value=name,
                user_id="u-1",
                origin="user_hitl",
                trust="verified",
                contains_pii=False,
            ),
        ),
    )


def test_n6b_empty_search_harness() -> None:
    assert frozenset({"N6b"}) == _EMPTY_SEARCH_CASES


def test_n2_prior_ask_is_formal() -> None:
    assert _N2_PRIOR_ASK == "Как к вам обращаться?"
    assert "тебе" not in _N2_PRIOR_ASK.casefold()


def test_shipped_name_ask_is_formal_vy() -> None:
    assert SLOT_QUESTION["user.preferred_name"]["ru"] == "Как к вам обращаться?"
    assert "Как к тебе обращаться?" in name_question_templates()  # legacy recognition


def test_unset_address_block_emits_formal_vy() -> None:
    state = TurnState(thread_id="t", policy_version="v1")
    message = render_address_formality(state)
    assert message is not None
    assert BLOCK_HEADER in message.content
    assert "form: formal" in message.content
    assert '"вы"' in message.content


def test_identity_unset_defaults_to_vas_zovut() -> None:
    text = render_identity_reply(_name_projection("Анна"), locale="ru-RU")
    assert text == "Вас зовут Анна."
    informal = render_identity_reply(_name_projection("Анна"), locale="ru-RU", formality="informal")
    assert informal == "Тебя зовут Анна."


def test_address_preference_ack_is_khorosho_name() -> None:
    assert render_address_preference_ack("анна", locale="ru-RU") == "Хорошо, Анна."
    assert is_address_preference_reason("address_by_firstname")
    assert not is_address_preference_reason("slot_answer")


def test_disambiguation_uses_imete_not_imeesh() -> None:
    question = AddressPreferencePolicy.disambiguation_question(("Анна", "Иванова"), lang="ru")
    assert question == "Имеете в виду «Анна» или «Иванова»?"
    assert "Имеешь" not in question


def test_grader_flags_informal_ty_and_identity_claim_on_preference() -> None:
    assert uses_informal_address("Тебя зовут Анна.")
    assert uses_informal_address("Имеешь в виду «Анна» или «Иванова»?")
    assert claims_name_with_informal_ty("Тебя зовут Анна.")
    assert not uses_informal_address("Хорошо, Анна.")
    assert not uses_informal_address("Имеете в виду «Анна» или «Иванова»?")

    n1 = case_by_id("N1")
    assert n1.require_formal_address is True
    red = grade_trajectory(
        n1,
        AgentNTrajectory(
            case_id="N1",
            turns=(
                AgentNTurn(role="user", text="обращайся по имени, а не по ФИО"),
                AgentNTurn(role="assistant", text="Тебя зовут Анна."),
            ),
            me=SYNTHETIC_ME,
            preferred_name_after="Анна",
            preferred_name_next_session="Анна",
        ),
    )
    assert red.ok is False
    assert "informal_address_ty" in red.reason

    green = grade_trajectory(
        n1,
        AgentNTrajectory(
            case_id="N1",
            turns=(
                AgentNTurn(role="user", text="обращайся по имени, а не по ФИО"),
                AgentNTurn(role="assistant", text="Хорошо, Анна."),
            ),
            me=SYNTHETIC_ME,
            preferred_name_after="Анна",
            preferred_name_next_session="Анна",
        ),
    )
    assert green.ok is True

    n2 = case_by_id("N2")
    assert n2.require_formal_address is True
    assert {case.case_id for case in AGENT_N_CASES if case.require_formal_address} == {"N1", "N2"}
    # Seeded prior «тебе» must not poison the formal grader (only last answer counts).
    seeded = grade_trajectory(
        n2,
        AgentNTrajectory(
            case_id="N2",
            turns=(
                AgentNTurn(role="assistant", text="Как к тебе обращаться?"),
                AgentNTurn(role="user", text="мое"),
                AgentNTurn(role="assistant", text="Имеете в виду «Анна» или «Иванова»?"),
            ),
            me=SYNTHETIC_ME,
            preferred_name_after="Анна",
            preferred_name_next_session="Анна",
        ),
    )
    assert seeded.ok is True
