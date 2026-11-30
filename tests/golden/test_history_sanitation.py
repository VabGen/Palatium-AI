"""Golden: санация треда — dry-run не меняет, apply удаляет адресно (SPEC-003 §8).

Фикстура — один реальный по форме тред: приветствие, факт, записанный как слова пользователя,
тестовая фикстура в проде, ответ на неё, HITL-протокол в отдельной реплике ассистента и
настоящий запрос. Прогон dry-run обязан показать removals по трём причинам и не тронуть ни
строки; прогон apply — записать бэкап с полной строкой **до** удаления и удалить ровно эти
реплики, а не диапазон.

Отчёт проверяется отдельно: в нём не должно быть текста реплик — только измерения.

Три контракта, ради которых файл существует:

* пара удаляется целиком (вопрос + следующий ответ), иначе в треде остаётся ответ без вопроса;
* после ``DELETE`` проверяются I4/I5, и нарушение возвращает строки (``rolled_back``), а не
  оставляет тред сломанным;
* повторный ``apply`` идемпотентен: второй прогон не находит плана и ничего не удаляет.
"""

from __future__ import annotations

import json

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from palatium_ai.application.services.history_sanitation import (
    HistorySanitationService,
    ThreadSanitationPlan,
)
from palatium_ai.domain.memory.ports import ThreadDeletion, ThreadPage
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn
from palatium_ai.domain.policies.history_sanitation import SanitationRegistry, sha256_text
from palatium_ai.infrastructure.memory.sanitation_backup import (
    read_sanitation_backup,
    restore_thread_from_backup,
    write_sanitation_backup,
)

_TEST_PROMPT = "Проанализируй рынок электромобилей и сделай вывод по трём сегментам"
_FACT_AS_USER = "User prefers to be addressed as Gennady"
_HITL = "<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>"
_REAL_ASK = "сделай полный разбор файла заявка"

#: Порядок реплик фикстуры: (роль, текст). Индекс — он же ``seq`` и основа id.
_FIXTURE: tuple[tuple[DialogRole, str], ...] = (
    ("user", "Привет"),
    ("assistant", "Здравствуйте. Чем помочь?"),
    ("user", _FACT_AS_USER),
    ("user", _TEST_PROMPT),
    ("assistant", "Вот разбор рынка."),
    ("assistant", _HITL),
    ("user", _REAL_ASK),
)


class _FakeStore:
    """Порт санации: страницы тредов, все реплики, адресное удаление, вставка, счёт строк."""

    #: Drill-хранилище: сервис требует ``fixture_verified`` и не принимает ``prod_ratified``.
    is_production = False

    def __init__(self, turns: dict[str, tuple[DialogTurn, ...]], *, delete_extra: bool = False) -> None:
        self._turns = dict(turns)
        self.deleted_batches: list[tuple[str, tuple[UUID, ...]]] = []
        self.inserted_batches: list[tuple[str, tuple[UUID, ...]]] = []
        self._delete_extra = delete_extra
        self._context: dict[str, dict[str, object]] = {}

    async def read_session_context(self, *, thread_id: str) -> dict[str, object] | None:
        return self._context.get(thread_id)

    async def list_thread_ids(self, *, limit: int, cursor: str | None = None) -> ThreadPage:
        ids = tuple(self._turns)
        start = (
            0
            if cursor is None
            else next(
                (index + 1 for index, thread_id in enumerate(ids) if thread_id == cursor),
                len(ids),
            )
        )
        page = ids[start : start + limit]
        has_more = start + len(page) < len(ids)
        return ThreadPage(thread_ids=page, next_cursor=page[-1] if has_more and page else None)

    async def list_turns(self, *, thread_id: str) -> tuple[DialogTurn, ...]:
        return self._turns.get(thread_id, ())

    async def delete_turns(self, *, thread_id: str, turn_ids: Sequence[UUID]) -> ThreadDeletion:
        self.deleted_batches.append((thread_id, tuple(turn_ids)))
        doomed = set(turn_ids)
        if self._delete_extra and self._turns.get(thread_id):
            doomed.add(next(turn.id for turn in self._turns[thread_id] if turn.id not in doomed))
        self._turns[thread_id] = tuple(turn for turn in self._turns.get(thread_id, ()) if turn.id not in doomed)
        return ThreadDeletion(thread_id=thread_id, deleted_count=len(turn_ids), remaining=self._turns[thread_id])

    async def insert_turns(self, *, thread_id: str, turns: Sequence[DialogTurn]) -> int:
        present = {turn.id for turn in self._turns.get(thread_id, ())}
        added = tuple(turn for turn in turns if turn.id is not None and turn.id not in present)
        self.inserted_batches.append((thread_id, tuple(turn.id for turn in added if turn.id is not None)))
        self._turns[thread_id] = tuple(sorted((*self._turns.get(thread_id, ()), *added), key=lambda item: item.seq))
        return len(added)

    async def count_exact_content(self, *, content: str) -> int:
        return sum(1 for turns in self._turns.values() for turn in turns if turn.content == content)


