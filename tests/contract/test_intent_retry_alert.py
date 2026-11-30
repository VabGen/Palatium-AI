# tests/contract/test_intent_retry_alert.py

"""T-R1f: the "gate closed too long" alert exists where the plan says it does.

An alert nobody checked is not an alert (MASTER_PLAN §3.2.6 п.7). The expression has two
halves that must both survive future edits:

* ``min_over_time(gate_closed_state[24h]) == 1`` — the gate was closed for the *whole*
  window, which a counter cannot answer (that is why the duration series is label-free);
* ``increase(palatium_intent_degraded_total[24h]) > 0`` — turns were actually degrading in
  that window, so the closure costs users something.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import yaml

_ALERTS = Path(__file__).resolve().parents[2] / "deploy" / "observability" / "prometheus" / "alerts" / "palatium-platform.yml"
_ALERT_NAME: Final = "PalatiumIntentRetryGateClosedTooLong"


def _rules() -> list[dict[str, object]]:
    document = yaml.safe_load(_ALERTS.read_text(encoding="utf-8"))
    rules: list[dict[str, object]] = []
    for group in document.get("groups", []):
        rules.extend(group.get("rules", []))
    return rules


def test_the_gate_alert_has_both_halves() -> None:
    rule = next((candidate for candidate in _rules() if candidate.get("alert") == _ALERT_NAME), None)
    assert rule is not None, f"{_ALERT_NAME} is missing from {_ALERTS.name}"

    expr = str(rule.get("expr", ""))
    assert "min_over_time(" in expr, "duration must be measured with min_over_time, not increase"
    assert "[24h]" in expr, "the window is the documented 24h"
    assert "palatium_intent_degraded_total" in expr, "the alert must address real degradations"
    assert "and on()" in expr, "the two halves are joined, not merely adjacent"


def test_the_gate_alert_does_not_page_at_a_warning_below_paging() -> None:
    """A closed gate before D10 is expected; the alert is a review prompt, not a page."""
    rule = next(candidate for candidate in _rules() if candidate.get("alert") == _ALERT_NAME)
    assert rule.get("labels", {}).get("severity") == "warning"
    assert str(rule.get("for")) == "15m"
