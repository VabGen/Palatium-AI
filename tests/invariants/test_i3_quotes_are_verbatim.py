"""I3 — every quote must be found verbatim in the attachment text, after one fixed normalisation.

Spec: ``docs/specs/SPEC-001.md`` §4 (``normalize_for_match`` / ``verify_quotes``).

A citation the document does not contain is the most expensive kind of hallucination: it
looks checkable, so nobody checks it. The verifier deletes the unmatched finding and — if
nothing survives — downgrades the status, because an empty success is banned by I1.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from tests.support.invariants import require_module

_SPEC = "SPEC-001 §4"
_VERIFIER = "palatium_ai.application.services.evidence_verifier"
_EVIDENCE = "palatium_ai.domain.agents.evidence"

_TEXT = "Штраф за просрочку составляет 10 процентов за каждый день просрочки."


def _evidence() -> Any:
    return require_module(_EVIDENCE, symbol="WorkerResult", spec=_SPEC)


def _verifier() -> Any:
    return require_module(_VERIFIER, symbol="verify_quotes", spec=_SPEC)


def _result_with_quote(quote: str) -> tuple[Any, Any]:
    evidence = _evidence()
    attachment_id = uuid4()
    finding = evidence.Finding(
        claim="Штраф за просрочку",
        kind="fact",
        evidence=(evidence.Evidence(attachment_id=attachment_id, page=1, quote=quote),),
    )
    coverage = evidence.Coverage(
        unit_kind="page",
        units_total=1,
        units_read=1,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=0,
        requirements_met=0,
    )
    return evidence.WorkerResult(status="success", findings=(finding,), coverage=coverage), attachment_id


def test_normalisation_is_case_and_whitespace_insensitive() -> None:
    verifier = _verifier()
    assert verifier.normalize_for_match("  ШТРАФ \n за  просрочку ") == verifier.normalize_for_match("штраф за просрочку")
    # ё → е is part of the one fixed normalisation; anything more would change the text.
    assert verifier.normalize_for_match("Ёлка") == verifier.normalize_for_match("елка")


@pytest.mark.asyncio()
async def test_quote_absent_from_the_text_is_dropped() -> None:
    verifier = _verifier()
    result, attachment_id = _result_with_quote("штраф десять процентов за каждый час")
    report = await verifier.verify_quotes(result, {attachment_id: _TEXT})

    assert [check.matched for check in report.checks] == [False]
    assert report.checks[0].finding_index == 0
    assert report.result.findings == (), "I3: an unmatched quote must not survive in the answer"


@pytest.mark.asyncio()
async def test_losing_every_finding_downgrades_success() -> None:
    verifier = _verifier()
    result, attachment_id = _result_with_quote("штраф десять процентов за каждый час")
    report = await verifier.verify_quotes(result, {attachment_id: _TEXT})

    assert report.result.status == "no_evidence", "I1 + I3: nothing left to call success"
    assert report.result.missing, "I1: an honest refusal names what is missing"


@pytest.mark.asyncio()
async def test_verbatim_quote_with_different_spacing_survives() -> None:
    verifier = _verifier()
    result, attachment_id = _result_with_quote("штраф за просрочку составляет 10 процентов")
    report = await verifier.verify_quotes(result, {attachment_id: _TEXT})

    assert [check.matched for check in report.checks] == [True]
    assert report.result.status == "success"
