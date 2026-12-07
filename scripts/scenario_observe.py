# scripts/scenario_observe.py

"""Observation for one scenario turn: what the user saw, and where the time went.

Three sources, each owning one fact and never re-deriving another's:

* the SSE stream — the text the user will read and the first-frame latency (TTFT),
  measured from ``TurnSseBridge.started_at`` exactly like ``palatium_sse_ttft_seconds``;
* ``agent.turn.hops`` (structlog JSONL, the same event ops reads) — node durations,
  external I/O, LLM call count and cost per turn;
* the checkpointed graph state — the classifier's label and the budget axis, which are
  facts about the route and are not recoverable from the answer text.

The parser is deliberately strict: a non-JSON log line is reported as a configuration
error instead of silently producing zeros. A metric of 0 ms that means "we could not read
the log" is worse than a failed run.
"""

from __future__ import annotations

import json
import logging
import time

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

from palatium_ai.application.orchestration.run_config import build_graph_run_config
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge, get_turn_sse_bridge
from palatium_ai.domain.content import ContentDocument

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from langgraph.graph.state import CompiledStateGraph

    from palatium_ai.application.orchestration.state import AgentGraphState
    from palatium_ai.application.services.intent_service import IntentService
    from palatium_ai.domain.policies.types import ComposerMode

__all__ = [
    "HOP_EVENT",
    "AnswerEvents",
    "FixtureBaseline",
    "HopLogCapture",
    "HopSample",
    "TurnObservation",
    "TurnStateView",
    "load_fixture_baseline",
    "read_turn_state",
    "run_turn",
]

#: The one log event the runner parses. Same name the dashboards use.
HOP_EVENT = "agent.turn.hops"

#: Frames that put readable prose in front of the user (TTFT is the first of these).
ANSWER_EVENTS: frozenset[str] = frozenset({"answer_delta", "text_delta", "block_delta"})


@dataclass(frozen=True, slots=True)
class AnswerEvents:
    """Event names the observation loop reacts to (injectable so a test can pin them)."""

    answer: frozenset[str] = ANSWER_EVENTS
    lead: str = "lead"
    result: str = "result"
    error: str = "error"


@dataclass(frozen=True, slots=True)
class HopSample:
    """One parsed ``agent.turn.hops`` record."""

    task_id: str
    hop_ms: dict[str, int]
    total_ms: int
    agent_ms: int
    io_ms: int
    count: int
    slowest_node: str | None
    slowest_ms: int
    budget_ms: int
    budget_exceeded: bool
    llm_calls: int
    llm_calls_successful: int
    token_total: int
    cost_usd_total: float


@dataclass(frozen=True, slots=True)
class TurnStateView:
    """The route facts the answer text cannot tell us."""

    kind: str | None
    continuation_kind: str | None
    requires_review: bool
    budget_exhausted: str | None
    #: Server-assigned thread fact: ``opening`` = this turn is the thread's first answer,
    #: ``prior`` = the assistant already answered here. Read from the checkpoint, never
    #: inferred from the answer text.
    phatic_opening: str | None = None


