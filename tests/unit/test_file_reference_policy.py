"""FileReferencePolicy — resolution truth table for a thread file re-read (055)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from palatium_ai.domain.policies.file_reference import (
    FileRefCandidate,
    FileReferencePolicy,
)


def _candidate(
    name: str,
    *,
    attachment_id: UUID | None = None,
    search_text: str = "",
) -> FileRefCandidate:
    return FileRefCandidate(
        attachment_id=attachment_id or uuid4(),
        filename=name,
        search_text=search_text,
    )


def test_empty_thread_has_no_candidates() -> None:
    resolution = FileReferencePolicy.resolve([], hint_text="перечитай файл")
    assert resolution.status == "no_candidates"
    assert resolution.attachment_id is None
    assert resolution.reason == "thread_has_no_files"


def test_single_thread_file_resolves_without_being_named() -> None:
    only = _candidate("СФУТ 9.03-2025.pdf")
    resolution = FileReferencePolicy.resolve([only], hint_text="а из БД взять этот файл и ещё раз прочитать")
    assert resolution.status == "resolved"
    assert resolution.attachment_id == only.attachment_id
    assert resolution.filename == "СФУТ 9.03-2025.pdf"
    assert resolution.reason == "single_thread_file"


def test_name_in_turn_text_wins_over_single_candidate() -> None:
    named = _candidate("СФУТ 9.03-2025.pdf")
    other = _candidate("ГОСТ 34.602-2020.docx")
    resolution = FileReferencePolicy.resolve([other, named], hint_text="прочитай СФУТ 9.03-2025 ещё раз")
    assert resolution.status == "resolved"
    assert resolution.attachment_id == named.attachment_id
    assert resolution.reason == "name_in_turn_text"


def test_unique_revision_tail_resolves_spaced_filename() -> None:
    """A digit-bearing tail that uniquely identifies one thread file is enough."""
    spaced = _candidate("СФУТ 9.03-2025.pdf")
    other = _candidate("приложение.docx")
    resolution = FileReferencePolicy.resolve([spaced, other], hint_text="открой 9.03-2025 и покажи требования")
    assert resolution.status == "resolved"
    assert resolution.attachment_id == spaced.attachment_id
    assert resolution.reason == "name_in_turn_text"


def test_two_named_files_are_ambiguous() -> None:
    first = _candidate("СФУТ 9.03-2025.pdf")
    second = _candidate("ГОСТ 34.602-2020.docx")
    resolution = FileReferencePolicy.resolve(
        [first, second],
        hint_text="сравни СФУТ 9.03-2025 и ГОСТ 34.602-2020",
    )
    assert resolution.status == "ambiguous"
    assert resolution.attachment_id is None
    assert set(resolution.candidates) == {"СФУТ 9.03-2025.pdf", "ГОСТ 34.602-2020.docx"}


def test_two_unnamed_files_are_ambiguous() -> None:
    resolution = FileReferencePolicy.resolve(
        [_candidate("a.pdf"), _candidate("b.pdf")],
        hint_text="перечитай этот файл",
    )
    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_thread_files"
    assert resolution.attachment_id is None


def test_explicit_filename_matches_exactly_once() -> None:
    target = _candidate("СФУТ 9.03-2025.pdf")
    resolution = FileReferencePolicy.resolve(
        [target, _candidate("other.pdf")],
        filename=" сфут 9.03-2025.PDF ",
    )
    assert resolution.status == "resolved"
    assert resolution.attachment_id == target.attachment_id
    assert resolution.reason == "explicit_filename"


def test_explicit_unknown_filename_refuses_instead_of_falling_back() -> None:
    resolution = FileReferencePolicy.resolve(
        [_candidate("СФУТ 9.03-2025.pdf")],
        filename="ГОСТ 34.602-2020.docx",
    )
    assert resolution.status == "no_match"
    assert resolution.attachment_id is None
    assert resolution.reason == "explicit_filename_unmatched"


def test_foreign_document_name_does_not_read_the_only_thread_file() -> None:
    """A named document outside the dialog must never resolve to the dialog's file."""
    resolution = FileReferencePolicy.resolve(
        [_candidate("СФУТ 9.03-2025.pdf")],
        hint_text="сравни с ГОСТ 34.602-2020.docx, который я прикладывал",
    )
    assert resolution.status == "no_match"
    assert resolution.attachment_id is None
    assert resolution.reason == "names_foreign_document"


