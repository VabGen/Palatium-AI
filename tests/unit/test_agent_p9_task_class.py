# tests/unit/test_agent_p9_task_class.py

"""P9 C2: the task_class axis, its parser fallbacks and the frozen catalogue."""

from __future__ import annotations

import json

from collections import Counter
from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.agent_p9.task_class_dataset import (
    TASK_CLASS_ACCEPTANCE_ACCURACY,
    TASK_CLASS_DEV,
    TASK_CLASS_SAMPLES,
    TASK_CLASS_TEST,
)
from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file
from palatium_ai.application.agents.intent_classifier.parsing import parse_classifier_output
from palatium_ai.domain.policies.task_class import TaskClassPolicy
from palatium_ai.domain.types.axes import (
    TASK_CLASS_DEFAULT,
    TASK_CLASS_MIN_CONFIDENCE,
    TASK_CLASSES,
)

ROOT = Path(__file__).resolve().parents[2]
DATASET_PATH = ROOT / "src" / "palatium_ai" / "application" / "agents" / "evals" / "agent_p9" / "task_class_dataset.py"
HASH_FILE = ROOT / "docs" / "agent_p9_task_class.sha256"

#: The owner's closed list (2026-12-10). A new class is a contract change, not a prompt edit.
OWNER_CLASSES: frozenset[str] = frozenset(
    {
        "extraction",
        "retelling",
        "analysis",
        "legal_check",
        "comparison",
        "draft",
        "transformation",
        "edms_search",
        "conversation",
        "complaint",
        "meta_question",
        "general_task",
    }
)


def _base_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "task_kind": "knowledge_request",
        "task_class": "retelling",
        "task_class_confidence": 0.9,
        "requires_mcp": False,
        "requires_user_choice": False,
        "underspecification_kind": "none",
        "candidate_capabilities": [],
        "grounding": "required",
        "grounding_reason": "needs the file",
        "transformation": "none",
        "file_reference": "none",
        "identity_ask_axis": "none",
        "attachment_scope": "auto",
        "attachment_kind": "any",
        "attachment_focus": "current_uploads",
        "response_shape": "auto",
        "memory_mutation": "none",
        "memory_text": "",
        "memory_key": "",
        "residual_ask": False,
        "confidence": 0.9,
        "reasoning": "because",
    }
    payload.update(overrides)
    return payload


def test_closed_set_matches_the_owner_list() -> None:
    assert set(TASK_CLASSES) == OWNER_CLASSES
    assert TASK_CLASS_DEFAULT == "general_task"
    assert 0.0 < TASK_CLASS_MIN_CONFIDENCE < 1.0


def test_catalogue_is_broad_enough_and_balanced() -> None:
    assert len(TASK_CLASS_SAMPLES) >= 150, "owner asked for 150+ labelled utterances"
    assert len(TASK_CLASS_TEST) >= 36, "test split must be able to fail a 90% gate"
    ids = [sample.sample_id for sample in TASK_CLASS_SAMPLES]
    assert len(ids) == len(set(ids)), "duplicate sample id"
    # Every class appears in both splits: a class with no test sample is not measured.
    assert set(Counter(sample.gold for sample in TASK_CLASS_DEV)) == OWNER_CLASSES
    assert set(Counter(sample.gold for sample in TASK_CLASS_TEST)) == OWNER_CLASSES
    assert len(TASK_CLASS_DEV) + len(TASK_CLASS_TEST) == len(TASK_CLASS_SAMPLES)
    assert TASK_CLASS_ACCEPTANCE_ACCURACY == 0.90


def test_dataset_matches_the_frozen_sha256() -> None:
    frozen = {}
    for line in HASH_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        digest, _, path = line.partition("  ")
        frozen[path.strip()] = digest.strip()
    key = "src/palatium_ai/application/agents/evals/agent_p9/task_class_dataset.py"
    assert key in frozen, f"{key} is not pinned in {HASH_FILE.name}"
    assert sha256_canonical_file(DATASET_PATH) == frozen[key], (
        "task_class catalogue changed after the freeze. Either revert the label or update "
        "docs/agent_p9_task_class.sha256 with the written reason."
    )