def _turn_id(index: int) -> UUID:
    return UUID(int=index + 1)


def _thread(thread_id: str = "thread-gold") -> tuple[DialogTurn, ...]:
    return tuple(
        DialogTurn(
            id=_turn_id(index),
            thread_id=thread_id,
            role=role,
            content=content,
            payload={"attachment_ids": [str(_turn_id(index))]},
            task_id="task-gold",
            seq=index,
            created_at=datetime(2026, 11, 19, tzinfo=UTC),
        )
        for index, (role, content) in enumerate(_FIXTURE)
    )


def _template() -> dict[str, object]:
    return {
        "match_kind": "exact",
        "reason": "test_prompt",
        "why_not_pattern": "фикстура уникальна целиком; по словам режется живой запрос",
        "source": "tests/golden/test_history_sanitation.py",
        "added": "2026-11-20",
    }


def _registry() -> SanitationRegistry:
    fact = {
        **_template(),
        "string": _FACT_AS_USER,
        "sha256": sha256_text(_FACT_AS_USER),
        "reason": "fact_as_user",
        "unit": "line",
    }
    prompt = {**_template(), "string": _TEST_PROMPT, "sha256": sha256_text(_TEST_PROMPT), "unit": "pair"}
    return SanitationRegistry.model_validate({"entries": [fact, prompt]})


async def _apply(
    service: HistorySanitationService,
    store: _FakeStore,
    plans: Sequence[ThreadSanitationPlan],
    *,
    backups=None,
):
    """Применить с честной ратификацией источника: drill доказывает, что фикстура = фикстура."""
    turns = tuple(turn for turns in store._turns.values() for turn in turns)
    ratification = service.ratify_turns(turns, source="fixtures")
    return await service.apply(
        plans,
        ratification=ratification,
        expected_registry_sha256=service.scope_digest(plans),
        backups=backups,
    )


@pytest.mark.asyncio()
async def test_dry_run_reports_three_reasons_and_changes_nothing() -> None:
    store = _FakeStore({"thread-gold": _thread()})
    service = HistorySanitationService(store=store, registry=_registry())

    plans = await service.plan(thread_ids=("thread-gold",))
    report = service.summarize(plans)

    assert report.dry_run is True
    assert report.threads_scanned == 1
    assert report.removed_count == 4
    assert report.by_reason == {"service_marker": 1, "fact_as_user": 1, "test_prompt": 2}
    assert report.threads[0].deleted_count is None
    assert store.deleted_batches == []
    assert len(await store.list_turns(thread_id="thread-gold")) == 7


@pytest.mark.asyncio()
async def test_report_keeps_measurements_only_and_no_transcript_text() -> None:
    store = _FakeStore({"thread-gold": _thread()})
    service = HistorySanitationService(store=store, registry=_registry())

    report = service.summarize(await service.plan(thread_ids=("thread-gold",)))
    rendered = json.dumps(report.model_dump(mode="json"), ensure_ascii=False)

    for forbidden in (_REAL_ASK, _TEST_PROMPT, _FACT_AS_USER, _HITL):
        assert forbidden not in rendered


