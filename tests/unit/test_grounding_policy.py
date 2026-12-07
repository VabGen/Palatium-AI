"""GroundingPolicy — empty retrieval actions + clarification copy."""

from palatium_ai.domain.policies.grounding import GroundingPolicy


def test_coerce_defaults_to_optional() -> None:
    assert GroundingPolicy.coerce_mode(None) == "optional"
    assert GroundingPolicy.coerce_mode("bogus") == "optional"
    assert GroundingPolicy.coerce_mode("required") == "required"


def test_empty_flag_off_stubs() -> None:
    d = GroundingPolicy.decide_empty_retrieval(enabled=False, grounding="optional")
    assert d.action == "stub"


def test_empty_optional_degrades() -> None:
    d = GroundingPolicy.decide_empty_retrieval(enabled=True, grounding="optional")
    assert d.action == "degrade_reason"
    assert d.action != "clarify"


def test_optional_empty_retrieve_is_not_clarify() -> None:
    """Social/optional empty hits degrade — clarify is reserved for required/knowledge."""
    d = GroundingPolicy.decide_empty_retrieval(
        enabled=True,
        grounding="optional",
        task_kind="social_conversation",
    )
    assert d.action == "degrade_reason"
    assert d.reason == "grounding_optional_empty"
    assert d.action != "clarify"


def test_empty_required_clarifies() -> None:
    d = GroundingPolicy.decide_empty_retrieval(enabled=True, grounding="required")
    assert d.action == "clarify"
    assert d.reason == "grounding_required_empty"


def test_knowledge_empty_follows_the_grounding_mode() -> None:
    """``task_kind`` must not override the grounding axis on its own.

    Decision (P4 gate review): an ``optional`` knowledge ask with zero hits degrades to
    the model's own knowledge and is marked ``grounding_degraded`` downstream — it is
    not small-talk. Only ``required`` may force a clarification (I2). The earlier
    unconditional ``knowledge_request -> clarify`` branch made the optional axis
    meaningless and contradicted ``test_optional_empty_degrades_to_llm``.
    """
    optional = GroundingPolicy.decide_empty_retrieval(
        enabled=True,
        grounding="optional",
        task_kind="knowledge_request",
    )
    assert optional.action == "degrade_reason"
    assert optional.reason == "grounding_optional_empty"

    required = GroundingPolicy.decide_empty_retrieval(
        enabled=True,
        grounding="required",
        task_kind="knowledge_request",
    )
    assert required.action == "clarify"
    assert required.reason == "grounding_required_empty"


def test_required_blocks_prior_skip_when_adaptive_on() -> None:
    assert GroundingPolicy.allows_prior_grounded_skip(enabled=True, grounding="required") is False
    assert GroundingPolicy.allows_prior_grounded_skip(enabled=True, grounding="optional") is True
    assert GroundingPolicy.allows_prior_grounded_skip(enabled=False, grounding="required") is True


def test_required_grounding_no_longer_gates_the_reread() -> None:
    """I6 / SPEC-002 §4: the skip gate is deleted, not disabled behind a flag.

    Keeping the method (and only changing its call site) would leave a ready-made way
    to bring the defect back; the invariant test pins the same absence by source scan.
    """
    assert not hasattr(GroundingPolicy, "allows_sticky_attachment_rehydrate")


def test_clarification_embeds_file_query() -> None:
    text = GroundingPolicy.required_empty_clarification("что в моём загруженном файле отчёт.docx?")
    assert "отчёт.docx" in text or "файле" in text
    assert "По запросу" in text
    assert "нет данных" in text.lower()
    assert "приложите файл" in text.lower() or "источник" in text.lower()


def test_clarification_embeds_sales_query_snippet() -> None:
    ask = "Сравни подписку на облачный сервис и покупку коробочного ПО"
    text = GroundingPolicy.required_empty_clarification(ask)
    assert "облачный" in text or "короб" in text
    assert "нет данных" in text.lower()
    assert text != GroundingPolicy.required_empty_clarification(None)


def test_empty_corpus_clarification_names_no_scope_ids_or_payload_fields() -> None:
    """The sentence may quote the user's own words and nothing else (plan 4).

    A clarification is user-facing prose: ids (user/thread/project/document/org), tool
    names and payload keys describe the plumbing, not the user's corpus. Digits are
    banned too — any number here would be a corpus size by another name.
    """
    text = GroundingPolicy.empty_corpus_clarification("Что сказано в регламенте?")
    assert "базе знаний пока нет ни одного документа" in text
    assert "Что сказано в регламенте?" in text  # the user's own words are allowed
    for forbidden in (
        "user_id",
        "thread_id",
        "project_id",
        "document_id",
        "org_id",
        "corpus_documents",
        "hit_count",
        "search_knowledge",
        "mcp",
        "knowledge.",
    ):
        assert forbidden not in text
    assert not any(ch.isdigit() for ch in text)


def test_empty_corpus_clarification_works_without_a_query() -> None:
    text = GroundingPolicy.empty_corpus_clarification(None)
    assert "ни одного документа" in text
    assert "«»" not in text


def test_clarification_strips_selected_option_machine_chrome() -> None:
    """Alive: HITL ``[selected_option …]`` must not appear in user-facing grounding copy."""
    ask = "не понял покажи в одном файле и что в другом [selected_option action_id=choice_3] Два отдельных блока"
    text = GroundingPolicy.empty_corpus_clarification(ask)
    assert "selected_option" not in text
    assert "action_id" not in text
    assert "choice_3" not in text
    assert "Два отдельных блока" in text or "покажи в одном файле" in text
    assert GroundingPolicy.display_query(ask) == ("не понял покажи в одном файле и что в другом Два отдельных блока")
