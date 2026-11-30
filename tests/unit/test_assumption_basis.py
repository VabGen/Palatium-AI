"""The assumption's *basis* is a closed server code, never a model sentence (ADR 0023, I21).

A guarantee and its reason are different material:

* the guarantee ("this answer relies on an assumption") is catalog copy, one line;
* the *basis* ("the search of available sources returned nothing") is a second catalog
  line selected by a closed code — ``AssumptionBasis`` — that the policy already put on
  the turn. Nothing about it is authored by the model.

The seam this module closes: ``uncertainty_reason`` used to be a free ``str`` at the
coercion boundary, so any string that reached it would have been legal material for a
user-facing line. It is now coerced to ``AssumptionBasis | None``; an unknown code yields
``None`` (guarantee only) and one label-free counter increment.
"""

from __future__ import annotations

from typing import Any, get_args

import pytest

from palatium_ai.application.agents.formatter.notices import (
    ASSUMPTION_BASED_ON_KEY,
    ASSUMPTION_BASIS_KEYS,
    TrustNotices,
)
from palatium_ai.application.i18n import DECLARED_LOCALES, catalog_keys, catalog_template
from palatium_ai.application.orchestration.node_inputs import build_formatter_input
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.content.content_document import AssumptionBasis
from palatium_ai.domain.policies.uncertainty import ASSUMPTION_BASIS_CODES, UncertaintyPolicy


def _state(disposition: str | None = None, reason: str = "") -> dict[str, Any]:
    output = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        candidate_capabilities=(),
        confidence=0.9,
        reasoning="General question, no source named.",
        uncertainty_disposition=disposition,  # type: ignore[arg-type]
        uncertainty_reason=reason,
    )
    return {
        "task_id": "task-1",
        "user_text": "что известно о рынке?",
        "thread_id": "thread-1",
        "classification": IntentTaskResult(
            task_id="task-1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            requires_review=False,
            output=output,
        ),
    }


def _input(disposition: str | None = "default_with_mark", reason: str = "optional_retrieval_empty") -> Any:
    state = _state(disposition, reason)
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]
    return build_formatter_input(snapshot, state)  # type: ignore[arg-type]


def _document() -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="Тело ответа."),),
        meta=DocumentMeta(confidence=0.8),
    )


# --- The closed set ---------------------------------------------------------------


def test_the_literal_the_map_and_the_coercion_share_one_closed_set() -> None:
    """Three registries that must never drift: type, catalog map, policy predicate."""
    declared = set(get_args(AssumptionBasis))
    assert declared == set(ASSUMPTION_BASIS_CODES)
    assert declared == set(ASSUMPTION_BASIS_KEYS)
    assert len(set(ASSUMPTION_BASIS_KEYS.values())) == len(declared), "two codes sharing one line"


@pytest.mark.parametrize("locale", DECLARED_LOCALES)
def test_every_locale_ships_every_basis_line(locale: str) -> None:
    """A missing translation is a product gap: the parity gate must see it, not the turn."""
    keys = set(catalog_keys(locale))
    for code, key in ASSUMPTION_BASIS_KEYS.items():
        assert key in keys, f"{locale}: {key} ({code}) is missing"
        assert catalog_template(locale, key).strip(), f"{locale}: {key} is empty"


def test_the_basis_is_coerced_only_from_a_closed_code() -> None:
    for code in get_args(AssumptionBasis):
        assert UncertaintyPolicy.assumption_basis("default_with_mark", code) == code
    assert UncertaintyPolicy.assumption_basis("default_with_mark", "источники не нашлись") is None
    assert UncertaintyPolicy.assumption_basis("default_with_mark", "unknown_code") is None
    assert UncertaintyPolicy.assumption_basis("default_with_mark", "") is None
    assert UncertaintyPolicy.assumption_basis("default_with_mark", None) is None
    assert UncertaintyPolicy.assumption_basis("proceed", "optional_retrieval_empty") is None
    assert UncertaintyPolicy.assumption_basis(None, "optional_retrieval_empty") is None


def test_the_basis_is_not_part_of_the_provider_schema() -> None:
    """I21 a: a field in a strict provider schema becomes required — the model would claim it."""
    schema = ContentDocument.model_json_schema()
    assert "assumption_basis" not in str(schema)


