#!/usr/bin/env python
"""Offline filler for missing catalog entries (ADR 0020, Slice 3).

The runtime never calls a model to pick a system line: a missing entry means the turn's
guarantee has no wording, and that must be a red parity gate, not a silent translation at
request time. This script closes the gap *before* the commit: it finds keys absent or blank
in a declared locale, has a small model draft them, validates the drafts structurally, and
appends them with a ``# needs-review: <date>`` marker.

What validation means here (fail-closed, no silent acceptance):

* every requested key must come back — a partial batch is rejected, not partially written;
* no unknown key — a hallucinated key would land in a file the parity gate never asks about;
* no empty text — an empty value is exactly the defect the parity test forbids;
* placeables must match the source exactly — ``{name}`` dropped means a sentence about
  nobody, and an invented ``{date}`` crashes the caller's ``.format``;
* the resulting file must still parse with ``fluent.runtime`` before it is written.

The CI parity gate does not read the marker and does not trust it: a drafted line is
formally valid (keys, placeables, non-empty) but only a human review makes it shipped copy.
CI never runs this script; it needs a provider credential.

Usage::

    uv run python scripts/i18n_translate.py --dry-run
    uv run python scripts/i18n_translate.py --locale kk --locale de
    uv run python scripts/i18n_translate.py --provider openai

Exit codes: ``0`` — nothing missing or every drafted entry written; ``2`` — the model
returned something the validator rejected (nothing for that locale was written).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fluent.runtime import FluentResource
from fluent.runtime.errors import FluentFormatError
from fluent.syntax import ast as fluent_ast
from fluent.syntax.parser import FluentParser
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from palatium_ai.application.i18n import CATALOG_DIR, DECLARED_LOCALES
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from palatium_ai.domain.ports.llm import LLMPort

#: Canonical catalog: owns the key set, the placeables and the source wording.
CANONICAL_LOCALE = "en"

#: Locales this script fills by default (the canonical one is the source, never a target).
DEFAULT_TARGETS: tuple[str, ...] = tuple(locale for locale in DECLARED_LOCALES if locale != CANONICAL_LOCALE)

#: Human-readable names so the model translates the language, not the tag.
_LOCALE_NAMES: Mapping[str, str] = {
    "ru": "Russian",
    "en": "English",
    "uk": "Ukrainian",
    "be": "Belarusian",
    "kk": "Kazakh",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "zh": "Simplified Chinese",
    "ar": "Arabic",
    "he": "Hebrew",
}

#: ``{name}`` (projected) and ``{ $name }`` (Fluent) are the same placeable to a reviewer.
_PLACEABLE = re.compile(r"\{\s*\$?([A-Za-z_][A-Za-z0-9_]*)\s*\}")

#: One-line ``--help`` summary, derived from the module docstring. ``__doc__`` is optional
#: (``str | None``) — under a module without a docstring the split would raise, and the
#: guard turns that into an empty description instead of a crash inside ``argparse``.
#: Computed once so the help text cannot drift from the module header.
_CLI_SUMMARY: str = ((__doc__ or "").strip().split("\n\n", 1)[0]).strip()


_SYSTEM_PROMPT = (
    "You maintain a Fluent (.ftl) localization catalog for a corporate AI assistant. "
    "You receive entries from the canonical English catalog and translate them into the "
    "target language. Rules: (1) preserve every placeable such as {name} or {total} "
    "character-for-character — they are substituted at runtime; (2) never add or remove a "
    "placeable; (3) one short line per entry, no newlines, no surrounding quotes, no key "
    "repetition; (4) keep the meaning and the register neutral — these are system lines "
    "shown when the assistant cannot answer in its own words; (5) return every requested "
    "key exactly once."
)


class TranslationRejectedError(RuntimeError):
    """The drafted batch violates the catalog contract; nothing is written for it."""


class TranslationItem(BaseModel):
    """One drafted line: the key is the catalog key, the text is the target wording."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=2_000)


