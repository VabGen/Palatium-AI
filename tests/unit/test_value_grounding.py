# tests/unit/test_value_grounding.py

"""P4: value-based grounding — containment mint, invented drop, quote path untouched."""

from __future__ import annotations

from uuid import uuid4

import pytest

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


def _price_values(source: str) -> list[str]:
    hits = ValueGroundingPolicy.extract_field_hits(source, fields=("price_terms",))
    return [hit.value for hit in hits]


def test_price_terms_accept_iso_codes_symbols_and_word_forms() -> None:
    """Currency vocabulary is reference data: every row must make a number a price."""
    cases = {
        "Сумма: 48 700,50 BYN": "48 700,50 BYN",
        "Итого: 12 000,00 €": "12 000,00 €",
        "Цена: 500 USD": "500 USD",
        "К оплате 100 тенге": "100 тенге",
        "Оплата 3 000,00 руб.": "3 000,00 руб.",
        "Аванс 5 000 ₽": "5 000 ₽",
        "Стоимость 900 KZT": "900 KZT",
    }
    for source, expected in cases.items():
        assert expected in _price_values(source), source


def test_price_terms_read_the_currency_before_the_amount_too() -> None:
    """Invoices write «USD 500.00» as often as «500 USD»."""
    assert "USD 500.00" in _price_values("К оплате: USD 500.00")


def test_price_terms_accept_a_currency_qualifier_between_sum_and_word() -> None:
    """«1 250 000 белорусских рублей» — the qualifier is data, not an adjective wildcard."""
    assert "1 250 000 белорусских рублей" in _price_values("Цена договора составляет 1 250 000 белорусских рублей.")
    assert "900 000 российских рублей" in _price_values("Сумма 900 000 российских рублей")


def test_price_terms_do_not_mistake_counts_dates_or_numbers_for_money() -> None:
    """A number without a currency marker is not a price (H-class regression guard)."""
    for source in (
        "Количество: 10 шт.",
        "Дата: 26.02.2026",
        "Счёт № 407",
        "Срок поставки: 30 календарных дней",
        "Вес 5 000 кг",
        "Сумма: 1 000,00",
        "рубленый картофель",
    ):
        assert _price_values(source) == [], source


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


def test_table_row_is_labelled_bank_and_not_duplicated_as_party() -> None:
    """A requisites row starts with «Заказчик», but it proves bank details, not parties.

    The old extractor took the whole line for ``parties`` and then minted the bare IBAN
    again for ``bank``: the user saw the same row twice under «Стороны» (live N3).
    """
    hits = ValueGroundingPolicy.extract_field_hits(SOURCE, fields=("parties", "bank"))

    bank_values = [hit.value for hit in hits if hit.field_id == "bank"]
    assert len(bank_values) == 1
    assert "BY00UNBS" in bank_values[0]
    assert "UNBSBY2X" in bank_values[0]
    party_values = [hit.value for hit in hits if hit.field_id == "parties"]
    assert all("BY00UNBS" not in value for value in party_values)


def test_containment_dedupe_keeps_the_widest_party_line() -> None:
    """The prose party line contains the short name; the short one is not a second fact."""
    source = (
        "Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1.\n"
        "Заказчик ООО «Ромашка»\tBY00UNBS00000000000000000000\tОАО «Банк А»\tUNBSBY2X\n"
    )

    hits = ValueGroundingPolicy.extract_field_hits(source, fields=("parties", "bank"))

    party_values = [hit.value for hit in hits if hit.field_id == "parties"]
    assert len(party_values) == 1
    assert "ул. Ленина" in party_values[0]


def test_display_value_keeps_table_cells_readable() -> None:
    hit = ValueGroundingPolicy.extract_field_hits(SOURCE, fields=("bank",))[0]

    claim = ValueGroundingPolicy.mint_findings((hit,), attachment_id=ATTACHMENT, source_text=SOURCE)[0].claim

    assert "\t" not in claim
    assert " · " in claim


def test_filter_answer_values_reports_only_invented_values() -> None:
    """N10: a value with no source fragment is reported; sourced values are not."""
    answer = (
        "Заказчик: ООО «Ромашка», р/с BY00UNBS00000000000000000000. "
        "Поручитель: ООО «ФантомИнвест», р/с BY99FAKE00000000000000000000."
    )

    invented = ValueGroundingPolicy.filter_answer_values(answer=answer, source_text=SOURCE)

    assert any("BY99FAKE" in value for value in invented)
    assert all("BY00UNBS" not in value for value in invented)


