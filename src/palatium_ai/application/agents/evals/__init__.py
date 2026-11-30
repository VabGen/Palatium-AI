# src/palatium_ai/application/agents/evals/__init__.py

"""Agent eval runner and baseline gate (075).

Do **not** eagerly import ``runner`` / ``cassette`` here: production
``Harness.call_llm`` loads ``constitution_hash.prompt_file_version`` through
this package, and Docker runtime images ship without ``tests/fixtures/llm``.
Eager cassette root discovery at import time killed every non-stream LLM call
(2026-11-11).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .report import AgentEvalReport, EvalSuiteReport, TaskEvalReport

if TYPE_CHECKING:
    # PEP 562 mirror: ``__getattr__`` below stays lazy (Docker images ship without
    # ``tests/fixtures/llm``, so ``runner`` must not be imported at module load), but the
    # static checker needs a declared binding to resolve these names in ``__all__``.
    from .runner import (
        build_suite_report,
        load_nightly_baseline,
        load_nightly_tasks,
        run_agent_evals,
        run_all_agent_evals,
        run_all_nightly_evals,
    )

__all__ = [
    "AgentEvalReport",
    "EvalSuiteReport",
    "TaskEvalReport",
    "build_suite_report",
    "load_nightly_baseline",
    "load_nightly_tasks",
    "run_agent_evals",
    "run_all_agent_evals",
    "run_all_nightly_evals",
]

_RUNNER_EXPORTS = frozenset(__all__) - {
    "AgentEvalReport",
    "EvalSuiteReport",
    "TaskEvalReport",
}


def __getattr__(name: str) -> Any:
    if name in _RUNNER_EXPORTS:
        from . import runner as _runner

        return getattr(_runner, name)
    msg = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(msg)