@dataclass(slots=True)
class TurnObservation:
    """Everything the report and the checks need about one turn."""

    scenario_id: str
    turn_index: int
    task_id: str
    thread_id: str
    user_text: str
    answer_text: str
    output: ContentDocument | None
    status: str
    confidence: float
    requires_review: bool
    state: TurnStateView
    hops: HopSample | None
    ttft_lead_ms: int | None = None
    ttft_answer_ms: int | None = None
    wall_ms: int = 0
    event_counts: dict[str, int] = field(default_factory=dict)
    error: str = ""

    @property
    def locale(self) -> str:
        return self.output.locale if self.output is not None else ""

    @property
    def chars(self) -> int:
        return len(self.answer_text)

    @property
    def block_count(self) -> int:
        return len(self.output.blocks) if self.output is not None else 0

    @property
    def citation_count(self) -> int:
        if self.output is None:
            return 0
        return len(self.output.meta.citations)

    def whitelisted(self) -> dict[str, object]:
        """The only shape that may reach ``turns.jsonl``: counts and ids, never replica text."""
        hops = self.hops
        return {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "scenario_id": self.scenario_id,
            "turn": self.turn_index,
            "task_id": self.task_id,
            "thread_id": self.thread_id,
            "kind": self.state.kind,
            "continuation_kind": self.state.continuation_kind,
            "phatic_opening": self.state.phatic_opening,
            "budget_exhausted": self.state.budget_exhausted,
            "status": self.status,
            "confidence": round(self.confidence, 4),
            "requires_review": self.requires_review,
            "locale": self.locale,
            "chars": self.chars,
            "blocks": self.block_count,
            "citations": self.citation_count,
            "hop_total_ms": hops.total_ms if hops else None,
            "hop_agent_ms": hops.agent_ms if hops else None,
            "hop_io_ms": hops.io_ms if hops else None,
            "hop_count": hops.count if hops else None,
            "hop_slowest_node": hops.slowest_node if hops else None,
            "hop_slowest_ms": hops.slowest_ms if hops else None,
            "hop_budget_ms": hops.budget_ms if hops else None,
            "hop_budget_exceeded": hops.budget_exceeded if hops else None,
            "llm_calls": hops.llm_calls if hops else None,
            "llm_calls_successful": hops.llm_calls_successful if hops else None,
            "token_total": hops.token_total if hops else None,
            "cost_usd_total": hops.cost_usd_total if hops else None,
            "ttft_lead_ms": self.ttft_lead_ms,
            "ttft_answer_ms": self.ttft_answer_ms,
            "wall_ms": self.wall_ms,
            "error": self.error,
        }


