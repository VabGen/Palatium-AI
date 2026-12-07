# src/palatium_ai/domain/policies/rewrite_coverage.py

"""Rewrite обязан нести **каждое** требование пользовательского запроса (D2, 055).

Канон «rewrite касается того же запроса» проверялся на уровне всего хода: выжил хотя бы
один содержательный токен — rewrite принимался. Этого мало. Запрос «покажи отчёт и дай
рекомендации», переписанный в «покажи отчёт по индексам», проходил гейт: «отчёт» выжил,
а второе требование («рекомендации») тихо исчезло, и ход отвечал на половину вопроса.
Улика 21.11 (`nodes.py:430`): `raw_chars=14 → rewritten_chars=428` (30×), 43→299,
47→269, 61→156, 55→183, warning `rewrite_dropped_user_ask` при этом продолжал идти.

Покрытие считается по **единицам требования** — структурно, без списков фраз:
предложение режется по терминаторам (`.!?;…`, перевод строки) и по сочинительным союзам
(«и», «а», «но», «также», «тоже», and/also/but/then). Единица покрыта, если rewrite
содержит хотя бы один её содержательный токен; в противном случае требование потеряно.
Проверка fail-open на уровне единицы (короткая единица без содержательных слов не может
быть «потеряна»), потому что подмену всего запроса уже ловит канон
``rewrite_preserves_ask`` — здесь ловится именно частичная потеря.

Потеря требования — не стилистика: эффективный запрос хода пересобирается из слов
пользователя (модель не дописывает за него), а Contextualizer помечается ``partial`` с
видимой причиной. Раздувание на self-contained (`new_topic`) ходу — тоже дефект: такая
реплика по контракту завершена без истории, и добавленная rewrite-масса это требования,
которых пользователь не высказывал.

Дифф для лога — только числа и флаги (:meth:`RewriteCoverage.counts`): текст реплик в
логах запрещён (I4/020).

``rewrite_changed`` (sprint D): флаг ``changed`` в ``contextualizer.rewrite_applied``
раньше был ``rewritten.strip() != raw_ask`` и загорался на пробелах/регистре при
``content_added=0`` / ``added_chars=0``. Теперь — только содержательный дифф
(novel/dropped content tokens, рост длины) или разный нормализованный поток токенов.
"""

from __future__ import annotations

import re

from dataclasses import dataclass

#: Содержательный токен запроса: длиннее предлогов/союзов. Сравнение идёт по префиксу,
#: поэтому словоформа («вопроса»/«вопрос») считается тем же требованием.
_ASK_TOKEN_MIN_CHARS = 5
_ASK_TOKEN_PREFIX_CHARS = 5
#: Rewrite может обогащать недоспецифицированный запрос; за этим порогом запрос считается
#: раздутым (канон 055: «тема подменена под видом обогащения»).
_REWRITE_MAX_GROWTH = 2
_REWRITE_MIN_BALLOON_CHARS = 48
#: Short elliptical ask («а подробнее»): novel content tokens above this budget mean the
#: rewrite invented clauses the user never spoke (alive doc continuity / hedge prose).
_CONTENT_ADDED_SHORT_ASK_MAX = 3
#: Char ceiling for "short ask" content_added budget (aligned with Continuity short fold).
_SHORT_ASK_CHAR_CEILING = 80
#: Границы предложения — единица требования не пересекает их.
_SENTENCE_BREAK_RE = re.compile(r"[.!?;…\n]+")
#: Сочинительные союзы стыкуют второе требование в том же предложении.
_CLAUSE_CONJUNCTIONS = frozenset(
    {
        "и",
        "а",
        "но",
        "также",
        "тоже",
        "and",
        "also",
        "but",
        "then",
    }
)
_EDGE_PUNCTUATION = " \t,.;:!?—–-()[]{}\"'«»“”„“"


def rewrite_ballooned(raw_chars: int, rewritten_chars: int) -> bool:
    """True когда rewrite вырос за пределы обогащения (канон 055)."""
    threshold = max(raw_chars * _REWRITE_MAX_GROWTH, _REWRITE_MIN_BALLOON_CHARS)
    return rewritten_chars >= threshold


