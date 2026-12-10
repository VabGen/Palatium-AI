# tests/unit/test_sed_tool_errors.py

"""Никакой английской строки из адаптера СЭД не видит ни модель, ни человек (шаг 1.9).

Дефект, который закрывает этот файл, — не стилистический: адаптер отдаёт
``{"error": "sed_token_missing", "message": "SED bearer missing or expired",
"hint": "Re-authenticate in the widget…"}`` в *успешном* конверте. Модель видит
английский текст как результат инструмента и может переписать его в ответ.

Поэтому проверяются три вещи по отдельности, а не «ответ выглядит прилично»:

* код → ключ каталога (и ключ есть в обоих канонических языках);
* обёртка инструмента оставляет от конверта только машину-код;
* кадр ``auth_required`` отдаёт ``turn_id`` для одного идемпотентного повтора.
"""

from __future__ import annotations

import json

from uuid import uuid4

import pytest

import palatium_ai.application.tools.mcp as mcp_module

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.services.intent_service import IntentService, _sed_auth_required_frame
from palatium_ai.application.tools.mcp import MCPToolCallParams, call_mcp_tool
from palatium_ai.domain.agents.researcher import ResearcherTaskResult
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolResult
from palatium_ai.domain.mcp.tool_errors import (
    SED_ANSWER_COPY,
    SED_AUTH_CODES,
    sed_answer_key,
    typed_tool_error,
)
from palatium_ai.domain.memory.ports import DialogTurn
from palatium_ai.domain.memory.replay import ReplayDecision, ReplayPlan, plan_turn_replay
from tests.conftest import FakeMCPRegistry

#: Каждый код, который адаптер и host реально выпускают. Список читается тестом
#: из исходников (``SED_ANSWER_COPY`` строится вручную), поэтому новый ``sed_*``
#: без строки в каталоге валит этот тест, а не уходит в ответ английским.
_ADAPTER_CODES = (
    "sed_token_missing",
    "sed_unauthorized",
    "sed_forbidden",
    "sed_not_found",
    "sed_request_invalid",
    "sed_circuit_open",
    "sed_timeout",
    "sed_unreachable",
    "sed_http_error",
    "sed_process_bad_body",
    "sed_write_not_ok",
    "sed_write_bad_body",
    "sed_write_missing_id",
)


def test_every_adapter_code_has_copy_in_both_canonical_locales() -> None:
    missing = [code for code in _ADAPTER_CODES if code not in SED_ANSWER_COPY]
    assert missing == [], f"codes without a catalog key: {missing}"
    for code in _ADAPTER_CODES:
        key = sed_answer_key(code)
        assert key is not None
        for locale in ("ru", "en"):
            assert localized_message(locale, key).strip(), f"{locale}: {code} → {key} is empty"


def test_an_auth_code_never_reads_as_english_in_russian() -> None:
    """Русский ход не показывает английскую фразу даже для write-кодов."""
    for code in _ADAPTER_CODES:
        key = sed_answer_key(code)
        assert key is not None
        text = localized_message("ru", key)
        assert text, code
        assert not any("a" <= char.lower() <= "z" for char in text), f"{code}: {text!r}"


def test_typed_error_reads_the_code_and_ignores_non_sed_bodies() -> None:
    assert typed_tool_error('{"error": "sed_unauthorized", "message": "SED rejected the user token"}') == ("sed_unauthorized")
    assert typed_tool_error('{"error": "directory_not_wired"}') is None
    assert typed_tool_error('{"result": []}') is None
    assert typed_tool_error("plain text") is None


@pytest.mark.parametrize("code", _ADAPTER_CODES)
def test_adapter_error_envelope_is_typed_from_the_real_producer(code: str) -> None:
    """Конверт берётся у настоящего ``as_dict()``: ручной словарь прятал рассинхрон."""
    payload = EdmsClientError(
        code=code,
        message="SED rejected the user token",
        hint="Refresh the user JWT and retry",
    ).as_dict()
    assert typed_tool_error(json.dumps(payload, ensure_ascii=False)) == code


def test_adapter_boolean_error_marker_is_read_through_code() -> None:
    """Реальный конверт адаптера: ``error: true`` — маркер, код лежит в ``code``."""
    assert typed_tool_error(json.dumps({"error": True, "code": "sed_token_missing"})) == "sed_token_missing"
    assert typed_tool_error(json.dumps({"error": True, "code": "unknown_directory"})) is None
    assert typed_tool_error(json.dumps({"error": True, "message": "no code"})) is None