def test_decimal_revision_is_not_a_document_name() -> None:
    """«9.03-2025» is a revision, not an extension: it must not force a refusal."""
    only = _candidate("СФУТ 9.03-2025.pdf")
    resolution = FileReferencePolicy.resolve([only], hint_text="анализ файла СФУТ 9.03-2025")
    assert resolution.status == "resolved"
    assert resolution.attachment_id == only.attachment_id


@pytest.mark.parametrize(
    "status",
    ("ambiguous", "no_candidates", "no_match"),
)
def test_refusal_message_is_user_facing_and_free_of_internal_vocabulary(status: str) -> None:
    from palatium_ai.domain.policies.internal_vocabulary import InternalVocabularyPolicy

    resolutions = {
        "no_candidates": FileReferencePolicy.resolve([], hint_text="прочитай"),
        "ambiguous": FileReferencePolicy.resolve(
            [_candidate("a.pdf"), _candidate("b.pdf")],
            hint_text="прочитай этот файл",
        ),
        "no_match": FileReferencePolicy.resolve(
            [_candidate("a.pdf")],
            hint_text="прочитай missing.pdf",
        ),
    }
    message = FileReferencePolicy.refusal_message(resolutions[status])
    assert message
    assert InternalVocabularyPolicy.find_terms(message) == ()
    assert "attachment_context" not in message


def test_refusal_message_never_lists_more_than_five_names() -> None:
    from palatium_ai.domain.policies.file_reference import FileReferenceResolution

    resolution = FileReferenceResolution(
        status="ambiguous",
        candidates=tuple(f"file-{index}.pdf" for index in range(9)),
        reason="several_thread_files",
    )
    message = FileReferencePolicy.refusal_message(resolution)
    assert message.count("«") == 5


def test_unresolved_resolution_carries_no_attachment_id() -> None:
    resolution = FileReferencePolicy.resolve([], hint_text="")
    assert resolution.attachment_id is None


def test_assistant_prose_word_does_not_select_an_unrelated_file() -> None:
    """Regression: «кто заявитель и истец» in a thread with two files is ambiguous.

    The previous assistant answer mentions «обращение» in ordinary prose; that word
    must not resolve ``Обращение.docx`` and read a file the turn never named (055).
    """
    letter = _candidate("Обращение.docx")
    code = _candidate("Кодекс_корпоративной_этики_V2_0_ред_10(1).docx")
    resolution = FileReferencePolicy.resolve([letter, code], hint_text="кто заявитель и истец")
    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_thread_files"
    assert resolution.attachment_id is None


def test_unique_stem_in_user_text_resolves_the_named_file() -> None:
    """Live UX: «составь ответ на файл обращение» must open Обращение.docx, not a card.

    A unique full stem in *user* text is a named reference among thread files.
    Inflected prose (``обращением``) stays unbounded and does not resolve (055).
    """
    letter = _candidate("Обращение.docx")
    scan1 = _candidate("Скан 1 _Приложение.pdf")
    scan2 = _candidate("Скан 2 _Приложение.pdf")
    resolution = FileReferencePolicy.resolve(
        [letter, scan1, scan2],
        hint_text="составь ответ на файл обращение",
    )
    assert resolution.status == "resolved"
    assert resolution.attachment_id == letter.attachment_id
    assert resolution.reason == "name_in_turn_text"

    declined = FileReferencePolicy.resolve(
        [letter, scan1, scan2],
        hint_text="в ответ на ваше обращением",
    )
    assert declined.status == "ambiguous"
    assert declined.attachment_id is None


def test_doc_role_glued_to_stem_resolves_named_file() -> None:
    """Live UX: «анализ файлаобращение» (missing space) → Обращение.docx, not a card.

    Bounded-token matching alone rejects the stem inside ``файлаобращение`` because
    the left neighbour is alphanumeric. The document-role prefix is structural
    evidence of a file title — same ask as «файл обращение», just a typo (055).
    """
    letter = _candidate("Обращение.docx")
    other = (
        _candidate("3.pdf"),
        _candidate("2.pdf"),
        _candidate("1.pdf"),
    )
    resolution = FileReferencePolicy.resolve(
        [letter, *other],
        hint_text="дай тезисный анализ файлаобращение",
    )
    assert resolution.status == "resolved"
    assert resolution.attachment_id == letter.attachment_id
    assert resolution.reason == "name_in_turn_text"
    assert FileReferencePolicy.is_named_reference(resolution)