@dataclass(frozen=True)
class RewriteCoverage:
    """Результат проверки покрытия: единицы требования + структурный дифф."""

    units: tuple[str, ...]
    lost_units: tuple[str, ...]
    raw_chars: int
    rewritten_chars: int
    added_chars: int
    content_added: int
    content_dropped: int
    ballooned: bool
    #: How many content stems (≥ ``_ASK_TOKEN_MIN_CHARS``) the raw ask carried.
    ask_content_tokens: int = 0

    @property
    def requirement_dropped(self) -> bool:
        """True когда rewrite потерял хотя бы одно требование пользователя."""
        return bool(self.lost_units)

    @property
    def inventing_enrichment(self) -> bool:
        """True when a short ask ballooned past the content_added budget (invented mass).

        Distinct from ``requirement_dropped``: the ask tokens may still appear in the
        rewrite while the model appends out-of-file clauses («обычно содержатся…»).
        Callers fold to prior+raw or keep the raw ask instead of trusting the inventing
        rewrite (alive / 055).

        F3: a multi-stem ask that kept every stem (``content_dropped==0``) is
        referent enrichment (filename / №), not hedge inventing — even when
        ``content_added`` is high.
        """
        if self.raw_chars <= 0 or self.raw_chars >= _SHORT_ASK_CHAR_CEILING:
            return False
        if not self.ballooned:
            return False
        if self.content_added <= _CONTENT_ADDED_SHORT_ASK_MAX:
            return False
        # Multi-stem ask with every stem kept → enrichment, not hedge inventing (F3).
        return not (self.content_dropped == 0 and self.ask_content_tokens >= 2)

    @property
    def dropped_all(self) -> bool:
        """True когда rewrite не является этим запросом целиком (подмена темы)."""
        return bool(self.units) and len(self.lost_units) == len(self.units)

    def counts(self) -> dict[str, int | bool]:
        """Поля для лога: только числа и флаги, без текста реплик (I4/020)."""
        return {
            "raw_chars": self.raw_chars,
            "rewritten_chars": self.rewritten_chars,
            "added_chars": self.added_chars,
            "content_added": self.content_added,
            "content_dropped": self.content_dropped,
            "requirement_units": len(self.units),
            "requirements_lost": len(self.lost_units),
            "requirement_dropped": self.requirement_dropped,
            "ballooned": self.ballooned,
        }


class RewriteCoveragePolicy:
    """Покрытие требований rewrite'ом + канон подмены запроса (055)."""

    @staticmethod
    def requirement_units(text: str) -> tuple[str, ...]:
        """Единицы требования: предложения и их сочинённые части, в порядке пользователя."""
        units: list[str] = []
        for sentence in _SENTENCE_BREAK_RE.split(text):
            units.extend(_split_clauses(sentence))
        cleaned = (unit.strip(_EDGE_PUNCTUATION) for unit in units)
        return tuple(unit for unit in cleaned if unit)

    @staticmethod
    def rewrite_preserves_ask(*, user_text: str, rewritten: str) -> bool:
        """True когда rewrite всё ещё про запрос пользователя (канон 055).

        Структурный тест, без списков фраз: хотя бы один содержательный токен хода
        (>= ``_ASK_TOKEN_MIN_CHARS``, буквенно-цифровой) выжил как префикс токена
        rewrite или как правка в один символ (опечатки: «завут»→«зовут»). Префиксное
        сравнение терпит словоформы («сводку»→«сводка»), но разные основы различает.

        Rewrite, не разделяющий с запросом ничего, его заменил: модель ответила на
        прошлый вопрос («покажи текст файла» → «Кто является истцом…») — это дефект
        «отвечает прошлым ответом». Обогащение недоспецифицированного запроса («дай
        короткую сводку» → «Сводка причин роста цен») оставляет токен и разрешено.
        Запрос без содержательных токенов недоспецифицирован по построению — обогащать
        можно любой.

        Раздувание — второй структурный сигнал: если rewrite вырос за
        ``_REWRITE_MAX_GROWTH`` и сохранил меньше половины содержательных слов, это
        подмена темы под видом обогащения, а не переписывание этого запроса.
        """
        asked = _content_tokens(user_text)
        if not asked:
            return True
        produced = _tokens(rewritten)
        if not produced:
            return False
        survived = sum(1 for token in asked if any(_ask_token_matches(token, candidate) for candidate in produced))
        if survived == 0:
            return False
        if not rewrite_ballooned(len(user_text), len(rewritten)):
            return True
        # At-most-half survival under inflation is topic substitution.
        if survived * 2 <= len(asked):
            return False
        # Inflected overlap («просил»/«просит», «договор»/«договора») can mark every
        # ask token as survived while the rewrite still invents a new topic mass.
        novel = _novel_content_token_count(asked, produced)
        return novel <= max(len(asked), survived)

    @classmethod
    def inspect(cls, *, user_text: str, rewritten: str) -> RewriteCoverage:
        """Диагностика rewrite: потерянные единицы требования + структурный дифф."""
        raw = user_text.strip()
        produced_text = rewritten.strip()
        units = cls.requirement_units(raw)
        whole_preserved = cls.rewrite_preserves_ask(user_text=raw, rewritten=produced_text)
        if whole_preserved:
            produced = _tokens(produced_text)
            lost = tuple(unit for unit in units if not _unit_covered(unit=unit, produced=produced))
        else:
            # Подмена всего запроса: потеряны все единицы, а не одна.
            lost = units
        asked = _content_tokens(raw)
        produced = _tokens(produced_text)
        survived = sum(1 for token in asked if any(_ask_token_matches(token, candidate) for candidate in produced))
        return RewriteCoverage(
            units=units,
            lost_units=lost,
            raw_chars=len(raw),
            rewritten_chars=len(produced_text),
            added_chars=max(0, len(produced_text) - len(raw)),
            content_added=_novel_content_token_count(asked, produced),
            content_dropped=max(0, len(asked) - survived),
            ballooned=rewrite_ballooned(len(raw), len(produced_text)),
            ask_content_tokens=len(asked),
        )

    @classmethod
    def rewrite_changed(
        cls,
        *,
        user_text: str,
        rewritten: str,
        coverage: RewriteCoverage | None = None,
    ) -> bool:
        """True when the rewrite is a substantive change, not strip/case/punct noise.

        Sprint D: ``contextualizer.rewrite_applied.changed`` must track content, not
        ``strip()`` inequality. Whitespace, case, and punctuation-only diffs keep
        ``content_added=0`` / ``added_chars=0`` and must log ``changed=False``.
        """
        cov = coverage if coverage is not None else cls.inspect(user_text=user_text, rewritten=rewritten)
        if cov.content_added > 0 or cov.content_dropped > 0 or cov.added_chars > 0:
            return True
        # Equal length after strip and no novel/dropped content stems: still changed
        # when the normalized token stream differs (reorder / short-token swap).
        return _normalized_token_surface(user_text) != _normalized_token_surface(rewritten)

    @classmethod
    def rebuild(cls, *, user_text: str, rewritten: str, coverage: RewriteCoverage | None = None) -> str:
        """Эффективный запрос хода: полный запрос пользователя, если rewrite неполон.

        Пересборка не сочиняет текст: берутся слова пользователя целиком. Причины две —
        потеря требования и (для self-contained ``new_topic``) раздувание; в обоих
        случаях модель дописала то, чего пользователь не просил.
        """
        raw = user_text.strip()
        produced_text = rewritten.strip()
        coverage = coverage if coverage is not None else cls.inspect(user_text=raw, rewritten=produced_text)
        if coverage.requirement_dropped:
            return raw
        return produced_text or raw


