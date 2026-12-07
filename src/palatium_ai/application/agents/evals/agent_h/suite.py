# src/palatium_ai/application/agents/evals/agent_h/suite.py

"""Suite packs for the H harness: the dev set (H1–H20) and the held-out test set (H21–H40).

The runner, fixtures and report code take a ``HSuite`` instead of reading the dev module
directly, so the same hot path measures both sets without a second copy of the loop. The
two grader modules are frozen separately (``docs/agent_h_grader.sha256`` /
``docs/agent_h_test_grader.sha256``); a suite only *references* its cases, it never
re-defines criteria.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from palatium_ai.application.agents.evals.agent_h.fixtures import (
    H_DOCS_DIR,
    H_FIXTURES_ROOT,
    all_cases_source_texts,
    build_h_docx_bytes,
    ensure_h_docs,
    load_h_doc_text,
    parse_gaps_for_case,
)
from palatium_ai.application.agents.evals.agent_h.heldout_fixtures import (
    HELDOUT_DOCS_DIR,
    HELDOUT_FIXTURES_ROOT,
    all_heldout_source_texts,
    build_heldout_docx_bytes,
    ensure_heldout_docs,
    load_heldout_doc_text,
    parse_gaps_for_heldout_case,
)
from palatium_ai.application.agents.evals.agent_h.test_fixtures import (
    H_TEST_DOCS_DIR,
    H_TEST_FIXTURES_ROOT,
    all_test_source_texts,
    build_test_docx_bytes,
    ensure_h_test_docs,
    load_h_test_doc_text,
    parse_gaps_for_test_case,
)
from palatium_ai.domain.mcp.agent_h_eval import AGENT_H_CASES, AGENT_H_DOCS, H_SYNTHETIC_ME, AgentHCase, HDocSpec
from palatium_ai.domain.mcp.agent_h_heldout_eval import HELDOUT_CASES, HELDOUT_DOCS, HELDOUT_ME
from palatium_ai.domain.mcp.agent_h_test_eval import AGENT_H_TEST_CASES, AGENT_H_TEST_DOCS, AGENT_H_TEST_ME

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

    from palatium_ai.domain.mcp.agent_n_eval import AgentNSyntheticMe

SuiteName = Literal["dev", "test", "heldout"]


@dataclass(frozen=True, slots=True)
class HSuite:
    """One H measurement set: cases, synthetic sources and the identity they run under."""

    name: SuiteName
    label: str
    cases: tuple[AgentHCase, ...]
    docs: Mapping[str, HDocSpec]
    me: AgentNSyntheticMe
    docs_dir: Path
    fixtures_root: Path
    build_docx: Callable[[HDocSpec], bytes]
    load_doc_text: Callable[[str], Awaitable[str]]
    source_text: Callable[[AgentHCase], str]
    parse_gaps: Callable[[AgentHCase, Sequence[str]], tuple[str, ...]]
    ensure_docs: Callable[..., list[Path]]

    @property
    def trajectories_root(self) -> Path:
        return self.fixtures_root / "trajectories" / "live"

    def case(self, case_id: str) -> AgentHCase:
        for case in self.cases:
            if case.case_id == case_id:
                return case
        msg = f"unknown {self.name} Agent-H case: {case_id}"
        raise KeyError(msg)

    def select(self, case_ids: Sequence[str] | None) -> tuple[AgentHCase, ...]:
        if not case_ids:
            return self.cases
        return tuple(self.case(case_id) for case_id in case_ids)

    def materialise(self, *, force: bool = False) -> list[Path]:
        return self.ensure_docs(force=force)


def _dev_parse_gaps(case: AgentHCase, parsed_texts: Sequence[str]) -> tuple[str, ...]:
    return parse_gaps_for_case(case.case_id, parsed_texts)


def _dev_source_text(case: AgentHCase) -> str:
    return all_cases_source_texts(case.case_id)


H_SUITE_DEV = HSuite(
    name="dev",
    label="H1–H20",
    cases=AGENT_H_CASES,
    docs=AGENT_H_DOCS,
    me=H_SYNTHETIC_ME,
    docs_dir=H_DOCS_DIR,
    fixtures_root=H_FIXTURES_ROOT,
    build_docx=build_h_docx_bytes,
    load_doc_text=load_h_doc_text,
    source_text=_dev_source_text,
    parse_gaps=_dev_parse_gaps,
    ensure_docs=ensure_h_docs,
)

H_SUITE_TEST = HSuite(
    name="test",
    label="H21–H40",
    cases=AGENT_H_TEST_CASES,
    docs=AGENT_H_TEST_DOCS,
    me=AGENT_H_TEST_ME,
    docs_dir=H_TEST_DOCS_DIR,
    fixtures_root=H_TEST_FIXTURES_ROOT,
    build_docx=build_test_docx_bytes,
    load_doc_text=load_h_test_doc_text,
    source_text=all_test_source_texts,
    parse_gaps=parse_gaps_for_test_case,
    ensure_docs=ensure_h_test_docs,
)

H_SUITE_HELDOUT = HSuite(
    name="heldout",
    label="H41–H60",
    cases=HELDOUT_CASES,
    docs={key: spec.as_h_doc_spec() for key, spec in HELDOUT_DOCS.items()},
    me=HELDOUT_ME,
    docs_dir=HELDOUT_DOCS_DIR,
    fixtures_root=HELDOUT_FIXTURES_ROOT,
    build_docx=build_heldout_docx_bytes,
    load_doc_text=load_heldout_doc_text,
    source_text=all_heldout_source_texts,
    parse_gaps=parse_gaps_for_heldout_case,
    ensure_docs=ensure_heldout_docs,
)

H_SUITES: dict[SuiteName, HSuite] = {"dev": H_SUITE_DEV, "test": H_SUITE_TEST, "heldout": H_SUITE_HELDOUT}


def suite_by_name(name: SuiteName) -> HSuite:
    return H_SUITES[name]


__all__ = [
    "H_SUITES",
    "H_SUITE_DEV",
    "H_SUITE_HELDOUT",
    "H_SUITE_TEST",
    "HSuite",
    "SuiteName",
    "suite_by_name",
]
