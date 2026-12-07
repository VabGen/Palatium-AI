"""P7 step 1-D — the reply language comes from the ask, not from code or prior prose.

Two live defects this pins:

* a Russian ask with pasted Python (`def add(a, b): return a + b`) resolved as Latin —
  un-fenced code reached ``script_family`` — and the reply switched to English;
* an expand turn resolved its locale from ``prior_context`` (the *previous assistant
  answer's* prose), so an English refusal made the next Russian expand write English.

The fallback is the dialog locale. Code carries no language at all, so a pure paste
resolves as ``weak`` and the sticky thread pin wins — never an English guess.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy
from palatium_ai.domain.policies.locale import ReplyLocalePolicy

_RU_ASK_WITH_CODE = "Объясни, что делает этот код: def add(a, b): return a + b"
_RU_ASK_WITH_LOANWORD = "Напиши функцию на Python, которая складывает два числа"
_PURE_CODE = "def add(a, b):\n    return a + b"
_EN_ASK = "Please explain what this function does and when to use it"


@pytest.mark.parametrize(
    "ask",
    (_RU_ASK_WITH_CODE, _RU_ASK_WITH_LOANWORD),
)
def test_russian_prose_with_code_is_not_a_latin_signal(ask: str) -> None:
    """The mutation guard: stop stripping code tokens and this falls back to ``latin``."""
    prose = ReplyLocalePolicy.strip_non_prose(ask)

    assert ReplyLocalePolicy.script_family(prose) != "latin"
    assert ReplyLocalePolicy.resolve(user_text=ask, prior_locale="ru-RU") == "ru-RU"
    assert ReplyLocalePolicy.resolve(user_text=ask, prior_locale="ru-RU") != "en-US"


def test_pure_code_carries_no_language_and_keeps_the_dialog_locale() -> None:
    assert ReplyLocalePolicy.code_dominated(_PURE_CODE) is True
    assert ReplyLocalePolicy.resolve(user_text=_PURE_CODE, prior_locale="ru-RU") == "ru-RU"
    assert ReplyLocalePolicy.resolve(user_text=_PURE_CODE, prior_locale="ru-RU") != "en-US"
    # A code paste is still *text* for content detectors, only not a language signal.
    assert ReplyLocalePolicy.strip_non_prose(_PURE_CODE) != ""


def test_an_english_ask_still_resolves_english() -> None:
    """The code filter must not swallow prose: an English ask stays an English signal."""
    assert ReplyLocalePolicy.resolve(user_text=_EN_ASK) == "en-US"
    assert ReplyLocalePolicy.resolve(user_text=_EN_ASK, prior_locale="ru-RU") == "en-US"


def test_a_russian_sentence_keeps_its_parenthetical() -> None:
    """Parentheses are prose punctuation; stripping «(это срочно)» would lose real words."""
    assert ReplyLocalePolicy.strip_non_prose("Итог: всё верно (это срочно)") == "Итог: всё верно (это срочно)"


def test_code_inside_a_fence_is_ignored_as_before() -> None:
    assert ReplyLocalePolicy.resolve(user_text="объясни\n```python\nprint('hello world')\n```", prior_locale="ru-RU") == "ru-RU"


def test_a_mixed_ask_follows_its_dominant_prose() -> None:
    latin_dominant = "explain the result of def add(a, b): return a + b in this snippet"
    cyrillic_dominant = "поясни результат работы этой функции на примере"

    assert ReplyLocalePolicy.resolve(user_text=latin_dominant, prior_locale=None) == "en-US"
    assert ReplyLocalePolicy.resolve(user_text=cyrillic_dominant, prior_locale="ru-RU") == "ru-RU"


def _rate_body() -> str:
    return "2. Ответственность. За каждый день просрочки начисляется 0,1% от суммы долга."


@pytest.mark.parametrize("locale", ("ru-RU", "uk-UA"))
def test_expand_copy_follows_the_dialog_locale(locale: str) -> None:
    """A rate-bearing file must not add an English «Calc:» line (the live defect)."""
    text = ExpandAnswerPolicy.extractive_expand(_rate_body(), locale=locale, ask="раскрой условия по неустойке")

    assert "Calc:" not in text
    assert "the percent accrues" not in text


def test_expand_without_copy_in_the_dialog_language_paints_no_foreign_line() -> None:
    """No German copy ⇒ fragments only; borrowing English would be the same defect."""
    text = ExpandAnswerPolicy.extractive_expand(_rate_body(), locale="de-DE", ask="раскрой условия")

    assert "File conditions expanded by clause" not in text
    assert "Deeper expansion unavailable" not in text
