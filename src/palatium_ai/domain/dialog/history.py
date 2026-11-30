# src/palatium_ai/domain/dialog/history.py

"""Диалоговое окно → типизированные реплики (SPEC-003 §5, I4).

До этой волны история попадала в промпт **строкой**: `f"{role}: {content}"` собиралась в
трёх местах (`ContextBuilder._load_key("history")`, `harness._flatten_dialog_window_json`,
`memory_extract._load_excerpt`), и ни одно из них не проверяло, что в строке лежит речь
человека. Служебный протокол `<<<…>>>`, HITL-ответы и факты, записанные как `user`,
проходили в модель как слова пользователя — отсюда «Меня зовут Palatium AI» и ответы не по
документу. Три сборщика к тому же обрезали текст по символам (`content[:cap] + "…"`,
`block[:12000]`), то есть резали мысль посреди предложения (I5).

Здесь один владелец трёх операций:

* ``history_messages`` — перевод окна в ``Message``: роль выводится из роли реплики, а не
  назначается вызывающим кодом (I4); реплики со служебным маркером **не создаются**;
  коррекции применяются существующей политикой (055 — ось живёт там, не здесь);
* ``render_history_block`` — сериализация уже проверенных реплик для тех контрактов, которые
  пока принимают строку. Сериализатор не обрезает текст: он либо включает реплику целиком,
  либо не включает вовсе и сообщает измеренную длину (I5);
* ``limit_history_messages`` — тот же отбор целых реплик для приёмников, которые уже берут
  ``tuple[Message, ...]`` (``PromptAssemblyParts.dialog_messages``).

Почему маркер вырезается, а не «чистится»: `<<<…>>>` — закрытый токен внутреннего протокола
(не эвристика, не список фраз). Реплика, целиком состоящая из протокола, после удаления пуста
и не создаётся вовсе; реплика, где протокол — часть текста, отбрасывается целиком, потому что
«подправленный» текст пользователя — уже не то, что он сказал.

Прежний ``DialogTurnWindow.as_prompt_block`` удалён (Wave 21): все потребители окна получают
``tuple[Message, ...]``, поэтому исчезла и посимвольная обрезка посреди реплики (I5). Подсказки
памяти (scratchpad / recall), которые раньше приклеивались к блоку синтетическими строками
``user:``, теперь входят отдельной ``system``-репликой с origin ``memory_facts`` (I4): это факт
о пользователе, а не его речь.
"""

from __future__ import annotations

from collections.abc import Sequence

from palatium_ai.core.prompting.fences import SERVICE_MARKER
from palatium_ai.domain.dialog.messages import Message, Origin
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.dialog_correction import DialogCorrectionPolicy

#: Служебные маркеры внутреннего протокола. Реплика с ними в диалог не попадает (I4).
_SERVICE_MARKER = SERVICE_MARKER

#: Предел числа «пинов» (подсказок, выпавших из окна) — как в прежнем `as_prompt_block`.
_MAX_PINS = 4
#: Пины короче этого не отличимы от шума и в контекст не идут (прежнее правило 065).
_MIN_PIN_CHARS = 3

#: Инструкция после коррекции: раньше это была первая строка текстового блока, теперь —
#: отдельная `system`-реплика с собственным origin, чтобы её нельзя было прочитать как
#: слова человека (I4).
_CORRECTION_GUARD = "prior assertions were superseded — answer only with the latest corrected facts; do not name retracted values"

#: Роль реплики → происхождение сообщения. ``system`` в окне — это компакт-сводка
#: (``_compacted_dialog_window_json``), поэтому origin ``compaction``, а не ``history``.
_ROLE_ORIGIN: dict[DialogRole, Origin] = {
    "user": "user_typed",
    "assistant": "history",
    "system": "compaction",
}

#: Пустая история — пустая строка, как было у обоих прежних сборщиков: `history` в контексте
#: агента оставался `""`, а не текстовой заглушкой.
_EMPTY_BLOCK = ""

#: Замена реплики, которая одна не помещается в лимит. Только измеренная длина, без оценки
#: содержания: сказать «файл пуст» или «текст бесполезен» здесь нельзя (I7).
#: Имя публичное: ту же пометку использует extractive-компакция (`domain.policies.compact`),
#: чтобы «не помещается целиком» звучало одинаково во всех местах, где реплика не влезла.
OVERSIZED_TURN_NOTE = "[ход: {chars} симв., не помещается в лимит целиком]"
_OVERSIZED_NOTE = OVERSIZED_TURN_NOTE


