# src/palatium_ai/application/agents/__init__.py

"""Application agents used by the orchestration graph.

Lazy façade (PEP 562). The eager version imported every agent on *any* access to
``palatium_ai.application.agents.<anything>`` — including a sibling that only needs
``formatter.messages`` — which forced function-local import workarounds across the
formatter package (C24 / F17). Names resolve on first access and are cached in module
globals; ``TYPE_CHECKING`` re-exports keep the static types.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .analyst import ANALYST_CONFIG, AnalystAgent
    from .coder import CODER_CONFIG, CoderAgent
    from .context_enricher import (
        CONTEXT_WEAVER_CONFIG,
        CONTEXTUALIZER_CONFIG,
        CONTINUATION_CONFIG,
        WEAVING_CONFIG,
        ContextualizerAgent,
        ContextWeaverAgent,
    )
    from .critic import CRITIC_CONFIG, CriticAgent
    from .formatter import FORMATTER_CONFIG, FormatterAgent
    from .intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
    from .memory_keeper import MEMORY_KEEPER_CONFIG, MemoryKeeperAgent
    from .researcher import RESEARCHER_CONFIG, ResearcherAgent
    from .supervisor import SUPERVISOR_CONFIG, SupervisorAgent
    from .text_ingestor import TEXT_INGESTOR_CONFIG, TextIngestorAgent

__all__ = [
    "ANALYST_CONFIG",
    "CODER_CONFIG",
    "CONTEXTUALIZER_CONFIG",
    "CONTEXT_WEAVER_CONFIG",
    "CONTINUATION_CONFIG",
    "CRITIC_CONFIG",
    "FORMATTER_CONFIG",
    "INTENT_CLASSIFIER_CONFIG",
    "MEMORY_KEEPER_CONFIG",
    "RESEARCHER_CONFIG",
    "SUPERVISOR_CONFIG",
    "TEXT_INGESTOR_CONFIG",
    "WEAVING_CONFIG",
    "AnalystAgent",
    "CoderAgent",
    "ContextWeaverAgent",
    "ContextualizerAgent",
    "CriticAgent",
    "FormatterAgent",
    "IntentClassifierAgent",
    "MemoryKeeperAgent",
    "ResearcherAgent",
    "SupervisorAgent",
    "TextIngestorAgent",
]

#: Public name → dotted module that owns it (``None`` = this package's own module).
_EXPORTS: dict[str, str] = {
    "ANALYST_CONFIG": ".analyst",
    "CODER_CONFIG": ".coder",
    "CONTEXT_WEAVER_CONFIG": ".context_enricher",
    "CONTEXTUALIZER_CONFIG": ".context_enricher",
    "CONTINUATION_CONFIG": ".context_enricher",
    "CRITIC_CONFIG": ".critic",
    "FORMATTER_CONFIG": ".formatter",
    "INTENT_CLASSIFIER_CONFIG": ".intent_classifier",
    "MEMORY_KEEPER_CONFIG": ".memory_keeper",
    "RESEARCHER_CONFIG": ".researcher",
    "SUPERVISOR_CONFIG": ".supervisor",
    "TEXT_INGESTOR_CONFIG": ".text_ingestor",
    "WEAVING_CONFIG": ".context_enricher",
    "AnalystAgent": ".analyst",
    "CoderAgent": ".coder",
    "ContextWeaverAgent": ".context_enricher",
    "ContextualizerAgent": ".context_enricher",
    "CriticAgent": ".critic",
    "FormatterAgent": ".formatter",
    "IntentClassifierAgent": ".intent_classifier",
    "MemoryKeeperAgent": ".memory_keeper",
    "ResearcherAgent": ".researcher",
    "SupervisorAgent": ".supervisor",
    "TextIngestorAgent": ".text_ingestor",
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
