# tests/unit/test_i18n_catalog_parity.py

"""The catalog is a contract, not a folder of sentences (ADR 0020, Slice 3).

A missing line is the quietest defect in the product: the turn still answers, just without
the guarantee it owed. So the gate checks the three things a human reviewer cannot eyeball
across eleven files:

* every declared locale has a file, and every message it declares is non-empty;
* a non-canonical locale may translate fewer keys, but a key it *does* translate uses the
  same placeables as ``en`` — otherwise ``.format`` raises or drops a value at runtime;
* the fallback never borrows English inside a Han/Arabic/Hebrew answer, and never makes a
  Ukrainian turn read English instead of Russian.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.i18n import (
    CANONICAL_LOCALES,
    CATALOG_DIR,
    DECLARED_LOCALES,
    FORMALITY_VALUES,
    catalog_keys,
    catalog_placeables,
    catalog_template,
    language_chain,
)
from palatium_ai.domain.policies.rewrite_voice import RewriteVoicePolicy

#: Structural selector, not a value slot: a locale may legitimately omit the ты/вы select
#: (English, Arabic, Hebrew do), so it is excluded from placeholder parity.
_STRUCTURAL = frozenset({"formality"})


def _reference_keys() -> tuple[str, ...]:
    return catalog_keys("en")


def test_every_declared_locale_has_a_catalog_file() -> None:
    missing = [locale for locale in DECLARED_LOCALES if not (CATALOG_DIR / f"{locale}.ftl").is_file()]
    assert missing == [], f"declared locales without a catalog: {missing}"


def test_canonical_locales_carry_the_same_keys() -> None:
    ru = set(catalog_keys("ru"))
    en = set(catalog_keys("en"))
    assert en, "the reference catalog is empty"
    assert ru == en, f"ru-only: {sorted(ru - en)}; en-only: {sorted(en - ru)}"


@pytest.mark.parametrize("locale", DECLARED_LOCALES)
def test_no_declared_value_is_empty(locale: str) -> None:
    """An empty value would suppress a line silently — that is the defect, not a style."""
    empty = [
        f"{key}[{formality}]"
        for key in catalog_keys(locale)
        for formality in FORMALITY_VALUES
        if not catalog_template(locale, key, formality=formality).strip()
    ]
    assert empty == [], f"{locale}: empty catalog values: {empty}"


@pytest.mark.parametrize("locale", DECLARED_LOCALES)
def test_a_translated_key_uses_the_reference_placeables(locale: str) -> None:
    reference = {key: set(catalog_placeables("en", key)) - _STRUCTURAL for key in _reference_keys()}
    mismatched: list[str] = []
    for key in catalog_keys(locale):
        expected = reference.get(key)
        assert expected is not None, f"{locale}: key {key!r} does not exist in the reference catalog"
        actual = set(catalog_placeables(locale, key)) - _STRUCTURAL
        if actual != expected:
            mismatched.append(f"{key}: {sorted(actual)} != {sorted(expected)}")
    assert mismatched == [], f"{locale}: placeholders drift from en: {mismatched}"


@pytest.mark.parametrize("locale", CANONICAL_LOCALES)
def test_every_reference_key_resolves_in_its_own_locale(locale: str) -> None:
    """The canonical pair must not depend on fallback for any line."""
    missing = [key for key in _reference_keys() if not catalog_template(locale, key).strip()]
    assert missing == [], f"{locale} relies on fallback for: {missing}"


def test_a_named_locale_resolves_its_own_script_family_and_never_crosses_scripts() -> None:
    """The fallback rule the repo already pins: uk→ru, de→en, zh/ar/he/ja → themselves."""
    assert language_chain("uk-UA") == ("uk", "ru")
    assert language_chain("de-DE") == ("de", "en")
    assert language_chain("zh-CN") == ("zh",)
    assert language_chain("ar") == ("ar",)
    assert language_chain("he") == ("he",)
    assert language_chain("ja-JP") == ("ja",), "a Japanese turn must never read Chinese"


def test_und_is_resolved_by_the_prose_script() -> None:
    assert language_chain("und", "найди темы") == ("ru",)
    assert language_chain("und", "find the topics") == ("en",)
    assert language_chain("und", "查找主题") == ("zh",)
    assert language_chain("und", "") == ()


def test_no_english_inside_a_han_answer() -> None:
    """A Han answer must carry Han copy or no copy — never a borrowed English line.

    P7 (owner 2026-12-06) ships the page ratio in every locale, so the assertion is
    "no Latin script", not "no key": a translated row is the point of the symmetry rule.
    """
    for locale in ("zh-CN", "ja-JP"):
        template = catalog_template(locale, "coverage_read_pages")
        assert template != catalog_template("en", "coverage_read_pages")
        if template:
            prose = template.format(read="", total="")
            assert not any("a" <= char.lower() <= "z" for char in prose), f"{locale}: {template!r}"


def test_a_ukrainian_turn_keeps_reading_russian_until_its_key_is_translated() -> None:
    """Before the catalog, uk-UA fell back to ru; partial translation must not change that."""
    assert catalog_template("uk-UA", "mcp_tool_error") == catalog_template("ru", "mcp_tool_error")
    assert catalog_template("uk-UA", "budget_exhausted_greeting").startswith("Вітаю")


def test_register_selects_a_variant_and_unset_keeps_the_shipped_wording() -> None:
    assert catalog_template("ru", "budget_exhausted_greeting", formality="formal") == "Здравствуйте! Я на связи."
    assert catalog_template("ru", "budget_exhausted_greeting", formality="informal") == "Привет! Я на связи."
    assert catalog_template("ru", "budget_exhausted_greeting") == "Здравствуйте! Я на связи."
    assert catalog_template("ru", "budget_exhausted_greeting_named", formality="formal") == "Здравствуйте, {name}! Я на связи."
    assert catalog_template("ru", "social_continuation") == "Я на связи."
    assert catalog_template("ru", "identity_name_stated", formality="formal") == "Вас зовут {name}."
    assert catalog_template("ru", "identity_name_stated", formality="informal") == "Тебя зовут {name}."
    # P3b: unset / Fluent default → formal («вы»).
    assert catalog_template("ru", "identity_name_stated") == "Вас зовут {name}."
    assert catalog_template("ru", "address_preference_ack") == "Хорошо, {name}."


@pytest.mark.parametrize("locale", DECLARED_LOCALES)
def test_spoken_copy_is_a_line_not_a_service_offer(locale: str) -> None:
    """A greeting/continuation that ends on a question offers help instead of speaking.

    Owner decision 2026-11-26: the shipped line is «Я на связи.», not «…Что разберём?».
    The closed set of affected keys is pinned here so a future edit cannot quietly bring
    the offer question back in any locale (the fallback to ``en`` is checked too).

    The question mark is the structural check every locale can carry; the authorship
    check below is the sharper one, and it is limited to the two languages its closed
    vocabulary covers.
    """
    keys = ("budget_exhausted_greeting", "budget_exhausted_greeting_named", "social_continuation")
    offenders = [
        f"{key}[{formality}]={catalog_template(locale, key, formality=formality)!r}"
        for key in keys
        for formality in FORMALITY_VALUES
        if catalog_template(locale, key, formality=formality).strip().endswith("?")
    ]
    assert offenders == [], f"{locale}: a spoken line must not end on an offer question: {offenders}"


@pytest.mark.parametrize("locale", ("ru", "en"))
def test_spoken_copy_does_not_read_as_an_assistant_service_offer(locale: str) -> None:
    """The same guarantee through the authorship detector, not just the final ``?``.

    ``RewriteVoicePolicy`` owns the closed vocabulary of assistant speech acts; a shipped
    line must not be classified as ``service_offer`` even when punctuation drifts, e.g.
    «Здравствуйте! Чем могу помочь» without the final ``?`` still offers help.

    The detector's vocabulary is Russian + English only, so this parameterisation is
    deliberately the two locales it can judge. Hebrew/Arabic/Chinese (and the Ukrainian/
    Belarusian variants of the same act) have no detector yet and are listed for native
    review in the report — a green here is not a claim about them.
    """
    keys = ("budget_exhausted_greeting", "budget_exhausted_greeting_named", "social_continuation")
    offenders = [
        f"{key}[{formality}]={catalog_template(locale, key, formality=formality)!r}"
        for key in keys
        for formality in FORMALITY_VALUES
        if RewriteVoicePolicy.detect(catalog_template(locale, key, formality=formality)) == "service_offer"
    ]
    assert offenders == [], f"{locale}: shipped copy reads as an assistant offer: {offenders}"


def test_the_service_offer_detector_is_not_vacuous() -> None:
    """A gate that never fires proves nothing: the old lines must trip it.

    The two nets are independent on purpose. ``?`` catches every locale but only a
    question; ``detect`` catches a first-person offer even with no question mark, yet its
    vocabulary is Russian + English. Neither alone covers «Чем помочь?» — which is why the
    parity test keeps both.
    """
    assert RewriteVoicePolicy.detect("Здравствуйте! Чем могу помочь?") == "service_offer"
    assert RewriteVoicePolicy.detect("Здравствуйте! Чем могу помочь") == "service_offer"
    assert RewriteVoicePolicy.detect("Hello! How can I help?") == "service_offer"
    # A bare «Чем помочь?» has no first person: only the ``?`` net sees it.
    assert RewriteVoicePolicy.detect("Привет! Чем помочь?") is None


def test_an_unknown_reason_is_an_empty_line_not_a_crash() -> None:
    """Data-driven reason codes (HITL summaries) may be unknown; the caller drops the line."""
    assert catalog_template("ru", "no_such_reason_code") == ""
    assert catalog_template("ru", "coverage_measured") == "", "telemetry-only key stays copy-free"


@pytest.mark.parametrize("locale", CANONICAL_LOCALES)
def test_every_template_is_formatable_with_its_placeables(locale: str) -> None:
    for key in _reference_keys():
        template = catalog_template(locale, key)
        if "{" not in template:
            continue
        values = {name: "x" for name in set(catalog_placeables(locale, key)) - _STRUCTURAL}
        assert template.format(**values), f"{locale}: {key} formats to an empty line"


def test_only_trust_keys_skip_the_script_family_fallback() -> None:
    """One locale, one non-trust key and one trust key: only the first borrows the family.

    ``uk`` already pins the fallback towards a translated neighbour; this pins the
    *contrast* in a locale with no trust copy at all — the exact rule
    ``OWN_LOCALE_ONLY_PREFIXES`` exists for: German UI text stays readable, a German
    guarantee never appears in English.
    """
    assert catalog_template("de-DE", "attachment_text_unavailable") == catalog_template("en", "attachment_text_unavailable")
    assert catalog_template("de-DE", "grounded_missing_line") == ""
    # P7: the coverage row now has reviewed copy in every locale, so it resolves from
    # *its own* catalog — never from English through the family fallback.
    assert catalog_template("de-DE", "coverage_read_pages") == "Gelesen: {read} von {total} Seiten."
    assert catalog_template("de-DE", "coverage_read_pages") != catalog_template("en", "coverage_read_pages")
    assert catalog_template("uk-UA", "mcp_tool_error") == catalog_template("ru", "mcp_tool_error")
    assert catalog_template("uk-UA", "coverage_read_pages") == "Прочитано: {read} з {total} сторінок."
