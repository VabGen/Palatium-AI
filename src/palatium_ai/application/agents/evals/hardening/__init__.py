# src/palatium_ai/application/agents/evals/hardening/__init__.py

"""Measurement harness for the prompt-hardening sprints (MASTER_PLAN §9).

Eval-only: nothing here is imported by a runtime path. The package owns the two
runners that produce a baseline and an A/B verdict, plus the pieces both need —
strict price resolution, a git-backed prompt source, a recording ``LLMPort`` and
the code graders that keep the A/B decision independent of a judge.

Deliberately no eager re-exports: importing ``baseline`` / ``ab_runner`` pulls in
LLM ports and the prompt registry, and the runners are entry points invoked by
``scripts/run_*``, never by ``import palatium_ai...hardening``. The submodules are
the API.
"""

from __future__ import annotations

__all__: list[str] = []
