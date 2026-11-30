"""I1 — ``status="success"`` requires at least one finding, and every finding has evidence.

Spec: ``docs/specs/SPEC-001.md`` §4. A confident "success" over an empty findings list is the
silent failure I1 bans: the user gets a clean answer that is backed by nothing.

Contract-first: ``domain/agents/evidence.py`` does not exist yet, so the module import is the
first assertion (see ``require_module``).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from pydantic import ValidationError

from tests.support.invariants import require_module

_SPEC = "SPEC-001 §4"
_MODULE = "palatium_ai.domain.agents.evidence"


def _coverage(module: Any, *, findings: int) -> Any:
    """Coverage as the *reader* would fill it: measured units, never an LLM self-report."""
    return module.Coverage(
        unit_kind="page",
        units_total=1,
        units_read=1,
        findings_total=findings,
        findings_with_evidence=findings,
        requirements_total=0,
        requirements_met=0,
    )


def _finding(module: Any) -> Any:
    return module.Finding(
        claim="Срок хранения в договоре не указан",
        kind="gap",
        evidence=(
            module.Evidence(
                attachment_id=uuid4(),
                page=1,
                quote="срок хранения в договоре не указан",
            ),
        ),
    )


def test_success_without_findings_is_rejected() -> None:
    evidence = require_module(_MODULE, symbol="WorkerResult", spec=_SPEC)
    with pytest.raises(ValidationError):
        evidence.WorkerResult(status="success", findings=(), coverage=_coverage(evidence, findings=0))


def test_success_with_evidence_backed_finding_is_accepted() -> None:
    evidence = require_module(_MODULE, symbol="WorkerResult", spec=_SPEC)
    result = evidence.WorkerResult(
        status="success",
        findings=(_finding(evidence),),
        coverage=_coverage(evidence, findings=1),
    )
    assert len(result.findings) == 1
    assert result.findings[0].evidence, "I1: a finding without evidence is not a finding"


def test_honest_refusal_must_name_what_is_missing() -> None:
    evidence = require_module(_MODULE, symbol="WorkerResult", spec=_SPEC)
    with pytest.raises(ValidationError):
        evidence.WorkerResult(status="no_evidence", findings=(), coverage=_coverage(evidence, findings=0))


def test_measured_empty_document_is_zero_coverage_not_renormalised() -> None:
    """``units_total == 0`` is a measured empty document: confidence is 0.0, not rescaled.

    Evidence and requirements are pinned at their maximum on purpose — this test isolates the
    coverage axis, and the rule (SPEC-001 §4) says the other axes may not certify a document
    that had no text to verify. Before the rule, the same input scored 0.7 for having been
    "read completely"; a confidence report about nothing can only come from arithmetic that
    let the surviving axes speak.
    """
    evidence = require_module(_MODULE, symbol="CoverageWeights", spec=_SPEC)
    weights = evidence.CoverageWeights(evidence=0.5, coverage=0.3, requirements=0.2)
    measured_empty = evidence.Coverage(
        unit_kind="page",
        units_total=0,
        units_read=0,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=1,
        requirements_met=1,
    )
    # 0.5 * 1.0 + 0.3 * 0.0 + 0.2 * 1.0 would be 0.7 — a confident report about no text.
    assert measured_empty.confidence(weights) == pytest.approx(0.0)
    # Unknowable size is a different fact: the axis is excluded and the rest renormalises.
    assert measured_empty.model_copy(update={"units_total": None}).confidence(weights) == pytest.approx(1.0)
