# scripts/scenario_ports.py

"""LLM wrappers that belong to the scenario runner and nowhere else.

Two wrappers, two jobs:

* :class:`TimedLLMPort` — pure measurement (role, latency, first stream delta). No
  behaviour change: the same call, the same model, the same result.
* :class:`FaultLLMPort` — deliberate breakage (timeout / 5xx / invalid JSON / canned
  answer) so a red repro can be reproduced on demand.

The quarantine is the point of this module. Fault injection is exactly the kind of
switch that ends up enabled in production by a stray import, so it is guarded twice:

1. it lives outside ``src/palatium_ai`` (the product tree) — a contract test asserts no
   product module imports it;
2. its constructor refuses to build unless ``PALATIUM_SCENARIO_FAULTS=1`` is set *and*
   the caller passed ``allow_injection=True``. That variable exists in no env template,
   so a production process that somehow imported the class still cannot arm it.

Nothing here reads, writes or logs a secret: the wrapped port owns credentials.
"""

from __future__ import annotations

import os
import time

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from palatium_ai.domain.llm.models import LLMCompletion, LLMStreamDelta, LLMUsage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping
    from typing import Any

    from pydantic import BaseModel

    from palatium_ai.domain.llm.controls import ReasoningEffort, TextVerbosity
    from palatium_ai.domain.llm.models import ChatMessage, LLMResponseFormat
    from palatium_ai.domain.ports.llm import LLMPort

__all__ = [
    "FAULTS_ENV",
    "CallLedger",
    "CallRecord",
    "CallSummary",
    "FaultInjectionRefusedError",
    "FaultKind",
    "FaultLLMPort",
    "FaultRule",
    "TimedLLMPort",
]

#: Opt-in switch for fault injection. Deliberately absent from every env template.
FAULTS_ENV = "PALATIUM_SCENARIO_FAULTS"

FaultKind = Literal["timeout", "http_500", "invalid_json", "canned"]


class FaultInjectionRefusedError(RuntimeError):
    """Raised when something outside the scenario runner tries to arm fault injection."""


