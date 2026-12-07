# src/palatium_ai/application/i18n.py

"""Shipped copy catalog: one Fluent source, deterministic runtime (ADR 0020, Slice 3).

Why a catalog and not another Python dict. User-facing *system* text (budget exits,
refusals, measured coverage, the repeat fuse) must not be re-invented per locale inside
code: two dicts drift, a missing entry is silent, and a new key is invisible until the
one locale someone tests breaks. Fluent (``fluent.runtime``, pure Python) gives one file
per locale, a strict parser, and per-key fallback; the offline script
(``scripts/i18n_translate.py``) fills missing entries with a ``# needs-review`` marker
that CI neither hides nor trusts.

What this module **is not**. It does not decide *what* the turn says: composition,
tone, and the answer to a conversational turn belong to the model (ADR 0020). It only
resolves the wording of a guarantee — the lines a turn owes when no model may write.

Three rules the implementation enforces:

* **Fallback chain** — exact locale → language → ``en``. ``und`` and an unmappable
  locale return ``""`` (and increment ``palatium_i18n_message_total{outcome="unresolved"}``)
  instead of silently answering in Russian; the caller drops the line (fail-closed).
  Trust keys (``grounded_*``/``coverage_*``) are the exception: they resolve from the
  locale's own catalog only (``OWN_LOCALE_ONLY_PREFIXES``) — a guarantee is reviewed per
  locale and never borrowed from the script family.
* **No empty strings** — a resolved language with no matching entry anywhere returns
  ``None`` and the adapter logs an error. An empty value in a catalog is a defect that
  the parity test rejects, not a way to suppress a line.
* **Register** — ``$formality`` (``unset``/``informal``/``formal``) is selected inside
  the catalog, so «Тебя зовут …» and «Здравствуйте!» cannot disagree about the register
  the user proved (C4). ``unset`` takes the message's default variant, which is the
  shipped wording — the pre-catalog behaviour is preserved exactly.

The projection to ``{name}``-style templates is deliberate: several shipped lines are
also *matched* against earlier answers (``domain/policies/copy_template.py``) and are
formatted by callers with ``str.format``. Keeping one templating convention keeps that
detection working; Fluent owns the catalog format, not a second formatter.
"""

from __future__ import annotations

import logging

from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fluent.runtime import FluentBundle, FluentResource
from fluent.syntax import ast as fluent_ast
from fluent.syntax.parser import FluentParser

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.turn.state import AddressFormality

if TYPE_CHECKING:
    from fluent.runtime.resolver import Message as FluentMessage

logger = logging.getLogger(__name__)

#: Catalog files live beside the package: ``src/palatium_ai/locales/<lang>.ftl``.
CATALOG_DIR: Final[Path] = Path(__file__).resolve().parents[1] / "locales"

#: Locales the product declares (``docs/specs/i18n.md``). Every one has a file; a locale
#: outside this tuple still resolves by script family, and its copy falls back to that
#: family's shipped language (see ``language_chain``).
DECLARED_LOCALES: Final[tuple[str, ...]] = ("ru", "en", "uk", "be", "kk", "de", "fr", "es", "zh", "ar", "he")

#: Locales whose catalog must carry *every* key (the parity gate compares them).
CANONICAL_LOCALES: Final[tuple[str, ...]] = ("ru", "en")

#: The Latin-script default. Every script's default is in ``_DEFAULT_BY_SCRIPT``; ``en``
#: is also the reference catalog the parity gate compares other locales against.
FALLBACK_LOCALE: Final[str] = "en"

#: Every value ``TurnState.address_formality`` can take. ``unset`` selects the Fluent
#: default variant (``*``) — for SED identity/greeting copy that is formal («вы», P3b).
FORMALITY_VALUES: Final[tuple[AddressFormality, ...]] = ("unset", "informal", "formal")

_FORMALITY_VARIABLE: Final[str] = "formality"


class CatalogError(RuntimeError):
    """A catalog file exists but cannot produce a template (malformed or unsupported)."""


def _elements(node: object) -> tuple[object, ...]:
    """Fluent flattens a one-element ``Pattern`` to the element itself; normalise it."""
    if isinstance(node, fluent_ast.Pattern):
        return tuple(node.elements)
    return (node,)


@cache
def _bundle(locales: tuple[str, ...]) -> FluentBundle:
    """Load ``locales`` into one bundle; missing files are skipped (fallback follows).

    Only shipped catalogs become bundle locales. A language tag we do not ship (``xx``)
    has no file and no Babel data; passing it to ``FluentBundle`` makes Fluent fall back
    to ``babel.Locale.default()``, which raises on a machine with no ``LANG`` set. The
    bundle is just a container here, so its metadata locale is the reference one and the
    message lookup is unchanged: an unshipped tag simply has no message.
    """
    shipped = tuple(locale for locale in locales if (CATALOG_DIR / f"{locale}.ftl").is_file())
    bundle = FluentBundle(list(shipped) or [FALLBACK_LOCALE], use_isolating=False)
    for locale in shipped:
        path = CATALOG_DIR / f"{locale}.ftl"
        if not path.is_file():
            continue
        try:
            # ``FluentResource`` raises on a parse error: a broken catalog is a startup
            # defect, never a silently skipped line.
            bundle.add_resource(FluentResource(path.read_text(encoding="utf-8")))
        except Exception as exc:
            raise CatalogError(f"catalog {path.name} failed to load: {exc}") from exc
    return bundle


