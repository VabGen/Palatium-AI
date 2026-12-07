# src/palatium_ai/domain/skills/hybrid.py

"""Hybrid skill ranking: lexical overlap + description similarity + domain prior.

Why it exists. The pure lexical scorer in :mod:`select` compares stemmed words and a
declared answer shape. On the frozen K0 split it leaves 11% of asks with no skill at all
and reaches recall@2 0.77, because a person and a skill card rarely share the same words
("сделай протокол совещания" vs a card written as "протокол встречи, решения, задачи").

Why it is behind a flag. The gain is measured, not proven on live traffic: the K0 set is
small (60 dev / 55 test asks) and it has **no** items with an empty expectation, so it
cannot price a false pick. A ranker that always returns two names scores better here by
construction. Until a labelled out-of-domain set exists, the safe default stays the lexical
scorer; this module ships dark and the measurement decides.

Honesty about the middle term: it is a **character 3-gram TF-IDF cosine**, not a neural
embedding — no provider, no key, no network, deterministic. It stands in exactly where a
real embedding backend would plug in later (same fusion weights, same interface); calling
it "embeddings" before that backend exists would describe a model we do not run.

Pure domain: no I/O, no config access, no phrase list of *skills* — the domain prior is a
closed mapping over the catalog's own category vocabulary (``SKILL_CATEGORIES``), applied
to the *description text* so it needs no extra field on the catalog line.
"""

from __future__ import annotations

import math
import re

from collections import Counter
from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict

from palatium_ai.domain.skills.select import SkillEntry, SkillRank, overlap_qualifies, tokenize

#: Category prior: the words a person uses when their ask belongs to a product area. This
#: is a rules-based stand-in for a trained domain classifier (the audit has no labelled
#: traffic), keyed by the catalog's closed category vocabulary. A key matches a *prefix*
#: inside a token so Russian inflection ("документа", "протоколы") hits without a stemmer
#: rewrite; the table is deliberately small and lives in one place.
DOMAIN_KEYWORDS: Mapping[str, tuple[str, ...]] = {
    "documents": (
        "документ",
        "приказ",
        "записк",
        "акт",
        "протокол",
        "отчёт",
        "отчет",
        "заявлен",
        "тз",
        "prd",
        "презентац",
        "слайд",
        "регламент",
        "справк",
        "резолюц",
        "поручен",
        "sop",
        "deck",
        "доклад",
    ),
    "letters": (
        "письм",
        "клиент",
        "ответ",
        "претензи",
        "рекламац",
        "рассылк",
        "email",
        "почт",
        "подписчик",
        "извинен",
        "напоминан",
        "контрагент",
    ),
    "approval": (
        "риск",
        "договор",
        "юрид",
        "соглашен",
        "152-фз",
        "gdpr",
        "iso",
        "аудит",
        "комплаенс",
        "политик",
        "утечк",
        "иск",
        "суд",
    ),
    "analysis": (
        "данн",
        "метрик",
        "выручк",
        "таблиц",
        "график",
        "конверси",
        "отчётност",
        "финанс",
        "фонд",
        "etf",
        "cac",
        "ltv",
        "nrr",
        "p&l",
        "аномали",
        "динамик",
        "корреляц",
        "вес",
    ),
    "code": (
        "код",
        "функци",
        "баг",
        "ошибк",
        "стектрейс",
        "ревью",
        "ривью",
        "уязвим",
        "sql",
        "запрос",
        "тест",
        "рефактор",
        "архитектур",
        "mermaid",
        "api",
        "цикл",
        "python",
        "owasp",
        "xss",
        "ssrf",
    ),
    "translation": ("перев", "перевиди", "локализ", "translate", "язык", "термин", "ru-ru", "en-us"),
    "planning": ("план", "спринт", "roadmap", "okr", "оцен", "срок", "цель", "этап", "задач", "ресурс", "человеко-дн", "стратег"),
    "marketing": (
        "лендинг",
        "реклам",
        "seo",
        "оффер",
        "заголовк",
        "объявлен",
        "тред",
        "статья",
        "текст",
        "копирайт",
        "тариф",
        "продающ",
        "канцелярит",
    ),
}

_NGRAM = 3
_SPACES = re.compile(r"[^\wа-яё]+", re.UNICODE)


