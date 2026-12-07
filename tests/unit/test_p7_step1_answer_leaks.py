"""P7 step 1-E — internal bookkeeping never reaches a person's answer.

The live defect: an honest refusal appended two measurement rows —

    Искал поля: —. Просмотрено фрагментов: all_read.
    Пунктов с дословным подтверждением: 0 из 2.

— so the person read service tokens (`all_read`, `chunks=…`) and an "N of M" metric, and
with no field searched the template painted an em dash instead of saying nothing at all.

The contract pinned here is the answer, not the code: a rendered answer and every shipped
catalog value are scanned for the tokens the product defines for itself. Nothing here is a
phrase list for a scenario; each entry is a name the codebase already uses internally.
"""

from __future__ import annotations

import re

from uuid import uuid4

import pytest

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.i18n import DECLARED_LOCALES, catalog_keys, catalog_template
from palatium_ai.application.orchestration.writer import _honest_exit_answer
from palatium_ai.application.services.evidence_measure import worker_result_from_sources
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy

#: Tokens the product uses to talk to itself. A person's answer may contain none of them.
FORBIDDEN_TOKENS: tuple[str, ...] = (
    "all_read",
    "partial_read",
    "chunks=",
    "Searched fields",
    "Fragments inspected",
    "Искал поля",
    "Просмотрено фрагментов",
    "Findings with verbatim evidence",
    "Пунктов с дословным подтверждением",
    "evidence_quotes_not_verbatim",
    "evidence_missing_attachment_side",
    "Calc:",
    "Расчёт:",
    "процент начисляется за каждый день",
)

_RATE_BODY = (
    "1. Предмет. Поставщик передаёт товар.\n"
    "2. Ответственность. За каждый день просрочки начисляется 0,1% от суммы долга, "
    "но не более 10% от цены договора.\n"
)


def _leaks(text: str) -> list[str]:
    lowered = text.casefold()
    return [token for token in FORBIDDEN_TOKENS if token.casefold() in lowered]


#: The only "N of M" copy a person may read: how many pages of a paginated source were
#: read. It is explicitly allowlisted (P7 owner decision 2026-12-06) — every other ratio
#: in a catalog value is a bookkeeping metric dressed as a sentence.
RATIO_ALLOWLIST: frozenset[str] = frozenset({"coverage_read_pages"})

#: Two numbers with a ratio connector between them — the shape of a metric, in any of the
#: shipped languages. It matches a template (``{ $read } из { $total }``) and a literal
#: (``3 из 4``) alike, and never a single count («прочитано 3»).
_RATIO = re.compile(
    r"(?:\{\s*\$?\w+\s*\}|\d+)\s*(?:из|of|/|von|de|sur|з|من|מתוך)\s*(?:\{\s*\$?\w+\s*\}|\d+)",
    re.IGNORECASE,
)


@pytest.mark.parametrize("locale", DECLARED_LOCALES)
def test_no_catalog_value_carries_a_service_token(locale: str) -> None:
    """Every shipped line is user copy; a metric or job code in one is the defect."""
    offenders = [
        f"{key}={catalog_template(locale, key)!r}" for key in catalog_keys(locale) if _leaks(catalog_template(locale, key))
    ]
    assert offenders == [], f"{locale}: service tokens in catalog copy: {offenders}"


@pytest.mark.parametrize("locale", DECLARED_LOCALES)
def test_only_the_page_count_may_be_a_ratio(locale: str) -> None:
    """P7: one allowlisted ratio (pages read), and no other "N of M" anywhere in copy."""
    offenders = [
        f"{key}={catalog_template(locale, key)!r}"
        for key in catalog_keys(locale)
        if key not in RATIO_ALLOWLIST and _RATIO.search(catalog_template(locale, key))
    ]
    assert offenders == [], f"{locale}: an unallowlisted ratio in catalog copy: {offenders}"
    # The allowlisted key must actually be a ratio — otherwise the allowlist is dead weight.
    if "coverage_read_pages" in catalog_keys(locale):
        assert _RATIO.search(catalog_template(locale, "coverage_read_pages"))


@pytest.mark.parametrize("locale", ("ru", "en", "kk", "de"))
def test_the_bookkeeping_keys_are_not_copy_any_more(locale: str) -> None:
    """Deleted from the catalog, so no renderer can paint them — not even by fallback."""
    for key in ("grounding_fields_searched", "coverage_evidence"):
        assert localized_message(locale, key, user_text="что в файле?") == "", f"{locale}: {key} still has copy"


def test_a_measured_gap_carries_no_chunk_token() -> None:
    """The count rides the coverage axis; ``chunks=all_read`` is not a missing reason.

    ``WorkerResult.missing`` is rendered into «Чего не хватило» on the degraded and
    budget-exhausted paths, so an encoded chunk count there reaches the person.
    """
    result = worker_result_from_sources(
        answer="В документе указана сумма.",
        attachment_id=uuid4(),
        source_text="Договор поставки. Стороны: ООО «Ромашка».",
        user_text="какая сумма в договоре?",
        expected_fields=("price_terms",),
        chunks_inspected=None,
    )

    assert result.missing, "an empty measurement still has to say what was missing"
    assert all(not item.startswith("chunks=") for item in result.missing)
    assert "all_read" not in " ".join(result.missing)
    # The job code itself stays in the measurement (scope logic reads it); the answer
    # renderer drops it — pinned by ``test_the_honest_exit_keeps_human_gaps…``.
    assert "evidence_quotes_not_verbatim" in result.missing


def test_expand_fallback_appends_no_calc_binder() -> None:
    """The extractive surface quotes the file; it does not narrate a rate calculation."""
    text = ExpandAnswerPolicy.extractive_expand(_RATE_BODY, locale="ru-RU", ask="раскрой условия по неустойке")

    assert text.strip()
    assert _leaks(text) == []


def test_expand_fallback_does_not_borrow_an_english_header() -> None:
    """No copy in the dialog language ⇒ fragments only, never an English sentence."""
    text = ExpandAnswerPolicy.extractive_expand(_RATE_BODY, locale="de-DE", ask="раскрой условия")

    assert text.strip()
    assert "File conditions expanded by clause" not in text
    assert "From the file on your question" not in text
    assert _leaks(text) == []


def test_the_honest_exit_keeps_human_gaps_and_drops_job_codes() -> None:
    """A code with no catalog sentence is silence; a measured label is still painted."""
    finding = Finding(
        claim="Стороны: ООО «Ромашка»",
        kind="fact",
        evidence=(Evidence(attachment_id=uuid4(), quote="Стороны: ООО «Ромашка»"),),
    )
    coverage = Coverage(
        unit_kind="page",
        units_total=4,
        units_read=3,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=0,
        requirements_met=0,
    )
    measured = WorkerResult(
        status="success",
        findings=(finding,),
        missing=("chunks=all_read", "evidence_quotes_not_verbatim", "Стороны"),
        # 3 of 4 pages is a partial read — the only state where the page ratio is lawful.
        read_complete=False,
        coverage=coverage,
    )

    answer = _honest_exit_answer(measured=measured, locale="ru-RU", user_text="что в файле?", information_need="attachment")
    text = " ".join(block.text for block in answer.blocks if getattr(block, "text", ""))

    assert _leaks(text) == []
    assert "Стороны" in text, "a measured label is what the person can act on"
    assert "Прочитано: 3 из 4 страниц." in text
