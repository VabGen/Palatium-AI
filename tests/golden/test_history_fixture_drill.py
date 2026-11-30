"""Golden: весь путь санации на операторской фикстуре, без прода (SPEC-003 §11 Q1).

Фикстура ``tests/golden/fixtures/history_thread_b6d3498e.json`` — тред ``b6d3498e`` с
текстами владельца. На ней проверяется то, что нельзя проверить рассуждением:

* записи реестра — ``fixture_verified`` и **никогда** ``prod_ratified``;
* пара удаляется целиком (вопрос + ответ), маркер — блоком, факт — строкой;
* после ``apply`` I4/I5 зелёные, а ``sessions.context`` (там ``TurnState``) не изменился;
* бэкап восстанавливает тред байт-в-байт;
* повторный прогон не находит плана (идемпотентность).

Прод-проход это не заменяет: ``prod_ratified`` появляется только после read-only прохода
по прод-базе, и фикстура такого состояния выдать не может.
"""

from __future__ import annotations

import json

from pathlib import Path

import pytest

from palatium_ai.application.services.history_sanitation import HistorySanitationService
from palatium_ai.domain.policies.history_sanitation import (
    SanitationRegistry,
    observe_registry,
)
from palatium_ai.infrastructure.memory.history_fixture import (
    FixtureHistoryStore,
    HistoryFixture,
    load_history_fixture,
)
from palatium_ai.infrastructure.memory.sanitation_backup import (
    read_sanitation_backup,
    restore_thread_from_backup,
    write_sanitation_backup,
)

_ROOT = Path(__file__).resolve().parents[2]
_FIXTURE = _ROOT / "tests" / "golden" / "fixtures" / "history_thread_b6d3498e.json"
_REGISTRY = _ROOT / "scripts" / "history_sanitation_registry.json"


def _registry() -> SanitationRegistry:
    return SanitationRegistry.model_validate_json(_REGISTRY.read_text(encoding="utf-8"))


def _fixture() -> HistoryFixture:
    return load_history_fixture(_FIXTURE)


def test_fixture_provenance_is_complete_and_self_referencing() -> None:
    """Каждая реплика называет свой ``turn_id`` и источник; иначе это пересказ, а не факт."""
    fixture = _fixture()

    assert fixture.thread_id == "b6d3498e"
    assert fixture.provenance.strip()
    for turn in fixture.turns:
        assert turn.provenance.turn_id == str(turn.turn_id)
        assert turn.provenance.source.strip()


def test_fixture_ratification_is_fixture_verified_never_prod() -> None:
    fixture = _fixture()

    verifications = observe_registry(_registry(), fixture.to_turns(), source="fixtures")

    assert [item.state for item in verifications] == ["fixture_verified"] * len(verifications)
    assert all(item.db_rows == 0 and item.fixture_rows == 1 for item in verifications)
    assert all(item.state != "prod_ratified" for item in verifications)


@pytest.mark.asyncio()
async def test_drill_deletes_pairs_and_a_block_and_keeps_the_real_dialogue(tmp_path: Path) -> None:
    fixture = _fixture()
    store = FixtureHistoryStore(fixture)
    service = HistorySanitationService(store=store, registry=_registry())
    before_context = await store.read_session_context(thread_id=fixture.thread_id)

    scan = await service.scan(thread_ids=(fixture.thread_id,))
    plans = scan.plans
    assert scan.clean is False
    assert len(plans) == 1
    assert [removal.turn.seq for removal in plans[0].removals] == [0, 1, 2, 3, 4, 5]
    assert plans[0].by_reason() == {"service_marker": 1, "fact_as_user": 1, "test_prompt": 4}

    ratification = service.ratify_turns(fixture.to_turns(), source="fixtures")
    dry_run = service.summarize(plans, scan=scan, ratification=ratification)
    files = write_sanitation_backup(
        plans,
        backup_dir=tmp_path,
        registry_path=_FIXTURE,
        snapshots={fixture.thread_id: await store.list_turns(thread_id=fixture.thread_id)},
    )
    backup = read_sanitation_backup(files[0])

    report = await service.apply(
        plans,
        ratification=ratification,
        expected_registry_sha256=dry_run.registry_sha256 or "",
        scan=scan,
        backups={backup.thread_id: backup},
    )

    assert report.is_complete() is True
    assert report.threads[0].deleted_count == 6
    assert report.threads[0].violations == ()
    remaining = await store.list_turns(thread_id=fixture.thread_id)
    # Живая пара «вопрос → ответ» осталась: ответа без вопроса нет (I5).
    assert [(turn.seq, turn.role) for turn in remaining] == [(6, "user"), (7, "assistant")]
    # TurnState живёт в sessions.context: удаление реплик его не тронуло.
    assert await store.read_session_context(thread_id=fixture.thread_id) == before_context


@pytest.mark.asyncio()
async def test_drill_backup_restores_the_thread_byte_for_byte(tmp_path: Path) -> None:
    fixture = _fixture()
    store = FixtureHistoryStore(fixture)
    service = HistorySanitationService(store=store, registry=_registry())
    original = await store.list_turns(thread_id=fixture.thread_id)

    plans = await service.plan(thread_ids=(fixture.thread_id,))
    files = write_sanitation_backup(
        plans,
        backup_dir=tmp_path,
        registry_path=_FIXTURE,
        snapshots={fixture.thread_id: original},
    )
    backup = read_sanitation_backup(files[0])
    await service.apply(
        plans,
        ratification=service.ratify_turns(fixture.to_turns(), source="fixtures"),
        expected_registry_sha256=service.scope_digest(plans),
        backups={backup.thread_id: backup},
    )

    result = await restore_thread_from_backup(store, backup, dry_run=False)

    assert result.verified is True
    restored = await store.list_turns(thread_id=fixture.thread_id)
    assert restored == original  # id, seq, роль, текст, payload — всё совпало


@pytest.mark.asyncio()
async def test_drill_is_idempotent(tmp_path: Path) -> None:
    fixture = _fixture()
    store = FixtureHistoryStore(fixture)
    service = HistorySanitationService(store=store, registry=_registry())
    ratification = service.ratify_turns(fixture.to_turns(), source="fixtures")

    plans = await service.plan(thread_ids=(fixture.thread_id,))
    await service.apply(
        plans,
        ratification=ratification,
        expected_registry_sha256=service.scope_digest(plans),
    )
    second_scan = await service.scan(thread_ids=(fixture.thread_id,))
    second = await service.apply(
        second_scan.plans,
        ratification=ratification,
        expected_registry_sha256=service.scope_digest(second_scan.plans),
    )

    assert second_scan.plans == ()
    assert second.removed_count == 0
    assert second.is_complete() is True


def test_a_changed_char_in_the_source_is_drift_not_a_silent_match(tmp_path: Path) -> None:
    """Источник разошёлся с реестром ⇒ ``drift_detected``; байтовое совпадение не «исправляется»."""
    raw = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    raw["turns"][1]["content"] = raw["turns"][1]["content"] + " "
    drifted = HistoryFixture.model_validate(raw)

    verifications = observe_registry(_registry(), drifted.to_turns(), source="fixtures")

    states = [item.state for item in verifications]

    # Разошлась ровно одна запись; две другие остаются подтверждёнными фикстурой.
    assert states == ["fixture_verified", "drift_detected", "fixture_verified"]