@dataclass(frozen=True, slots=True)
class FaultRule:
    """One scripted fault for one agent role (``'*'`` matches every role)."""

    role: str
    kind: FaultKind
    #: How many calls are broken before the port goes back to the real model.
    times: int = 1
    #: Answer for ``kind="canned"``. Ignored for the failure kinds.
    payload: str = ""

    def __post_init__(self) -> None:
        """Validate the rule after construction."""
        if not self.role.strip():
            msg = "FaultRule.role must not be blank ('*' matches every role)"
            raise ValueError(msg)
        if self.times < 1:
            msg = "FaultRule.times must be >= 1"
            raise ValueError(msg)
        if self.kind == "canned" and not self.payload.strip():
            msg = 'FaultRule(kind="canned") requires a non-empty payload'
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One model call as the runner saw it (no prompt, no answer — counts only)."""

    role: str
    model: str
    streaming: bool
    duration_ms: int
    ok: bool
    error: str = ""
    first_delta_ms: int | None = None


@dataclass(frozen=True, slots=True)
class CallSummary:
    """Aggregate of the ledger, shaped for the scenario report."""

    calls: int
    failed: int
    by_role: dict[str, int]
    ms_by_role: dict[str, int]


@dataclass
class CallLedger:
    """Collects call records for one scenario run."""

    records: list[CallRecord] = field(default_factory=list)

    def record(self, item: CallRecord) -> None:
        self.records.append(item)

    def summary(self) -> CallSummary:
        by_role: dict[str, int] = {}
        ms_by_role: dict[str, int] = {}
        for item in self.records:
            by_role[item.role] = by_role.get(item.role, 0) + 1
            ms_by_role[item.role] = ms_by_role.get(item.role, 0) + item.duration_ms
        return CallSummary(
            calls=len(self.records),
            failed=sum(1 for item in self.records if not item.ok),
            by_role=by_role,
            ms_by_role=ms_by_role,
        )


class TimedLLMPort:
    """``LLMPort`` proxy that records latency per call; never changes the answer."""

    def __init__(self, inner: LLMPort, ledger: CallLedger, *, role: str) -> None:
        self._inner = inner
        self._ledger = ledger
        self._role = role

    @property
    def inner(self) -> LLMPort:
        """The wrapped adapter (the runner needs it to read ``resolved_model``)."""
        return self._inner

    @property
    def resolved_model(self) -> str:
        """Model the wrapped adapter will request by default."""
        return self._inner.resolved_model

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> LLMCompletion:
        started = time.perf_counter()
        try:
            completion = await self._inner.generate(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
            )
        except Exception as exc:
            self._record(model=model, started=started, ok=False, error=type(exc).__name__)
            raise
        self._record(model=model or completion.model, started=started, ok=True)
        return completion

    async def generate_stream(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        started = time.perf_counter()
        first_delta_ms: int | None = None
        try:
            async for delta in self._inner.generate_stream(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
            ):
                if first_delta_ms is None:
                    first_delta_ms = _elapsed_ms(started)
                yield delta
        except Exception as exc:
            self._record(
                model=model,
                started=started,
                ok=False,
                error=type(exc).__name__,
                streaming=True,
                first_delta_ms=first_delta_ms,
            )
            raise
        self._record(model=model, started=started, ok=True, streaming=True, first_delta_ms=first_delta_ms)

    def _record(
        self,
        *,
        model: str | None,
        started: float,
        ok: bool,
        error: str = "",
        streaming: bool = False,
        first_delta_ms: int | None = None,
    ) -> None:
        self._ledger.record(
            CallRecord(
                role=self._role,
                model=(model or self.resolved_model or "unknown").strip(),
                streaming=streaming,
                duration_ms=_elapsed_ms(started),
                ok=ok,
                error=error,
                first_delta_ms=first_delta_ms,
            ),
        )


class FaultLLMPort:
    """``LLMPort`` proxy that burns a scripted number of calls per role.

    The failure kinds raise — they do not sleep. A real 30 s provider timeout would make
    a red-repro suite unusable; what the product must survive is the *shape* of the
    failure (exception at the boundary), not the wall clock of it.
    """

    def __init__(
        self,
        inner: LLMPort,
        rules: tuple[FaultRule, ...],
        *,
        role: str,
        allow_injection: bool = False,
    ) -> None:
        self._assert_allowed(allow_injection)
        self._inner = inner
        self._rules = rules
        self._role = role
        self._spent: dict[int, int] = {}

    @staticmethod
    def _assert_allowed(allow_injection: bool) -> None:
        if not allow_injection or os.environ.get(FAULTS_ENV) != "1":
            msg = (
                "FaultLLMPort is a scenario-runner tool: it refuses to build outside the runner "
                f"(pass allow_injection=True and set {FAULTS_ENV}=1). A production process must "
                "never be able to inject LLM faults."
            )
            raise FaultInjectionRefusedError(msg)

    @property
    def resolved_model(self) -> str:
        """Model the wrapped adapter will request when no fault is armed."""
        return self._inner.resolved_model

    def _next_rule(self, role: str) -> FaultRule | None:
        for index, rule in enumerate(self._rules):
            if rule.role not in {role, "*"}:
                continue
            spent = self._spent.get(index, 0)
            if spent >= rule.times:
                continue
            self._spent[index] = spent + 1
            return rule
        return None

    @staticmethod
    def _raise_for(rule: FaultRule) -> None:
        if rule.kind == "timeout":
            msg = f"scenario fault: simulated provider timeout ({rule.role})"
            raise TimeoutError(msg)
        if rule.kind == "http_500":
            msg = f"scenario fault: simulated provider 500 ({rule.role})"
            raise RuntimeError(msg)
        if rule.kind == "invalid_json":
            msg = f"scenario fault: simulated malformed structured output ({rule.role})"
            raise ValueError(msg)

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> LLMCompletion:
        rule = self._next_rule(self._role)
        if rule is not None:
            if rule.kind == "canned":
                return LLMCompletion(content=rule.payload, model="scenario-canned", usage=LLMUsage())
            self._raise_for(rule)
        return await self._inner.generate(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )

    async def generate_stream(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        rule = self._next_rule(self._role)
        if rule is not None:
            if rule.kind == "canned":
                yield LLMStreamDelta(content=rule.payload, finish_reason="stop")
                return
            self._raise_for(rule)
        async for delta in self._inner.generate_stream(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        ):
            yield delta


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