def test_excise_cuts_the_unfounded_value_and_keeps_the_prose() -> None:
    """P9 C1/C3: the strict filter narrows the answer — it does not replace it.

    D05/D06/D11 (analysis / legal check / full review) were turned into a findings dump
    or a refusal because every value in the model's prose was checked against the file.
    The excision keeps the model's answer and removes only the value the source lacks.
    """
    answer = (
        "Договор № ДГ-87/26 закрепляет поставку оборудования. "
        "Поручитель: ООО «ФантомИнвест», р/с BY99FAKE00000000000000000000. "
        "Срок поставки — 30 дней."
    )

    rewritten, removed = ValueGroundingPolicy.excise_unfounded_values(answer=answer, source_text=SOURCE)

    assert any("BY99FAKE" in value for value in removed)
    assert "BY99FAKE" not in rewritten
    assert "Договор № ДГ-87/26 закрепляет поставку оборудования" in rewritten
    assert "Срок поставки — 30 дней" in rewritten


def test_excision_reports_nothing_when_every_value_is_sourced() -> None:
    answer = "Заказчик: ООО «Ромашка», УНП 100000001."

    rewritten, removed = ValueGroundingPolicy.excise_unfounded_values(answer=answer, source_text=SOURCE)

    assert removed == ()
    assert rewritten == answer


def test_filter_answer_values_ignores_paraphrased_subject_clause() -> None:
    """A paragraph-shaped «предмет» is not a value: a faithful rewrite must not be flagged.

    ``subject`` and the «оплата производится …» clause are extracted as whole paragraphs;
    comparing them with the source would report every summary as invented (N10 false
    positive), so only atomic shapes (names, numbers, dates, IBAN, signatories) count.
    """
    answer = "Договор закрепляет поставку оборудования в Минск, а оплата производится в течение пятнадцати банковских дней."

    invented = ValueGroundingPolicy.filter_answer_values(answer=answer, source_text=SOURCE)

    assert invented == ()


def test_signature_lines_are_grounded_and_rendered_without_blank_slots() -> None:
    """N3: the signature block names the signatories; the blanks are layout, not a value."""
    source = (
        "7. ПОДПИСИ СТОРОН\n\nЗаказчик: ________________ / Сидоров И.И. /\n\nИсполнитель: ________________ / Козлова М.М. /\n"
    )
    hits = ValueGroundingPolicy.extract_field_hits(source, fields=("signatures",))
    findings = ValueGroundingPolicy.mint_findings(hits, attachment_id=ATTACHMENT, source_text=source)

    claims = [finding.claim for finding in findings]
    assert any("Сидоров" in claim for claim in claims)
    assert any("Козлова" in claim for claim in claims)
    assert all("____" not in claim for claim in claims)
    assert all(classify_quote(finding.evidence[0].quote, source) == "verbatim" for finding in findings)


def test_signature_heading_without_a_name_is_not_a_field_value() -> None:
    """«Подписи сторон» alone must not be minted as a signature fact."""
    assert ValueGroundingPolicy.extract_field_hits("7. ПОДПИСИ СТОРОН\n", fields=("signatures",)) == ()


def test_quote_limit_is_one_number_for_prompt_schema_and_mint() -> None:
    """P4 cause 1: the prompt said 300 while the schema accepted 2000."""
    from palatium_ai.domain.agents.evidence import QUOTE_MAX_CHARS
    from palatium_ai.domain.agents.researcher import ResearcherFinding

    quote_field = ResearcherFinding.model_fields["quote"]
    assert quote_field.metadata
    assert QUOTE_MAX_CHARS == 2000
    assert any(getattr(item, "max_length", None) == QUOTE_MAX_CHARS for item in quote_field.metadata)


def test_table_only_docx_keeps_the_cell_tail_for_search_and_citation() -> None:
    """P4 step 3: DocxParser table cells reach value grounding whole (no prefix clip)."""
    import asyncio

    from pathlib import Path

    from palatium_ai.application.agents.text_ingestor.chunking import chunk_text
    from palatium_ai.infrastructure.parsing.document_parser import DocxParser

    docx = Path("tests/fixtures/agent_n/repro/Договор_реквизиты_только_таблица.docx")
    parsed = asyncio.run(
        DocxParser(max_chars=200_000).parse(
            docx.read_bytes(),
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            filename=docx.name,
        )
    )
    body = "\n\n".join(page.text for page in parsed.pages if page.text.strip())
    assert "UNBSBY2X" in body  # the last table cell survives the parse
    _strategy, chunks = chunk_text(body, max_chars=1200)
    assert any("UNBSBY2X" in chunk.text for chunk in chunks)

    hits = ValueGroundingPolicy.extract_field_hits(body, fields=("parties", "bank"))
    findings = ValueGroundingPolicy.mint_findings(hits, attachment_id=ATTACHMENT, source_text=body)
    ids = {rid for finding in findings for rid in finding.requirement_ids}
    assert {"parties", "bank"} <= ids


