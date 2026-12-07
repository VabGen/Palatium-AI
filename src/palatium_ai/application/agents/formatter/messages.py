# src/palatium_ai/application/agents/formatter/messages.py

"""Adapter: machine reason code → shipped catalog line (ADR 0020, Slice 3).

The wording lives in ``src/palatium_ai/locales/*.ftl``; this module keeps the call-site
contract that the rest of the code already depends on:

* the return value is a Python ``str.format`` template (``{name}``, ``{items}``), because
  several lines are formatted by callers *and* matched against earlier answers by
  ``domain/policies/copy_template.py`` — one templating convention, not two;
* an unknown or intentionally absent code yields ``""`` (the caller drops the line), and
  the catalog metric records it as ``missing`` rather than leaving a silent blank.
"""

from __future__ import annotations

from palatium_ai.application.i18n import catalog_template
from palatium_ai.domain.agents.evidence import MissingScope
from palatium_ai.domain.policies.clarification_question import ClarificationQuestionPolicy
from palatium_ai.domain.turn.state import AddressFormality

#: Closed fallback when a clarify turn only echoed the user's goal and named no reason:
#: «приложите файл или назовите документ» (localized). Reusing the source-required line
#: keeps one owner for the sentence and makes it resolve in every locale.
CLARIFICATION_FALLBACK_REASON: str = "clarification_source_required"

#: What a measured gap is, → (title key, line key). The three rows are not synonyms:
#: «Чего не хватило» is answer coverage, «в документе не указано» may only follow a full
#: read, and a truncated read can only report «в просмотренной части не нашёл» (H8).
_MISSING_COPY_KEYS: dict[MissingScope, tuple[str, str]] = {
    "coverage": ("grounded_partial_title", "grounded_missing_line"),
    "document": ("grounded_absent_title", "grounded_absent_line"),
    "partial_read": ("grounded_partial_absence_title", "grounded_partial_absence_line"),
}


def localized_message(
    locale: str,
    reason: str,
    *,
    user_text: str = "",
    formality: AddressFormality = "unset",
) -> str:
    """Resolve a machine reason to shipped copy in the turn's language and register.

    ``formality`` comes from ``TurnState.address_formality``: ``unset`` keeps the shipped
    wording (the pre-catalog behaviour), ``formal``/``informal`` pick the matching Fluent
    variant, so an apology and a name statement cannot disagree about «ты/вы» (C4).
    """
    return catalog_template(locale, reason, user_text=user_text, formality=formality)


def missing_copy_keys(scope: MissingScope) -> tuple[str, str]:
    """``(title key, line key)`` for a measured gap — the scope decides *what* it claims.

    ``coverage`` keeps the historical «Чего не хватило» pair; ``document`` may only be used
    after a full read, ``partial_read`` describes the inspected part. Unknown scopes fail
    back to coverage, the weakest claim. Callers resolve both keys and require both.
    """
    return _MISSING_COPY_KEYS.get(scope, _MISSING_COPY_KEYS["coverage"])


def clarification_line(
    locale: str,
    *,
    question: str = "",
    reason: str = "",
    user_text: str = "",
) -> str:
    """The question a clarify turn asks: the worker's own sentence, else the reason's copy.

    Why one resolver and not two branches at the call sites: ``clarification_question`` is
    *data* (the worker asked it, and it may quote the user's request), while a bare reason
    (``clarification_source_required``) is *copy* and must follow the turn's locale. Nodes and
    the deterministic writer both read state, so the precedence lives here once.

    Two closed rules keep the card from asking nothing:

    * a question that only echoes the user's goal is not a question — it is dropped in
      favour of the reason's line (``ClarificationQuestionPolicy``);
    * when an echo carries no reason code either, the turn falls back to the closed
      source-required question instead of returning ``""`` — the defect this fixes was a
      clarify turn that painted the user's own words back at them.

    A turn with neither a question nor a code still fails closed: there is genuinely
    nothing to ask (I7), and the caller must not invent a question.
    """
    asked = (question or "").strip()
    code = (reason or "").strip()
    if asked and not ClarificationQuestionPolicy.is_goal_echo(asked, user_text):
        return asked
    if code:
        return localized_message(locale, code, user_text=user_text)
    if asked:
        return localized_message(locale, CLARIFICATION_FALLBACK_REASON, user_text=user_text)
    return ""
