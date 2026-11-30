# src/palatium_ai/domain/policies/compact.py

"""When and how to compact dialog context (065) — threshold from model_registry.

Границы реплик, а не символы (I5). Компакция — единственное разрешённое место, где текст
истории становится короче, поэтому она обязана резать **по репликам**: отбрасывается целая
реплика, а не половина фразы. ``split_dialog_messages`` — единственный разбор плоского окна
(``role: content``) на реплики; ``chunk_dialog_messages`` пакует целые реплики в порции для
LLM-сводки, чтобы длинный диалог суммировался частями, а не обрезался по 120 000 символов.
"""

from __future__ import annotations

import re

from collections.abc import Sequence

from palatium_ai.core.context.tokens import count_tokens
from palatium_ai.core.types.model_registry import context_limit_tokens
from palatium_ai.domain.dialog.history import OVERSIZED_TURN_NOTE

# 065: compact at 80% of tier context limit (not a magic number in call sites).
COMPACT_THRESHOLD_RATIO = 0.8
_EXTRACTIVE_HEAD_CHARS = 1_500
_EXTRACTIVE_TAIL_CHARS = 4_000

#: Заголовок реплики в плоском окне: ``role: ``. Роль — закрытый набор, поэтому
#: «строка, начинающаяся на user: » — это граница реплики, а не эвристика по содержанию.
_MESSAGE_HEAD = re.compile(r"^(?:user|assistant|system|tool): ", re.MULTILINE)


def split_dialog_messages(dialog: str) -> tuple[str, ...]:
    """Плоское окно ``role: content`` → целые реплики (никогда не половина реплики).

    Текст до первой известной роли (если он есть) считается отдельной репликой: он пришёл
    от вызывающего и не должен исчезнуть только потому, что не похож на роль. Внутри
    реплики переносы строк сохраняются — многострочный ответ остаётся одним куском.
    """
    text = dialog.strip()
    if not text:
        return ()
    starts = [match.start() for match in _MESSAGE_HEAD.finditer(text)]
    if not starts:
        return (text,)

    segments: list[str] = []
    preamble = text[: starts[0]].strip()
    if preamble:
        segments.append(preamble)
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(text)
        segment = text[start:end].strip()
        if segment:
            segments.append(segment)
    return tuple(segments)


def chunk_dialog_messages(dialog: str, *, max_chars: int) -> tuple[str, ...]:
    """Упаковать целые реплики в порции не длиннее ``max_chars``.

    Реплика, которая одна больше лимита, остаётся целой отдельной порцией: разрезать её —
    значит выдать половину утверждения за утверждение (I5). Лимит здесь — размер запроса к
    LLM, а не бюджет контекста, поэтому превышение на одну реплику допустимо и видно.
    """
    if max_chars <= 0:
        msg = "max_chars must be positive"
        raise ValueError(msg)
    segments = split_dialog_messages(dialog)
    if not segments:
        return ()

    chunks: list[str] = []
    current: list[str] = []
    used = 0
    for segment in segments:
        extra = len(segment) + (1 if current else 0)
        if current and used + extra > max_chars:
            chunks.append("\n".join(current))
            current = [segment]
            used = len(segment)
            continue
        current.append(segment)
        used += extra
    if current:
        chunks.append("\n".join(current))
    return tuple(chunks)


def pack_items(items: Sequence[str], *, max_chars: int) -> tuple[tuple[str, ...], ...]:
    """Сгруппировать готовые тексты (сводки) по размеру, не разрезая ни один из них.

    Нужен для map-reduce сводки: порции — это целые промежуточные сводки. Если одна сводка
    уже больше лимита, она — отдельная группа (уменьшить её может только следующая LLM-сводка).
    """
    if max_chars <= 0:
        msg = "max_chars must be positive"
        raise ValueError(msg)
    groups: list[tuple[str, ...]] = []
    current: list[str] = []
    used = 0
    for item in items:
        if not item:
            continue
        extra = len(item) + (2 if current else 0)
        if current and used + extra > max_chars:
            groups.append(tuple(current))
            current = [item]
            used = len(item)
            continue
        current.append(item)
        used += extra
    if current:
        groups.append(tuple(current))
    return tuple(groups)


def _omitted_middle(omitted: Sequence[str], omitted_chars: int) -> str:
    """Пометка о пропущенной середине: только измерения, без пересказа содержания."""
    if not omitted:
        return ""
    return f"[... middle omitted by compact: {len(omitted)} messages, {omitted_chars} chars ...]\n\n"


