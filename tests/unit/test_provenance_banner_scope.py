"""The banner's scope is the owner's decision (2026-12-09), encoded as a closed rule.

Two questions the policy answers, and no wording is read to answer either:

1. *When may the "answer not confirmed by external sources" banner be painted?* Only
   when the turn **had** to be grounded (``grounding="required"``) and no proof survived.
   A turn that never had to be sourced cannot be "not confirmed".
2. *Is an honest non-result an unverified answer?* No. A measured empty result or a tool
   failure the turn reports honestly makes no claim about the corpus, so the banner's
   sentence would be a false blame. The *claim-without-support* code
   (``grounding_required_no_evidence``) keeps the banner — there it is the point.

The flags are measurements: ``WorkerResult`` from the worker path, ``tool_evidence`` from
the tool path (G12), ``honest_non_answer`` from the worker's machine code. The mutation
tests at the bottom pin that a guess (a phrase, a default) cannot produce the same state.
"""

from __future__ import annotations

from uuid import UUID

import pytest

from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.researcher import (
    GROUNDING_REQUIRED_NO_EVIDENCE,
    MCP_EMPTY_CORPUS_RESULT,
    MCP_EMPTY_RESULT,
    MCP_SERVER_UNAVAILABLE,
    MCP_TOOL_ERROR,
    RESEARCHER_TOOL_ARGS_INVALID,
)
from palatium_ai.domain.mcp.tool_errors import SED_ANSWER_COPY
from palatium_ai.domain.policies.provenance import NON_ANSWER_CODES, ProvenancePolicy


def _measured_empty() -> WorkerResult:
    """A worker that read the source and asserted nothing (honest empty)."""
    return WorkerResult(
        status="no_evidence",
        findings=(),
        missing=("evidence_quotes_not_verbatim",),
        coverage=Coverage(
            unit_kind="paragraph",
            units_total=0,
            units_read=0,
            findings_total=0,
            findings_with_evidence=0,
            requirements_total=0,
            requirements_met=0,
        ),
    )


def _measured_with_finding() -> WorkerResult:
    return _measured_empty().model_copy(
        update={"status": "success", "findings": (), "missing": ("evidence_quotes_not_verbatim",)}
    )


def _stamp(**overrides: object) -> str:
    kwargs: dict[str, object] = {
        "task_kind": "knowledge_request",
        "grounding": "required",
        "worker_result": None,
    }
    kwargs.update(overrides)
    return ProvenancePolicy.stamp(**kwargs)  # type: ignore[arg-type]


# ── 1. The banner is scoped to required grounding without proof ─────────────────────────


def test_required_grounding_without_any_measurement_is_unverified() -> None:
    assert _stamp() == "unverified"


def test_optional_grounding_without_a_measurement_is_not_unverified() -> None:
    """The docstring always said "required"; the code used to blame every turn."""
    assert _stamp(grounding="optional") == "not_applicable"


def test_no_grounding_without_a_measurement_is_not_unverified() -> None:
    assert _stamp(grounding="none") == "not_applicable"


def test_a_worker_record_without_findings_only_blames_required_grounding() -> None:
    assert _stamp(worker_result=_measured_empty()) == "unverified"
    assert _stamp(worker_result=_measured_empty(), grounding="optional") == "not_applicable"
    assert _stamp(worker_result=_measured_empty(), grounding="none") == "not_applicable"


def test_measured_evidence_stays_verified() -> None:
    """A record with findings is a measurement with support — the banner never applies."""
    result = _measured_empty().model_copy(update={"status": "success", "findings": (_finding(),)})
    assert _stamp(worker_result=result) == "verified"


def _finding() -> Finding:
    return Finding(
        claim="Пункт 4.4: поставка партиями по заявке.",
        kind="fact",
        evidence=(Evidence(attachment_id=UUID(int=1), quote="Поставка осуществляется партиями"),),
    )


# ── 2. Honest non-results are answers, not claims ──────────────────────────────────────


@pytest.mark.parametrize(
    "code",
    (
        MCP_EMPTY_RESULT,
        MCP_EMPTY_CORPUS_RESULT,
        MCP_TOOL_ERROR,
        MCP_SERVER_UNAVAILABLE,
        RESEARCHER_TOOL_ARGS_INVALID,
    ),
)
def test_an_honest_non_answer_does_not_carry_the_banner(code: str) -> None:
    assert ProvenancePolicy.is_honest_non_answer(code)
    assert _stamp(honest_non_answer=True) == "not_applicable"


@pytest.mark.parametrize("code", sorted(SED_ANSWER_COPY))
def test_every_sed_code_is_an_honest_non_answer(code: str) -> None:
    """The SED registry is the adapter's own list: a new code cannot ship unclassified."""
    assert ProvenancePolicy.is_honest_non_answer(code)


def test_the_claim_without_support_keeps_the_banner() -> None:
    """«We read the source and cannot point at the sentence» is exactly what the banner says."""
    assert not ProvenancePolicy.is_honest_non_answer(GROUNDING_REQUIRED_NO_EVIDENCE)
    assert _stamp(worker_result=_measured_empty()) == "unverified"


def test_evidence_outranks_a_failure_from_another_tool() -> None:
    """One tool returned data, another failed: the answer rests on data → verified."""
    assert _stamp(tool_evidence=True, honest_non_answer=True) == "verified"


def test_a_policy_refusal_keeps_precedence() -> None:
    assert _stamp(policy_refusal=True, honest_non_answer=True) == "not_applicable"
    assert _stamp(policy_refusal=True, tool_evidence=True) == "not_applicable"


def test_degraded_grounding_still_blames_a_claiming_turn() -> None:
    assert _stamp(grounding_degraded=True) == "unverified"
    assert _stamp(grounding_degraded=True, task_kind="social_conversation") == "not_applicable"


# ── 3. Fail closed: an unknown code is not an excuse ───────────────────────────────────


def test_an_unknown_code_is_not_a_non_answer() -> None:
    assert not ProvenancePolicy.is_honest_non_answer("something_else")
    assert not ProvenancePolicy.is_honest_non_answer(None)
    assert _stamp(honest_non_answer=False) == "unverified"


def test_only_unverified_paints_the_notice() -> None:
    assert ProvenancePolicy.renders_notice("unverified")
    assert not ProvenancePolicy.renders_notice("verified")
    assert not ProvenancePolicy.renders_notice("not_applicable")


def test_the_non_answer_set_names_no_claiming_code() -> None:
    """A future widening must not swallow the code whose banner is the product."""
    assert GROUNDING_REQUIRED_NO_EVIDENCE not in NON_ANSWER_CODES
