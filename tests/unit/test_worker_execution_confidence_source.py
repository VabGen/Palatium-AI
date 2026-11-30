# tests/unit/test_worker_execution_confidence_source.py

"""F2 (H0, 22.11): занятое покрытие печаталось как уверенность модели.

Дефект, который закрывает этот контракт. В окне 21.11 три из трёх измеренных успехов
прочитали 6/21, 8/21 и 8/21 фрагментов, но строка `agent.worker.execution` несла
`confidence=0.9` и `confidence_source="llm_self_report"` — то есть число, которое модель
сказала о себе, стояло там, где уже есть детерминированный замер покрытия. Читатель лога
видел «уверенный полный ответ» над ответом по трети файла.

SPEC-001 §5 требует обратного: `confidence` берётся **из `Coverage.confidence(weights)`**
с `confidence_source="coverage"`. Два числа не должны подменять друг друга, поэтому
самооценка модели уезжает в отдельное поле `llm_confidence` (тот же приём, что C5:
`requested_*` рядом с `applied_*`), а не выбрасывается.

Почему спай логгера, а не ``structlog.testing.capture_logs()``: глобальная конфигурация
structlog задаётся другими модулями (уровень фильтра), и в полном прогоне событие просто
не доходит до процессоров. Здесь проверяется **содержимое строки**, а не путь до транспорта,
поэтому подмена логгера модуля — более узкий и детерминированный инструмент.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration import nodes
from palatium_ai.application.orchestration.policy import shipped_policy
from palatium_ai.domain.agents.contracts import TaskResult
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.researcher import ResearcherTaskResult

_QUOTE = "Договор вступает в силу с момента подписания обеими сторонами."
_CLAIM = "Договор вступает в силу с момента подписания."


class _SpyLogger:
    """Собирает ``(event, fields)`` — ровно то, что уходит в строку лога."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def execution_line(self) -> dict[str, Any]:
        for event, fields in self.events:
            if event == "agent.worker.execution":
                return fields
        raise AssertionError(f"no agent.worker.execution row: {[event for event, _ in self.events]}")


@pytest.fixture()
def spy(monkeypatch: pytest.MonkeyPatch) -> _SpyLogger:
    logger = _SpyLogger()
    monkeypatch.setattr(nodes, "logger", logger)
    return logger


def _measured(units_read: int, units_total: int) -> WorkerResult:
    finding = Finding(
        claim=_CLAIM,
        kind="fact",
        evidence=(Evidence(attachment_id=uuid4(), quote=_QUOTE),),
    )
    return WorkerResult(
        status="success",
        findings=(finding,),
        coverage=Coverage(
            unit_kind="paragraph",
            units_total=units_total,
            units_read=units_read,
            findings_total=1,
            findings_with_evidence=1,
            requirements_total=0,
            requirements_met=0,
        ),
    )


def _result(*, measured: WorkerResult | None, confidence: float) -> ResearcherTaskResult:
    return ResearcherTaskResult(
        task_id="task-f2",
        agent_role="researcher",
        status="success",
        confidence=confidence,
        requires_review=False,
        worker_result=measured,
    )


def test_the_logged_confidence_is_the_measured_coverage_not_the_self_report(spy: _SpyLogger) -> None:
    measured = _measured(units_read=6, units_total=21)

    nodes._record_worker_execution(_result(measured=measured, confidence=0.9))

    line = spy.execution_line()
    expected = measured.coverage.confidence(shipped_policy().confidence)
    assert line["confidence"] == expected
    assert line["confidence_source"] == "coverage"
    # Самооценка не выброшена: иначе читатель лога потерял бы вторую сторону сравнения.
    assert line["llm_confidence"] == 0.9


def test_a_full_read_logs_one_hundred_percent_coverage(spy: _SpyLogger) -> None:
    """Обратный случай: замер не должен занижать — 21/21 даёт 1.0, а не самооценку."""
    measured = _measured(units_read=21, units_total=21)

    nodes._record_worker_execution(_result(measured=measured, confidence=0.4))

    line = spy.execution_line()
    assert line["confidence"] == 1.0
    assert line["confidence_source"] == "coverage"
    assert line["llm_confidence"] == 0.4, "низкая самооценка не подменяет замер"


def test_an_unmeasured_turn_keeps_the_self_report_and_says_so(spy: _SpyLogger) -> None:
    """Нет замера — нет подмены: поле остаётся самооценкой с прежним именем источника."""
    nodes._record_worker_execution(_result(measured=None, confidence=0.9))

    line = spy.execution_line()
    assert line["confidence"] == 0.9
    assert line["confidence_source"] == "llm_self_report"
    assert "llm_confidence" not in line, "одно число не печатается дважды под разными именами"


def test_the_result_type_without_a_measured_record_is_not_logged_at_all(spy: _SpyLogger) -> None:
    """Строка принадлежит researcher-результату: чужой TaskResult не порождает лог."""
    nodes._record_worker_execution(
        TaskResult(
            task_id="task-other",
            agent_role="critic",
            status="success",
            confidence=1.0,
            requires_review=False,
        )
    )

    assert spy.events == []