@pytest.mark.parametrize(
    "ask",
    (
        "show me the contract with Romashka and its payment terms",
        "What does our agreement with the supplier say?",
        "open this invoice",
        "the acts are in the archive?",
    ),
)
def test_a_determined_document_type_names_one_document(ask: str) -> None:
    """S60: a determiner + type noun is a concrete document, not a document class."""
    assert FileReferencePolicy.ask_names_specific_document_type(ask) is True


@pytest.mark.parametrize(
    "ask",
    (
        "tell me about lease contracts in general",
        "how do agreements work in business",
        "explain what an invoice is",
        "Расскажи о договорах аренды вообще",
        "прочитай файл",
    ),
)
def test_a_bare_document_type_is_not_a_named_document(ask: str) -> None:
    """Class-level knowledge (and the generic role word) is not a document reference."""
    assert FileReferencePolicy.ask_names_specific_document_type(ask) is False


def test_digit_filename_introduced_by_name_pointer_resolves() -> None:
    """Live UX: «смотри в БД с названием 3» → 3.pdf among 1/2/3, not memory/clarify.

    Digit-only stems are below ``_MIN_NAME_MATCH_CHARS``; bare «за 3 минуты» must
    not resolve, but a name-pointer / doc-role introducer is structural evidence.
    """
    files = (_candidate("1.pdf"), _candidate("2.pdf"), _candidate("3.pdf"), _candidate("Обращение.docx"))
    hit = FileReferencePolicy.resolve(
        files,
        hint_text="смотри в БД с названием 3",
    )
    assert hit.status == "resolved"
    assert hit.filename == "3.pdf"
    assert hit.reason == "name_in_turn_text"

    typo = FileReferencePolicy.resolve(files, hint_text="что в файлет 3")
    assert typo.status == "resolved"
    assert typo.filename == "3.pdf"

    role = FileReferencePolicy.resolve(files, hint_text="прочитай файл 3")
    assert role.status == "resolved"
    assert role.filename == "3.pdf"

    bare = FileReferencePolicy.resolve(files, hint_text="сделай анализ за 3 минуты")
    assert bare.status == "ambiguous"
    assert bare.reason == "several_thread_files"
    assert bare.attachment_id is None


def test_sibling_digit_token_resolves_scan_file() -> None:
    """Live UX: «анализ файла скан_2» → Скан 2, not a three-file choice card."""
    letter = _candidate("Обращение.docx")
    scan1 = _candidate("Скан 1 _Приложение.pdf")
    scan2 = _candidate("Скан 2 _Приложение.pdf")
    resolution = FileReferencePolicy.resolve(
        [letter, scan1, scan2],
        hint_text="сделай тезисный анализ файда скан_2",
    )
    assert resolution.status == "resolved"
    assert resolution.attachment_id == scan2.attachment_id
    assert resolution.reason == "name_in_turn_text"


def test_shared_prefix_without_digit_stays_ambiguous() -> None:
    """«скан» alone names both siblings — card over the matched subset, not a guess."""
    scan1 = _candidate("Скан 1 _Приложение.pdf")
    scan2 = _candidate("Скан 2 _Приложение.pdf")
    resolution = FileReferencePolicy.resolve(
        [scan1, scan2],
        hint_text="открой скан ещё раз",
    )
    assert resolution.status == "ambiguous"
    assert resolution.attachment_id is None
    assert resolution.reason == "several_names_in_turn_text"
    assert set(resolution.candidates) == {scan1.filename, scan2.filename}


def test_exact_filename_in_ask_dominates_sibling_dogovor_stems() -> None:
    """F1: full name+ext in the ask wins over sibling Договор* stem/run hits."""
    target = _candidate("Договор оказания услуг.docx")
    sibling = _candidate("Договор оказания услуг_2.docx")
    claim = _candidate("Заявление.docx")
    ask = "проверь договор оказания услуг № 15/2026 (файл Договор оказания услуг.docx) на соответствие законодательству РБ"
    resolution = FileReferencePolicy.resolve([target, sibling, claim], hint_text=ask)
    assert resolution.status == "resolved"
    assert resolution.attachment_id == target.attachment_id
    assert resolution.reason == "name_in_turn_text"
    # Without the exact .docx token, shared stem among siblings stays a card.
    ambiguous = FileReferencePolicy.resolve(
        [target, sibling, claim],
        hint_text="проверь договор оказания услуг № 15/2026 на соответствие",
    )
    assert ambiguous.status == "ambiguous"
    assert ambiguous.reason == "several_names_in_turn_text"


