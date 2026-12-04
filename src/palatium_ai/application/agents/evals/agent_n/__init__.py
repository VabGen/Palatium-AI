# src/palatium_ai/application/agents/evals/agent_n/__init__.py

"""P1 / P1b Agent-N trajectory baseline helpers (fixtures + live harness + report)."""

from palatium_ai.application.agents.evals.agent_n.fixtures import (
    FIXTURES_ROOT,
    iter_baseline_runs,
    load_baseline_trajectory,
    load_ideal_trajectory,
)
from palatium_ai.application.agents.evals.agent_n.report import (
    render_baseline_markdown,
    render_live_baseline_markdown,
)

__all__ = [
    "FIXTURES_ROOT",
    "iter_baseline_runs",
    "load_baseline_trajectory",
    "load_ideal_trajectory",
    "render_baseline_markdown",
    "render_live_baseline_markdown",
]