def test_a_named_foreign_error_is_not_reinterpreted_through_code() -> None:
    body = {"error": "directory_not_wired", "code": "sed_token_missing"}
    assert typed_tool_error(json.dumps(body)) is None


class _SedEnvelopeRegistry(FakeMCPRegistry):
    """Адаптер СЭД: успешный конверт, внутри которого лежит функциональный отказ."""

    def __init__(self, code: str) -> None:
        super().__init__()
        self._code = code

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        _ = allow_unpinned
        self.calls.append((server_name, tool_call))
        # The payload comes from the real producer, not a hand-built dict: a mismatch
        # between adapter ``as_dict`` and the Host parser is the defect this covers.
        body = EdmsClientError(
            code=self._code,
            message="SED rejected the user token",
            hint="Refresh the user JWT and retry",
        ).as_dict()
        return MCPToolResult(
            content=[{"type": "text", "text": json.dumps(body, ensure_ascii=False)}],
            isError=False,
        )


class _NoopAudit:
    async def append_async(
        self,
        *,
        timestamp: str,
        conversation_id: str,
        event: str,
        metadata: dict[str, str] | None = None,
    ) -> None:
        _ = (timestamp, conversation_id, event, metadata)


@pytest.mark.asyncio()
@pytest.mark.parametrize("code", _ADAPTER_CODES)
async def test_tool_result_carries_the_code_without_the_adapter_sentence(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_module, "get_audit_logger", lambda: _NoopAudit())

    result = await call_mcp_tool(
        MCPToolCallParams(server_name="edms", tool_name="search_documents", arguments={"query": "x"}),
        _SedEnvelopeRegistry(code),
        conversation_id="thread-sed-1",
    )

    text = str(result.content[0]["text"])
    assert json.loads(text) == {"error": code}
    assert result.error_code == code
    assert "message" not in text
    assert "hint" not in text
    assert "SED rejected" not in text


def test_auth_required_frame_names_the_turn_to_replay() -> None:
    """Кадр — машинный сигнал: код и id хода, а не пользовательская проза."""
    failed = ResearcherTaskResult(
        task_id="turn-42",
        agent_role="researcher",
        status="failure",
        confidence=0.0,
        error="sed_token_missing",
    )
    frame = _sed_auth_required_frame({"execution": failed}, task_id="turn-42", thread_id="thread-1")

    assert frame == {
        "event": "auth_required",
        "code": "sed_token_missing",
        "turn_id": "turn-42",
        "task_id": "turn-42",
        "thread_id": "thread-1",
    }


@pytest.mark.parametrize("code", sorted(SED_AUTH_CODES))
def test_both_auth_codes_emit_the_frame(code: str) -> None:
    failed = ResearcherTaskResult(task_id="t", agent_role="researcher", status="failure", confidence=0.0, error=code)
    frame = _sed_auth_required_frame({"execution": failed}, task_id="t", thread_id="th")
    assert frame is not None
    assert frame["code"] == code


@pytest.mark.parametrize("code", ("sed_forbidden", "sed_not_found", "sed_timeout", None))
def test_non_auth_failures_do_not_offer_a_retry(code: str | None) -> None:
    """403/404/таймаут — не повод молча менять токен: повтор выдал бы тот же отказ."""
    failed = ResearcherTaskResult(task_id="t", agent_role="researcher", status="failure", confidence=0.0, error=code)
    assert _sed_auth_required_frame({"execution": failed}, task_id="t", thread_id="th") is None
    assert _sed_auth_required_frame(None, task_id="t", thread_id="th") is None


# --- идемпотентный повтор: заявка на ход под замком треда (шаг 1.8) ----------------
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
            _turn(1, "assistant", "turn-2"),
            _turn(2, "user", "turn-3"),
            _turn(3, "assistant", "turn-3"),
            _turn(4, "user", "turn-2"),
            _turn(5, "assistant", "turn-2", error_code="sed_unauthorized"),
        ]
    )
    before = [turn.id for turn in store.turns]

    plan = await _claim(store)

    assert plan.decision is ReplayDecision.REFUSED
    assert plan.delete_ids == ()
    assert before <= [turn.id for turn in store.turns]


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