def _message(locale: str, key: str) -> FluentMessage | None:
    try:
        return _bundle((locale,)).get_message(key)
    except KeyError:
        return None


def resolve_language(locale: str, user_text: str = "") -> str:
    """The language a locale names, or the script's shipped language; ``""`` if neither.

    ``ru-RU`` → ``ru``; ``und`` with Cyrillic prose → ``ru``; ``zh-CN`` → ``zh``. The
    *language* is only the first candidate in ``language_chain``: copy that exists in the
    locale's own file wins, then the script family's shipped language.
    """
    language, _family = _locale_language_and_script(locale, user_text)
    if language:
        return language
    return _DEFAULT_BY_SCRIPT.get(_family, "")


def language_chain(locale: str, user_text: str = "") -> tuple[str, ...]:
    """Ordered catalogs to try, most specific first.

    A *named* language tries its own file, then the script's shared fallback (Cyrillic → ru,
    Latin → en) — the rule this repository already pinned: a Ukrainian user reads Russian
    today and must not start reading English tomorrow. Han/Arabic/Hebrew have **no**
    cross-language fallback (an English coverage line inside a Han answer is a defect,
    ``tests/unit/test_coverage_lines.py``), so a Japanese turn never reads Chinese.

    An *unnamed* locale (``und``) is resolved by the prose's script: the copy is written in
    that script's shipped language (ru/en/zh/ar/he); an unmappable script yields ``()`` and
    the caller drops the line.
    """
    language, family = _locale_language_and_script(locale, user_text)
    if not language:
        script_default = _DEFAULT_BY_SCRIPT.get(family, "")
        return (script_default,) if script_default else ()
    chain = [language]
    shared = _SHARED_SCRIPT_FALLBACK.get(family, "")
    if shared and shared != language:
        chain.append(shared)
    return tuple(chain)


def _locale_language_and_script(locale: str, user_text: str) -> tuple[str, str]:
    """Split a tag into (its own language, script family); ``und`` is resolved by prose."""
    normalized = ReplyLocalePolicy.normalize(locale)
    if normalized is None or normalized == "und":
        normalized = ReplyLocalePolicy.normalize(ReplyLocalePolicy.resolve(user_text=user_text))
    if normalized is None or normalized == "und":
        return "", ReplyLocalePolicy.script_family(ReplyLocalePolicy.strip_non_prose(user_text))
    return normalized.split("-", 1)[0], ReplyLocalePolicy.locale_script_family(normalized)


#: Script family → the language its copy is written in. One row per declared script;
#: ``weak``/``other`` are absent on purpose: silence beats a guessed language.
_DEFAULT_BY_SCRIPT: Final[dict[str, str]] = {
    "cyrillic": "ru",
    "latin": FALLBACK_LOCALE,
    "han": "zh",
    "arabic": "ar",
    "hebrew": "he",
}

#: Script families where one language is the shared fallback for every named language of
#: that script. Only Cyrillic and Latin qualify — the other scripts have no such rule.
_SHARED_SCRIPT_FALLBACK: Final[dict[str, str]] = {
    "cyrillic": "ru",
    "latin": FALLBACK_LOCALE,
}

#: Keys that are a *guarantee about the answer* (coverage measured, gaps named, section
#: names) and therefore resolve from the locale's **own** catalog only. The script-family
#: fallback stays for UI copy (a Ukrainian turn keeps reading Russian `mcp_tool_error`),
#: but a trust line is reviewed per locale: an English "What was missing" inside a German
#: answer, or a Russian "Прочитано" inside a Ukrainian one, is an unreviewed promise.
#: Absent key → the renderer drops the line (full answer) or declines the document
#: (partial, I7). It never borrows a neighbour language.
OWN_LOCALE_ONLY_PREFIXES: Final[tuple[str, ...]] = ("grounded_", "coverage_")


def _render(
    node: object,
    *,
    key: str,
    formality: AddressFormality,
) -> str:
    """Project one Fluent node onto the shipped ``{name}`` templating."""
    if isinstance(node, fluent_ast.TextElement):
        return node.value
    if not isinstance(node, fluent_ast.Placeable):
        raise CatalogError(f"{key}: unsupported element {type(node).__name__}")
    expression = node.expression
    if isinstance(expression, fluent_ast.VariableReference):
        return "{" + expression.id.name + "}"
    if isinstance(expression, fluent_ast.SelectExpression):
        return _render_select(expression, key=key, formality=formality)
    raise CatalogError(f"{key}: unsupported placeable {type(expression).__name__}")