def test_the_meta_accepts_a_typed_basis_only() -> None:
    """A typo must fail loudly at construction, not render as a stray user-facing line."""
    meta = DocumentMeta(confidence=0.5, assumption_basis="optional_retrieval_empty")
    assert meta.assumption_basis == "optional_retrieval_empty"
    with pytest.raises(ValueError, match="assumption_basis"):
        DocumentMeta(confidence=0.5, assumption_basis="source text")


# --- Rendering --------------------------------------------------------------------


def test_the_guarantee_and_its_basis_are_one_notice_block() -> None:
    blocks = TrustNotices.blocks(
        "ru-RU",
        unverified=False,
        assumed=True,
        basis="optional_retrieval_empty",
    )

    assert len(blocks) == 1
    body = blocks[0].body
    guarantee = catalog_template("ru-RU", ASSUMPTION_BASED_ON_KEY)
    basis = catalog_template("ru-RU", ASSUMPTION_BASIS_KEYS["optional_retrieval_empty"])
    assert body.startswith(guarantee)
    assert body.endswith(basis)
    assert body.index(guarantee) < body.index(basis)


def test_an_unknown_basis_still_renders_the_guarantee() -> None:
    """Fail closed on the *explanation*, not on the guarantee."""
    blocks = TrustNotices.blocks("ru-RU", unverified=False, assumed=True, basis=None, basis_unknown=True)

    assert len(blocks) == 1
    assert blocks[0].body == catalog_template("ru-RU", ASSUMPTION_BASED_ON_KEY)


