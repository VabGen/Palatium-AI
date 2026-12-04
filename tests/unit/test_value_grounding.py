# tests/unit/test_value_grounding.py

"""P4: value-based grounding — containment mint, invented drop, quote path untouched."""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.services.evidence_measure import (
    merge_value_grounded_findings,
    worker_result_from_sources,
)
from palatium_ai.application.services.evidence_verifier import classify_quote
from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy

SOURCE = (
    "ДОГОВОР ПОСТАВКИ № ДГ-87/26\n"
    "г. Минск  12.01.2026\n\n"
    "1. СТОРОНЫ\n"
    "Заказчик: ООО «Ромашка», УНП 100000001.\n"
    "Исполнитель: ООО «Вектор», УНП 100000002.\n\n"
    "2. ПРЕДМЕТ ДОГОВОРА\n"
    "Исполнитель обязуется поставить оборудование по спецификации Приложения №1.\n\n"
    "3. ЦЕНА\n"
    "Цена договора составляет 1 250 000 белорусских рублей.\n"
    "Оплата производится в течение 15 банковских дней.\n\n"
    "РЕКВИЗИТЫ\n"
    "Заказчик ООО «Ромашка»\tр/с BY00UNBS00000000000000000000\tОАО «Банк А»\tБИК UNBSBY2X\n"
)

ATTACHMENT = uuid4()


def test_classify_ask_quote_vs_factual() -> None:
    assert ValueGroundingPolicy.classify_ask("процитируй пункт о форс-мажоре") == "quote_required"
    assert ValueGroundingPolicy.classify_ask("какие реквизиты договора") == "factual_fields"
    assert ValueGroundingPolicy.classify_ask("привет") == "other"
    # N5/N9: «киберстраховании» must not trip ``р/?с`` as a bank ask.
    assert ValueGroundingPolicy.classify_ask("есть ли в договоре условие о киберстраховании") == "other"
    assert ValueGroundingPolicy.classify_ask("покажи р/с и бик") == "factual_fields"


def test_normalize_value_strips_grouping_and_date_seps() -> None:
    assert ValueGroundingPolicy.normalize_value("1 250 000") == ValueGroundingPolicy.normalize_value("1250000")
    assert ValueGroundingPolicy.normalize_value("12.01.2026") == ValueGroundingPolicy.normalize_value("12/01/2026")


def test_extract_and_mint_findings_from_table_row() -> None:
    hits = ValueGroundingPolicy.extract_field_hits(SOURCE, fields=("parties", "bank", "price_terms"))
    findings = ValueGroundingPolicy.mint_findings(hits, attachment_id=ATTACHMENT, source_text=SOURCE)
    assert findings
    assert all(classify_quote(f.evidence[0].quote, SOURCE) == "verbatim" for f in findings)
    ids = {rid for f in findings for rid in f.requirement_ids}
    assert "parties" in ids
    assert "bank" in ids


def test_invented_value_not_minted() -> None:
    bad = "Заказчик: ООО «ФантомИнвест», р/с BY99FAKE00000000000000000000"
    hits = ValueGroundingPolicy.extract_field_hits(bad, fields=("parties", "bank"))
    # Hits extracted from answer prose…
    assert hits
    # …but mint against the real source drops them (value not in SOURCE).
    findings = ValueGroundingPolicy.mint_findings(hits, attachment_id=ATTACHMENT, source_text=SOURCE)
    for finding in findings:
        assert "фантоминвест" not in finding.claim.casefold()
        assert "by99fake" not in finding.claim.casefold()


def test_quote_ask_keeps_verbatim_only_path() -> None:
    paraphrase = "Стороны договора — Ромашка и Вектор."
    merged = merge_value_grounded_findings(
        answer=paraphrase,
        attachment_id=ATTACHMENT,
        source_text=SOURCE,
        base=(),
        user_text="процитируй дословно стороны договора",
    )
    assert merged == ()


def test_factual_ask_mints_even_when_answer_is_paraphrase() -> None:
    result = worker_result_from_sources(
        answer="В договоре указаны стороны и сумма.",
        attachment_id=ATTACHMENT,
        source_text=SOURCE,
        user_text="какие реквизиты договора",
        expected_fields=("parties", "price_terms", "bank"),
    )
    assert result.findings
    assert result.status in {"success", "partial"}
    ids = {rid for f in result.findings for rid in f.requirement_ids}
    assert "parties" in ids