class TranslationBatch(BaseModel):
    """Structured response of one locale: every requested key, no extras."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    items: tuple[TranslationItem, ...]


@dataclass(frozen=True)
class LocalePlan:
    """What one locale owes: keys to draft, in canonical order, and the file to write."""

    locale: str
    path: Path
    keys: tuple[str, ...]


def _elements(node: object) -> tuple[object, ...]:
    """Fluent flattens a one-element ``Pattern`` to the element itself; normalise it."""
    if isinstance(node, fluent_ast.Pattern):
        return tuple(node.elements)
    return (node,)


def _project_element(element: object) -> str:
    """Project one element onto the shipped ``{name}`` templating (read-only view)."""
    if isinstance(element, fluent_ast.TextElement):
        return element.value
    if not isinstance(element, fluent_ast.Placeable):
        raise TranslationRejectedError(f"unsupported Fluent element: {type(element).__name__}")
    expression = element.expression
    if isinstance(expression, fluent_ast.VariableReference):
        return "{" + expression.id.name + "}"
    if isinstance(expression, fluent_ast.SelectExpression):
        chosen = next((variant for variant in expression.variants if variant.default), None)
        if chosen is None:
            raise TranslationRejectedError("select expression without a default variant")
        return "".join(_project_element(item) for item in _elements(chosen.value))
    raise TranslationRejectedError(f"unsupported Fluent placeable: {type(expression).__name__}")


def _project(message: fluent_ast.Message) -> str:
    """The default-register wording of one message, placeables as ``{name}``."""
    if message.value is None:
        raise TranslationRejectedError(f"{message.id.name}: message has no value")
    return "".join(_project_element(element) for element in _elements(message.value))


def _has_text(node: object) -> bool:
    """True when a pattern carries a letter (a key with only whitespace is missing)."""
    for element in _elements(node):
        if isinstance(element, fluent_ast.TextElement) and element.value.strip():
            return True
        if isinstance(element, fluent_ast.Placeable):
            return True
        if isinstance(element, fluent_ast.SelectExpression) and any(_has_text(variant.value) for variant in element.variants):
            return True
    return False


def _parse_catalog(path: Path) -> dict[str, fluent_ast.Message]:
    """Messages declared in one catalog file, keyed by id; junk is a hard error."""
    if not path.is_file():
        raise FileNotFoundError(f"catalog file is missing: {path}")
    resource = FluentParser(with_spans=False).parse(path.read_text(encoding="utf-8"))
    messages: dict[str, fluent_ast.Message] = {}
    for entry in resource.body:
        if isinstance(entry, fluent_ast.Junk):
            annotations = "; ".join(annotation.message or "unknown" for annotation in entry.annotations)
            raise TranslationRejectedError(f"{path.name}: malformed catalog entry ({annotations})")
        if isinstance(entry, fluent_ast.Message):
            messages[entry.id.name] = entry
    return messages


def source_entries(catalog_dir: Path = CATALOG_DIR) -> dict[str, str]:
    """The canonical key set with its default-register wording, in declaration order."""
    messages = _parse_catalog(catalog_dir / f"{CANONICAL_LOCALE}.ftl")
    return {key: _project(message) for key, message in messages.items()}


def missing_keys(path: Path, keys: Sequence[str]) -> tuple[str, ...]:
    """Canonical keys this locale has neither declared nor worded, in canonical order."""
    messages = _parse_catalog(path)
    return tuple(key for key in keys if key not in messages or not _has_text(messages[key].value))


def plan_locales(
    catalog_dir: Path,
    *,
    targets: Sequence[str] = DEFAULT_TARGETS,
) -> tuple[LocalePlan, ...]:
    """One plan per target locale; locales with nothing missing are omitted."""
    source = source_entries(catalog_dir)
    keys = tuple(source)
    plans: list[LocalePlan] = []
    for locale in targets:
        path = catalog_dir / f"{locale}.ftl"
        missing = missing_keys(path, keys)
        if missing:
            plans.append(LocalePlan(locale=locale, path=path, keys=missing))
    return tuple(plans)


def placeables(text: str) -> frozenset[str]:
    """Placeable names in a projected or Fluent line, order-insensitive."""
    return frozenset(_PLACEABLE.findall(text))


def _one_line(text: str) -> str:
    """Fluent values are line-oriented; a draft is one line by contract, not by hope."""
    return " ".join(text.split())


def validate_batch(
    source: Mapping[str, str],
    items: Sequence[TranslationItem],
) -> dict[str, str]:
    """Check a drafted batch against the source; return key → one-line wording.

    Raises:
    ------
    TranslationRejectedError
        Unknown/duplicate/missing key, empty wording, or a placeable set that differs
        from the source. Any of these would ship a line the parity gate cannot vouch for.

    """
    drafted: dict[str, str] = {}
    for item in items:
        if item.key not in source:
            raise TranslationRejectedError(f"unknown key not present in {CANONICAL_LOCALE}: {item.key!r}")
        if item.key in drafted:
            raise TranslationRejectedError(f"duplicate key in the drafted batch: {item.key!r}")
        text = _one_line(item.text)
        if not text:
            raise TranslationRejectedError(f"empty wording for {item.key!r}")
        expected = placeables(source[item.key])
        actual = placeables(text)
        if expected != actual:
            raise TranslationRejectedError(
                f"placeables differ for {item.key!r}: expected {sorted(expected)}, got {sorted(actual)}"
            )
        drafted[item.key] = text
    missing = [key for key in source if key not in drafted]
    if missing:
        raise TranslationRejectedError(f"drafted batch is incomplete, missing keys: {', '.join(missing)}")
    return {key: drafted[key] for key in source}


def render_block(translations: Mapping[str, str], *, reviewed_on: str) -> str:
    """The appended section: one ``# needs-review`` marker per drafted entry."""
    entries = [
        f"# needs-review: {reviewed_on} ({CANONICAL_LOCALE} → draft)\n{key} = {text}" for key, text in translations.items()
    ]
    return "\n\n" + "\n\n".join(entries) + "\n"