def test_a_missing_basis_copy_keeps_the_guarantee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A supported locale with an incomplete catalog: the guarantee is still owed."""
    import palatium_ai.application.agents.formatter.notices as notices

    basis_key = ASSUMPTION_BASIS_KEYS["optional_retrieval_empty"]
    original = notices.catalog_template

    def _line(locale: str, key: str, *, user_text: str = "", formality: str = "unset") -> str:
        return "" if key == basis_key else original(locale, key, user_text=user_text, formality=formality)  # type: ignore[arg-type]

    monkeypatch.setattr(notices, "catalog_template", _line)
    blocks = TrustNotices.blocks("ru-RU", unverified=False, assumed=True, basis="optional_retrieval_empty")

    assert len(blocks) == 1
    assert blocks[0].body == catalog_template("ru-RU", ASSUMPTION_BASED_ON_KEY)


def test_the_boundary_records_the_basis_on_the_document() -> None:
    from palatium_ai.application.agents.formatter.parsing import align_formatter_meta

    task_input = _input().model_copy(update={"provenance": "unverified", "assumption_basis": "optional_retrieval_empty"})

    aligned = align_formatter_meta(_document(), task_input)

    assert aligned.meta.assumption == "assumed"
    assert aligned.meta.assumption_basis == "optional_retrieval_empty"
    body = aligned.blocks[1].body  # type: ignore[union-attr]
    assert catalog_template("ru-RU", ASSUMPTION_BASIS_KEYS["optional_retrieval_empty"]) in body


def test_a_verified_turn_records_no_basis() -> None:
    from palatium_ai.application.agents.formatter.parsing import align_formatter_meta

    task_input = _input().model_copy(
        update={
            "provenance": "verified",
            "uncertainty_disposition": "proceed",
            "assumption_basis": None,
        }
    )

    aligned = align_formatter_meta(_document(), task_input)

    assert aligned.meta.assumption == "none"
    assert aligned.meta.assumption_basis is None


# --- Wiring from the turn state ---------------------------------------------------


def test_the_input_carries_the_typed_basis_and_no_copy() -> None:
    task_input = _input()

    assert task_input.uncertainty_disposition == "default_with_mark"
    assert task_input.assumption_basis == "optional_retrieval_empty"
    assert catalog_template("ru-RU", ASSUMPTION_BASIS_KEYS["optional_retrieval_empty"]) not in (task_input.worker_summary or "")


def test_a_free_text_reason_becomes_no_basis_and_is_counted() -> None:
    """The coercion boundary: an unknown code is dropped, never rendered (I21)."""
    before = agent_metrics.assumption_basis_unknown_count()

    task_input = _input(reason="источники не нашлись")

    assert task_input.assumption_basis is None
    assert agent_metrics.assumption_basis_unknown_count() == before + 1


def test_a_known_code_is_not_counted_as_unknown() -> None:
    before = agent_metrics.assumption_basis_unknown_count()

    task_input = _input(reason="clarify_demoted_unjustified")

    assert task_input.assumption_basis == "clarify_demoted_unjustified"
    assert agent_metrics.assumption_basis_unknown_count() == before


def test_an_assumption_turn_is_counted_for_the_cache_decision() -> None:
    """Seam 5: the share of assumed turns must be measured before caching is reconsidered."""
    before = agent_metrics.assumption_turn_count()

    _input()

    assert agent_metrics.assumption_turn_count() == before + 1


def test_a_proceed_turn_is_not_counted_as_an_assumption() -> None:
    before = agent_metrics.assumption_turn_count()

    _input(disposition="proceed", reason="sufficient_to_proceed")

    assert agent_metrics.assumption_turn_count() == before


# --- The metric -------------------------------------------------------------------


def test_the_notice_metric_counts_a_rendered_line() -> None:
    before = agent_metrics.trust_notice_count("assumption", "rendered", "ru")

    TrustNotices.blocks("ru-RU", unverified=False, assumed=True, basis="optional_retrieval_empty")

    assert agent_metrics.trust_notice_count("assumption", "rendered", "ru") == before + 1


def test_the_notice_metric_counts_a_missing_catalog_line() -> None:
    before = agent_metrics.trust_notice_count("provenance", "no_catalog_copy", "other")

    TrustNotices.blocks("ja-JP", unverified=True)

    assert agent_metrics.trust_notice_count("provenance", "no_catalog_copy", "other") == before + 1


def test_the_notice_metric_counts_an_unknown_basis() -> None:
    before = agent_metrics.trust_notice_count("assumption", "basis_unknown", "ru")

    TrustNotices.blocks("ru-RU", unverified=False, assumed=True, basis=None, basis_unknown=True)

    assert agent_metrics.trust_notice_count("assumption", "basis_unknown", "ru") == before + 1


@pytest.mark.parametrize("tag", ("ja-JP", "xx", "", "tr-TR", "und"))
def test_an_unsupported_locale_is_folded_into_other(tag: str) -> None:
    TrustNotices.blocks(tag, unverified=True)

    labels = {label for label in agent_metrics.trust_notice_labels() if label == ("provenance", "no_catalog_copy", "other")}
    assert labels, "an unsupported locale must be counted under 'other', not as its own series"
    for _kind, outcome, locale in agent_metrics.trust_notice_labels():
        assert outcome in {"rendered", "no_catalog_copy", "basis_unknown"}
        assert locale in {"ru", "en", "uk", "be", "kk", "de", "fr", "es", "zh", "ar", "he", "other"}


def test_an_underscore_tag_counts_under_its_language() -> None:
    """``ru_RU`` is the tag Java/HTTP clients send, and the resolver already accepts it.

    The counter split only on ``-``, so the same tag that produced Russian copy was counted
    under ``other`` — the alert "locale X has no catalog copy" could never name Russian.
    """
    before = agent_metrics.trust_notice_count("provenance", "rendered", "ru")
    before_other = agent_metrics.trust_notice_count("provenance", "rendered", "other")

    TrustNotices.blocks("ru_RU", unverified=True)

    assert agent_metrics.trust_notice_count("provenance", "rendered", "ru") == before + 1
    assert agent_metrics.trust_notice_count("provenance", "rendered", "other") == before_other


def test_the_notice_metric_labels_are_a_closed_set() -> None:
    """Cardinality: a user-supplied tag cannot mint a new series, and the axes are typed."""
    TrustNotices.blocks("ru-RU", unverified=True, assumed=True, basis="optional_retrieval_empty")
    TrustNotices.blocks("zh-CN", unverified=True)
    TrustNotices.blocks("ja-JP", unverified=True)

    labels = set(agent_metrics.trust_notice_labels())
    assert {kind for kind, _outcome, _locale in labels} <= {"provenance", "assumption"}
    assert {outcome for _kind, outcome, _locale in labels} <= {"rendered", "no_catalog_copy", "basis_unknown"}
    assert {locale for _kind, _outcome, locale in labels} <= {
        "ru",
        "en",
        "uk",
        "be",
        "kk",
        "de",
        "fr",
        "es",
        "zh",
        "ar",
        "he",
        "other",
    }
