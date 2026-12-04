# src/palatium_ai/domain/turn/address_block.py

"""Блок ``ADDRESS FORMALITY`` — каким регистром отвечать этому пользователю (C4).

Зачем отдельный блок. Регистр «вы/ты» теперь хранится в ``TurnState``, но писатель его не
видит, пока блок не доедет до промпта: без этого поле состояния было бы записано и забыто, и
ответы продолжали бы переключаться между формами в одном треде.

P3b / SED: при ``unset`` (нет свидетельства пользователя) в промпт уходит **formal**
(«вы») — продуктовый дефолт для ответов СЭД. Informal («ты») только после evidence
пользователя (C4). ``TurnState`` по-прежнему хранит ``unset`` до первого evidence;
блок лишь проецирует дефолт на писателя.
"""

from __future__ import annotations

from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.turn.state import AddressFormality, TurnState

#: Ярлык блока. Не переводится: на него ссылаются спека и промпт писателя.
BLOCK_HEADER = "ADDRESS FORMALITY (turn state):"

_INSTRUCTIONS: dict[str, tuple[str, str]] = {
    "informal": (
        "- form: informal",
        '- instruction: address the user with the informal second person ("ты").',
    ),
    "formal": (
        "- form: formal",
        '- instruction: address the user with the polite second person ("вы").',
    ),
}


def render_address_formality(state: TurnState) -> Message | None:
    """``system``-сообщение о регистре хода; ``unset`` → formal (SED default «вы»)."""
    formality: AddressFormality = state.address_formality
    # Product default for SED: polite «вы» until the user proves «ты».
    effective: AddressFormality = "formal" if formality == "unset" else formality
    lines = _INSTRUCTIONS.get(effective)
    if lines is None:
        return None
    return Message(role="system", origin="turn_state", content="\n".join((BLOCK_HEADER, *lines)))


__all__ = ["BLOCK_HEADER", "render_address_formality"]
