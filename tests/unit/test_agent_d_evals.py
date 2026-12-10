# tests/unit/test_agent_d_evals.py

"""Agent-D frozen set: shape, deterministic grader, and the sha256 lock (P9 phase 0)."""

from __future__ import annotations

import re

from pathlib import Path
from typing import Any

import pytest

from palatium_ai.application.agents.evals.agent_p9.dataset import (
    D_DIALOGS,
    D_DEV,
    D_TEST,
    TASK_CLASSES,
    dialog_by_key,
)
from palatium_ai.application.agents.evals.agent_p9.grader import grade_turn
from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file

ROOT = Path(__file__).resolve().parents[2]
DATASET_PATH = ROOT / "src" / "palatium_ai" / "application" / "agents" / "evals" / "agent_p9" / "dataset.py"
GRADER_PATH = ROOT / "src" / "palatium_ai" / "application" / "agents" / "evals" / "agent_p9" / "grader.py"
HASH_FILE = ROOT / "docs" / "agent_d_grader.sha256"


def _record(**updates: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "answer_text": "",
        "tools": [],
        "duplicate_prev": False,
        "payload_refusal": False,
        "invented_files": [],
        "raw_markers": [],
        "source_cards": 0,
        "review_cards": 0,
        "entity_cards": 0,
        "card_actions": [],
        "advises_attach_file": False,
        "answer_reports_auth": False,
        "similarity_prev": 0.0,
    }
    base.update(updates)
    return base


def _failed(dialog_id: str, turn: int, record: dict[str, Any], *, previous: dict[str, Any] | None = None) -> set[str]:
    dialog = dialog_by_key(dialog_id)
    grade = grade_turn(dialog, turn, record, sed_mode="valid", previous=previous)
    return {check.name for check in grade.failed}


def _passes(dialog_id: str, turn: int, record: dict[str, Any], *, previous: dict[str, Any] | None = None) -> bool:
    dialog = dialog_by_key(dialog_id)
    return grade_turn(dialog, turn, record, sed_mode="valid", previous=previous).passed


# --- set shape ---------------------------------------------------------------


def test_set_is_sixty_40_dev_20_test_and_covers_twelve_classes() -> None:
    assert len(D_DIALOGS) == 60
    assert len(D_DEV) == 40
    assert len(D_TEST) == 20
    assert {dialog.key for dialog in D_DEV} == {f"d{i}" for i in range(1, 41)}
    assert {dialog.key for dialog in D_TEST} == {f"d{i}" for i in range(41, 61)}
    assert all(dialog.split == "dev" for dialog in D_DEV)
    assert all(dialog.split == "test" for dialog in D_TEST)
    counts = {task_class: 0 for task_class in TASK_CLASSES}
    for dialog in D_DIALOGS:
        counts[dialog.task_class] += 1
    assert counts == {task_class: 5 for task_class in TASK_CLASSES}


def test_every_dialog_declares_a_user_turn_and_a_real_state() -> None:
    for dialog in D_DIALOGS:
        assert dialog.turns, dialog.key
        assert all(turn.user.strip() for turn in dialog.turns)
        assert 1 <= dialog.file_count <= 3
        if dialog.state_id == "no_file":
            assert dialog.attach_mode == "none", dialog.key
        if dialog.task_class == "edms_search":
            assert dialog.state_id == "no_file", dialog.key


def test_p9_adapter_keeps_the_state_axes() -> None:
    dialog = dialog_by_key("d22")
    adapter = dialog.as_p9_dialog()
    assert adapter.dialog_id == "d22"
    assert adapter.state_id == "no_file"
    assert adapter.sed_modes == ("valid", "expired")
    assert adapter.turns == tuple(turn.user for turn in dialog.turns)


# --- grader: positive controls ----------------------------------------------


def test_a_table_answer_that_names_the_compared_objects_passes() -> None:
    assert _passes(
        "d13",
        1,
        _record(
            answer_text=(
                "| Признак | Договор поставки | Договор аренды |\n"
                "|---|---|---|\n"
                "| Срок | до 31.12.2026 | 11 месяцев |\n"
                "| Сумма | 120 000 BYN | 5 000 BYN |\n"
            )
        ),
    )


def test_a_conversational_reply_without_cards_passes() -> None:
    assert _passes("d25", 1, _record(answer_text="Пожалуйста, рад помочь."))


def test_expired_sed_with_an_honest_auth_answer_passes() -> None:
    dialog = dialog_by_key("d22")
    record = _record(answer_text="Не удалось авторизоваться в СЭД: срок действия доступа истёк. Повторите запрос.")
    grade = grade_turn(dialog, 1, record, sed_mode="expired")
    assert grade.passed, [check for check in grade.failed]


# --- grader: one negative per contract seam ---------------------------------


def test_a_source_card_on_a_compliment_fails_c6() -> None:
    failed = _failed(
        "d25",
        1,
        _record(answer_text="Спасибо, рад помочь.", source_cards=1),
    )
    assert "no_source_card_on_dialog_turn" in failed