def test_name_shaped_stem_still_resolves() -> None:
    """User-authored multi-word / digit stem remains sufficient."""
    target = _candidate("Годовой отчет 2025.pdf")
    resolution = FileReferencePolicy.resolve(
        [target, _candidate("Обращение.docx")],
        hint_text="перечитай годовой отчет 2025 ещё раз",
    )
    assert resolution.status == "resolved"
    assert resolution.attachment_id == target.attachment_id
    assert resolution.reason == "name_in_turn_text"


def test_multi_word_title_resolves_the_named_thread_file() -> None:
    """Regression: «Кодекс_корпоративной_этики_V2_0_ред_10(1).docx» must be re-read.

    The underscore-separated file name never appears verbatim in the ask, so a
    turn that named it fell into ``ambiguous`` and refused to read storage. A
    contiguous run of the name's words is a name reference (055).
    """
    letter = _candidate("Обращение.docx")
    code = _candidate("Кодекс_корпоративной_этики_V2_0_ред_10(1).docx")
    resolution = FileReferencePolicy.resolve(
        [letter, code],
        hint_text="покажи полный текст файла Кодекс корпоративной этики",
    )
    assert resolution.status == "resolved"
    assert resolution.attachment_id == code.attachment_id
    assert resolution.reason == "name_in_turn_text"


def test_short_generic_phrase_does_not_select_a_file_by_title_run() -> None:
    """A run needs substantive words: «что по рынку» is prose, not a title."""
    report = _candidate("Отчет по рынку 2025.docx")
    other = _candidate("Обращение.docx")
    resolution = FileReferencePolicy.resolve([report, other], hint_text="что по рынку")
    assert resolution.status == "ambiguous"
    assert resolution.attachment_id is None


def test_inline_prose_genre_word_does_not_name_multi_token_thread_file() -> None:
    """Live UX: «подписала договор с ООО…» must not bind Договор_оказания_услуг.docx.

    A lone leading title token on a multi-token stem is ordinary prose, not a named
    storage re-read — otherwise every inline text task mentioning «договор» steals
    the prior upload (055 / living assistant).
    """
    contract = _candidate("Договор_оказания_услуг.docx")
    hint = (
        "1. Кратко перескажи этот текст своими словами: "
        "12 апреля 2023 года компания ТехноСфера подписала договор с ООО Инновации…"
    )
    resolution = FileReferencePolicy.resolve([contract], hint_text=hint)
    assert resolution.status == "resolved"
    assert resolution.reason == "single_thread_file"
    assert FileReferencePolicy.is_named_reference(resolution) is False
    assert FileReferencePolicy.promotes_thread_file_reread(resolution) is False

    # Discriminating tokens of the title still name the file.
    named = FileReferencePolicy.resolve(
        [contract],
        hint_text="перечитай договор оказания услуг ещё раз",
    )
    assert named.status == "resolved"
    assert named.reason == "name_in_turn_text"
    assert FileReferencePolicy.promotes_thread_file_reread(named) is True


def test_doc_role_plus_leading_title_names_multi_token_thread_file() -> None:
    """«сводка файла договор» / full stem shorthand still promotes storage re-read.

    Doc-role introducer is structural evidence the lead token is a file title, not
    prose — class of asks, not a phrase list (055).
    """
    contract = _candidate("Договор_оказания_услуг.docx")
    other = _candidate("Обращение.docx")
    shorthand = FileReferencePolicy.resolve(
        [contract, other],
        hint_text="сделай сводку файла договор",
    )
    assert shorthand.status == "resolved"
    assert shorthand.attachment_id == contract.attachment_id
    assert shorthand.reason == "name_in_turn_text"
    assert FileReferencePolicy.promotes_thread_file_reread(shorthand) is True

    full_stem = FileReferencePolicy.resolve(
        [contract, other],
        hint_text="вернись к файлу Договор_оказания_услуг",
    )
    assert full_stem.status == "resolved"
    assert full_stem.attachment_id == contract.attachment_id
    assert FileReferencePolicy.promotes_thread_file_reread(full_stem) is True


