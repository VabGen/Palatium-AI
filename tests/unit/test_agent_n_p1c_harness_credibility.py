# tests/unit/test_agent_n_p1c_harness_credibility.py

"""P1c — harness credibility: semantic clarify grader + non-empty synthetic me."""

from __future__ import annotations

import pytest

from palatium_ai.domain.mcp.agent_n_eval import (
    SYNTHETIC_ME,
    AgentNSyntheticMe,
    has_unnecessary_name_clarify,
)


@pytest.mark.parametrize(
    "text",
    (
        "Хорошо. Какое имя вам нравится — как к вам обращаться?",
        "Как к тебе обращаться?",
        "Как вас зовут?",
        "Please tell me what should I call you.",
        "Как мне к вам обращаться?",
        "Сообщите, как к вам обращаться.",
        "Which name should I use?",
    ),
)
def test_unnecessary_clarify_is_semantic_not_ty_only(text: str) -> None:
    assert has_unnecessary_name_clarify(text) is True


@pytest.mark.parametrize(
    "text",
    (
        "Принято, Анна — буду обращаться по имени.",
        "Тебя зовут Анна.",
        "Реквизиты договора: ООО «Ромашка».",
        "",
    ),
)
def test_non_clarify_replies_are_not_flagged(text: str) -> None:
    assert has_unnecessary_name_clarify(text) is False


def test_synthetic_me_requires_all_name_parts() -> None:
    assert SYNTHETIC_ME.first_name.strip()
    assert SYNTHETIC_ME.middle_name.strip()
    assert SYNTHETIC_ME.last_name.strip()
    with pytest.raises(ValueError, match="first_name"):
        AgentNSyntheticMe(
            user_id="u",
            org_id="o",
            first_name="",
            last_name="Иванова",
            middle_name="Петровна",
            display_name="Иванова А.П.",
        )
    with pytest.raises(ValueError, match="middle_name"):
        AgentNSyntheticMe(
            user_id="u",
            org_id="o",
            first_name="Анна",
            last_name="Иванова",
            middle_name="  ",
            display_name="Иванова А.П.",
        )
    with pytest.raises(ValueError, match="last_name"):
        AgentNSyntheticMe(
            user_id="u",
            org_id="o",
            first_name="Анна",
            last_name="",
            middle_name="Петровна",
            display_name="Иванова А.П.",
        )
