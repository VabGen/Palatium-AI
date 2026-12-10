# src/palatium_ai/domain/policies/search_query.py

"""Шаг 2 (G2): имя файла треда не становится запросом поиска по СЭД или базе знаний.

Дефект (docs/AGENT_P8_DIAGNOSIS.md, G2): платформа сама дописывала имя вложения в
запрос — Contextualizer переписывал реплику, ``_maybe_inherit_prior_file_ask``
склеивал прошлую просьбу с текущей, и это имя уезжало в ``search_documents`` /
``search_knowledge``. Пользователь просил «сводку по файлу», а поиск шёл по названию
файла: корпус отвечал «ничего не найдено», хотя файл лежит в треде.

Правило структурное, без списков фраз:

* имя берётся только из того, что платформа **точно** знает — заголовки конвертов
  текущего хода (``source=attachment:<uuid>:<имя>``);
* имя удаляется из запроса, только если его **нет в словах пользователя** этого хода
  (``raw_user_text``). Имя, которое человек напечатал сам, — часть его просьбы, и
  трогать его нельзя: «найди договор поставки в СЭД» остаётся поиском по этим словам;
* заголовок конверта и речь расходятся в одном месте: грамматика фенса заменяет
  пробелы и знаки на ``_``, поэтому сравниваются оба прочтения одного имени.

Ни одна ветка не смотрит на формулировку просьбы: только «имя известно платформе»,
«имя есть в словах человека» и точное вхождение подстроки.
"""

from __future__ import annotations

import re

from collections.abc import Sequence
from dataclasses import dataclass

from palatium_ai.core.prompting.fences import iter_fences

#: Инструменты, чей свободный текст — запрос по корпусу документов/знаний.
DOCUMENT_SEARCH_TOOLS: frozenset[str] = frozenset({"search_documents", "search_knowledge"})

_SOURCE_PREFIX = "attachment:"
#: Короче двух знаков «имя» — это не заголовок, а случайный символ в конверте.
_MIN_TITLE_CHARS = 2
#: Что остаётся на месте удалённого имени: пробел, иначе слова склеятся.
_SPACE = " "
_EDGE_SEPARATORS = " \t,.;:—–-()[]{}\"'«»\n"


@dataclass(frozen=True, slots=True)
class SearchQuery:
    """Запрос после снятия имён вложений (текст + что именно снято)."""

    text: str
    removed: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        """True когда из запроса убрано хотя бы одно имя."""
        return bool(self.removed)


class SearchQueryPolicy:
    """Pure policy: запрос по корпусу без имён файлов, которые добавила платформа."""

    @classmethod
    def for_retrieval(
        cls,
        *,
        query_text: str,
        raw_user_text: str,
        attachment_titles: Sequence[str],
    ) -> SearchQuery:
        """Снять из запроса имена вложений, которых человек в этом ходе не называл."""
        query = " ".join((query_text or "").split())
        spoken = (raw_user_text or "").casefold()
        removed: list[str] = []
        for title in attachment_titles:
            for variant in title_variants(title):
                folded = variant.casefold()
                if folded in spoken:
                    # Человек сам назвал файл — это его слова, а не добавка платформы.
                    continue
                if folded not in query.casefold():
                    continue
                query = _remove(query, variant)
                if variant not in removed:
                    removed.append(variant)
        return SearchQuery(text=_tidy(query), removed=tuple(removed))


def attachment_titles(untrusted_context: str) -> tuple[str, ...]:
    """Имена вложений из заголовков конвертов текущего хода (порядок сохраняется)."""
    names: list[str] = []
    for envelope in iter_fences(untrusted_context or "", kind="tool_output"):
        source = (envelope.attrs.get("source") or "").strip()
        if not source.startswith(_SOURCE_PREFIX):
            continue
        # ``attachment:<uuid>:<имя>``: имя — всё после второго двоеточия, включая «:»,
        # если они есть в самом названии.
        _, _, rest = source.partition(":")
        _uuid, _, name = rest.partition(":")
        clean = " ".join(name.split())
        if clean and clean.casefold() not in {item.casefold() for item in names}:
            names.append(clean)
    return tuple(names)


def title_variants(title: str) -> tuple[str, ...]:
    """Прочтения одного имени: как в заголовке, без расширения и с пробелами."""
    clean = " ".join((title or "").split())
    if not clean:
        return ()
    base = [clean]
    stem = clean.rsplit(".", 1)[0] if "." in clean else ""
    if stem:
        base.append(stem)
    variants: list[str] = []
    seen: set[str] = set()
    for item in (*base, *(candidate.replace("_", " ") for candidate in base)):
        collapsed = " ".join(item.split())
        folded = collapsed.casefold()
        if len(collapsed) < _MIN_TITLE_CHARS or folded in seen:
            continue
        seen.add(folded)
        variants.append(collapsed)
    return tuple(variants)


def _remove(query: str, variant: str) -> str:
    """Удалить вхождение имени по регистру, не трогая остальные слова."""
    pattern = re.compile(re.escape(variant), re.IGNORECASE)
    return pattern.sub(_SPACE, query)


def _tidy(query: str) -> str:
    """Схлопнуть пробелы, оставшиеся от удалённого имени, и снять крайние разделители."""
    return " ".join(query.split()).strip(_EDGE_SEPARATORS)


__all__ = [
    "DOCUMENT_SEARCH_TOOLS",
    "SearchQuery",
    "SearchQueryPolicy",
    "attachment_titles",
    "title_variants",
]