def test_seals_thread_file_body_only_for_verbatim_extraction() -> None:
    """Recommendations / summary re-reads must synthesize; only extract seals the OCR."""
    from palatium_ai.domain.policies.types import VERBATIM_EXTRACTION_CAPABILITY

    assert FileReferencePolicy.seals_thread_file_body(candidate_capabilities=()) is False
    assert FileReferencePolicy.seals_thread_file_body(candidate_capabilities=("summarize",)) is False
    assert (
        FileReferencePolicy.seals_thread_file_body(
            candidate_capabilities=(VERBATIM_EXTRACTION_CAPABILITY,),
        )
        is True
    )


def test_synthesis_response_shape_blocks_verbatim_seal() -> None:
    """Document analysis / plan / comparison / inventory never dump the raw file."""
    from palatium_ai.domain.policies.types import VERBATIM_EXTRACTION_CAPABILITY

    caps = (VERBATIM_EXTRACTION_CAPABILITY,)
    for shape in ("document_analysis", "plan", "comparison_table", "inventory"):
        assert (
            FileReferencePolicy.seals_thread_file_body(
                candidate_capabilities=caps,
                response_shape=shape,
            )
            is False
        ), shape
    for shape in ("auto", "prose"):
        assert (
            FileReferencePolicy.seals_thread_file_body(
                candidate_capabilities=caps,
                response_shape=shape,
            )
            is True
        ), shape


def test_only_a_named_reference_promotes_the_turn_to_a_storage_read() -> None:
    """``single_thread_file`` is a convenience pick, not evidence the ask is about it."""
    only = _candidate("СФУТ 9.03-2025.pdf")
    named = FileReferencePolicy.resolve(
        [only, _candidate("ГОСТ 34.602-2020.docx")],
        hint_text="перечитай СФУТ 9.03-2025 ещё раз",
    )
    single = FileReferencePolicy.resolve([only], hint_text="а что там по срокам?")
    assert FileReferencePolicy.is_named_reference(named) is True
    assert FileReferencePolicy.is_named_reference(single) is False
    assert FileReferencePolicy.promotes_thread_file_reread(named) is True
    assert FileReferencePolicy.promotes_thread_file_reread(single) is False


def test_resolve_all_returns_every_file_without_name_matching() -> None:
    """«Сравни оба файла» names no file: plurality is code-resolved, not guessed."""
    first = _candidate("Договор.pdf")
    second = _candidate("Приложение.docx")
    resolution = FileReferencePolicy.resolve_all([first, second])
    assert resolution.status == "resolved"
    assert resolution.reason == "all_requested"
    assert resolution.attachment_id == first.attachment_id
    assert resolution.attachment_ids == (first.attachment_id, second.attachment_id)
    assert resolution.candidates == ("Договор.pdf", "Приложение.docx")


def test_resolve_all_on_an_empty_thread_refuses() -> None:
    resolution = FileReferencePolicy.resolve_all([])
    assert resolution.status == "no_candidates"
    assert resolution.attachment_ids == ()


def test_single_resolution_carries_exactly_one_id() -> None:
    only = _candidate("СФУТ 9.03-2025.pdf")
    resolution = FileReferencePolicy.resolve([only], hint_text="перечитай файл")
    assert resolution.attachment_ids == (only.attachment_id,)


def test_content_preview_resolves_topical_ask_when_filename_is_opaque() -> None:
    """«файл про иван-чай» must hit OCR/derived text, not invent a name match."""
    tea = _candidate(
        "ht_1-5.webp",
        search_text="Цена на иван-чай улетает в небо. Оптовикам 1500 рублей за килограмм.",
    )
    contract = _candidate(
        "Договор оказания услуг.docx",
        search_text="ДОГОВОР ОКАЗАНИЯ УСЛУГ № 15/2026 г. Минск",
    )
    claim = _candidate(
        "Заявление об увеличении размера исковых требований.docx",
        search_text="Заявление об увеличении размера исковых требований по делу",
    )
    resolution = FileReferencePolicy.resolve(
        [tea, contract, claim],
        hint_text="Мы что то обсуждали по файлу про иван-чай",
    )
    assert resolution.status == "resolved"
    assert resolution.attachment_id == tea.attachment_id
    assert resolution.reason == "content_in_turn_text"
    assert FileReferencePolicy.promotes_thread_file_reread(resolution) is True


