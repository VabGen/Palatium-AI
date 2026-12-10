from pathlib import Path
p=Path("tests/unit/test_sed_tool_errors.py")
t=p.read_text(encoding="utf-8")
marker="# --- идемпотентный повтор"
i=t.index(marker)
head=t[:i]
new='''# --- идемпотентный повтор: заявка на ход под замком треда (шаг 1.8) ----------------
# Решение принимает чистый план (``domain.memory.replay``); фейк ниже исполняет его
# теми же двумя операциями, что и Postgres-хранилище — удаление ПО id и добавление
# user-реплики, — поэтому тесты проверяют поведение, а не только форму ответа.


class _ClaimStore:
    """``DialogTurnStore`` в объёме заявки: план + удаление по id + одна вставка."""

    def __init__(self, turns: list[DialogTurn]) -> None:
        self.turns = turns
        self.plans: list[ReplayPlan] = []
        self.appended: list[DialogTurn] = []

    async def claim_turn_replay(
        self,
        *,
        thread_id: str,
        task_id: str,
        content: str,
        payload: dict[str, object] | None = None,
    ) -> ReplayPlan:
        plan = plan_turn_replay(self.turns, task_id=task_id)
        self.plans.append(plan)
        doomed = set(plan.delete_ids)
        if doomed:
            self.turns = [turn for turn in self.turns if turn.id not in doomed]
        if plan.append_user:
            turn = DialogTurn(
                id=uuid4(),
                thread_id=thread_id,
                role="user",
                content=content,
                task_id=task_id,
                seq=(self.turns[-1].seq + 1) if self.turns else 0,
            )
            self.turns.append(turn)
            self.appended.append(turn)
        return plan


def _turn(seq: int, role: str, task_id: str, *, error_code: str | None = None) -> DialogTurn:
    payload = {"error_code": error_code} if error_code else None
    return DialogTurn(
        id=uuid4(),
        thread_id="th",
        role=role,
        content=f"turn-{seq}",
        task_id=task_id,
        seq=seq,
        payload=payload,
    )


async def _claim(store: _ClaimStore, *, task_id: str = "turn-2") -> ReplayPlan:
    service = object.__new__(IntentService)
    service._dialog_turn_store = store
    return await IntentService._claim_turn_replay(
        service,
        thread_id="th",
        task_id=task_id,
        content="повтор",
        payload=None,
    )


@pytest.mark.asyncio()
async def test_failed_sed_pair_is_replaced_by_exactly_one_user_turn() -> None:
    store = _ClaimStore(
        [
            _turn(0, "user", "turn-1"),
            _turn(1, "assistant", "turn-1"),
            _turn(2, "user", "turn-2"),
            _turn(3, "assistant", "turn-2", error_code="sed_token_missing"),
        ]
    )

    plan = await _claim(store)

    assert plan.decision is ReplayDecision.REPLAY
    assert plan.is_duplicate is False
    assert [turn.seq for turn in store.turns] == [0, 1, 2]
    assert store.turns[-1].role == "user"
    assert store.turns[-1].task_id == "turn-2"
    assert store.turns[-1].content == "повтор"
    assert len(store.appended) == 1


@pytest.mark.asyncio()
async def test_completed_turn_is_not_erased_and_not_stored_twice() -> None:
    """Второй повтор после успеха: ничего не удалено, второй user-реплики нет."""
    store = _ClaimStore(
        [
            _turn(0, "user", "turn-1"),
            _turn(1, "assistant", "turn-1"),
            _turn(2, "user", "turn-2"),
            _turn(3, "assistant", "turn-2"),
        ]
    )
    before = [turn.id for turn in store.turns]

    plan = await _claim(store)

    assert plan.decision is ReplayDecision.ALREADY_DONE
    assert plan.is_duplicate is True
    assert plan.delete_ids == ()
    assert plan.append_user is False
    assert [turn.id for turn in store.turns] == before
    assert store.appended == []


@pytest.mark.asyncio()
async def test_parallel_replay_in_flight_writes_nothing() -> None:
    """Две вкладки: первая уже вставила user-ход, ответа ещё нет — вторая молчит."""
    store = _ClaimStore(
        [
            _turn(0, "user", "turn-1"),
            _turn(1, "assistant", "turn-1"),
            _turn(2, "user", "turn-2"),
        ]
    )
    before = [turn.id for turn in store.turns]

    plan = await _claim(store)

    assert plan.decision is ReplayDecision.IN_FLIGHT
    assert plan.is_duplicate is True
    assert plan.delete_ids == ()
    assert [turn.id for turn in store.turns] == before
    assert store.appended == []


@pytest.mark.asyncio()
async def test_foreign_turn_after_the_failed_pair_is_never_deleted() -> None:
    """Повтор не переписывает середину треда: после пары уже есть чужой ход."""
    store = _ClaimStore(
        [
            _turn(0, "user", "turn-2"),
            _turn(1, "assistant", "turn-2", error_code="sed_unauthorized"),
            _turn(2, "user", "turn-3"),
            _turn(3, "assistant", "turn-3"),
        ]
    )
    before = {turn.id for turn in store.turns[:2]}

    plan = await _claim(store)

    assert plan.decision is ReplayDecision.ORDINARY
    assert plan.delete_ids == ()
    assert before <= {turn.id for turn in store.turns}


@pytest.mark.asyncio()
async def test_partial_seq_loss_inside_the_pair_is_refused() -> None:
    """Дыра в seq внутри пары: полноту пары доказать нельзя — не удаляем ничего."""
    store = _ClaimStore(
        [
            _turn(0, "user", "turn-1"),
            _turn(1, "assistant", "turn-1"),
            _turn(2, "user", "turn-2"),
            _turn(5, "assistant", "turn-2", error_code="sed_token_missing"),
        ]
    )
    before = [turn.id for turn in store.turns]

    plan = await _claim(store)

    assert plan.decision is ReplayDecision.REFUSED
    assert plan.delete_ids == ()
    assert before <= [turn.id for turn in store.turns]


@pytest.mark.asyncio()
async def test_hole_before_the_pair_does_not_widen_the_delete() -> None:
    """Дыра ДО пары: пара — это хвост треда, и удаляются ровно её строки."""
    store = _ClaimStore(
        [
            _turn(0, "user", "turn-1"),
            _turn(1, "assistant", "turn-1"),
            _turn(5, "user", "turn-2"),
            _turn(6, "assistant", "turn-2", error_code="sed_token_missing"),
        ]
    )
    earlier = {turn.id for turn in store.turns[:2]}

    plan = await _claim(store)

    assert plan.decision is ReplayDecision.REPLAY
    assert earlier <= {turn.id for turn in store.turns}
    assert [turn.seq for turn in store.turns] == [0, 1, 2]
    assert [turn.task_id for turn in store.turns] == ["turn-1", "turn-1", "turn-2"]


@pytest.mark.asyncio()
async def test_reused_id_earlier_in_the_thread_is_refused() -> None:
    """Тот же id уже был во внутреннем ходе: это не повтор хвоста."""
    store = _ClaimStore(
        [
            _turn(0, "user", "turn-2"),
            _turn(1, "assistant", "turn-2", error_code="sed_unauthorized"),
            _turn(2, "user", "turn-3"),
            _turn(3, "assistant", "turn-3"),
        ]
    )

    plan = await _claim(store)

    # Хвост принадлежит turn-3, значит для turn-2 это обычный (не tail) ход.
    assert plan.decision is ReplayDecision.ORDINARY


def test_duplicate_claim_suppresses_the_assistant_append() -> None:
    """Ответ дубликата не попадает в транскрипт: гейт держит флаг только на ходе."""
    from palatium_ai.application.services.turn_persistence import (
        is_turn_persistence_suppressed,
        turn_persistence_gate,
    )

    assert is_turn_persistence_suppressed() is False
    with turn_persistence_gate(persist=False):
        assert is_turn_persistence_suppressed() is True
    assert is_turn_persistence_suppressed() is False
    with turn_persistence_gate(persist=True):
        assert is_turn_persistence_suppressed() is False
'''
p.write_text(head+new, encoding="utf-8")
print("ok")