def test_parser_reads_a_valid_class() -> None:
    parsed = parse_classifier_output(json.dumps(_base_payload()))
    assert parsed.task_class == "retelling"
    assert parsed.task_class_confidence == pytest.approx(0.9)


def test_missing_class_takes_the_safe_default() -> None:
    payload = _base_payload()
    del payload["task_class"]
    parsed = parse_classifier_output(json.dumps(payload))
    assert parsed.task_class == TASK_CLASS_DEFAULT
    # Absent confidence is 0.0 → the class is below the gate, so no branch trusts it.
    assert parsed.task_class_confidence == 0.0


def test_unknown_class_takes_the_safe_default() -> None:
    parsed = parse_classifier_output(json.dumps(_base_payload(task_class="summary_please")))
    assert parsed.task_class == TASK_CLASS_DEFAULT
    # The claim belonged to a discarded label, so it is discarded with it.
    assert parsed.task_class_confidence == 0.0
    assert not TaskClassPolicy.is_strict_extraction(parsed.task_class, parsed.task_class_confidence)


@pytest.mark.parametrize(
    "raw, expected",
    (
        (1.7, 1.0),
        (-0.2, 0.0),
        ("0.75", 0.75),
        (True, 0.0),
        ("high", 0.0),
        (None, 0.0),
    ),
)
def test_confidence_is_clamped_and_never_guessed(raw: object, expected: float) -> None:
    parsed = parse_classifier_output(json.dumps(_base_payload(task_class_confidence=raw)))
    assert parsed.task_class_confidence == pytest.approx(expected)


def test_low_confidence_ignores_the_class_instead_of_refusing() -> None:
    assert TaskClassPolicy.effective("extraction", 0.69) == TASK_CLASS_DEFAULT
    assert TaskClassPolicy.effective("extraction", 0.70) == "extraction"
    assert TaskClassPolicy.is_strict_extraction("extraction", 0.69) is False


def test_only_extraction_enables_strict_value_checking() -> None:
    assert TaskClassPolicy.is_strict_extraction("extraction", 0.95) is True
    for other in OWNER_CLASSES - {"extraction"}:
        assert TaskClassPolicy.is_strict_extraction(other, 1.0) is False, other


def test_dialog_meta_classes_are_trusted_only_above_the_gate() -> None:
    assert TaskClassPolicy.is_dialog_meta("complaint", 0.9) is True
    assert TaskClassPolicy.is_dialog_meta("meta_question", 0.9) is True
    assert TaskClassPolicy.is_dialog_meta("meta_question", 0.2) is False
    assert TaskClassPolicy.is_dialog_meta("analysis", 1.0) is False


def test_catalogue_covers_every_class_with_typographic_variety() -> None:
    """A catalogue of look-alike phrases would measure the prompt's examples, not the axis."""
    joined = " ".join(sample.text for sample in TASK_CLASS_SAMPLES).lower()
    assert "ё" in joined, "Russian typography variety (ё) is missing"
    assert any(" " not in sample.text for sample in TASK_CLASS_SAMPLES), "no one-token turn"
    assert any(sample.continuation_kind == "format" for sample in TASK_CLASS_SAMPLES)
    assert any(sample.attachment_count >= 2 for sample in TASK_CLASS_SAMPLES)
    assert any(sample.has_thread_files for sample in TASK_CLASS_SAMPLES)
    assert any(sample.has_prior_dialog for sample in TASK_CLASS_SAMPLES)
    # Latin-script asks: the axis must not be a Russian-only keyword match.
    assert any(any("a" <= ch <= "z" for ch in sample.text.lower()) for sample in TASK_CLASS_SAMPLES)


def test_task_class_does_not_replace_task_kind() -> None:
    """The output keeps both axes: class is a work product, kind is the route."""
    parsed = parse_classifier_output(json.dumps(_base_payload(task_kind="tool_execution", task_class="edms_search")))
    assert parsed.task_kind == "tool_execution"
    assert parsed.task_class == "edms_search"
    assert isinstance(parsed.task_class, str)
    assert parsed.task_class in TASK_CLASSES


def test_sample_label_is_a_closed_member() -> None:
    for sample in TASK_CLASS_SAMPLES:
        assert sample.gold in OWNER_CLASSES, sample.sample_id
        assert sample.split in {"dev", "test"}
        assert sample.text.strip() == sample.text