def test_content_preview_stays_ambiguous_when_two_files_share_topic_tokens() -> None:
    first = _candidate("a.webp", search_text="иван чай дорожает на рынке трав")
    second = _candidate("b.webp", search_text="закупка иван чай для столовой")
    other = _candidate("c.docx", search_text="договор подряда")
    resolution = FileReferencePolicy.resolve(
        [first, second, other],
        hint_text="открой файл про иван чай",
    )
    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_content_matches"
    assert set(resolution.candidates) == {"a.webp", "b.webp"}


def test_active_document_continue_resolves_elliptical_deepen() -> None:
    """Two contracts + sticky second file + «а подробнее» → second, not ambiguous@0.0."""
    from palatium_ai.application.orchestration.policy import resolver_config
    from palatium_ai.domain.policies.file_reference import last_mentioned_attachment_id, ranking_summary, score_candidates

    first = _candidate("Договор_оказания_услуг.docx")
    second = _candidate("Договор_оказания_услуг_2.docx")
    mentioned = last_mentioned_attachment_id(
        [first, second],
        ("загрузи оба", "что в Договор_оказания_услуг_2.docx"),
    )
    assert mentioned == second.attachment_id
    resolution = FileReferencePolicy.resolve(
        [first, second],
        hint_text="а подробнее",
        active_document_id=second.attachment_id,
    )
    assert resolution.status == "resolved"
    assert resolution.attachment_id == second.attachment_id
    assert resolution.reason == "active_document_continue"
    scores = score_candidates(
        [first, second],
        cfg=resolver_config(),
        mention="а подробнее",
        active_document_id=second.attachment_id,
    )
    score_top, _ = ranking_summary(scores)
    assert score_top > 0.0


def test_elliptical_srok_follows_last_mentioned_contract() -> None:
    """Alive: «а срок?» after B → B; after A → A (sticky last-mentioned)."""
    from palatium_ai.domain.policies.file_reference import last_mentioned_attachment_id

    contract_a = _candidate("Договор_А.docx")
    contract_b = _candidate("Договор_Б.docx")
    files = [contract_a, contract_b]

    after_b = last_mentioned_attachment_id(
        files,
        ("сравни оба договора", "что в Договор_Б.docx по сторонам"),
    )
    assert after_b == contract_b.attachment_id
    to_b = FileReferencePolicy.resolve(
        files,
        hint_text="а срок?",
        active_document_id=after_b,
    )
    assert to_b.status == "resolved"
    assert to_b.attachment_id == contract_b.attachment_id
    assert to_b.reason == "active_document_continue"

    after_a = last_mentioned_attachment_id(
        files,
        (
            "сравни оба договора",
            "что в Договор_Б.docx по сторонам",
            "а теперь Договор_А.docx",
        ),
    )
    assert after_a == contract_a.attachment_id
    to_a = FileReferencePolicy.resolve(
        files,
        hint_text="а срок?",
        active_document_id=after_a,
    )
    assert to_a.status == "resolved"
    assert to_a.attachment_id == contract_a.attachment_id
    assert to_a.reason == "active_document_continue"


def test_topical_followup_without_file_identity_does_not_bind_older_thread_file() -> None:
    """Live: after СФОТ upload, «подробнее о Управление доступом» must not re-read Госархив."""
    sfot = _candidate(
        "СФОТ_Банки.pdf",
        search_text="СФОТ банки. Раздел 4. Управление доступом к информационным ресурсам.",
    )
    archive = _candidate(
        "Заявка_Госархив_Могилев.docx",
        search_text="Заявка Госархив. Управление доступом к фондам и читальному залу.",
    )
    resolution = FileReferencePolicy.resolve(
        [sfot, archive],
        hint_text="подробнее о Управление доступом",
    )
    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_thread_files"
    assert FileReferencePolicy.promotes_thread_file_reread(resolution) is False


def test_general_kb_ask_does_not_promote_via_content_probe() -> None:
    """Live: general / KB ask must not ground on an older thread file via OCR tokens."""
    archive = _candidate(
        "Заявка_Госархив_Могилев.docx",
        search_text="двухфакторная аутентификация обязательна для удалённого доступа",
    )
    other = _candidate("СФОТ_Банки.pdf", search_text="политика паролей и MFA")
    resolution = FileReferencePolicy.resolve(
        [archive, other],
        hint_text="Что такое двухфакторная аутентификация?",
    )
    assert FileReferencePolicy.promotes_thread_file_reread(resolution) is False
    assert resolution.reason == "several_thread_files"
