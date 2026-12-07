"""Contract: the LLM may propose findings, but only the document can confirm them.

Wave 1b measured the sealed ``read_attachment`` path, where the answer *is* the file body. A
synthesized answer is different: the model paraphrases, so the only way to keep I1 meaningful is
to make it supply the sentence it claims to have copied — and then check that sentence against the
body we handed it. These tests pin that loop end to end.
"""

from __future__ import annotations

import json

from uuid import uuid4

import pytest

from palatium_ai.application.agents.researcher.parsing import parse_researcher_output
from palatium_ai.application.services.evidence_measure import (
    findings_from_claims,
    page_for_quote,
    worker_result_from_claims,
)
from palatium_ai.application.services.evidence_verifier import verify_quotes

ATTACHMENT = uuid4()
BODY = (
    "[[page 1]]\n"
    "Договор хранения заключается в письменной форме.\n"
    "[[page 2]]\n"
    "Срок хранения в договоре не указан.\n"
    "Стороны несут ответственность за сохранность имущества."
)


def _payload(**overrides: object) -> str:
    body: dict[str, object] = {
        "summary": "Срок хранения в договоре не указан. Это нарушает обычай делового оборота.",
        "confidence": 0.8,
        "sources_used": ["attachment:fence"],
        "findings": [
            {
                "claim": "Срок хранения не указан",
                "quote": "Срок хранения в договоре не указан.",
                "kind": "gap",
            }
        ],
    }
    body.update(overrides)
    return json.dumps(body, ensure_ascii=False)


def test_parser_reads_a_well_formed_finding() -> None:
    parsed = parse_researcher_output(_payload())
    assert len(parsed.findings) == 1
    assert parsed.findings[0].quote == "Срок хранения в договоре не указан."
    assert parsed.findings[0].kind == "gap"


def test_parser_defaults_missing_kind_to_fact() -> None:
    parsed = parse_researcher_output(_payload(findings=[{"claim": "ok", "quote": "Срок хранения в договоре не указан."}]))
    assert parsed.findings[0].kind == "fact"


@pytest.mark.parametrize(
    "raw_findings",
    (
        "not-a-list",
        [{"claim": "x"}],
        [{"quote": "Срок хранения в договоре не указан."}],
        [{"claim": "x", "quote": "short"}],
        [{"claim": "", "quote": "Срок хранения в договоре не указан."}],
        [None, 42, ["nested"]],
    ),
    ids=("not-a-list", "no-quote", "no-claim", "quote-too-short", "empty-claim", "garbage-entries"),
)
def test_malformed_findings_are_dropped_not_repaired(raw_findings: object) -> None:
    """Repairing a broken entry would mean writing a quote the model did not send."""
    parsed = parse_researcher_output(_payload(findings=raw_findings))
    assert parsed.findings == ()


def test_parser_keeps_well_formed_entries_and_leaves_verification_to_the_source() -> None:
    """Two layers, two jobs: the parser checks *shape*, ``findings_from_claims`` checks the text.

    The parser has no attachment body, so it cannot know that "штраф 10% в день" is invented —
    and it must not guess. Only the entry that is too short to be an anchor is dropped here.
    """
    parsed = parse_researcher_output(
        _payload(
            findings=[
                {"claim": "good", "quote": "Срок хранения в договоре не указан."},
                {"claim": "bad", "quote": "штраф 10% в день"},
                {"claim": "short", "quote": "ок"},
            ]
        )
    )
    assert [finding.claim for finding in parsed.findings] == ["good", "bad"]

    verified = findings_from_claims(
        ((finding.claim, finding.quote) for finding in parsed.findings),
        attachment_id=ATTACHMENT,
        source_text=BODY,
    )
    assert [finding.claim for finding in verified] == ["good"]


def test_claim_whose_quote_is_not_in_the_body_is_dropped() -> None:
    findings = findings_from_claims(
        [("Штраф десять процентов", "штраф 10% в день")],
        attachment_id=ATTACHMENT,
        source_text=BODY,
    )
    assert findings == ()


def test_quoted_sentence_becomes_a_finding_with_its_page() -> None:
    findings = findings_from_claims(
        [("Срок хранения не указан", "Срок хранения в договоре не указан.")],
        attachment_id=ATTACHMENT,
        source_text=BODY,
    )
    assert len(findings) == 1
    assert findings[0].evidence[0].page == 2, "page comes from our marker, not from the model"
    assert findings[0].kind == "fact"


def test_claim_kind_survives_verification() -> None:
    findings = findings_from_claims(
        [("Срок хранения не указан", "Срок хранения в договоре не указан.", "gap")],
        attachment_id=ATTACHMENT,
        source_text=BODY,
    )
    assert len(findings) == 1
    assert findings[0].kind == "gap"


def test_a_repeated_quote_yields_one_finding() -> None:
    quote = "Срок хранения в договоре не указан."
    findings = findings_from_claims(
        [("раз", quote), ("два", quote)],
        attachment_id=ATTACHMENT,
        source_text=BODY,
    )
    assert len(findings) == 1


def test_page_is_unknown_without_markers() -> None:
    assert page_for_quote("Срок хранения в договоре не указан.", "Срок хранения в договоре не указан.") is None


def test_page_is_unknown_when_the_quote_straddles_a_boundary() -> None:
    """A quote that spans two pages has no single page; a plausible number would be a lie."""
    text = (
        "[[page 3]]\n"
        "Стороны несут ответственность за сохранность имущества. Договор\n"
        "[[page 4]]\n"
        "хранения заключается на срок, согласованный сторонами."
    )
    # No single page body contains this: page 3 ends at "Договор", page 4 starts at "хранения".
    assert page_for_quote(text, "Договор хранения заключается на срок") is None


def test_coverage_counts_proposed_and_verified_separately() -> None:
    """3 proposed, 1 real quote → evidence term 1/3, not 1.0 (SPEC-001 §7)."""
    claims = [
        ("Срок хранения не указан", "Срок хранения в договоре не указан."),
        ("Штраф десять процентов", "штраф 10% в день"),
        ("Письменная форма", "устная форма договора"),
    ]
    result = worker_result_from_claims(
        claims,
        answer="Срок хранения в договоре не указан.",
        attachment_id=ATTACHMENT,
        source_text=BODY,
    )

    assert result.status == "success"
    assert result.coverage.findings_total == 3
    assert result.coverage.findings_with_evidence == 1


def test_nothing_verified_is_not_success() -> None:
    result = worker_result_from_claims(
        [("Штраф десять процентов", "штраф 10% в день")],
        answer="Штраф десять процентов в день.",
        attachment_id=ATTACHMENT,
        source_text=BODY,
    )
    assert result.status == "no_evidence"
    assert result.missing


@pytest.mark.asyncio()
async def test_verified_findings_survive_the_i3_verifier() -> None:
    """The producer and ``verify_quotes`` must agree, or I3 would delete what I1 just built."""
    result = worker_result_from_claims(
        [("Срок хранения не указан", "Срок хранения в договоре не указан.")],
        answer="Срок хранения в договоре не указан.",
        attachment_id=ATTACHMENT,
        source_text=BODY,
    )
    report = await verify_quotes(result, {ATTACHMENT: BODY})

    assert report.result.status == "success"
    assert len(report.result.findings) == 1
    assert all(check.matched for check in report.checks)
