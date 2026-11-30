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
from palatium_ai.domain.turn.state import AddressFormality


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
    the deterministic writer both read state, so the precedence lives here once. Empty means
    the turn has no question to ask: callers fail closed instead of painting a card (I7).
    """
    asked = (question or "").strip()
    if asked:
        return asked
    code = (reason or "").strip()
    if not code:
        return ""
    return localized_message(locale, code, user_text=user_text)
