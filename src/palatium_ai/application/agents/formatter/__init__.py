# src/palatium_ai/application/agents/formatter/__init__.py

"""Formatter agent package (030) — presentation LLM + mechanical pre-clean.

The package is a *facade*, and importing it used to be expensive: ``__init__`` eagerly
imported ``agent`` (1 100+ lines plus orchestration), so every sibling module that needed
``formatter.messages`` paid for the whole agent — and the cycle that created was worked
around with function-local imports in ``budgets``, ``fast_path``, ``notices`` and
``llm_stream`` (C24 / F17).

Exports are now lazy (PEP 562). ``TYPE_CHECKING`` re-exports keep static types: a type
checker sees the real classes, while runtime only imports the module a name comes from.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from palatium_ai.application.agents.formatter.agent import FormatterAgent
    from palatium_ai.application.agents.formatter.cleanup import mechanical_cleanup
    from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
    from palatium_ai.application.agents.formatter.parsing import parse_formatter_document

__all__ = [
    "FORMATTER_CONFIG",
    "FormatterAgent",
    "mechanical_cleanup",
    "parse_formatter_document",
]

#: Public name → module that owns it. One table, so ``__getattr__`` and ``__dir__``
#: cannot drift from ``__all__``.
_EXPORTS: dict[str, str] = {
    "FORMATTER_CONFIG": "palatium_ai.application.agents.formatter.config",
    "FormatterAgent": "palatium_ai.application.agents.formatter.agent",
    "mechanical_cleanup": "palatium_ai.application.agents.formatter.cleanup",
    "parse_formatter_document": "palatium_ai.application.agents.formatter.parsing",
}


def __getattr__(name: str) -> object:
    """Resolve a public export on first access (PEP 562)."""
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_name), name)
    # Cache in the module namespace: the second access is a plain attribute lookup, and
    # ``from …formatter import FormatterAgent`` keeps working for every existing caller.
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
