"""SPEC-004 / I11 contract: the turn-policy table fails fast on an invariant violation.

``test_i11_single_writer`` asserts the shipped table validates. This file asserts the
validator actually *rejects* the broken variants — a no-op ``validate_policy`` would pass
the invariant test and enforce nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml

from palatium_ai.application.orchestration import policy


def _raw() -> dict[str, Any]:
    loaded: Any = yaml.safe_load(policy.DEFAULT_POLICY_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _rejects(mutate: Callable[[dict[str, Any]], None], *, mentions: str) -> None:
    raw = _raw()
    mutate(raw)
    table = policy.PolicyTable.model_validate(raw)
    with pytest.raises(policy.PolicyViolationError) as caught:
        policy.validate_policy(table)
    assert mentions in str(caught.value), f"the message must name the row and the invariant: {caught.value}"


def test_shipped_table_validates_and_covers_every_task_kind() -> None:
    table = policy.shipped_policy()

    assert table.version == 1
    assert set(table.intents) == set(get_args(policy.TaskKind))
    assert table.critic == policy.critic_thresholds()


def test_shipped_critic_floors_come_from_the_table_not_from_code() -> None:
    raw = _raw()
    assert raw["critic"]["accuracy_floor"] == policy.critic_thresholds().accuracy_floor


def test_required_grounding_cannot_use_reason_only() -> None:
    _rejects(
        lambda raw: raw["intents"]["knowledge_request"].update({"grounding": "required", "strategy": "reason_only"}),
        mentions="I2",
    )


def test_required_grounding_cannot_be_written_by_the_formatter() -> None:
    _rejects(
        lambda raw: raw["intents"]["knowledge_request"].update({"grounding": "required", "writer": "formatter"}),
        mentions="I11",
    )


def test_formatter_cannot_paint_an_evidence_strategy() -> None:
    _rejects(
        lambda raw: raw["intents"]["multi_step_workflow"].update({"writer": "formatter"}),
        mentions="writer=formatter",
    )


def test_worker_writer_needs_a_worker_strategy() -> None:
    _rejects(
        lambda raw: raw["intents"]["knowledge_request"].update(
            {"grounding": "optional", "writer": "worker", "strategy": "format_only"}
        ),
        mentions="cannot paint strategy",
    )


def test_zero_calls_cannot_have_a_writer() -> None:
    """I11: a writer needs a call. Social is the row that proves the rule still binds now
    that ``clarification_needed`` allows the classifier call it already paid (§10 п.4).
    """
    _rejects(
        lambda raw: raw["intents"]["social_conversation"].update({"max_llm_calls": 0}),
        mentions="I11",
    )


def test_worker_row_cannot_exit_with_a_template_when_the_budget_ends() -> None:
    """I1/I2: an unproven worker answer must name what is missing, not pretend to be whole."""
    _rejects(
        lambda raw: raw["intents"]["knowledge_request"].update({"budget_exhausted_writer": "deterministic"}),
        mentions="honest_exit",
    )


def test_social_cannot_exit_with_a_canned_greeting_when_the_budget_ends() -> None:
    """Alive 2026-12-01: social voice is composed — exhaustion must be honest_exit (ADR 0020)."""
    _rejects(
        lambda raw: raw["intents"]["social_conversation"].update({"budget_exhausted_writer": "deterministic"}),
        mentions="honest_exit",
    )


def test_unknown_budget_exhausted_writer_is_rejected_at_load(tmp_path: Path) -> None:
    raw = _raw()
    raw["intents"]["social_conversation"]["budget_exhausted_writer"] = "refuse_loudly"

    broken = tmp_path / "policy.yaml"
    broken.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(policy.PolicyViolationError, match="does not match the schema"):
        policy.load_policy(broken)


def test_missing_budget_exhausted_writer_is_rejected_at_load(tmp_path: Path) -> None:
    """The YAML is the only source of the exhaustion outcome (SPEC-004 §10 п.4).

    ``_exhaustion_problems`` compares the field with ``writer``; it must never supply a
    default. So a row that omits the key is a schema error on the shipped path, not a
    silently derived ``deterministic``/``honest_exit``.
    """
    raw = _raw()
    raw["intents"]["social_conversation"].pop("budget_exhausted_writer")

    broken = tmp_path / "policy.yaml"
    broken.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(policy.PolicyViolationError, match="does not match the schema"):
        policy.load_policy(broken)


def test_missing_task_kind_is_a_boot_error() -> None:
    _rejects(lambda raw: raw["intents"].pop("social_conversation"), mentions="missing rows")


def test_identity_row_cannot_claim_a_second_model_call() -> None:
    """I8/S3: the answer is a stored fact; the only call the row may allow is the classifier."""
    _rejects(
        lambda raw: raw["intents"]["identity_question"].update({"max_llm_calls": 2}),
        mentions="I8",
    )


def test_deterministic_strategy_cannot_have_a_writer() -> None:
    """I11: ``memory_lookup`` has no author — the profile row is already the sentence."""
    _rejects(
        lambda raw: raw["intents"]["identity_question"].update({"writer": "formatter"}),
        mentions="deterministic",
    )


def test_a_row_whose_answer_needs_work_cannot_exit_with_a_template() -> None:
    """Defect ①: «переформатируй в таблицу» without budget is an honest exit, not a greeting."""
    _rejects(
        lambda raw: raw["intents"]["response_formatting"].update({"budget_exhausted_writer": "deterministic"}),
        mentions="deterministic is only allowed",
    )


def test_a_worker_row_cannot_claim_a_deterministic_exit() -> None:
    """I1/I2: prose over unproven evidence is forbidden, budget or no budget."""
    _rejects(
        lambda raw: raw["intents"]["knowledge_request"].update({"budget_exhausted_writer": "deterministic"}),
        mentions="worker row always exits honestly",
    )


def test_the_three_fact_card_rows_are_the_only_template_exits() -> None:
    """Social is composed (ADR 0020); only identity / capability / clarify stay deterministic."""
    table = policy.shipped_policy()
    template_rows = {kind for kind, row in table.intents.items() if row.budget_exhausted_writer == "deterministic"}

    assert template_rows == policy.DETERMINISTIC_EXHAUSTION_KINDS
    assert "social_conversation" not in template_rows
    assert "response_formatting" not in template_rows


def test_overlay_is_typed_so_an_unknown_intent_cannot_load(tmp_path: Path) -> None:
    """Overlay membership is guaranteed by the closed ``TaskKind`` literal, not by a second check."""
    raw = _raw()
    raw["grounding_overlay"]["intents"].append("factual_question")

    broken = tmp_path / "policy.yaml"
    broken.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(policy.PolicyViolationError, match="does not match the schema"):
        policy.load_policy(broken)


def test_unknown_tier_is_rejected_at_load(tmp_path: Path) -> None:
    raw = _raw()
    raw["intents"]["tool_execution"]["tier"] = "tier-mid"

    broken = tmp_path / "policy.yaml"
    broken.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(policy.PolicyViolationError, match="does not match the schema"):
        policy.load_policy(broken)


def test_missing_policy_file_is_a_boot_error(tmp_path: Path) -> None:
    with pytest.raises(policy.PolicyViolationError, match="unreadable"):
        policy.load_policy(tmp_path / "absent.yaml")


def test_app_factory_runs_the_policy_gate() -> None:
    """The table is only a gate if startup validates it — assert the wiring, not a comment."""
    from palatium_ai.presentation import app as app_module

    assert app_module.shipped_policy is policy.shipped_policy