def test_content_ask_stays_on_the_verbatim_path() -> None:
    """«что сказано про срок» is a content ask, not a field ask: one quote = success."""
    assert ValueGroundingPolicy.classify_ask("что сказано про срок хранения?") == "other"
    assert ValueGroundingPolicy.classify_ask("расскажи, что указано в договоре") == "other"
    # A requisites word keeps a field ask even when it is phrased as a question.
    assert ValueGroundingPolicy.classify_ask("что указано в реквизитах?") == "factual_fields"


def test_expected_fields_follow_the_ask_not_the_catalogue() -> None:
    """A narrow ask must not be reported as partial because four other fields are absent."""
    assert ValueGroundingPolicy.expected_fields_for_ask("какая сумма договора") == ("price_terms",)
    assert ValueGroundingPolicy.expected_fields_for_ask("какие реквизиты договора") == (
        "parties",
        "number_date",
        "subject",
        "price_terms",
        "bank",
        "signatures",
    )

    result = worker_result_from_sources(
        answer="Цена договора составляет 1 250 000 белорусских рублей.",
        attachment_id=ATTACHMENT,
        source_text=SOURCE,
        user_text="какая сумма договора",
    )
    assert result.findings
    assert result.status == "success"


def test_absent_topic_is_read_from_the_user_ask() -> None:
    """The absence label is the user's phrase — no built-in scenario latch."""
    assert ValueGroundingPolicy.absent_topic("есть ли в договоре условие о киберстраховании") == "условие о киберстраховании"
    assert ValueGroundingPolicy.absent_topic("есть ли в документе условие о страховании груза") == "условие о страховании груза"
    assert ValueGroundingPolicy.absent_topic("какие реквизиты договора") is None
    assert ValueGroundingPolicy.absent_topic("привет") is None


def test_topic_presence_is_conservative() -> None:
    """Only a topic whose content words are absent may be reported as «не найдено»."""
    assert not ValueGroundingPolicy.topic_present_in_source(
        "условие о киберстраховании",
        SOURCE,
    )
    assert ValueGroundingPolicy.topic_present_in_source(
        "условие о страховании груза",
        "Договор: страхование груза обязательно для сторон.",
    )
    # A generic label proves nothing; callers must fall back to the LLM path.
    assert ValueGroundingPolicy.topic_present_in_source("условие", SOURCE)


def test_a_foreign_currency_amount_is_a_price_term() -> None:
    """H1: «Стоимость услуг: 48 700,50 BYN» produced no price finding — only «руб» matched."""
    source = (
        "Акт оказанных услуг № АКТ-14/26\n"
        "Исполнитель — ООО «Меркурий»\n"
        "Стоимость услуг: 48 700,50 BYN.\n"
        "Сумма к оплате: 48 700,50 BYN, НДС не облагается.\n"
    )

    hits = ValueGroundingPolicy.extract_field_hits(source, fields=("price_terms",))

    assert hits
    assert "48 700,50" in hits[0].value


def test_a_count_is_not_a_price_term_without_a_currency() -> None:
    hits = ValueGroundingPolicy.extract_field_hits("Оборудование складское, шт. 10, цена 278 000,00", fields=("price_terms",))

    assert hits == ()


def test_bank_table_split_across_rows_proves_account_and_bic() -> None:
    """H6: account and BIC are separate rows; taking only IBAN rows dropped the BIC."""
    source = (
        "Банковские реквизиты Поставщика:\n"
        "Получатель\tООО «Вектор-Строй», УНП 190000205\n"
        "Расчётный счёт\tBY44UNBS00000000000000000205\n"
        "Банк\tОАО «Банк Развития», BIC UNBSBY2Z\n"
    )

    hits = ValueGroundingPolicy.extract_field_hits(source, fields=("bank",))
    values = [hit.value for hit in hits]

    assert any("BY44UNBS" in value for value in values)
    assert any("UNBSBY2Z" in value for value in values)


