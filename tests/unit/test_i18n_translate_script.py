"""Offline catalog translation: fail-closed validation and a review marker (ADR 0020).

The script never runs in CI (it needs a provider), so its contract is pinned here with a
fake client: a draft is written only when every key came back, no key was invented, the
placeables match the canonical line, and the file still parses. Anything else is a
rejection, not a partially filled catalog.
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from palatium_ai.domain.llm.models import LLMCompletion

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "i18n_translate.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("i18n_translate", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # ``@dataclass`` resolves annotations through ``sys.modules[cls.__module__]``.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


i18n_translate = _load()

_HEADER = "# test catalog\n\n"
_EN = _HEADER + (
    "mcp_empty_result = No results found for the request.\n\n"
    "identity_name_stated = Your name is { $name }.\n\n"
    "coverage_read_pages = Read: { $read } of { $total } pages.\n"
)


class _FakeLLM:
    """One canned structured response; records the request for assertions."""

    def __init__(self, content: str) -> None:
        self._content = content
        self.calls: list[dict[str, Any]] = []
        self.resolved_model = "fake-model"

    async def generate(self, messages: list[Any], **kwargs: Any) -> LLMCompletion:
        self.calls.append({"messages": messages, **kwargs})
        return LLMCompletion(content=self._content, model=self.resolved_model)


@pytest.fixture()
def catalog(tmp_path: Path) -> tuple[Path, Path]:
    """A tiny catalog directory: canonical en plus a target with one translated key."""
    en = tmp_path / "en.ftl"
    en.write_text(_EN, encoding="utf-8")
    kk = tmp_path / "kk.ftl"
    kk.write_text(
        _HEADER + "mcp_empty_result = Сұрау бойынша ештеңе табылмады.\n",
        encoding="utf-8",
    )
    return tmp_path, kk


def _items(*pairs: tuple[str, str]) -> tuple[Any, ...]:
    return tuple(i18n_translate.TranslationItem(key=key, text=text) for key, text in pairs)


def test_missing_keys_are_the_absent_ones(catalog: tuple[Path, Path]) -> None:
    directory, target = catalog
    source = i18n_translate.source_entries(directory)

    missing = i18n_translate.missing_keys(target, tuple(source))

    assert missing == ("identity_name_stated", "coverage_read_pages")
    assert set(source) == {"mcp_empty_result", "identity_name_stated", "coverage_read_pages"}


def test_a_whitespace_only_value_counts_as_missing() -> None:
    """Defensive read of an already-parsed message; the parity gate catches the file case."""
    from fluent.syntax import ast as fluent_ast

    whitespace = fluent_ast.Pattern(elements=[fluent_ast.TextElement("   ")])
    placeable = fluent_ast.Pattern(
        elements=[
            fluent_ast.Placeable(expression=fluent_ast.VariableReference(id=fluent_ast.Identifier("name"))),
        ]
    )

    assert i18n_translate._has_text(whitespace) is False
    assert i18n_translate._has_text(placeable) is True


def test_plan_skips_a_locale_with_nothing_missing(catalog: tuple[Path, Path]) -> None:
    directory, target = catalog
    source = i18n_translate.source_entries(directory)
    complete = _HEADER + "\n\n".join(f"{key} = {i18n_translate._one_line(source[key])}" for key in source)
    target.write_text(complete + "\n", encoding="utf-8")

    plans = i18n_translate.plan_locales(directory, targets=("kk",))

    assert plans == ()


def test_validate_batch_returns_canonical_order(catalog: tuple[Path, Path]) -> None:
    directory, _target = catalog
    source = i18n_translate.source_entries(directory)
    drafted = i18n_translate.validate_batch(
        source,
        _items(
            ("coverage_read_pages", "Оқылды: { $read } / { $total } бет."),
            ("mcp_empty_result", "Сұрау бойынша ештеңе табылмады."),
            ("identity_name_stated", "Сіздің атыңыз — { $name }."),
        ),
    )

    assert tuple(drafted) == ("mcp_empty_result", "identity_name_stated", "coverage_read_pages")
    assert drafted["coverage_read_pages"] == "Оқылды: { $read } / { $total } бет."


def test_validate_batch_collapses_newlines_into_one_line(catalog: tuple[Path, Path]) -> None:
    directory, _target = catalog
    source = i18n_translate.source_entries(directory)

    drafted = i18n_translate.validate_batch(
        source,
        _items(
            ("mcp_empty_result", "Сұрау бойынша\n  ештеңе табылмады."),
            ("identity_name_stated", "Сіздің атыңыз — { $name }."),
            ("coverage_read_pages", "Оқылды: { $read } / { $total } бет."),
        ),
    )

    assert "\n" not in drafted["mcp_empty_result"]


@pytest.mark.parametrize(
    "items,reason",
    (
        ((("mcp_empty_result", "   "),), "empty wording"),
        ((("invented_key", "Something."),), "unknown key"),
        (
            (
                ("mcp_empty_result", "Сұрау бойынша ештеңе табылмады."),
                ("mcp_empty_result", "Дубль."),
            ),
            "duplicate key",
        ),
        ((("identity_name_stated", "Сіздің атыңыз."),), "placeables differ"),
    ),
)
def test_validate_batch_rejects_an_unshippable_draft(
    catalog: tuple[Path, Path],
    items: tuple[tuple[str, str], ...],
    reason: str,
) -> None:
    directory, _target = catalog
    source = i18n_translate.source_entries(directory)

    with pytest.raises(i18n_translate.TranslationRejectedError, match=reason):
        i18n_translate.validate_batch(source, _items(*items))


def test_validate_batch_rejects_an_incomplete_batch(catalog: tuple[Path, Path]) -> None:
    directory, _target = catalog
    source = i18n_translate.source_entries(directory)

    with pytest.raises(i18n_translate.TranslationRejectedError, match="incomplete"):
        i18n_translate.validate_batch(
            source,
            _items(("mcp_empty_result", "Сұрау бойынша ештеңе табылмады.")),
        )


def test_apply_translations_keeps_existing_copy_and_adds_the_marker(catalog: tuple[Path, Path]) -> None:
    _directory, target = catalog
    before = target.read_text(encoding="utf-8")

    i18n_translate.apply_translations(
        target,
        {"identity_name_stated": "Сіздің атыңыз — { $name }."},
        reviewed_on="2026-11-23",
    )

    after = target.read_text(encoding="utf-8")
    assert after.startswith(before.rstrip("\n"))
    assert "# needs-review: 2026-11-23" in after
    assert "identity_name_stated = Сіздің атыңыз — { $name }." in after
    assert "mcp_empty_result = Сұрау бойынша ештеңе табылмады." in after


def test_main_writes_drafts_via_the_injected_client(
    catalog: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory, target = catalog
    payload = json.dumps(
        {
            "items": [
                {"key": "identity_name_stated", "text": "Сіздің атыңыз — { $name }."},
                {"key": "coverage_read_pages", "text": "Оқылды: { $read } / { $total } бет."},
            ]
        },
        ensure_ascii=False,
    )
    llm = _FakeLLM(payload)

    code = i18n_translate.main(
        ["--locale", "kk", "--catalog-dir", str(directory), "--date", "2026-11-23"],
        llm=llm,
    )

    assert code == 0
    assert "drafted 2 entries" in capsys.readouterr().out
    after = target.read_text(encoding="utf-8")
    assert "identity_name_stated = Сіздің атыңыз — { $name }." in after
    assert len(llm.calls) == 1
    assert llm.calls[0]["response_format"] == "json_schema"
    assert llm.calls[0]["response_model"] is i18n_translate.TranslationBatch


def test_dry_run_prints_the_plan_and_writes_nothing(
    catalog: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory, target = catalog
    before = target.read_text(encoding="utf-8")
    llm = _FakeLLM("{}")

    code = i18n_translate.main(
        ["--locale", "kk", "--catalog-dir", str(directory), "--dry-run"],
        llm=llm,
    )

    assert code == 0
    assert target.read_text(encoding="utf-8") == before
    assert llm.calls == []
    out = capsys.readouterr().out
    assert "kk: 2 missing" in out
    assert "identity_name_stated" in out


def test_main_leaves_the_file_untouched_when_the_draft_is_rejected(catalog: tuple[Path, Path]) -> None:
    directory, target = catalog
    before = target.read_text(encoding="utf-8")
    payload = json.dumps(
        {"items": [{"key": "identity_name_stated", "text": "Сіздің атыңыз."}]},
        ensure_ascii=False,
    )

    with pytest.raises(i18n_translate.TranslationRejectedError):
        i18n_translate.main(
            ["--locale", "kk", "--catalog-dir", str(directory)],
            llm=_FakeLLM(payload),
        )

    assert target.read_text(encoding="utf-8") == before


def test_the_help_summary_is_the_first_docstring_paragraph() -> None:
    """``--help`` survives a docstring-less module: the description is guarded, not split blindly.

    ``__doc__`` is ``str | None`` for a type checker, so ``__doc__.split(...)`` was an
    optional-member access waiting to raise; the pin keeps the guard *and* keeps the
    summary single-sourced with the module header (a duplicated literal would drift).
    """
    parser = i18n_translate._build_parser()

    assert parser.description == i18n_translate._CLI_SUMMARY
    assert parser.description, "an empty --help summary means the docstring was lost"
    assert parser.description.startswith("Offline filler for missing catalog entries")