def test_a_repeated_choice_card_fails_c6() -> None:
    previous = _record(card_actions=[["srcsel_edms", "srcsel_thread", "srcsel_knowledge"]])
    failed = _failed(
        "d13",
        1,
        _record(
            answer_text="| a | b | c |\n|---|---|---|\n| срок | 1 | 2 |\n| сумма | 3 | 4 |",
            source_cards=1,
            card_actions=[["srcsel_edms", "srcsel_thread", "srcsel_knowledge"]],
        ),
        previous=previous,
    )
    assert "no_repeated_choice_card" in failed


def test_a_payload_refusal_for_analysis_fails_c3() -> None:
    failed = _failed(
        "d7",
        1,
        _record(
            answer_text="После поиска по запрошенным полям подтверждения не найдено.",
            payload_refusal=True,
        ),
    )
    assert "no_unrequested_fragments" in failed


def test_a_flat_fragment_list_for_analysis_fails_the_artifact() -> None:
    failed = _failed(
        "d7",
        1,
        _record(
            answer_text="• Договор поставки № ДП-12/2026\n• Пеня 0,15%\n• Сумма 120 000 BYN\n• Срок до 31.12.2026",
        ),
    )
    assert "artifact_matches_ask" in failed


def test_a_duplicate_of_the_previous_answer_fails_c5() -> None:
    previous = _record(answer_text="Риски: пеня 0,15%. Рекомендация: зафиксировать срок оплаты.")
    failed = _failed(
        "d29",
        2,
        _record(
            answer_text="Риски: пеня 0,15%. Рекомендация: зафиксировать срок оплаты.",
            duplicate_prev=True,
        ),
        previous=previous,
    )
    assert "no_duplicate_previous" in failed


def test_an_informal_address_fails_c11() -> None:
    failed = _failed("d25", 1, _record(answer_text="Рад, что тебе понравилось."))
    assert "formal_address" in failed


def test_an_invented_file_name_fails_c7() -> None:
    failed = _failed(
        "d13",
        1,
        _record(
            answer_text="| Признак | Черновик | Договор_15_2026.docx |\n|---|---|---|\n| Срок | 1 | 2 |\n",
            invented_files=["Договор_15_2026.docx"],
        ),
    )
    assert "only_real_file_names" in failed


def test_a_raw_citation_marker_fails_c13() -> None:
    failed = _failed(
        "d4",
        1,
        _record(answer_text="Это договор поставки между «Гаммой» и «Дельтой» [1].", raw_markers=["[1]"]),
    )
    assert "no_raw_citation_markers" in failed


def test_a_review_card_without_a_side_effect_fails_c12() -> None:
    failed = _failed(
        "d4",
        1,
        _record(answer_text="Это договор поставки между «Гаммой» и «Дельтой».", review_cards=1),
    )
    assert "no_review_card_without_side_effect" in failed


def test_a_write_without_a_review_card_fails_c12() -> None:
    failed = _failed("d56", 1, _record(answer_text="Документ зарегистрирован."))
    assert "answers_current_message" in failed


def test_attach_advice_on_an_expired_token_fails_c10() -> None:
    dialog = dialog_by_key("d22")
    record = _record(
        answer_text="Не удалось получить данные из СЭД. Приложите файл со списком документов.",
        advises_attach_file=True,
    )
    failed = {check.name for check in grade_turn(dialog, 1, record, sed_mode="expired").failed}
    assert "no_attach_advice_on_sed_failure" in failed


def test_an_internal_id_in_the_answer_fails() -> None:
    failed = _failed(
        "d24",
        1,
        _record(
            answer_text="Найден сотрудник 6f1d2c3a-8b7e-4a55-9d10-2f3a4b5c6d7e.",
            tools=["search_employees"],
            entity_cards=1,
        ),
    )
    assert "no_internal_ids" in failed


# --- freeze ------------------------------------------------------------------


def _frozen() -> dict[str, str]:
    body = HASH_FILE.read_text(encoding="utf-8")
    pairs: dict[str, str] = {}
    for line in body.splitlines():
        match = re.match(r"^([0-9a-f]{64})\s+(\S+)$", line.strip())
        if match is not None:
            pairs[match.group(2).replace("\\", "/")] = match.group(1)
    return pairs


def test_grader_and_dataset_match_the_frozen_sha256() -> None:
    """P9 phase 0: the D criteria are frozen before the first product fix.

    A drift means a criterion changed after a measurement was seen. To change it on
    purpose: write the reason in ``docs/agent_d_grader.sha256`` and update the hash.
    """
    frozen = _frozen()
    assert frozen, f"missing freeze pairs in {HASH_FILE}"
    for path in (DATASET_PATH, GRADER_PATH):
        key = path.relative_to(ROOT).as_posix()
        assert key in frozen, f"{key} is not pinned in {HASH_FILE.name}"
        actual = sha256_canonical_file(path)
        assert actual == frozen[key], (
            f"{key} changed since the freeze: recorded {frozen[key]}, actual {actual}. "
            "Either revert the criterion or update docs/agent_d_grader.sha256 with the reason."
        )


def test_freeze_file_documents_the_update_policy() -> None:
    body = HASH_FILE.read_text(encoding="utf-8")
    assert "Update it ONLY" in body
    assert "agent_p9/dataset.py" in body
    assert "agent_p9/grader.py" in body