def test_a_tax_id_ask_is_a_fact_ask_with_its_own_field() -> None:
    """H17: «какой ИНН у отправителя письма» used to classify as ``other`` — no field
    was expected, so a missing tax id could never be reported as missing."""
    assert ValueGroundingPolicy.classify_ask("какой ИНН у отправителя письма") == "factual_fields"
    assert ValueGroundingPolicy.expected_fields_for_ask("какой ИНН у отправителя письма") == ("tax_id",)


def test_a_tax_id_is_read_from_its_labelled_row() -> None:
    source = "Отправитель: ООО «Меркурий»\nИНН 190000021\nБанк: ОАО «Банк Развития»\n"

    hits = ValueGroundingPolicy.extract_field_hits(source, fields=("tax_id",))

    assert [hit.value for hit in hits] == ["ИНН 190000021"]
    assert "ИНН" in hits[0].fragment


def test_bare_digits_are_not_a_tax_id() -> None:
    """A number without the label is an invoice number, a date or a quantity."""
    for source in ("Счёт № 407", "Дата: 26.02.2026", "Количество: 10 шт.", "Вес 5 000 кг"):
        assert ValueGroundingPolicy.extract_field_hits(source, fields=("tax_id",)) == (), source


@pytest.mark.parametrize(
    "value,source,grounded",
    (
        # Owner 3b: a value bounded by digits is a *different* value.
        ("5000", "Цена 50000 рублей", False),
        ("50000", "Цена 50000 рублей", True),
        ("5000", "Цена 5 000 рублей", True),
        ("250 000", "1 250 000 белорусских рублей", False),
        ("1 250 000", "1250000", True),
        # Contract number with a prefix: a different number is not that number.
        ("№ ДГ-87/26", "Договор поставки № ДГ-87/26", True),
        ("№ ДГ-8/26", "Договор поставки № ДГ-87/26", False),
        ("ДГ-87/26", "Договор поставки от 12.01.2026 № ДГ-87/26", True),
        # Dates: separator style does not matter, the calendar day does.
        ("12.01.2026", "г. Минск  12/01/2026", True),
        ("12.01.2026", "г. Минск  12/01/2025", False),
    ),
)
def test_value_matching_needs_a_whole_value_not_a_fragment(value: str, source: str, grounded: bool) -> None:
    assert ValueGroundingPolicy.value_in_fragment(value, source) is grounded


def test_excision_keeps_the_answer_coherent() -> None:
    """Owner 3a: after excision the answer is prose, not a hole with punctuation."""
    answer = (
        "Заказчик — ООО «Ромашка», р/с BY99FAKE00000000000000000000. "
        "Цена договора — 1 250 000 белорусских рублей. "
        "Оплата в течение 15 банковских дней."
    )

    rewritten, removed = ValueGroundingPolicy.excise_unfounded_values(answer=answer, source_text=SOURCE)

    assert removed
    assert "BY99FAKE" not in rewritten
    # Not empty, not cut mid-sentence: every retained sentence ends with terminal punctuation.
    assert rewritten
    assert all(sentence.rstrip().endswith((".", "!", "?")) for sentence in rewritten.split("\n"))
    assert "Цена договора — 1 250 000 белорусских рублей." in rewritten
    assert "Оплата в течение 15 банковских дней." in rewritten
    # The sourced party survives; only the invented account number is gone.
    assert "ООО «Ромашка»" in rewritten


def test_excision_leaves_no_artefacts_for_the_user() -> None:
    """Owner 3c: no empty brackets, dangling separators or double punctuation in the answer."""
    answer = (
        "Поручитель: ООО «ФантомИнвест», р/с BY99FAKE00000000000000000000. "
        "Срок действия — 12 месяцев () []. "
        "Оплата — в течение 15 банковских дней."
    )

    rewritten, _removed = ValueGroundingPolicy.excise_unfounded_values(answer=answer, source_text=SOURCE)

    for artefact in ("[]", "()", "{}", ", ,", "— ,", " ,", " .", ": .", "  "):
        assert artefact not in rewritten, artefact
    assert "ФантомИнвест" not in rewritten
    assert rewritten == "Срок действия — 12 месяцев. Оплата — в течение 15 банковских дней."


def test_excision_drops_a_sentence_that_held_only_the_invented_value() -> None:
    answer = "Поручитель: ООО «ФантомИнвест», р/с BY99FAKE00000000000000000000. Срок поставки — 30 дней."

    rewritten, removed = ValueGroundingPolicy.excise_unfounded_values(answer=answer, source_text=SOURCE)

    assert removed
    assert "Поручитель" not in rewritten
    assert rewritten == "Срок поставки — 30 дней."
