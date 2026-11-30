# src/palatium_ai/domain/dialog/messages.py

"""Реплика диалога — контракт того, что реально видит модель (SPEC-003 §4).

Отдельный тип от ``domain/agents/messages.py``: там контракт агента (``AgentInput`` /
``AgentOutput``, 030), здесь — одна реплика транскрипта. Смешивать их нельзя (050).

I4. ``role="user"`` означает *слова, которые набрал человек*, и ничего больше. HITL-ответ,
результат инструмента, факт памяти, персона и служебный протокол ``<<<…>>>`` в прошлой
жизни приходили как реплики пользователя, поэтому модель училась на собственной сантехнике
(«Меня зовут Palatium AI»). Валидатор закрывает это на конструкторе, а не на чтении.

I5. Реплика либо входит в контекст целиком, либо заменяется другой репликой (компакция,
заглушка tool-результата). Валидатор здесь не нужен, но тип обязан хранить ``content``
неизменным: обрезка текста — это потеря требования пользователя, а не экономия токенов.
"""

from __future__ import annotations

from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.core.prompting.fences import SERVICE_MARKER

Role = Literal["system", "user", "assistant", "tool"]
"""Роль в терминах провайдера. Других ролей протокол не знает."""

Origin = Literal[
    "user_typed",
    "hitl_resume",
    "tool_result",
    "memory_facts",
    "memory_inferred",
    "memory_notes",
    "persona",
    "history",
    "compaction",
    "turn_state",
    "correction_guard",
]
"""Откуда взялась реплика. Origin — причина, по которой у неё именно эта роль (I4).

``memory_inferred`` — выведенный, **не подтверждённый** факт о пользователе. Отдельный origin
от ``memory_facts`` не косметика: по нему потребитель (тест, аудит) отличает банк догадок, не
разбирая строки, а заголовок блока держит статус, когда строка прочитана без хвостовой пометки
(ADR 0008).

``memory_notes`` — заметка пользователя из этого треда (scratchpad-пин: «сравни файлы A и B»).
Это не факт о человеке и не находка recall: пин — прямая просьба, и его блок называется иначе,
чтобы модель не путала обязательное со справочным (D4b-2).

``turn_state`` — блок состояния хода (активный документ, разрешённые вложения): инструкция
движка, а не речь пользователя и не факт из профиля. Отдельный origin не даёт выдать такой
блок за слова человека или за факт о нём (I4/I8).

``correction_guard`` — строка «прежние утверждения отменены, называй только исправленное»
после того, как ``DialogCorrectionPolicy`` вычистила отменённую реплику. Это инструкция
движка, а не речь пользователя: раньше она шла первой строкой текстового блока, а в
сообщениях без собственного origin пришлось бы либо потерять её, либо выдать за слова
человека (I4).
"""

#: Служебные маркеры внутреннего протокола (HITL, untrusted-фенсы). В диалоге их нет.
_SERVICE_MARKER = SERVICE_MARKER

#: Origin'ы, которые обязаны быть tool-сообщениями: это результат механики, не речь.
_TOOL_ORIGINS: frozenset[str] = frozenset({"hitl_resume", "tool_result"})
#: Origin'ы, которые обязаны быть system-сообщениями: это факты и правила, не реплики.
_SYSTEM_ORIGINS: frozenset[str] = frozenset(
    {"memory_facts", "memory_inferred", "memory_notes", "persona", "compaction", "turn_state", "correction_guard"}
)


class Message(BaseModel):
    """Одна реплика транскрипта. Frozen: контекст хода не переписывается по месту."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Role
    content: str = Field(min_length=1)
    origin: Origin
    #: Идентификатор вызова инструмента, к которому относится tool-результат.
    tool_call_id: str | None = Field(default=None, min_length=1)
    #: Имя инструмента/файла для заглушки старого tool-результата (I5). Не факт ответа.
    tool_name: str | None = Field(default=None, min_length=1)
    turn_id: UUID | None = None

    @model_validator(mode="after")
    def _role_matches_origin(self) -> Self:
        """I4: роль выводится из происхождения, а не назначается вызывающим кодом."""
        if self.role == "user" and self.origin != "user_typed":
            msg = f"I4: role=user допустим только для origin=user_typed, получено {self.origin!r}"
            raise ValueError(msg)
        if self.origin in _TOOL_ORIGINS and self.role != "tool":
            msg = f"I4: origin={self.origin!r} обязан быть role=tool, получено {self.role!r}"
            raise ValueError(msg)
        if self.origin in _SYSTEM_ORIGINS and self.role != "system":
            msg = f"I4: origin={self.origin!r} обязан быть role=system, получено {self.role!r}"
            raise ValueError(msg)
        if _SERVICE_MARKER in self.content:
            msg = f"I4: служебные маркеры {_SERVICE_MARKER}…>>> не попадают в реплики диалога"
            raise ValueError(msg)
        return self


__all__ = ["Message", "Origin", "Role"]