class HopLogCapture(logging.Handler):
    """Collects ``agent.turn.hops`` records from the product logging chain.

    Attached to the root logger *after* ``setup_logging`` so the rendered record is the
    same JSON ops ships; a parser would otherwise have to duplicate the processor chain.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self._by_task: dict[str, HopSample] = {}
        self._non_json_lines = 0
        self._parsed_lines = 0

    def emit(self, record: logging.LogRecord) -> None:
        payload = self._payload(record)
        if payload is None:
            return
        if payload.get("event") != HOP_EVENT:
            return
        sample = _sample_from_payload(payload)
        if sample is not None:
            self._by_task[sample.task_id] = sample

    def _payload(self, record: logging.LogRecord) -> dict[str, Any] | None:
        raw = record.msg
        if isinstance(raw, dict):
            return cast("dict[str, Any]", raw)
        try:
            text = record.getMessage()
        except TypeError, ValueError:
            return None
        if not text.lstrip().startswith("{"):
            self._non_json_lines += 1
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            self._non_json_lines += 1
            return None
        self._parsed_lines += 1
        return parsed if isinstance(parsed, dict) else None

    def require_json_logs(self) -> None:
        """Refuse to report zeros when the log chain is not JSON (fail-closed)."""
        if self._non_json_lines and not self._parsed_lines:
            msg = (
                "hop log lines are not JSON: set LOG_JSON=1 (or LOG_JSON_LOGS=true) so "
                "agent.turn.hops can be parsed; refusing to report zero latencies"
            )
            raise RuntimeError(msg)

    def for_task(self, task_id: str) -> HopSample | None:
        return self._by_task.get(task_id)


def _int(payload: Mapping[str, Any], key: str, default: int = 0) -> int:
    value = payload.get(key, default)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return default


def _float(payload: Mapping[str, Any], key: str, default: float = 0.0) -> float:
    value = payload.get(key, default)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return default


def _sample_from_payload(payload: Mapping[str, Any]) -> HopSample | None:
    task_id = str(payload.get("task_id") or "").strip()
    if not task_id:
        return None
    raw_hop_ms = payload.get("hop_ms")
    hop_ms: dict[str, int] = {}
    if isinstance(raw_hop_ms, dict):
        hop_ms = {
            str(node): int(ms) for node, ms in raw_hop_ms.items() if isinstance(ms, (int, float)) and not isinstance(ms, bool)
        }
    slowest_node = payload.get("hop_slowest_node")
    return HopSample(
        task_id=task_id,
        hop_ms=hop_ms,
        total_ms=_int(payload, "hop_total_ms"),
        agent_ms=_int(payload, "hop_agent_ms"),
        io_ms=_int(payload, "hop_io_ms"),
        count=_int(payload, "hop_count"),
        slowest_node=str(slowest_node) if slowest_node else None,
        slowest_ms=_int(payload, "hop_slowest_ms"),
        budget_ms=_int(payload, "hop_budget_ms"),
        budget_exceeded=bool(payload.get("hop_budget_exceeded", False)),
        llm_calls=_int(payload, "llm_calls"),
        llm_calls_successful=_int(payload, "llm_calls_successful"),
        token_total=_int(payload, "token_total"),
        cost_usd_total=_float(payload, "cost_usd_total"),
    )


def _as_mapping(value: object) -> Mapping[str, Any]:
    return cast("Mapping[str, Any]", value) if isinstance(value, dict) else {}


def _field(value: object, name: str) -> Any:
    """Read one attribute from a checkpoint value that may be a dict *or* a revived model.

    ``JsonPlusSerializer`` with the checkpoint allowlist restores ``IntentTaskResult`` as a
    pydantic instance, not a dict, so a dict-only reader silently reports ``kind=None``
    for every turn — and a ``None`` kind cannot be matched against the baseline ceilings.
    """
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def read_turn_state(values: Mapping[str, Any]) -> TurnStateView:
    """Project the route facts out of the checkpointed state (read-only)."""
    classification = values.get("classification")
    output = _field(classification, "output")
    kind = _field(output, "task_kind")
    continuation = _field(output, "continuation_kind")
    requires_review = _field(classification, "requires_review")
    budget = values.get("budget_exhausted")
    phatic = values.get("phatic_opening")
    return TurnStateView(
        kind=str(kind) if kind else None,
        continuation_kind=str(continuation) if continuation else None,
        requires_review=bool(requires_review) if requires_review is not None else False,
        budget_exhausted=str(budget) if budget else None,
        phatic_opening=str(phatic) if phatic else None,
    )


async def read_state(
    graph: CompiledStateGraph[AgentGraphState],
    *,
    thread_id: str,
    task_id: str,
) -> dict[str, Any]:
    """Checkpointed state of one turn (``{}`` when the turn wrote nothing)."""
    snapshot = await graph.aget_state(build_graph_run_config(thread_id=thread_id, task_id=task_id))
    return dict(snapshot.values) if snapshot is not None else {}


def _document_of(result: Mapping[str, Any]) -> ContentDocument | None:
    raw = result.get("output")
    if not isinstance(raw, dict):
        return None
    try:
        return ContentDocument.model_validate(raw)
    except Exception:  # noqa: BLE001  # an unreadable document is a finding, not a crash
        return None


def _bridge_elapsed_ms(bridge: TurnSseBridge | None, fallback_start: float) -> int:
    start = bridge.started_at if bridge is not None else fallback_start
    return max(0, int((time.perf_counter() - start) * 1000))


async def run_turn(
    service: IntentService,
    *,
    text: str,
    thread_id: str,
    task_id: str,
    user_id: str | None,
    org_id: str | None,
    capture: HopLogCapture,
    events: AnswerEvents | None = None,
    scenario_id: str = "",
    turn_index: int = 1,
    attachment_ids: Sequence[UUID] | None = None,
    composer_mode: ComposerMode | None = None,
) -> TurnObservation:
    """Run one turn through the production SSE path and measure it.

    ``composer_mode`` is the only source/routing hint the client actually sends
    (``web/src/api/client.ts``); a harness state that claims the UI "selected a
    source" must go through this parameter, not around it.
    """
    resolved_events = events or AnswerEvents()
    fallback_start = time.perf_counter()
    first_lead_ms: int | None = None
    first_answer_ms: int | None = None
    counts: dict[str, int] = {}
    result_payload: dict[str, Any] = {}
    error_text = ""

    async for event in service.process_stream(
        text,
        thread_id,
        task_id=task_id,
        user_id=user_id,
        org_id=org_id,
        attachment_ids=attachment_ids,
        composer_mode=composer_mode,
    ):
        name = str(event.get("event") or "")
        counts[name] = counts.get(name, 0) + 1
        bridge = get_turn_sse_bridge()
        if name == resolved_events.lead and first_lead_ms is None:
            first_lead_ms = _bridge_elapsed_ms(bridge, fallback_start)
        elif name in resolved_events.answer and first_answer_ms is None:
            first_answer_ms = _bridge_elapsed_ms(bridge, fallback_start)
        elif name == resolved_events.error:
            error_text = str(event.get("message") or "")
        elif name == resolved_events.result:
            raw_result = event.get("result")
            result_payload = dict(raw_result) if isinstance(raw_result, dict) else {}

    wall_ms = max(0, int((time.perf_counter() - fallback_start) * 1000))
    capture.require_json_logs()

    document = _document_of(result_payload)
    confidence_raw = result_payload.get("confidence", 0.0)
    confidence = float(confidence_raw) if isinstance(confidence_raw, (int, float)) else 0.0
    status = str(result_payload.get("status") or ("error" if error_text else "unknown"))
    requires_review = bool(result_payload.get("requires_review", False))

    return TurnObservation(
        scenario_id=scenario_id,
        turn_index=turn_index,
        task_id=task_id,
        thread_id=thread_id,
        user_text=text,
        answer_text=document.plain_text() if document is not None else "",
        output=document,
        status=status,
        confidence=confidence,
        requires_review=requires_review,
        state=TurnStateView(kind=None, continuation_kind=None, requires_review=False, budget_exhausted=None),
        hops=capture.for_task(task_id),
        ttft_lead_ms=first_lead_ms,
        ttft_answer_ms=first_answer_ms,
        wall_ms=wall_ms,
        event_counts=counts,
        error=error_text,
    )


@dataclass(frozen=True, slots=True)
class FixtureCeiling:
    """One row of ``meta.ceilings`` from the 2026-11-18 baseline."""

    kind: str
    max_llm_calls: int
    latency_budget_ms: int
    max_cost_usd: float


@dataclass(frozen=True, slots=True)
class FixtureCase:
    """One observed baseline row (pre-fix numbers, kept as the reference point)."""

    case_id: str
    observed_kind: str
    ms: int
    calls: int
    usd: float


@dataclass(frozen=True, slots=True)
class FixtureBaseline:
    """The golden baseline file, loaded once per run."""

    source: str
    date: str
    ceilings: dict[str, FixtureCeiling]
    cases: tuple[FixtureCase, ...]

    def ceiling_for(self, kind: str | None) -> FixtureCeiling | None:
        return self.ceilings.get(kind) if kind else None

    def baseline_ms(self, kind: str | None) -> int | None:
        """Median observed latency of the baseline rows for this kind (None if absent)."""
        if not kind:
            return None
        values = sorted(case.ms for case in self.cases if case.observed_kind == kind)
        if not values:
            return None
        return values[len(values) // 2]

    def baseline_calls(self, kind: str | None) -> int | None:
        if not kind:
            return None
        values = sorted(case.calls for case in self.cases if case.observed_kind == kind)
        if not values:
            return None
        return values[len(values) // 2]


def load_fixture_baseline(path: Path) -> FixtureBaseline:
    """Read ``tests/golden/fixtures/turn_hops_2026-11-18.json`` into typed rows."""
    data = json.loads(path.read_text(encoding="utf-8"))
    meta = _as_mapping(data.get("meta"))
    raw_ceilings = _as_mapping(meta.get("ceilings"))
    ceilings: dict[str, FixtureCeiling] = {}
    for kind, row in raw_ceilings.items():
        mapping = _as_mapping(row)
        ceilings[str(kind)] = FixtureCeiling(
            kind=str(kind),
            max_llm_calls=_int(mapping, "max_llm_calls"),
            latency_budget_ms=_int(mapping, "latency_budget_ms"),
            max_cost_usd=_float(mapping, "max_cost_usd"),
        )
    raw_cases = data.get("cases")
    cases: list[FixtureCase] = []
    if isinstance(raw_cases, list):
        for item in raw_cases:
            mapping = _as_mapping(item)
            cases.append(
                FixtureCase(
                    case_id=str(mapping.get("case_id") or ""),
                    observed_kind=str(mapping.get("observed_kind") or ""),
                    ms=_int(mapping, "ms"),
                    calls=_int(mapping, "calls"),
                    usd=_float(mapping, "usd"),
                ),
            )
    return FixtureBaseline(
        source=str(meta.get("source") or ""),
        date=str(meta.get("date") or ""),
        ceilings=ceilings,
        cases=tuple(cases),
    )
