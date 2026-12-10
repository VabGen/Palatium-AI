# src/palatium_ai/domain/policies/answer_prose_boundary.py

"""Шов 3 (владелец, шаг 4): дамп инструмента и ложное «файлов нет» не доходят до человека.

Два дефекта одного класса — служебный факт печатается как ответ:

* (c) результат инструмента попадал в прозу сырым JSON с полями payload
  (``{"stub": true, …}``, ``document_id``). Это не текст ответа, а дамп: пользователь
  видит внутренние идентификаторы и служебные ключи (020/055).
* (d) ответ утверждал «в текущем сообщении файлы не прикреплены», хотя в треде файлы
  есть (I7: обвинение без доказательства запрещено; ``chars_read`` здесь вообще не
  измерялся).

Оба правила стоят на одной границе — ``align_formatter_meta`` — потому что через неё
проходят *все* пути Formatter (LLM, fast path, ``grounded_render``, детерминированный
fallback). Проверка структурная: закрытый словарь ключей payload и предикаты
прикрепления, а не списки фраз и не промпт.

Правило снятия — по предложению: дамп и ложное утверждение вырезаются вместе с
предложением, а опустевший блок удаляется ``prune_payload`` (пустая строка в контракте
запрещена, добивать её пробелом — выдумывать контент).
"""

from __future__ import annotations

import re

from collections.abc import Callable
from typing import TYPE_CHECKING

from palatium_ai.domain.policies.payload_prune import DROP_KEY, prune_payload

if TYPE_CHECKING:
    from palatium_ai.domain.content import ContentDocument

#: Поля payload инструмента. Печать такого ключа — дамп, а не ответ. Закрытый словарь
#: служебных имён продукта: совпадение по границе ``\w``, поэтому ``document_id`` не
#: ловится внутри ``parent_document_id`` как «своё» имя.
TOOL_PAYLOAD_KEYS: tuple[str, ...] = (
    "document_id",
    "attachment_id",
    "chunk_id",
    "blob_key",
    "sha256",
    "mime_type",
    "tool_name",
    "task_id",
    "stub",
)

_PAYLOAD_KEY_ALT = "|".join(TOOL_PAYLOAD_KEYS)
#: JSON-объект, начатый с любого ключа: ``{"stub": true``, ``{"document_id": …``.
_JSON_OBJECT_RE = re.compile(r"\{\s*\"[^\"\n]{1,64}\"\s*:")
#: Ключ payload в любом виде — в кавычках, с двоеточием или голым именем.
_PAYLOAD_KEY_RE = re.compile(rf"(?<!\w)(?:{_PAYLOAD_KEY_ALT})(?!\w)", re.IGNORECASE)

#: Утверждение «файлов/вложений нет» — только про прикрепление к треду, не про
#: «документ не найден» (это законный grounded-отказ, если прочитано 0 символов).
_ABSENCE_RU_RE = re.compile(
    r"(?:\b(?:файл|файлы|файлов|вложени\w*)\s+"
    r"(?:не\s+(?:прикреплен\w*|загружен\w*|приложен\w*|добавлен\w*|передан\w*)|отсутству\w*)"
    r"|\b(?:в|во)\s+(?:этом\s+|текущем\s+|данном\s+)?(?:сообщении|запросе|треде|диалоге|переписке)\s+"
    r"(?:нет|не\s+было|отсутству\w*)\s+(?:\S+\s+){0,3}?(?:файл|вложени)\w*)",
    re.IGNORECASE,
)
_ABSENCE_EN_RE = re.compile(
    r"\b(?:(?:files?|attachments?)\s+(?:are\s+|were\s+|is\s+)?not\s+"
    r"(?:attached|uploaded|provided|present)"
    r"|no\s+(?:files?|attachments?)\s+(?:are\s+|were\s+|is\s+)?"
    r"(?:attached|uploaded|provided|present))\b",
    re.IGNORECASE,
)

#: Предложение целиком; терминатор сохраняется, чтобы пунктуация ответа не менялась.
_SENTENCE_RE = re.compile(r"[^.!?;\n]+[.!?;]*")

#: Блоки, содержимое которых — дословный текст (код/формула), а не проза: их строки
#: не переписываются точечно, блок снимается целиком, если это дамп.
VERBATIM_BLOCK_TYPES: frozenset[str] = frozenset({"code", "formula"})