def _render_select(
    expression: fluent_ast.SelectExpression,
    *,
    key: str,
    formality: AddressFormality,
) -> str:
    selector = expression.selector
    if not isinstance(selector, fluent_ast.VariableReference) or selector.id.name != _FORMALITY_VARIABLE:
        raise CatalogError(f"{key}: only ${_FORMALITY_VARIABLE} may select a variant")
    chosen = next(
        (
            variant
            for variant in expression.variants
            if isinstance(variant.key, fluent_ast.Identifier) and variant.key.name == formality
        ),
        None,
    )
    if chosen is None:
        chosen = next((variant for variant in expression.variants if variant.default), None)
    if chosen is None:
        raise CatalogError(f"{key}: no ${_FORMALITY_VARIABLE} variant for {formality!r} and no default")
    return "".join(_render(element, key=key, formality=formality) for element in _elements(chosen.value))


def _project(message: FluentMessage, *, key: str, formality: AddressFormality) -> str:
    if message.value is None:
        raise CatalogError(f"{key}: message has no value (attributes are not templates)")
    return "".join(_render(element, key=key, formality=formality) for element in _elements(message.value))


def catalog_template(
    locale: str,
    key: str,
    *,
    user_text: str = "",
    formality: AddressFormality = "unset",
) -> str:
    """The shipped template for ``key`` in ``locale``; ``""`` when no candidate has it.

    Empty is *not* an error: a data-driven reason code (an HITL summary) may legitimately
    have no copy, and a Han answer must not borrow an English line. Both cases are counted
    (``missing``), so an accidental deletion still shows up in the metric while the parity
    gate fails first.
    """
    chain = language_chain(locale, user_text)
    if key.startswith(OWN_LOCALE_ONLY_PREFIXES):
        # Trust copy is per-locale reviewed; the family language is not a substitute.
        chain = chain[:1]
    if not chain:
        agent_metrics.record_i18n_message(outcome="unresolved", lang="other")
        return ""
    for index, language in enumerate(chain):
        message = _message(language, key)
        if message is None:
            continue
        agent_metrics.record_i18n_message(outcome="resolved" if index == 0 else "fallback", lang=chain[0])
        return _project(message, key=key, formality=formality)
    agent_metrics.record_i18n_message(outcome="missing", lang=chain[0])
    return ""


def catalog_templates(
    locale: str,
    key: str,
    *,
    user_text: str = "",
) -> tuple[str, ...]:
    """Every register variant of one line — what template matching must recognise.

    A thread may have greeted formally while the current turn is informal; comparing
    against only the current register's wording would miss our own earlier answer.
    """
    variants = (catalog_template(locale, key, user_text=user_text, formality=formality) for formality in FORMALITY_VALUES)
    return tuple(dict.fromkeys(text for text in variants if text))


def catalog_keys(locale: str) -> tuple[str, ...]:
    """Keys declared in one catalog file (for the parity gate, not for rendering)."""
    resource = _parsed(locale)
    if resource is None:
        return ()
    return tuple(entry.id.name for entry in resource.body if isinstance(entry, fluent_ast.Message))


@cache
def _parsed(locale: str) -> fluent_ast.Resource | None:
    """Parse one catalog file as syntax only — keys and placeables without a bundle."""
    path = CATALOG_DIR / f"{locale}.ftl"
    if not path.is_file():
        return None
    try:
        return FluentParser(with_spans=False).parse(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise CatalogError(f"catalog {path.name} failed to parse: {exc}") from exc


def catalog_placeables(locale: str, key: str) -> tuple[str, ...]:
    """Placeables used by one key in one locale, across every select variant."""
    message = _message(locale, key)
    if message is None:
        return ()
    return tuple(sorted({*_placeables(message.value)}))


def _placeables(node: object) -> tuple[str, ...]:
    found: list[str] = []
    for element in _elements(node):
        if not isinstance(element, fluent_ast.Placeable):
            continue
        expression = element.expression
        if isinstance(expression, fluent_ast.VariableReference):
            found.append(expression.id.name)
        elif isinstance(expression, fluent_ast.SelectExpression):
            selector = expression.selector
            if isinstance(selector, fluent_ast.VariableReference):
                found.append(selector.id.name)
            for variant in expression.variants:
                found.extend(_placeables(variant.value))
    return tuple(found)


__all__ = [
    "CANONICAL_LOCALES",
    "CATALOG_DIR",
    "DECLARED_LOCALES",
    "FALLBACK_LOCALE",
    "FORMALITY_VALUES",
    "CatalogError",
    "catalog_keys",
    "catalog_placeables",
    "catalog_template",
    "catalog_templates",
    "language_chain",
    "resolve_language",
]