class CompactPolicy:
    """Pure policy: budget gate + extractive fallback (never silent trim)."""

    @staticmethod
    def limit_tokens(*, model_tier: str) -> int:
        return context_limit_tokens(model_tier=model_tier)

    @classmethod
    def threshold_tokens(cls, *, model_tier: str) -> int:
        limit = cls.limit_tokens(model_tier=model_tier)
        return max(1, int(limit * COMPACT_THRESHOLD_RATIO))

    @classmethod
    def needs_compact(cls, *, tokens: int, model_tier: str) -> bool:
        return tokens >= cls.threshold_tokens(model_tier=model_tier)

    @staticmethod
    def package_tokens(*, dialog: str, goal: str, plan: str, last_results: str) -> int:
        """Token count of the compactable package (dialog dominates growth)."""
        parts = (dialog, goal, plan, last_results)
        return sum(count_tokens(part) for part in parts if part.strip())

    @staticmethod
    def extractive_summary(dialog: str, *, tokens_before: int) -> str:
        """Детерминированная компакция целыми репликами с явной пометкой (I5).

        Голова и хвост набираются **целыми репликами** в пределах своих бюджетов; то, что не
        поместилось, заменяется пометкой с измеренным числом пропущенных реплик и символов.
        Реплика, которая одна больше бюджета хвоста (в том числе самая новая), не режется: она
        заменяется измеренной пометкой — та же норма, что у ``render_history_block``.
        """
        segments = split_dialog_messages(dialog)
        if not segments:
            return ""
        total_chars = sum(len(segment) + 1 for segment in segments)
        if total_chars <= _EXTRACTIVE_HEAD_CHARS + _EXTRACTIVE_TAIL_CHARS:
            marker = f"[context_compacted method=extractive tokens_before={tokens_before} note=under_slice_budget]\n"
            return f"{marker}{'\n'.join(segments)}"

        head: list[str] = []
        used = 0
        for segment in segments:
            cost = len(segment) + (1 if head else 0)
            if used + cost > _EXTRACTIVE_HEAD_CHARS:
                break
            head.append(segment)
            used += cost

        tail: list[str] = []
        used = 0
        for segment in reversed(segments[len(head) :]):
            cost = len(segment) + (1 if tail else 0)
            if used + cost > _EXTRACTIVE_TAIL_CHARS:
                break
            tail.insert(0, segment)
            used += cost

        if not tail:
            # Новейшая реплика одна больше бюджета хвоста. Обрезать её нельзя (I5), а
            # выбросить молча — значит ответить «до этого ничего не было» на только что
            # заданный вопрос. Доменная норма для этого случая уже есть в
            # `domain.dialog.history`: измеренная пометка вместо половины фразы.
            tail = [OVERSIZED_TURN_NOTE.format(chars=len(segments[-1]))]
            omitted = segments[len(head) : -1]
            omitted_chars = sum(len(segment) + 1 for segment in omitted)
            marker = (
                f"[context_compacted method=extractive tokens_before={tokens_before} "
                f"omitted_chars={omitted_chars} omitted_messages={len(omitted)} "
                "newest_oversized=true]\n"
            )
            middle = _omitted_middle(omitted, omitted_chars)
            return f"{marker}{'\n'.join(head)}\n\n{middle}{tail[0]}"
        omitted = segments[len(head) : len(segments) - len(tail)]
        if not omitted:
            marker = (
                f"[context_compacted method=extractive tokens_before={tokens_before} note=boundary_slice_no_messages_omitted]\n"
            )
            return f"{marker}{'\n'.join(segments)}"

        omitted_chars = sum(len(segment) + 1 for segment in omitted)
        marker = (
            f"[context_compacted method=extractive tokens_before={tokens_before} "
            f"omitted_chars={omitted_chars} omitted_messages={len(omitted)}]\n"
        )
        middle = _omitted_middle(omitted, omitted_chars)
        return f"{marker}{'\n'.join(head)}\n\n{middle}{'\n'.join(tail)}"

    @staticmethod
    def dedupe_exact_lines(dialog: str) -> str:
        """Exact-line dedupe after normalize (065.4); order preserved."""
        seen: set[str] = set()
        out: list[str] = []
        for raw in dialog.splitlines():
            line = " ".join(raw.split())
            if not line:
                continue
            key = line.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(line)
        return "\n".join(out)


__all__ = [
    "COMPACT_THRESHOLD_RATIO",
    "CompactPolicy",
    "chunk_dialog_messages",
    "pack_items",
    "split_dialog_messages",
]