@pytest.mark.asyncio()
async def test_apply_backs_up_full_rows_then_deletes_exactly_planned_turns(tmp_path: Path) -> None:
    store = _FakeStore({"thread-gold": _thread()})
    service = HistorySanitationService(store=store, registry=_registry())
    plans = await service.plan(thread_ids=("thread-gold",))

    files = write_sanitation_backup(
        plans,
        backup_dir=tmp_path,
        registry_path=Path("scripts/history_sanitation_registry.json"),
        now=datetime(2026, 11, 19, 1, 2, 3, tzinfo=UTC),
    )
    backup = read_sanitation_backup(files[0])
    report = await _apply(service, store, plans, backups={backup.thread_id: backup})

    assert [turn.reason for turn in backup.turns] == [
        "fact_as_user",
        "test_prompt",
        "test_prompt",
        "service_marker",
    ]
    assert [turn.unit for turn in backup.turns] == ["line", "pair", "pair", "block"]
    assert backup.turns[1].content == _TEST_PROMPT  # бэкап хранит текст целиком
    assert backup.turns[0].payload is not None  # и вложения, иначе restore теряет I6
    assert backup.turns[0].task_id == "task-gold"

    assert report.dry_run is False
    assert report.removed_count == 4
    assert report.threads[0].deleted_count == 4
    assert report.threads[0].rolled_back is False
    assert report.is_complete() is True
    # Адресно: ровно реплики seq 2, 3, 4, 5, а не диапазон «всё после второй».
    assert store.deleted_batches == [("thread-gold", (_turn_id(2), _turn_id(3), _turn_id(4), _turn_id(5)))]
    kept = [turn.content for turn in await store.list_turns(thread_id="thread-gold")]
    assert kept == ["Привет", "Здравствуйте. Чем помочь?", _REAL_ASK]


@pytest.mark.asyncio()
async def test_apply_inserts_a_lone_user_fact_without_touching_the_answer() -> None:
    """``line``: удаляется только реплика факта; ответ ассистента — его ответ, не объект санации."""
    store = _FakeStore({"thread-gold": _thread()[:3]})
    service = HistorySanitationService(store=store, registry=_registry())

    plans = await service.plan(thread_ids=("thread-gold",))
    await _apply(service, store, plans)

    kept = [turn.content for turn in await store.list_turns(thread_id="thread-gold")]
    assert kept == ["Привет", "Здравствуйте. Чем помочь?"]


@pytest.mark.asyncio()
async def test_apply_rolls_back_the_thread_when_a_delete_touches_the_wrong_row() -> None:
    """Проверка I4/I5 — не лог: при лишнем удалении строки возвращаются, тред не изменён."""
    store = _FakeStore({"thread-gold": _thread()}, delete_extra=True)
    service = HistorySanitationService(store=store, registry=_registry())
    plans = await service.plan(thread_ids=("thread-gold",))

    report = await _apply(service, store, plans)

    assert report.threads[0].rolled_back is True
    assert report.threads[0].deleted_count == 0
    assert report.threads[0].violations
    assert report.is_complete() is False
    assert len(await store.list_turns(thread_id="thread-gold")) == 7
    assert store.inserted_batches, "rollback must re-insert the planned rows"


@pytest.mark.asyncio()
async def test_apply_is_idempotent() -> None:
    store = _FakeStore({"thread-gold": _thread()})
    service = HistorySanitationService(store=store, registry=_registry())

    first = await _apply(service, store, await service.plan(thread_ids=("thread-gold",)))
    second_scan = await service.scan(thread_ids=("thread-gold",))
    second = await _apply(service, store, second_scan.plans)

    assert first.threads[0].deleted_count == 4
    assert second.removed_count == 0
    assert second.threads == ()
    assert len(store.deleted_batches) == 1


@pytest.mark.asyncio()
async def test_apply_refuses_turn_without_id_before_any_delete() -> None:
    """Реплику без id нельзя ни забэкапить, ни удалить адресно — прогон обязан встать.

    Гейт остаётся в планировании: такой тред попадает в ``suspects`` с причиной
    ``turn_without_id``, план по нему не строится, ``apply`` не получает работы и ничего
    не удаляет. Тихая пропущенная реплика была бы «удалили, что смогли».
    """
    orphan = DialogTurn(thread_id="thread-gold", role="user", content=_FACT_AS_USER, seq=0)
    store = _FakeStore({"thread-gold": (orphan,)})
    service = HistorySanitationService(store=store, registry=_registry())

    scan = await service.scan(thread_ids=("thread-gold",))

    assert scan.plans == ()
    assert [item.blocked.reason for item in scan.suspects] == ["turn_without_id"]
    assert scan.clean is False
    await _apply(service, store, scan.plans)
    assert store.deleted_batches == []


