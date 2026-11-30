"""050 — one exception name, and the metric identity is not that name.

The alias existed because the spec and the repo convention spelled the class differently.
Two spellings of one entity is a second opinion: within a month both appear at call sites,
and the ``except`` that catches one stops looking like it catches the other. The pin below
is deliberately narrow — it forbids the bare spelling and nothing else, so a legitimate
``BudgetExhaustedError`` is never caught in the net.

The second half pins the boundary the rename must not cross: the metric is keyed on the event
(``palatium_turn_budget_exhausted_total`` + ``axis``/``mode``), never on ``type(exc).__name__``.
Renaming a class must not redraw a dashboard.
"""

from __future__ import annotations

import inspect
import re

from pathlib import Path

from palatium_ai.application.services import turn_budget_guard
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.policies import turn_budget
from tests.support.invariants import REPO_ROOT

_SRC = REPO_ROOT / "src"

#: ``\b`` on both sides: ``BudgetExhaustedError`` is a different word and must not match.
_BARE = re.compile(r"\bBudgetExhausted\b")


def _src_files() -> list[Path]:
    return sorted(_SRC.rglob("*.py"))


def test_the_bare_spelling_is_gone_from_src() -> None:
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{lineno}"
        for path in _src_files()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if _BARE.search(line)
    ]

    assert offenders == [], "use BudgetExhaustedError; the bare name was removed deliberately"


def test_the_pin_does_not_fire_on_the_canonical_name() -> None:
    """Proof of teeth: the pattern separates the two spellings instead of matching substrings."""
    assert _BARE.search("BudgetExhausted")
    assert _BARE.search("except BudgetExhaustedError:") is None
    assert _BARE.search("BudgetExhaustedError(axis=axis)") is None


def test_the_domain_module_exports_one_name_and_no_alias() -> None:
    assert turn_budget.__all__.count("BudgetExhaustedError") == 1
    assert "BudgetExhausted" not in turn_budget.__all__
    assert "BudgetExhausted" not in turn_budget.__dict__, "an alias is a second name for one entity"


def test_every_importer_binds_the_canonical_class() -> None:
    assert turn_budget_guard.BudgetExhaustedError is turn_budget.BudgetExhaustedError


def test_the_metric_is_keyed_on_the_axis_not_on_the_class_name() -> None:
    parameters = inspect.signature(agent_metrics.record_turn_budget_exhausted).parameters

    assert list(parameters) == ["axis", "mode"], "metric labels are the axis and the mode, not the exception type"
