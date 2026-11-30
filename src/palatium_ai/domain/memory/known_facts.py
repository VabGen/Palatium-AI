# src/palatium_ai/domain/memory/known_facts.py

"""Блоки памяти о пользователе — по одному на уровень доверия (SPEC-005 §5 п.2, SPEC-003 §4).

До этой волны факты попадали в промпт как ``memory_hits`` — плоские строки без происхождения,
а затем — одним блоком ``KNOWN FACTS`` с пометкой в конце строки. Модель видела заголовок
«известные факты» над догадкой, выведенной из сна: различие держалось хвостом строки, и
потерять его можно было, отрезав хвост.

Теперь банков два, и это два разных сообщения:

* ``KNOWN FACTS`` (``origin=memory_facts``) — то, что пользователь подтвердил;
* ``PROFILE (UNCONFIRMED)`` (``origin=memory_inferred``) — выведенное, не подтверждённое.

Статус живёт в заголовке блока, поэтому не теряется при любом чтении текста, а ``origin``
позволяет потребителю (тесту, аудиту) отличить банк, не разбирая строки.

Что здесь намеренно **не** делается:

* нет отбора фактов — отбор уже сделан ``ProfileProjection`` (один selector, 050); второй
  фильтр по ``trust``/``valid_at`` в рендерере дал бы второе мнение о том же;
* нет догадок из текста: строка берётся дословно из ``ProfileFact.text``;
* нет персоны: блоки никогда не описывают ассистента (I8 — ответ о пользователе из фактов);
* пустой банк → нет сообщения: пустая инструкция стоит токенов и не сообщает ничего.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from palatium_ai.core.prompting.fences import contains_envelope_marker
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.policies.locale import ReplyLocalePolicy

#: Ярлык подтверждённого банка. Не переводится: это имя протокольного блока (на него ссылаются
#: спека и агентные промпты), а не фраза для пользователя — строки под ним уже локализованы.
BLOCK_HEADER = "KNOWN FACTS:"

#: Ярлык банка догадок. Тоже протокольный: он и держит статус, когда строка прочитана без хвоста.
INFERRED_BLOCK_HEADER = "PROFILE (UNCONFIRMED):"

#: Пометка достоверности. Появляется только в банке догадок: подтверждённый факт не нуждается
#: в оговорке, а неподтверждённый без неё читается как утверждение (ADR 0008).
_TRUST_MARK: dict[str, str] = {
    "ru": "[не подтверждено]",
    "en": "[unconfirmed]",
}
_DEFAULT_FALLBACK = "ru"

#: Origin банка — часть контракта: по нему потребитель отличает догадку, не разбирая текст.
_BlockOrigin = Literal["memory_facts", "memory_inferred"]

_VERIFIED_ORIGIN: _BlockOrigin = "memory_facts"
_INFERRED_ORIGIN: _BlockOrigin = "memory_inferred"


def render_fact_blocks(facts: Sequence[ProfileFact], *, locale: str) -> tuple[Message, ...]:
    """Собрать ``system``-сообщения по уровню доверия: подтверждённые, затем догадки.

    Порядок банков — контракт (подтверждённое первым читается как основание, догадка — как
    гипотеза над ним). Порядок строк внутри банка = порядок ``facts``: сортировка здесь была бы
    вторым правилом отбора.
    """
    lang = _language(locale)
    verified: list[str] = []
    inferred: list[str] = []
    for fact in facts:
        text = fact.text.strip()
        if not text or contains_envelope_marker(text):
            # Маркер в тексте факта сломал бы I4 на конструкторе ``Message``. Пропуск, а не
            # очистка: «подправленная» строка факта — уже не то, что хранится в medium.
            # Предикат — грамматика фенса (``<<<``/``>>>``), а не «любые ``<<``»: факт про
            # ``std::cerr <<`` — слова пользователя, а не протокол.
            continue
        if fact.trust == "verified":
            verified.append(f"- {text}")
        else:
            inferred.append(f"- {text} {_TRUST_MARK[lang]}")
    blocks: list[Message] = []
    if verified:
        blocks.append(_block(header=BLOCK_HEADER, origin=_VERIFIED_ORIGIN, lines=verified))
    if inferred:
        blocks.append(_block(header=INFERRED_BLOCK_HEADER, origin=_INFERRED_ORIGIN, lines=inferred))
    return tuple(blocks)


def _block(*, header: str, origin: _BlockOrigin, lines: Sequence[str]) -> Message:
    return Message(role="system", origin=origin, content="\n".join([header, *lines]))


def _language(locale: str) -> str:
    """BCP-47 → ключ таблицы; семейство письменности решает фолбэк (один владелец: 055)."""
    normalized = ReplyLocalePolicy.normalize(locale) or ""
    lang = normalized.split("-", 1)[0]
    if lang in _TRUST_MARK:
        return lang
    family = ReplyLocalePolicy.locale_script_family(normalized or "und")
    if family == "latin":
        return "en"
    return _DEFAULT_FALLBACK


__all__ = ["BLOCK_HEADER", "INFERRED_BLOCK_HEADER", "render_fact_blocks"]