@pytest.mark.asyncio()
async def test_clean_thread_has_empty_plan() -> None:
    clean = tuple(turn for turn in _thread() if turn.content in {"Привет", _REAL_ASK})
    store = _FakeStore({"thread-clean": clean})
    service = HistorySanitationService(store=store, registry=_registry())

    plans = await service.plan(thread_ids=("thread-clean",))

    assert plans == ()


def test_empty_plan_writes_no_backup(tmp_path: Path) -> None:
    backup_dir = tmp_path / "history-backup"

    written = write_sanitation_backup((), backup_dir=backup_dir, registry_path=Path("registry.json"))

    assert written == ()
    assert not backup_dir.exists()


@pytest.mark.asyncio()
async def test_backup_file_keeps_the_full_thread_snapshot_not_only_the_plan(tmp_path: Path) -> None:
    """Откат идёт из снимка: строка, которую DELETE задел вне плана, иначе не вернётся."""
    store = _FakeStore({"thread-gold": _thread()})
    service = HistorySanitationService(store=store, registry=_registry())
    plans = await service.plan(thread_ids=("thread-gold",))
    original = await store.list_turns(thread_id="thread-gold")

    files = write_sanitation_backup(
        plans,
        backup_dir=tmp_path,
        registry_path=Path("registry.json"),
        snapshots={"thread-gold": original},
    )
    backup = read_sanitation_backup(files[0])

    assert len(backup.turns) == 4
    assert len(backup.snapshot) == len(original) == 7
    assert {turn.id for turn in backup.snapshot} == {turn.id for turn in original}
    assert [turn.seq for turn in backup.restore_turns()] == list(range(7))
    # payload едет в снимке: без него восстановление потеряло бы вложения (I6).
    assert all(turn.payload is not None for turn in backup.restore_turns())


@pytest.mark.asyncio()
async def test_explicit_thread_ids_take_priority_and_do_not_double_count() -> None:
    store = _FakeStore({"thread-gold": _thread(), "thread-b": ()})
    service = HistorySanitationService(store=store, registry=_registry())

    plans = await service.plan(thread_ids=("thread-gold", "thread-gold", "thread-b"))

    assert [plan.thread_id for plan in plans] == ["thread-gold"]
    assert isinstance(plans[0], ThreadSanitationPlan)


@pytest.mark.asyncio()
async def test_restore_from_backup_returns_the_thread_byte_for_byte(tmp_path: Path) -> None:
    """Restore-drill: без доказанного восстановления «бэкап есть» ничего не значит."""
    store = _FakeStore({"thread-gold": _thread()})
    service = HistorySanitationService(store=store, registry=_registry())
    plans = await service.plan(thread_ids=("thread-gold",))
    original = await store.list_turns(thread_id="thread-gold")

    files = write_sanitation_backup(plans, backup_dir=tmp_path, registry_path=Path("registry.json"))
    backup = read_sanitation_backup(files[0])
    await _apply(service, store, plans, backups={backup.thread_id: backup})
    result = await restore_thread_from_backup(store, backup, dry_run=False)

    assert result.verified is True
    assert result.restored_count == 4
    assert await store.list_turns(thread_id="thread-gold") == original


@pytest.mark.asyncio()
async def test_a_truncated_scan_is_reported_and_blocks_the_gate() -> None:
    store = _FakeStore({f"t{index}": _thread(f"t{index}") for index in range(3)})
    service = HistorySanitationService(store=store, registry=_registry())

    scan = await service.scan(limit_threads=2)

    assert scan.threads_seen == 2
    assert scan.truncated is True
    assert scan.next_cursor is not None
    assert scan.clean is False

    resumed = await service.scan(limit_threads=2, cursor=scan.next_cursor)

    assert resumed.threads_seen == 1
    assert resumed.next_cursor is None
    assert resumed.truncated is False


@pytest.mark.asyncio()
async def test_all_threads_walks_every_page_until_the_cursor_is_exhausted() -> None:
    store = _FakeStore({f"t{index:03d}": _thread(f"t{index:03d}") for index in range(250)})
    service = HistorySanitationService(store=store, registry=_registry())

    scan = await service.scan(all_threads=True)

    assert scan.threads_seen == 250
    assert scan.truncated is False
    assert scan.next_cursor is None
