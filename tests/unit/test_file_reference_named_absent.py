"""Name-miss «файл заявление» must be no_match — never sticky active contract."""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.domain.policies.file_reference import FileRefCandidate, FileReferencePolicy


def _cand(name: str) -> FileRefCandidate:
    return FileRefCandidate(attachment_id=uuid4(), filename=name)


def test_file_zayavlenie_absent_is_no_match_not_sticky_contract() -> None:
    contract_a = _cand("Договор оказания услуг.docx")
    contract_b = _cand("Договор оказания услуг_2.docx")
    active = contract_b.attachment_id

    resolution = FileReferencePolicy.resolve(
        [contract_a, contract_b],
        hint_text="а что там с ответом на файл заявление",
        active_document_id=active,
    )

    assert resolution.status == "no_match"
    assert resolution.reason == "named_file_absent"
    assert "заявление" in (resolution.requested_name or "").casefold()
    assert resolution.attachment_id is None
    refusal = FileReferencePolicy.refusal_message(resolution)
    assert "не найден" in refusal.casefold()
    assert "заявление" in refusal.casefold()


def test_file_zayavlenie_present_resolves_that_file() -> None:
    contract = _cand("Договор оказания услуг.docx")
    claim = _cand("Заявление об увеличении размера исковых требований.docx")

    resolution = FileReferencePolicy.resolve(
        [contract, claim],
        hint_text="а что там с ответом на файл заявление",
        active_document_id=contract.attachment_id,
    )

    assert resolution.status == "resolved"
    assert resolution.attachment_id == claim.attachment_id
    assert resolution.reason == "name_in_turn_text"
