"""Contract: one denominator for evidence minted at several steps (SPEC-001 §5/§7).

A chunked read mints findings at the map step (that is where the model saw real text) and the
reduce step proposes its own claims. The evidence term must count *both* proposals: otherwise a
document where the map found three facts and the reduce invented seven would score 1.0.
"""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.services.evidence_measure import (
    worker_result_from_claims,
    worker_result_from_sources,
)
from palatium_ai.domain.agents.evidence import Evidence, Finding

BODY = "ДОГОВОР ХРАНЕНИЯ № 15/2026\nСрок хранения в договоре не указан.\nСтороны несут ответственность за сохранность имущества."


def _verified(quote: str) -> Finding:
    return Finding(
        claim="Извлечено картой",
        kind="fact",
        evidence=(Evidence(attachment_id=uuid4(), quote=quote),),
    )


def test_map_findings_and_claims_share_one_denominator() -> None:
    result = worker_result_from_sources(
        answer="Срок хранения в договоре не указан.",
        attachment_id=uuid4(),
        source_text=BODY,
        verified=(_verified("ДОГОВОР ХРАНЕНИЯ № 15/2026"),),
        claims=(("Штраф за просрочку", "штраф 50 000 рублей"),),
    )

    assert result.status == "success", "one real anchor is enough to answer"
    assert result.coverage.findings_total == 2, "both proposals are counted"
    assert result.coverage.findings_with_evidence == 1


def test_verified_findings_are_deduped_against_claims() -> None:
    quote = "Срок хранения в договоре не указан."
    result = worker_result_from_sources(
        answer=quote,
        attachment_id=uuid4(),
        source_text=BODY,
        verified=(_verified(quote),),
        claims=(("Повтор", quote),),
    )

    assert len(result.findings) == 1, "the same anchor cited twice is one finding"
    assert result.coverage.findings_total == 2


def test_claims_only_path_is_unchanged() -> None:
    """``worker_result_from_claims`` keeps its own contract: denominator = model proposals."""
    result = worker_result_from_claims(
        [("Срок", "Срок хранения в договоре не указан."), ("Штраф", "штраф 50 000 рублей")],
        answer="Срок хранения в договоре не указан.",
        attachment_id=uuid4(),
        source_text=BODY,
    )

    assert result.coverage.findings_total == 2
    assert result.coverage.findings_with_evidence == 1


def test_no_anchor_at_all_is_no_evidence_even_with_verified_empty() -> None:
    result = worker_result_from_sources(
        answer="Штраф за просрочку огромный.",
        attachment_id=uuid4(),
        source_text=BODY,
        verified=(),
        claims=(("Штраф", "штраф 50 000 рублей"),),
    )

    assert result.status == "no_evidence"
    assert result.missing, "a refusal names what is missing (I7)"
