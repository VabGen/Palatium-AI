# src/palatium_ai/domain/policies/contextualizer_rewrite.py

"""Принимать переписанный запрос только если сообщение не самодостаточно (шаг 1.12, подготовка).

Статус: **подготовлено, не подключено**. Владелец решил применять это правило в шаге 2,
после замера доли переписанных ходов (``scripts/agent_p8_rewrite_share.py``). До тех пор
узел Contextualizer работает как есть: модуль не импортируется из приложения и не меняет
текущее поведение.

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
    ) -> RewriteAcceptance:
        """Accept only when the turn cannot be understood without the prior.

        ``coverage`` is optional so a caller can pass the diff it already measured; when
        absent it is computed here — the same pure policy the node would use.
        """
        raw = (raw_ask or "").strip()
        candidate = (rewritten or "").strip()
        if not candidate:
            return RewriteAcceptance(accept=False, reason="empty_rewrite")
        if candidate == raw:
            return RewriteAcceptance(accept=True, reason="unchanged")
        if not has_assistant_prior:
            return RewriteAcceptance(accept=False, reason="no_assistant_prior")

        kind = str(continuation_kind or "").strip()
        if kind in _PRIOR_DEPENDENT:
            return RewriteAcceptance(accept=True, reason=f"prior_dependent:{kind}")

        cov = coverage if coverage is not None else RewriteCoveragePolicy.inspect(user_text=raw, rewritten=candidate)
        if cov.ask_content_tokens < ELLIPTICAL_ASK_CONTENT_TOKENS:
            return RewriteAcceptance(accept=True, reason="elliptical_follow_up")

        # Самодостаточный ход: слова пользователя дословно. Сигналы диффа уточняют
        # причину для телеметрии шага 2, но не превращают отказ в согласие.
        if cov.inventing_enrichment:
            return RewriteAcceptance(accept=False, reason="self_contained:inventing_enrichment")
        if cov.ballooned:
            return RewriteAcceptance(accept=False, reason="self_contained:ballooned")
        return RewriteAcceptance(accept=False, reason="self_contained:new_topic")


__all__ = ["ELLIPTICAL_ASK_CONTENT_TOKENS", "RewriteAcceptance", "RewriteAcceptancePolicy"]
