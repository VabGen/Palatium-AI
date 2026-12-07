# src/palatium_ai/application/agents/evals/agent_g/suite.py

"""Suite packs for Agent G: the dev set (G1–G30) and the withheld test set (G31–G50).

The runner and the report code take a ``GSuite`` instead of importing the case tuple
directly, so the same hot path measures both sets. Criteria live in one frozen module
(``agent_g_eval.py``); a suite only *references* cases, it never re-defines them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from palatium_ai.domain.mcp.agent_g_eval import AGENT_G_CASES, AGENT_G_DEV_CASES, AGENT_G_TEST_CASES, AgentGCase

if TYPE_CHECKING:
    from collections.abc import Sequence

GSuiteName = Literal["dev", "test"]


@dataclass(frozen=True, slots=True)
class GSuite:
    """One G measurement set."""

    name: GSuiteName
    label: str
    cases: tuple[AgentGCase, ...]

    def case(self, case_id: str) -> AgentGCase:
        for case in self.cases:
            if case.case_id == case_id:
                return case
        msg = f"unknown {self.name} Agent-G case: {case_id}"
        raise KeyError(msg)

    def select(self, case_ids: Sequence[str] | None) -> tuple[AgentGCase, ...]:
        if not case_ids:
            return self.cases
        return tuple(self.case(case_id) for case_id in case_ids)


G_SUITE_DEV = GSuite(name="dev", label="G1–G30", cases=AGENT_G_DEV_CASES)
G_SUITE_TEST = GSuite(name="test", label="G31–G50", cases=AGENT_G_TEST_CASES)

G_SUITES: dict[GSuiteName, GSuite] = {"dev": G_SUITE_DEV, "test": G_SUITE_TEST}

#: Every case, both sets — the unit tests check ids and criteria over this tuple.
G_ALL_CASES = AGENT_G_CASES


def suite_by_name(name: GSuiteName) -> GSuite:
    return G_SUITES[name]


__all__ = [
    "G_ALL_CASES",
    "G_SUITES",
    "G_SUITE_DEV",
    "G_SUITE_TEST",
    "GSuite",
    "GSuiteName",
    "suite_by_name",
]