def apply_translations(
    path: Path,
    translations: Mapping[str, str],
    *,
    reviewed_on: str,
) -> None:
    """Append validated entries; the file must still parse before it is replaced."""
    if not translations:
        return
    original = path.read_text(encoding="utf-8")
    updated = original.rstrip("\n") + render_block(translations, reviewed_on=reviewed_on)
    try:
        FluentResource(updated)
    except FluentFormatError as exc:
        raise TranslationRejectedError(f"{path.name}: drafted entries do not parse: {exc}") from exc
    path.write_text(updated, encoding="utf-8")


def _request_payload(locale: str, entries: Mapping[str, str]) -> str:
    return json.dumps(
        {
            "target_locale": locale,
            "target_language": _LOCALE_NAMES.get(locale, locale),
            "entries": [{"key": key, "text": text} for key, text in entries.items()],
        },
        ensure_ascii=False,
    )


async def translate_missing(
    llm: LLMPort,
    *,
    locale: str,
    entries: Mapping[str, str],
) -> dict[str, str]:
    """One structured call per locale; the batch is validated before it can reach a file."""
    completion: LLMCompletion = await llm.generate(
        [
            ChatMessage(role="system", content=_SYSTEM_PROMPT),
            ChatMessage(role="user", content=_request_payload(locale, entries)),
        ],
        response_format="json_schema",
        response_model=TranslationBatch,
        temperature=0.0,
        max_tokens=4_000,
    )
    try:
        batch = TranslationBatch.model_validate_json(completion.content)
    except ValidationError as exc:
        raise TranslationRejectedError(f"{locale}: response does not match TranslationBatch: {exc}") from exc
    return validate_batch(entries, batch.items)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=_CLI_SUMMARY)
    parser.add_argument(
        "--locale",
        action="append",
        choices=list(DEFAULT_TARGETS),
        help="target locale (repeatable); default: every declared non-canonical locale",
    )
    parser.add_argument("--catalog-dir", type=Path, default=CATALOG_DIR, help="catalog directory override")
    parser.add_argument("--provider", default=None, help="LLM provider name (default: settings default)")
    parser.add_argument("--date", default=None, help="review marker date (YYYY-MM-DD, default: today)")
    parser.add_argument("--dry-run", action="store_true", help="print the missing plan, write nothing")
    return parser


def main(argv: Sequence[str] | None = None, *, llm: LLMPort | None = None) -> int:
    """CLI entry point; ``llm`` is an injection seam for tests, never a production path."""
    args = _build_parser().parse_args(argv)
    targets = tuple(args.locale) if args.locale else DEFAULT_TARGETS
    plans = plan_locales(args.catalog_dir, targets=targets)
    if not plans:
        print("i18n_translate: nothing missing")
        return 0
    source = source_entries(args.catalog_dir)
    if args.dry_run:
        for plan in plans:
            print(f"{plan.locale}: {len(plan.keys)} missing → {', '.join(plan.keys)}")
        return 0

    reviewed_on = args.date or datetime.now(tz=UTC).date().isoformat()
    client = llm
    if client is None:
        from palatium_ai.core.config.settings import get_settings
        from palatium_ai.infrastructure.llm.factory import create_llm_client

        client = create_llm_client(get_settings(), args.provider)

    for plan in plans:
        requested = {key: source[key] for key in plan.keys}
        drafted = asyncio.run(translate_missing(client, locale=plan.locale, entries=requested))
        apply_translations(plan.path, drafted, reviewed_on=reviewed_on)
        print(f"{plan.locale}: drafted {len(drafted)} entries → {plan.path.name} (needs review)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except TranslationRejectedError as exc:
        print(f"i18n_translate: rejected: {exc}", file=sys.stderr)
        sys.exit(2)