class AttachmentPresencePolicy:
    """I7: «файлы не прикреплены» не заявляется при наличии файлов в треде (шов 3d)."""

    @staticmethod
    def claims_absent(text: str) -> bool:
        """True когда текст утверждает отсутствие файлов/вложений."""
        return bool(_ABSENCE_RU_RE.search(text) or _ABSENCE_EN_RE.search(text))

    @classmethod
    def strip(cls, text: str) -> str:
        """Снять предложения с ложным утверждением; пустой результат — честная пустота."""
        if not cls.claims_absent(text):
            return text
        kept = [sentence for sentence in _SENTENCE_RE.findall(text) if not cls.claims_absent(sentence)]
        return "".join(kept).strip()

    @classmethod
    def sanitize_document(cls, document: ContentDocument, *, has_thread_files: bool) -> ContentDocument:
        """Снять ложное утверждение на границе Formatter, когда файлы в треде есть."""
        if not has_thread_files:
            return document
        return _sanitize_document(document, cls.strip)


class ToolPayloadLeakPolicy:
    """(c): результат инструмента не печатается как сырой JSON или дамп полей."""

    @staticmethod
    def leaks(text: str) -> bool:
        """True когда строка несёт JSON-объект или служебный ключ payload."""
        return bool(_JSON_OBJECT_RE.search(text) or _PAYLOAD_KEY_RE.search(text))

    @classmethod
    def strip(cls, text: str) -> str:
        """Дамп — не текст ответа: фрагмент снимается целиком, а не правится.

        Точечная хирургия оставила бы обломки JSON (``}`` или ``"items": [``), которые
        всё равно не читаются человеком; поэтому вырезается всё предложение.
        """
        if not cls.leaks(text):
            return text
        kept = [sentence for sentence in _SENTENCE_RE.findall(text) if not cls.leaks(sentence)]
        return "".join(kept).strip()

    @classmethod
    def sanitize_document(cls, document: ContentDocument) -> ContentDocument:
        """Снять дамп на границе Formatter (все пути, один вызов)."""
        return _sanitize_document(document, cls.strip)


def _sanitize_document(document: ContentDocument, transform: Callable[[str], str]) -> ContentDocument:
    """Прогнать прозу документа через ``transform``; опустевшие блоки снять.

    Пере-валидация только при изменении: чистый документ не строится заново (граница
    зовётся на каждом рендере, в том числе повторно на repair-проходе).
    """
    payload = document.model_dump(mode="json")
    if not _transform_node(payload, transform):
        return document
    pruned = prune_payload(payload)
    if not isinstance(pruned, dict):
        return document
    return type(document).model_validate(pruned)


def _transform_node(node: object, transform: Callable[[str], str]) -> bool:
    """Обойти дамп и переписать прозу; True когда что-то изменилось."""
    if isinstance(node, dict):
        if node.get("type") in VERBATIM_BLOCK_TYPES:
            return False
        changed = False
        emptied = False
        for key, value in tuple(node.items()):
            if isinstance(value, dict | list):
                changed = _transform_node(value, transform) or changed
            elif isinstance(value, str) and key != "type":
                outcome = _rewrite_field(node, key, transform)
                changed = outcome[0] or changed
                emptied = outcome[1] or emptied
        if emptied and not any(value.strip() for key, value in node.items() if key != "type" and isinstance(value, str)):
            # Блок/пункт снимается только когда содержания не осталось; иначе пустое
            # поле (например, заголовок callout) не повод терять тело.
            node[DROP_KEY] = True
        return changed
    if isinstance(node, list):
        changed = False
        for child in node:
            changed = _transform_node(child, transform) or changed
        return changed
    return False


def _rewrite_field(node: dict[str, object], key: str, transform: Callable[[str], str]) -> tuple[bool, bool]:
    """Переписать одно строковое поле; вернуть ``(изменилось, поле опустело)``."""
    value = node[key]
    if not isinstance(value, str):
        return False, False
    rewritten = transform(value)
    if rewritten == value:
        return False, False
    if rewritten:
        node[key] = rewritten
        return True, False
    if "meta" in node:
        # Корень документа: пустой title — честное «заголовка нет».
        node[key] = None if key == "title" else ""
        return True, False
    # Блок или пункт списка без содержания: добивать пробелом нельзя, но и старый
    # текст оставлять нельзя — иначе проверка «осталось ли что-то» увидит его же.
    node[key] = ""
    return True, True


__all__ = [
    "TOOL_PAYLOAD_KEYS",
    "VERBATIM_BLOCK_TYPES",
    "AttachmentPresencePolicy",
    "ToolPayloadLeakPolicy",
]
