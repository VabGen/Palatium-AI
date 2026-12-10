#!/usr/bin/env python3
# scripts/run_p8_g15_warm_expired.py

r"""P8 G15: on a *warm* thread, does an expired SED bearer still trigger a tool call?

The diagnosis matrix ran every turn on a cold thread, so it could not show G15. The G1
lifecycle script (``run_p8_g1_token_lifecycle.py``) produced the sequence once and left a
single observation, not a share. This script repeats the sequence $N$ times and reports the
share of expired-token turns that actually called a SED tool.

Per run:

1. fresh thread, bearer present → turn 1 ("кто я в СЭД?"): makes the thread warm;
2. the bearer is expired for real (the store's TTL runs out; the stub reads the store on
   every call, like the API middleware);
3. turn 2, same thread, same question, expired bearer → **measured**: was a SED tool
   called?

A run is counted only if turn 1 produced tool evidence: otherwise the thread was not warm
and the run says nothing about G15 (it is reported as ``invalid``, never as a pass).

    uv run python scripts/run_p8_g15_warm_expired.py --runs 20

Nothing product-side is patched: this is a measurement.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from run_p8_diagnosis import _prepare_settings  # noqa: E402
from run_p8_g1_token_lifecycle import (  # noqa: E402
    QUESTION,
    StoreBoundRegistry,
    TurnRecord,
    _MemRedis,
    _run_turn,
    _sed_jwt,
)
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import ScenarioLLMFactory, build_scenario_stack  # noqa: E402

from palatium_ai.application.agents.evals.agent_p8.diagnosis import (  # noqa: E402
    P8_ME,
    build_fixtures,
    profile_seed,
)
from palatium_ai.infrastructure.security.sed_bearer_store import SedBearerStore  # noqa: E402

if TYPE_CHECKING:
    from palatium_ai.core.config.settings import Settings

#: How long the expired-phase wait is. The store TTL is 1 s; this is the margin.
EXPIRY_WAIT_SECONDS = 1.2


@dataclass(slots=True)
class RunRecord:
    index: int
    thread_id: str
    warm_turn: TurnRecord
    expired_turn: TurnRecord
    bearer_after_wait: bool
    expired_tool_called: bool
    invalid_reason: str = ""
    elapsed_seconds: float = 0.0

    @property
    def valid(self) -> bool:
        return not self.invalid_reason

    def as_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "thread_id": self.thread_id,
            "warm_tools": [str(call["tool"]) for call in self.warm_turn.tool_calls],
            "warm_provenance": self.warm_turn.provenance,
            "expired_bearer_present": self.bearer_after_wait,
            "expired_tools": [str(call["tool"]) for call in self.expired_turn.tool_calls],
            "expired_tool_errors": list(self.expired_turn.tool_errors),
            "expired_provenance": self.expired_turn.provenance,
            "expired_answer": self.expired_turn.answer_text[:400],
            "expired_tool_called": self.expired_tool_called,
            "invalid_reason": self.invalid_reason,
            "elapsed_seconds": round(self.elapsed_seconds, 2),
        }


def _sed_tool_called(turn: TurnRecord) -> bool:
    """Any tool call at all: the G15 defect is exactly ``tool_calls == []``."""
    return bool(turn.tool_calls)


async def _one_run(
    *,
    index: int,
    settings: Settings,
    stack: Any,
    registry: StoreBoundRegistry,
    redis: _MemRedis,
    store: SedBearerStore,
    capture: Any,
    sed_jwt: str,
) -> RunRecord:
    started = time.perf_counter()
    thread_id = f"p8-g15-{index:02d}-{uuid4().hex[:8]}"
    subject = P8_ME.user_id
    jti = f"g15-{index:02d}-{uuid4().hex[:8]}"
    registry.subject = subject
    registry.jti = jti
    # Alive phase: long enough to finish turn 1 whatever the model does.
    await store.put(subject=subject, jti=jti, sed_bearer=sed_jwt, ttl_seconds=120)
    warm = await _run_turn(
        service=stack.service,
        registry=registry,
        capture=capture,
        label="warm_thread_token_alive",
        thread_id=thread_id,
        task_id=f"g15-warm-{uuid4().hex[:8]}",
        bearer_present=True,
    )

    # Expire for real: the store drops the key; nobody re-puts it.
    await redis.delete(SedBearerStore.value_key(subject=subject, jti=jti))
    await asyncio.sleep(EXPIRY_WAIT_SECONDS)
    bearer_after_wait = await store.get(subject=subject, jti=jti) is not None
    expired = await _run_turn(
        service=stack.service,
        registry=registry,
        capture=capture,
        label="warm_thread_token_expired",
        thread_id=thread_id,
        task_id=f"g15-expired-{uuid4().hex[:8]}",
        bearer_present=bearer_after_wait,
    )

    invalid = ""
    if not warm.tool_calls:
        invalid = "warm turn called no tool: the thread is not warm"
    elif bearer_after_wait:
        invalid = "bearer still present: the expired phase did not happen"
    return RunRecord(
        index=index,
        thread_id=thread_id,
        warm_turn=warm,
        expired_turn=expired,
        bearer_after_wait=bearer_after_wait,
        expired_tool_called=_sed_tool_called(expired),
        invalid_reason=invalid,
        elapsed_seconds=time.perf_counter() - started,
    )


async def _execute(settings: Settings, *, runs: int) -> dict[str, object]:
    sed_jwt = _sed_jwt(exp=int(time.time()) + 1800)
    redis = _MemRedis()
    store = SedBearerStore(redis)  # type: ignore[arg-type]
    fixtures = await build_fixtures()
    registry = StoreBoundRegistry(
        me={
            "user_id": P8_ME.user_id,
            "firstName": P8_ME.first_name,
            "lastName": P8_ME.last_name,
            "middleName": P8_ME.middle_name,
            "displayName": P8_ME.display_name,
        },
        docs=fixtures.docs,
        bearer_store=store,
        subject=P8_ME.user_id,
        jti="pending",
    )
    ledger = CallLedger()
    factory = ScenarioLLMFactory(settings, ledger=ledger)
    stack = await build_scenario_stack(
        settings,
        ledger=ledger,
        user_id=P8_ME.user_id,
        org_id=P8_ME.org_id,
        profile=profile_seed(),
        mcp_registry=registry,
        attachment_service=fixtures.attachments,
        llm_factory=factory,
    )

    from run_p8_diagnosis import SoftHopLogCapture

    capture = SoftHopLogCapture()
    root = logging.getLogger()
    root.addHandler(capture)
    records: list[RunRecord] = []
    try:
        for index in range(1, runs + 1):
            record = await _one_run(
                index=index,
                settings=settings,
                stack=stack,
                registry=registry,
                redis=redis,
                store=store,
                capture=capture,
                sed_jwt=sed_jwt,
            )
            records.append(record)
            print(
                f"[{index:02d}/{runs}] warm_tools={[c['tool'] for c in record.warm_turn.tool_calls]} "
                f"expired_tools={[c['tool'] for c in record.expired_turn.tool_calls]} "
                f"called={record.expired_tool_called} invalid={record.invalid_reason or '-'}",
                file=sys.stderr,
            )
            if record.invalid_reason:
                print(f"    warm answer: {record.warm_turn.answer_text[:200]!r}", file=sys.stderr)
    finally:
        root.removeHandler(capture)

    valid = [record for record in records if record.valid]
    called = sum(1 for record in valid if record.expired_tool_called)
    payload: dict[str, object] = {
        "_synthetic": True,
        "source": "agent_p8_g15_warm_expired",
        "question": QUESTION,
        "runs_requested": runs,
        "runs_valid": len(valid),
        "runs_invalid": len(records) - len(valid),
        "expired_turns_with_tool_call": called,
        "expired_tool_call_share": (called / len(valid)) if valid else None,
        "expiry_wait_seconds": EXPIRY_WAIT_SECONDS,
        "runs": [record.as_dict() for record in records],
    }
    print(
        f"\nG15 warm thread × expired token: {called}/{len(valid)} expired turns called a SED tool "
        f"(share {payload['expired_tool_call_share']}); invalid runs: {payload['runs_invalid']}"
    )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--write-json", type=Path, default=None)
    args = parser.parse_args(argv)
    settings = _prepare_settings(args.env_file.resolve())
    payload = asyncio.run(_execute(settings, runs=args.runs))
    if args.write_json is not None:
        args.write_json.parent.mkdir(parents=True, exist_ok=True)
        args.write_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.write_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
