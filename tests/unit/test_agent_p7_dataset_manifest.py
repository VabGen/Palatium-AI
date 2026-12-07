# tests/unit/test_agent_p7_dataset_manifest.py

"""P7 diagnosis dataset: a crashed run must never publish a half-empty evidence base."""

from __future__ import annotations

import json

from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.agent_p7.dataset import (
    MANIFEST_NAME,
    P7DatasetError,
    artifact_name,
    build_manifest,
    expected_combos,
    expected_combos_for_groups,
    file_digest,
    manifest_sha256,
    parse_matrix_group,
    publish_dataset,
    read_dataset,
    reset_staging,
    verify_dataset,
)

STATES = ("attachments", "no_file")
DIALOGS = ("code", "widget")


def _artifact(root: Path, *, state_id: str, dialog_id: str, run: int, answer: str = "ответ") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    payload = {
        "source": "agent_p7_diagnosis",
        "state_id": state_id,
        "dialog_id": dialog_id,
        "run": run,
        "turns": [
            {"phase": "warmup", "turn": 1, "answer_text": "прогрев"},
            {"phase": "dialog", "turn": 2, "answer_text": answer},
        ],
    }
    path = root / artifact_name(state_id, dialog_id, run)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _fill_full_matrix(root: Path, *, runs: int = 1) -> Path:
    for state_id in STATES:
        for dialog_id in DIALOGS:
            for run in range(1, runs + 1):
                _artifact(root, state_id=state_id, dialog_id=dialog_id, run=run)
    return root


def test_publish_then_verify_roundtrip(tmp_path: Path) -> None:
    target = tmp_path / "diagnosis"
    expected = expected_combos(states=STATES, dialogs=DIALOGS, runs=1)
    staging = reset_staging(target)
    _fill_full_matrix(staging)

    manifest = publish_dataset(staging, target, expected=expected)

    assert manifest["file_count"] == 4
    assert manifest["turn_count"] == 8
    assert manifest["dialog_turn_count"] == 4
    assert manifest["states"] == sorted(STATES)
    assert (target / MANIFEST_NAME).is_file()
    assert verify_dataset(target)["set_sha256"] == manifest["set_sha256"]
    assert not staging.exists()


def test_verify_fails_without_manifest(tmp_path: Path) -> None:
    target = _fill_full_matrix(tmp_path / "diagnosis")

    with pytest.raises(P7DatasetError, match="manifest is missing"):
        verify_dataset(target)


def test_verify_fails_on_empty_directory(tmp_path: Path) -> None:
    target = tmp_path / "diagnosis"
    target.mkdir()
    (target / MANIFEST_NAME).write_text(json.dumps({"schema": "agent_p7_diagnosis_dataset/1"}), encoding="utf-8")

    with pytest.raises(P7DatasetError, match="dataset is empty"):
        verify_dataset(target)


def test_build_manifest_refuses_empty_set(tmp_path: Path) -> None:
    empty = tmp_path / "diagnosis"
    empty.mkdir()

    with pytest.raises(P7DatasetError, match="dataset is empty"):
        build_manifest(empty, expected=expected_combos(states=STATES, dialogs=DIALOGS, runs=1))


def test_publish_refuses_incomplete_set_and_keeps_previous(tmp_path: Path) -> None:
    target = tmp_path / "diagnosis"
    expected = expected_combos(states=STATES, dialogs=DIALOGS, runs=1)
    first = reset_staging(target)
    _fill_full_matrix(first)
    published = publish_dataset(first, target, expected=expected)

    # Second attempt died after one artifact: staging is incomplete.
    second = reset_staging(target)
    _artifact(second, state_id="attachments", dialog_id="code", run=1, answer="новый")

    with pytest.raises(P7DatasetError, match="dataset is incomplete"):
        publish_dataset(second, target, expected=expected)

    surviving = verify_dataset(target)
    assert surviving["set_sha256"] == published["set_sha256"]
    assert surviving["file_count"] == 4
    assert (second / "attachments_code_r1.json").is_file()


def test_verify_fails_when_artifact_changed_after_publish(tmp_path: Path) -> None:
    target = tmp_path / "diagnosis"
    expected = expected_combos(states=STATES, dialogs=DIALOGS, runs=1)
    staging = reset_staging(target)
    _fill_full_matrix(staging)
    publish_dataset(staging, target, expected=expected)

    tampered = target / artifact_name("attachments", "code", 1)
    tampered.write_text(tampered.read_text(encoding="utf-8").replace("ответ", "подмена"), encoding="utf-8")

    with pytest.raises(P7DatasetError, match="content changed after publish"):
        verify_dataset(target)


def test_verify_fails_when_artifact_removed(tmp_path: Path) -> None:
    target = tmp_path / "diagnosis"
    expected = expected_combos(states=STATES, dialogs=DIALOGS, runs=1)
    staging = reset_staging(target)
    _fill_full_matrix(staging)
    publish_dataset(staging, target, expected=expected)

    (target / artifact_name("no_file", "widget", 1)).unlink()

    with pytest.raises(P7DatasetError, match="does not match manifest"):
        verify_dataset(target)


def test_expected_combos_rejects_zero_runs() -> None:
    with pytest.raises(P7DatasetError, match="runs must be >= 1"):
        expected_combos(states=STATES, dialogs=DIALOGS, runs=0)


def test_matrix_groups_union_blocks() -> None:
    combos = expected_combos_for_groups(["attachments:code,widget:2", "no_file:code:1"])

    assert len(combos) == 5
    assert "attachments|code|2" in combos
    assert "no_file|code|1" in combos
    assert "no_file|widget|1" not in combos


def test_matrix_group_rejects_malformed_spec() -> None:
    for spec in ("attachments:code", "attachments:code:0", "attachments:code:x", ":code:1", "attachments::1"):
        with pytest.raises(P7DatasetError):
            parse_matrix_group(spec)


def test_read_dataset_rejects_foreign_file(tmp_path: Path) -> None:
    root = tmp_path / "diagnosis"
    root.mkdir()
    (root / "stray.json").write_text(json.dumps({"source": "something_else"}), encoding="utf-8")

    with pytest.raises(P7DatasetError, match="unexpected file in dataset"):
        read_dataset(root)


def test_manifest_sha256_matches_written_file(tmp_path: Path) -> None:
    target = tmp_path / "diagnosis"
    expected = expected_combos(states=STATES, dialogs=DIALOGS, runs=1)
    staging = reset_staging(target)
    _fill_full_matrix(staging)
    manifest = publish_dataset(staging, target, expected=expected)

    assert file_digest(target / MANIFEST_NAME) == manifest_sha256(manifest)
    assert manifest_sha256(manifest) == manifest_sha256(verify_dataset(target))