def _split_clauses(sentence: str) -> list[str]:
    """Режет предложение по сочинительным союзам, сохраняя порядок пользователя."""
    parts: list[list[str]] = [[]]
    for token in sentence.split():
        bare = token.strip(_EDGE_PUNCTUATION).casefold()
        if bare in _CLAUSE_CONJUNCTIONS and parts[-1]:
            parts.append([])
            continue
        parts[-1].append(token)
    return [" ".join(part) for part in parts if part]


def _unit_covered(*, unit: str, produced: tuple[str, ...]) -> bool:
    """Единица покрыта, если rewrite содержит хотя бы один её содержательный токен."""
    asked = _content_tokens(unit)
    if not asked:
        return True
    return any(any(_ask_token_matches(token, candidate) for candidate in produced) for token in asked)


def _tokens(text: str) -> tuple[str, ...]:
    """Case-folded alphanumeric tokens (punctuation is not part of a token)."""
    out: list[str] = []
    current: list[str] = []
    for ch in text.casefold():
        if ch.isalnum():
            current.append(ch)
        elif current:
            out.append("".join(current))
            current = []
    if current:
        out.append("".join(current))
    return tuple(out)


def _content_tokens(text: str) -> tuple[str, ...]:
    """Tokens long enough to carry the request (skips prepositions structurally)."""
    return tuple(token for token in _tokens(text) if len(token) >= _ASK_TOKEN_MIN_CHARS)


def _ask_token_matches(asked: str, candidate: str) -> bool:
    """Prefix fold or single-edit typo tolerance for content stems (055: structural).

    Typos inside the prefix window («завут»→«зовут») must not demote a real continuity
    ask to ``new_topic`` — that falsely marks dialog-grounded answers.
    """
    if candidate.startswith(asked[:_ASK_TOKEN_PREFIX_CHARS]):
        return True
    if asked.startswith(candidate[:_ASK_TOKEN_PREFIX_CHARS]):
        return True
    if len(asked) >= _ASK_TOKEN_MIN_CHARS and len(candidate) >= _ASK_TOKEN_MIN_CHARS:
        return _edit_distance_at_most_one(asked, candidate)
    return False


def _edit_distance_at_most_one(left: str, right: str) -> bool:
    """True when strings are equal or differ by at most one insert/delete/substitute."""
    if left == right:
        return True
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    if len(longer) - len(shorter) > 1:
        return False
    if len(shorter) == len(longer):
        return sum(a != b for a, b in zip(shorter, longer, strict=True)) <= 1
    # One insertion into shorter yields longer.
    i = j = diffs = 0
    while i < len(shorter) and j < len(longer):
        if shorter[i] == longer[j]:
            i += 1
            j += 1
            continue
        diffs += 1
        if diffs > 1:
            return False
        j += 1
    return True


def _novel_content_token_count(asked: tuple[str, ...], produced: tuple[str, ...]) -> int:
    """How many long rewrite tokens are not related to any ask token."""
    count = 0
    for candidate in produced:
        if len(candidate) < _ASK_TOKEN_MIN_CHARS:
            continue
        related = any(_ask_token_matches(token, candidate) for token in asked)
        if not related:
            count += 1
    return count


def _normalized_token_surface(text: str) -> str:
    """Case-folded alphanumeric token stream; strips whitespace/punct for equality."""
    return " ".join(_tokens(text))


__all__ = ["RewriteCoverage", "RewriteCoveragePolicy", "rewrite_ballooned"]