def history_messages(
    window: DialogTurnWindow,
    *,
    pinned_user_texts: tuple[str, ...] | list[str] = (),
    max_pins: int = _MAX_PINS,
) -> tuple[Message, ...]:
    """Реплики окна как ``Message``: без протокольных маркеров, без обрезки, по порядку.

    Порядок сохраняется (старые → новые): выбор бюджета — дело вызывающего, а не этого
    перевода. Коррекции применяются здесь, потому что это единственный путь окна в промпт:
    иначе отменённое утверждение вернулось бы через тот сборщик, который забыл политику.

    ``pinned_user_texts`` (scratchpad / recall hints) — факты о пользователе, а не его речь:
    они входят как ``system``/``memory_facts``, а не как синтетические строки ``user:``
    (I4). Пин, который уже есть в окне, не дублируется; пин, отменённый коррекцией, не
    возвращается (055); служебный маркер в пине отбрасывает пин целиком (I4).
    """
    turns = DialogCorrectionPolicy.redact_superseded(window.turns)
    # Scratchpad/medium pins must not re-introduce values the dialog corrected.
    raw_pins = tuple(str(p).strip() for p in pinned_user_texts if str(p).strip())
    pins = DialogCorrectionPolicy.filter_superseded_texts(raw_pins, window.turns)

    messages: list[Message] = []
    for turn in turns:
        message = _to_message(turn)
        if message is not None:
            messages.append(message)

    haystack = " ".join(message.content for message in messages).casefold()
    pin_messages: list[Message] = []
    pin_limit = max(0, max_pins)
    for text in pins:
        if len(pin_messages) >= pin_limit:
            break
        if len(text) < _MIN_PIN_CHARS or text.casefold() in haystack:
            continue
        if _SERVICE_MARKER in text:
            continue
        pin_messages.append(Message(role="system", origin="memory_facts", content=text))

    # После коррекции (или отброса отменённого пина) модель обязана знать, что прежние
    # утверждения отменены, — иначе вычищенная реплика читается как «вопрос снят».
    guard: tuple[Message, ...] = ()
    if turns != window.turns or pins != raw_pins:
        guard = (Message(role="system", origin="correction_guard", content=_CORRECTION_GUARD),)
    return (*guard, *pin_messages, *messages)


def render_history_block(
    messages: Sequence[Message],
    *,
    max_chars: int | None = None,
) -> str:
    """Отрендерить реплики строками ``role: content``; при лимите — только целые реплики.

    ``max_chars is None`` — весь блок без ограничения (вызывающий сам решает бюджет).
    С лимитом реплики берутся от новых к старым **целиком**: реплика, которая не помещается,
    пропускается, а не режется. Если не помещается самая новая — она заменяется пометкой с
    измеренной длиной: обрезанный наполовину текст читается моделью как утверждение, а
    пометка не утверждает ничего.
    """
    if not messages:
        return _EMPTY_BLOCK
    if max_chars is None:
        return "\n".join(_line(message) for message in messages)
    if max_chars <= 0:
        return _EMPTY_BLOCK
    kept, oversized = _fit_to_budget(messages, max_chars=max_chars)
    if oversized is not None:
        # Даже самая новая реплика не помещается целиком — не режем её (I5).
        return _OVERSIZED_NOTE.format(chars=len(oversized.content))
    return "\n".join(_line(message) for message in kept)


def limit_history_messages(
    messages: Sequence[Message],
    *,
    max_chars: int,
) -> tuple[Message, ...]:
    """Оставить целые реплики в пределах лимита (для приёмника ``list[Message]``).

    Тот же отбор, что и у ``render_history_block``: от новых к старым, только целиком. Если
    новейшая реплика не помещается, история пуста — вызывающий обязан обработать пустоту, а
    не получить половину фразы, выданную за утверждение (I5).
    """
    if max_chars <= 0:
        return ()
    kept, _oversized = _fit_to_budget(messages, max_chars=max_chars)
    return kept


def _fit_to_budget(
    messages: Sequence[Message],
    *,
    max_chars: int,
) -> tuple[tuple[Message, ...], Message | None]:
    """Отбор целых реплик: ``(сохранённые в исходном порядке, не поместившаяся новейшая)``."""
    selected: list[Message] = []
    used = 0
    for message in reversed(messages):
        extra = len(_line(message)) + (1 if selected else 0)
        if used + extra <= max_chars:
            selected.append(message)
            used += extra
            continue
        if not selected:
            return (), message
        break
    selected.reverse()
    return tuple(selected), None


def _to_message(turn: DialogTurn) -> Message | None:
    """Одна реплика → ``Message``, или ``None`` когда в диалог ей нельзя."""
    content = turn.content
    if not content.strip():
        return None
    if _SERVICE_MARKER in content:
        return None
    return Message(
        role=turn.role,
        origin=_ROLE_ORIGIN[turn.role],
        content=content,
    )


def _line(message: Message) -> str:
    return f"{message.role}: {message.content}"


__all__ = ["history_messages", "limit_history_messages", "render_history_block"]
