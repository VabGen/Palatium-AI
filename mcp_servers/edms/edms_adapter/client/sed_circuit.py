# mcp_servers/edms/edms_adapter/client/sed_circuit.py

"""SED upstream circuit (adapter→Канцлер hop).

Algorithm matches ``palatium_ai.core.resilience.circuit.ConsecutiveFailureCircuit``
(parity covered in W7 tests). Kept under the adapter so the lean MCP image does not
import ``palatium_ai.core`` (logging stack). Host↔MCP circuit stays on the registry.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

CircuitState = Literal["closed", "open", "half_open"]


@dataclass(slots=True)
class SedUpstreamCircuit:
    """Mutable consecutive-failure circuit for live SED HTTP."""

    consecutive_failures: int = 0
    open_until: float = 0.0
    failures_to_open: int = 3
    open_seconds: float = 30.0
    state: CircuitState = field(default="closed", init=False)
    _probe_in_flight: bool = field(default=False, init=False, repr=False)

    def _maybe_transition_from_open(self, now: float) -> None:
        if self.state == "open" and now >= self.open_until:
            self.state = "half_open"
            self._probe_in_flight = False

    def is_open(self, now: float) -> bool:
        """True while calls must be refused (open, or half_open probe taken)."""
        self._maybe_transition_from_open(now)
        if self.state == "closed":
            return False
        if self.state == "half_open":
            return self._probe_in_flight
        return now < self.open_until

    def allow_request(self, now: float) -> bool:
        """Acquire permission to run (handles half-open single probe)."""
        if self.is_open(now):
            return False
        if self.state == "half_open":
            self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        """Reset after a successful call."""
        self.consecutive_failures = 0
        self.open_until = 0.0
        self.state = "closed"
        self._probe_in_flight = False

    def record_failure(self, now: float) -> None:
        """Record failure; re-open from half_open or count toward threshold."""
        self._probe_in_flight = False
        if self.state == "half_open":
            self.state = "open"
            self.open_until = now + self.open_seconds
            return
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failures_to_open:
            self.state = "open"
            self.open_until = now + self.open_seconds


# Process-wide SED circuit (one Канцлер origin per adapter process).
SED_UPSTREAM_CIRCUIT = SedUpstreamCircuit()
