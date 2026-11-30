# tests/contract/test_prompt_assembly_dialog_messages.py

"""История в промпте — живые реплики, а не строка внутри system (SPEC-003 §5, I4).

Приёмник — ``PromptAssemblyParts.dialog_messages``. Контракт:

* история идёт ``ChatMessage`` с ролью реплики, а не текстом ``user: …`` внутри системного
  блока: модель должна видеть чередование ролей;
* два источника истории в одном промпте запрещены (иначе история дублируется);
* история не попадает под prefix-cache — кэшируется только stable-префикс.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.policies.prompt_assembly import (
    PromptAssemblyParts,
    PromptAssemblyPolicy,
)


def _history() -> tuple[Message, ...]:
    return (
        Message(role="user", origin="user_typed", content="разбери заявку"),
        Message(role="assistant", origin="history", content="разбираю"),
    )


def test_dialog_messages_keep_real_roles() -> None:
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(
            system_identity="Ты ассистент.",
            dialog_messages=_history(),
            user_content="что дальше?",
        )
    )

    assert [(m.role, m.content) for m in assembled.messages] == [
        ("system", assembled.messages[0].content),
        ("user", "разбери заявку"),
        ("assistant", "разбираю"),
        ("user", "что дальше?"),
    ]
    PromptAssemblyPolicy.assert_tier_invariants(assembled)


def test_history_is_not_glued_into_a_system_block() -> None:
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(system_identity="id", dialog_messages=_history(), user_content="q")
    )
    system_text = "\n".join(m.content for m in assembled.messages if m.role == "system")

    assert "разбери заявку" not in system_text
    assert "user:" not in system_text


def test_history_sits_after_context_and_before_volatile_system() -> None:
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(
            system_identity="id",
            memory_block="- факт",
            dialog_messages=_history(),
            timestamp="2026-11-19T00:00:00Z",
            user_content="q",
        )
    )
    roles = [m.role for m in assembled.messages]
    content = [m.content for m in assembled.messages]

    context_index = next(i for i, text in enumerate(content) if "факт" in text)
    history_index = content.index("разбери заявку")
    volatile_index = next(i for i, text in enumerate(content) if "Timestamp" in text or "2026-11-19" in text)

    assert context_index < history_index < volatile_index
    assert roles[-1] == "user"


def test_only_the_stable_prefix_is_cache_marked() -> None:
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(system_identity="id", dialog_messages=_history(), user_content="q")
    )

    assert assembled.messages[0].cache_control == "ephemeral"
    assert all(m.cache_control is None for m in assembled.messages[1:])


def test_two_history_sources_are_rejected() -> None:
    with pytest.raises(ValueError, match="not both"):
        PromptAssemblyParts(
            system_identity="id",
            dialog_messages=_history(),
            dialog_block="user: старый путь",
            user_content="q",
        )


def test_empty_dialog_messages_keep_legacy_block_path() -> None:
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(
            system_identity="id",
            dialog_block="user: legacy",
            user_content="q",
        )
    )
    volatile = next(m for m in assembled.messages if "legacy" in m.content)
    assert volatile.role == "system"
