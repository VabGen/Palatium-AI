# src/palatium_ai/domain/policies/contextualizer_rewrite.py

"""Принимать переписанный запрос только если сообщение не самодостаточно (шаг 2, G2).

Статус: **подключено** в ``application/orchestration/nodes.continuation_node`` (шаг 2):
самодостаточный ход получает слова пользователя дословно, решение пишется в лог
``contextualizer.rewrite_acceptance`` только числами и причиной. Раздувание и
сочинение на **продолжении** остаются телеметрией (решение владельца 2026-12-08):
там расширение эллиптической реплики — работа Contextualizer по канону 055.

Дефект (G2, docs/AGENT_P8_DIAGNOSIS.md): Contextualizer переписал запрос в **53/65**
ходов `conv`; на самодостаточном ходу переписывание дописало то, чего пользователь не
говорил («сравни предоставленные данные … с файлом 'договор'» вместо просьбы
подготовить данные). Лечить это промптом запрещено, поэтому решение структурное и
опирается на уже существующие доменные оси:

* нет предыдущего хода → переписывать нечего;
* продолжение (answer/format/clarify) → переписывание нужно, чтобы связать реплику с
  общей задачей;
* эллиптический ход (меньше ``ELLIPTICAL_ASK_CONTENT_TOKENS`` содержательных основ)
  после ответа → без диалога не читается, переписывание обязательно;
* самодостаточный новый запрос → оставить слова пользователя дословно.

Раздувание проверяется только для самодостаточного хода: расширение эллиптической
реплики — это и есть работа Contextualizer (канон 055, ``RewriteCoveragePolicy.rebuild``
применяет раздувание лишь к self-contained ``new_topic``). Для самодостаточного хода
сигнал уточняет причину отказа, а не решение.

Ни одна ветка не читает формулировку: только типизированные оси хода и структурный дифф.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from palatium_ai.domain.mcp.edms_lexicon import document_object_terms, text_asks_edms_self_profile
from palatium_ai.domain.policies.rewrite_coverage import RewriteCoverage, RewriteCoveragePolicy

#: Типы хода, которые по определению опираются на предыдущий ответ.
_PRIOR_DEPENDENT: frozenset[str] = frozenset({"answer", "format", "clarify"})

#: Меньше трёх содержательных основ — ход эллиптический: «Продолжай.», «А по второму
#: району?», «Сделай по-другому.». Порог тот же по смыслу, что и «запрос без
#: содержательных токенов недоспецифицирован» в ``RewriteCoveragePolicy``.
ELLIPTICAL_ASK_CONTENT_TOKENS = 3


class RewriteAcceptance(BaseModel):
    """Решение по одной паре «запрос пользователя → переписанный запрос»."""

    model_config = {"frozen": True}

    accept: bool
    reason: str = Field(min_length=1, max_length=64)


class RewriteAcceptancePolicy:
    """Pure policy: оси хода (+ структурный дифф) → принять переписывание или слова пользователя."""

    @classmethod
    def decide(
        cls,
        *,
        raw_ask: str,
        rewritten: str,
        has_assistant_prior: bool,
        continuation_kind: str,
        coverage: RewriteCoverage | None = None,
        recent_context: str = "",
    ) -> RewriteAcceptance:
        """Accept only when the turn cannot be understood without the prior.

        ``coverage`` is optional so a caller can pass the diff it already measured; when
        absent it is computed here — the same pure policy the node would use.
        ``recent_context`` is the verbatim text of the last dialog turns: it licenses an
        antecedent («второй район», «этот договор»), never an invented object.
        """
        raw = (raw_ask or "").strip()
        candidate = (rewritten or "").strip()
        if not candidate:
            return RewriteAcceptance(accept=False, reason="empty_rewrite")
        if candidate == raw:
            return RewriteAcceptance(accept=True, reason="unchanged")
        if not has_assistant_prior:
            return RewriteAcceptance(accept=False, reason="no_assistant_prior")

        # Seam 3a (owner step 4): «мой отдел» / «дай мои контакты» — самодостаточный
        # вопрос о себе. Переписывание подменяет референта тредом («условия оплаты в
        # документе»), поэтому слова пользователя сохраняются дословно. Это правило
        # стоит до ветки continuation: «а мои роли?» — тоже вопрос о себе.
        if text_asks_edms_self_profile(raw):
            return RewriteAcceptance(accept=False, reason="self_profile_ask")

        # Seam 3a: rewrite не вводит документ-объект, которого нет ни в сообщении, ни
        # в последних репликах. Антецедент допустим, выдумка — нет; расширение
        # эллиптического хода (без новых объектов) под этот запрет не попадает.
        invented = _invents_document_object(raw=raw, rewritten=candidate, recent_context=recent_context)

        kind = str(continuation_kind or "").strip()
        if kind in _PRIOR_DEPENDENT:
            if invented:
                return RewriteAcceptance(accept=False, reason="invented_document_object")
            return RewriteAcceptance(accept=True, reason=f"prior_dependent:{kind}")

        cov = coverage if coverage is not None else RewriteCoveragePolicy.inspect(user_text=raw, rewritten=candidate)
        if cov.ask_content_tokens < ELLIPTICAL_ASK_CONTENT_TOKENS:
            if invented:
                return RewriteAcceptance(accept=False, reason="invented_document_object")
            return RewriteAcceptance(accept=True, reason="elliptical_follow_up")

        # Самодостаточный ход: слова пользователя дословно. Сигналы диффа уточняют
        # причину для телеметрии шага 2, но не превращают отказ в согласие.
        return RewriteAcceptance(accept=False, reason=_self_contained_reason(cov))


def _self_contained_reason(coverage: RewriteCoverage) -> str:
    """Reason code for a rejected self-contained rewrite (telemetry only)."""
    if coverage.inventing_enrichment:
        return "self_contained:inventing_enrichment"
    if coverage.ballooned:
        return "self_contained:ballooned"
    return "self_contained:new_topic"


def _invents_document_object(*, raw: str, rewritten: str, recent_context: str) -> bool:
    """True when the rewrite names a document object absent from ask and recent turns.

    Closed vocabulary (``DOCUMENT_OBJECT_TERMS``) and prefix fold, no phrase list: the
    gate asks *what the rewrite is about*, not how it is worded. Empty ``recent_context``
    means only the ask licenses objects — the old document name cannot be assumed.
    """
    allowed = document_object_terms(raw) | document_object_terms(recent_context)
    return bool(document_object_terms(rewritten) - allowed)


__all__ = ["ELLIPTICAL_ASK_CONTENT_TOKENS", "RewriteAcceptance", "RewriteAcceptancePolicy"]
