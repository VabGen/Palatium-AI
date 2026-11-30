# src/palatium_ai/application/__init__.py

# application/ (Приложение): use cases, bootstrap, orchestration.

"""Application layer façade.

Lazy exports (PEP 562). Eagerly importing ``bootstrap`` here made every
``palatium_ai.application.<anything>`` import — down to ``formatter.messages`` — pull
``wiring`` and the whole agent family with it (C24 / F17). Names resolve on first access
and are cached; ``TYPE_CHECKING`` re-exports keep static types.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .bootstrap import AppResources, shutdown, startup
    from .services.intent_service import IntentService
    from .wiring import build_intent_service

__all__ = ["AppResources", "IntentService", "build_intent_service", "shutdown", "startup"]

_EXPORTS: dict[str, str] = {
    "AppResources": ".bootstrap",
    "IntentService": ".services.intent_service",
    "build_intent_service": ".wiring",
    "shutdown": ".bootstrap",
    "startup": ".bootstrap",
}


def __getattr__(name: str) -> object:
    """Resolve a public export on first access (PEP 562)."""
    relative = _EXPORTS.get(name)
    if relative is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(relative, __name__), name)
    globals()[name] = value  # cache: later lookups bypass __getattr__
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