class HybridWeights(BaseModel):
    """Fusion weights and the empty-answer rule, in one frozen value."""

    model_config = ConfigDict(frozen=True)

    #: Weight of the lexical overlap term (shared meaning-bearing words + a specificity tie-break).
    lexical: float = 1.0
    #: Weight of the description-similarity term (char-3-gram TF-IDF cosine).
    similarity: float = 0.5
    #: Weight of the domain prior.
    domain: float = 2.0
    #: ``True`` (product default): an entry must earn its place the way the lexical scorer
    #: demands — a declared shape, a long shared token, two short ones, or a domain hit.
    #: ``False`` reproduces the benchmark variant that always fills both slots; it measures
    #: better on a split with no empty-expectation items and that is exactly its risk.
    require_signal: bool = True


def rank_skill_entries_hybrid(
    user_text: str,
    entries: Sequence[SkillEntry],
    *,
    response_shape: str | None = None,
    weights: HybridWeights | None = None,
) -> tuple[SkillRank, ...]:
    """Score every entry by the three signals and return them ranked best-first.

    Same shape as :func:`select.rank_skill_entries` so a caller can swap one for the other
    without branching on the result type.
    """
    settings = weights or HybridWeights()
    query = tokenize(user_text)
    shape = (response_shape or "").strip()
    ask_domains = _domain_scores(user_text)
    idf = _idf(entries)
    docs = {entry.name: _vector(entry.description, idf=idf) for entry in entries}
    query_vector = _vector(user_text, idf=idf)

    ranked: list[SkillRank] = []
    for entry in entries:
        desc_tokens = tokenize(entry.description)
        overlap = query & desc_tokens
        on_axis = bool(shape) and shape in entry.shapes
        similarity = _cosine(query_vector, docs[entry.name])
        domain = _entry_domain(entry.description, ask_domains)
        lexical = len(overlap) + (0.01 * (len(overlap) / len(desc_tokens)) if desc_tokens else 0.0)
        score = settings.lexical * lexical + settings.similarity * similarity + settings.domain * domain
        signal = on_axis or overlap_qualifies(overlap) or domain > 0.0
        ranked.append(
            SkillRank(
                name=entry.name,
                shared=len(overlap),
                score=score,
                qualified=on_axis or (signal if settings.require_signal else True),
            )
        )
    ranked.sort(key=lambda rank: (not rank.qualified, -rank.score, rank.name))
    return tuple(ranked)


def _entry_domain(description: str, ask_domains: Mapping[str, float]) -> float:
    if not ask_domains:
        return 0.0
    low = description.lower()
    best = 0.0
    for category, score in ask_domains.items():
        if any(key in low for key in DOMAIN_KEYWORDS.get(category, ())):
            best = max(best, score)
    return best


def _domain_scores(text: str) -> dict[str, float]:
    low = text.lower()
    scores: dict[str, float] = {}
    for category, keys in DOMAIN_KEYWORDS.items():
        hits = sum(1 for key in keys if key in low)
        if hits:
            scores[category] = min(1.0, hits / 2)
    return scores


def _grams(text: str) -> Counter[str]:
    flat = _SPACES.sub(" ", text.lower())
    flat = f"  {flat}  "
    return Counter(flat[index : index + _NGRAM] for index in range(len(flat) - _NGRAM + 1))


def _idf(entries: Sequence[SkillEntry]) -> dict[str, float]:
    document_frequency: Counter[str] = Counter()
    for entry in entries:
        document_frequency.update(set(_grams(entry.description)))
    total = len(entries)
    return {gram: math.log((total + 1) / (count + 0.5)) for gram, count in document_frequency.items()}


def _vector(text: str, *, idf: Mapping[str, float] | None = None) -> dict[str, float]:
    grams = _grams(text)
    total = sum(grams.values()) or 1
    if idf is None:
        return {gram: count / total for gram, count in grams.items()}
    return {gram: (count / total) * idf.get(gram, 0.0) for gram, count in grams.items()}


def _cosine(left: Mapping[str, float], right: Mapping[str, float]) -> float:
    if not left or not right:
        return 0.0
    dot = sum(weight * right.get(gram, 0.0) for gram, weight in left.items())
    left_norm = math.sqrt(sum(weight * weight for weight in left.values()))
    right_norm = math.sqrt(sum(weight * weight for weight in right.values()))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


__all__ = [
    "DOMAIN_KEYWORDS",
    "HybridWeights",
    "rank_skill_entries_hybrid",
]
