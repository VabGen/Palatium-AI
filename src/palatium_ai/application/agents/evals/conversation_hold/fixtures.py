# src/palatium_ai/application/agents/evals/conversation_hold/fixtures.py

"""Long-dialog conversation-hold eval: what the writer sees (no LLM, ADR 0028 § этап 2).

Conductivity: hand-authored transcript → ``build_formatter_dialog_messages`` → needles.
Measures the seam stage 3 will change (dialog assembly for the answering model).
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file
from palatium_ai.application.agents.evals.conversation_hold.policy import (
    CONVERSATION_HOLD_EARLY_CONSTRAINT_MIN_TURNS,
    CONVERSATION_HOLD_FIXTURE_FLOOR,
    CONVERSATION_HOLD_MAX_TURNS,
    CONVERSATION_HOLD_REVISIONS,
    ConversationHoldClass,
)
from palatium_ai.application.agents.formatter.config import FORMATTER_DIALOG_MAX_TOKENS
from palatium_ai.application.agents.formatter.parsing import build_formatter_dialog_messages
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow

_FIXTURES_ROOT = Path(__file__).resolve().parents[6] / "tests" / "fixtures" / "conversation_hold"
_DIALOGS_DIR = _FIXTURES_ROOT / "dialogs"
_BASELINE_PATH = (
    Path(__file__).resolve().parents[6] / "evals" / "baselines" / "conversation-hold-2026-12-01-after" / "baseline.json"
)


class HoldCriteria(BaseModel, frozen=True):
    """Needle checks against the writer-visible history assembly."""

    min_assistant_messages: int = Field(ge=0)
    must_retain: tuple[str, ...] = ()
    #: Substrings that must *not* appear (e.g. abandoned topic after a hard switch).
    must_absent: tuple[str, ...] = ()


class ConversationHoldDialog(BaseModel, frozen=True):
    """One long-dialog case. ``expected`` = current baseline; ``ideal`` = stage-3 target."""

    case_id: str = Field(min_length=1)
    hold_class: ConversationHoldClass
    note: str = Field(min_length=1)
    turns: list[dict[str, str]] = Field(min_length=2)
    check_turn_index: int = Field(ge=0)
    #: Writer flags at the check turn (not Continuity LLM output).
    writer: dict[str, Any]
    expected: HoldCriteria
    ideal: HoldCriteria


class ConversationHoldObservation(BaseModel, frozen=True):
    """What ``build_formatter_dialog_messages`` actually handed the writer."""

    case_id: str
    hold_class: ConversationHoldClass
    assistant_count: int
    user_count: int
    total_chars: int
    dialog_budget_tokens: int
    roles: tuple[str, ...]
    retained: tuple[str, ...]
    missing: tuple[str, ...]
    unexpected_present: tuple[str, ...]
    baseline_ok: bool
    ideal_ok: bool


def fixtures_root() -> Path:
    return _FIXTURES_ROOT


def baseline_path() -> Path:
    return _BASELINE_PATH


def load_dialog(path: Path) -> ConversationHoldDialog:
    raw = json.loads(path.read_text(encoding="utf-8"))
    dialog = ConversationHoldDialog.model_validate(raw)
    n = len(dialog.turns)
    if not (2 <= n <= CONVERSATION_HOLD_MAX_TURNS):
        msg = f"{dialog.case_id}: need 2..{CONVERSATION_HOLD_MAX_TURNS} turns, got {n}"
        raise ValueError(msg)
    if dialog.hold_class == "early_constraint_late_apply" and n < CONVERSATION_HOLD_EARLY_CONSTRAINT_MIN_TURNS:
        msg = f"{dialog.case_id}: early_constraint needs ≥{CONVERSATION_HOLD_EARLY_CONSTRAINT_MIN_TURNS} turns, got {n}"
        raise ValueError(msg)
    if dialog.check_turn_index >= n:
        msg = f"{dialog.case_id}: check_turn_index out of range"
        raise ValueError(msg)
    if dialog.turns[dialog.check_turn_index].get("role") != "user":
        msg = f"{dialog.case_id}: check turn must be user"
        raise ValueError(msg)
    return dialog


def load_all_dialogs() -> list[ConversationHoldDialog]:
    paths = sorted(_DIALOGS_DIR.glob("*.json"))
    if len(paths) < CONVERSATION_HOLD_FIXTURE_FLOOR:
        msg = f"conversation-hold floor {CONVERSATION_HOLD_FIXTURE_FLOOR} not met ({len(paths)} dialogs)"
        raise ValueError(msg)
    return [load_dialog(p) for p in paths]


def file_sha256(path: Path) -> str:
    """Canonical (LF-normalised) digest — a Windows CRLF checkout hashes the same."""
    return sha256_canonical_file(path)


def assert_pins_match() -> None:
    by_id = {r.case_id: r for r in CONVERSATION_HOLD_REVISIONS}
    dialogs = load_all_dialogs()
    if len(dialogs) != len(CONVERSATION_HOLD_REVISIONS):
        msg = f"dialog count {len(dialogs)} != CONVERSATION_HOLD_REVISIONS {len(CONVERSATION_HOLD_REVISIONS)}"
        raise AssertionError(msg)
    for dialog in dialogs:
        pin = by_id.get(dialog.case_id)
        if pin is None:
            msg = f"missing pin for {dialog.case_id}"
            raise AssertionError(msg)
        if pin.hold_class != dialog.hold_class:
            msg = f"{dialog.case_id}: pin class {pin.hold_class} != fixture {dialog.hold_class}"
            raise AssertionError(msg)
        path = _FIXTURES_ROOT / pin.relative_path
        digest = file_sha256(path)
        if digest != pin.sha256:
            msg = (
                f"{dialog.case_id} sha256 drift: got {digest}, pin {pin.sha256} — "
                "run scripts/refresh_conversation_hold_pins.py --write"
            )
            raise AssertionError(msg)


def _window_before_check(dialog: ConversationHoldDialog) -> DialogTurnWindow:
    thread_id = f"ch-{dialog.case_id}"
    prior = dialog.turns[: dialog.check_turn_index]
    built: list[DialogTurn] = []
    for seq, turn in enumerate(prior):
        built.append(
            DialogTurn(
                id=uuid4(),
                thread_id=thread_id,
                role=turn["role"],  # type: ignore[arg-type]
                content=turn["content"],
                seq=seq,
                created_at=datetime.now(UTC),
            )
        )
    return DialogTurnWindow(thread_id=thread_id, turns=tuple(built), limit=max(12, len(built) + 2))


def _formatter_input(dialog: ConversationHoldDialog, window: DialogTurnWindow) -> FormatterInput:
    check = dialog.turns[dialog.check_turn_index]
    writer = dialog.writer
    task_kind = str(writer.get("task_kind") or "social_conversation")
    user_text = str(writer.get("user_text") or check["content"])
    packet = ContextPacket(
        task_id=dialog.case_id,
        user_text=user_text,
        task_kind=task_kind,  # type: ignore[arg-type]
        route="formatter",
        route_plan="conversation-hold eval",
        requires_mcp=False,
        candidate_capabilities=(),
        execution_plan=ToolExecutionPlan(
            strategy="format_only",
            requires_tool_call=False,
            rationale="conversation_hold",
        ),
        context_summary="conversation_hold",
        untrusted_context=str(writer.get("untrusted_context") or ""),
    )
    return FormatterInput(
        task_id=dialog.case_id,
        context_packet=packet,
        worker_summary=str(writer.get("worker_summary") or ""),
        dialog_window=window,
        refers_to_prior=bool(writer.get("refers_to_prior", True)),
        raw_user_text=str(writer.get("raw_user_text") or check["content"]),
    )


def _criteria_ok(criteria: HoldCriteria, *, assistant_count: int, blob: str) -> tuple[bool, tuple[str, ...], tuple[str, ...]]:
    retained = tuple(needle for needle in criteria.must_retain if needle in blob)
    missing = tuple(needle for needle in criteria.must_retain if needle not in blob)
    unexpected = tuple(needle for needle in criteria.must_absent if needle in blob)
    ok = assistant_count >= criteria.min_assistant_messages and not missing and not unexpected
    return ok, retained, unexpected


def observe(dialog: ConversationHoldDialog) -> ConversationHoldObservation:
    """Eval-only: writer history assembly on the check turn (no Continuity/LLM)."""
    window = _window_before_check(dialog)
    task = _formatter_input(dialog, window)
    messages = build_formatter_dialog_messages(task)
    blob = "\n".join(message.content for message in messages)
    assistant_count = sum(1 for message in messages if message.role == "assistant")
    user_count = sum(1 for message in messages if message.role == "user")
    needles = (*dialog.expected.must_retain, *dialog.ideal.must_retain)
    unique_needles = tuple(dict.fromkeys(needles))
    retained = tuple(needle for needle in unique_needles if needle in blob)
    missing_ideal = tuple(needle for needle in dialog.ideal.must_retain if needle not in blob)
    baseline_ok, _, unexpected = _criteria_ok(
        dialog.expected,
        assistant_count=assistant_count,
        blob=blob,
    )
    ideal_ok, _, ideal_unexpected = _criteria_ok(
        dialog.ideal,
        assistant_count=assistant_count,
        blob=blob,
    )
    return ConversationHoldObservation(
        case_id=dialog.case_id,
        hold_class=dialog.hold_class,
        assistant_count=assistant_count,
        user_count=user_count,
        total_chars=sum(len(message.content) for message in messages),
        dialog_budget_tokens=FORMATTER_DIALOG_MAX_TOKENS,
        roles=tuple(message.role for message in messages),
        retained=retained,
        missing=missing_ideal,
        unexpected_present=tuple(dict.fromkeys((*unexpected, *ideal_unexpected))),
        baseline_ok=baseline_ok,
        ideal_ok=ideal_ok,
    )


def assert_baseline(dialog: ConversationHoldDialog, observation: ConversationHoldObservation) -> None:
    """CI gate: current-code contract (``expected``) must hold."""
    if observation.case_id != dialog.case_id:
        msg = f"observation case_id {observation.case_id} != {dialog.case_id}"
        raise AssertionError(msg)
    window = _window_before_check(dialog)
    messages = build_formatter_dialog_messages(_formatter_input(dialog, window))
    blob = "\n".join(message.content for message in messages)
    assistant_count = sum(1 for message in messages if message.role == "assistant")
    if assistant_count < dialog.expected.min_assistant_messages:
        msg = f"{dialog.case_id}: assistant_count {assistant_count} < expected {dialog.expected.min_assistant_messages}"
        raise AssertionError(msg)
    for needle in dialog.expected.must_retain:
        if needle not in blob:
            msg = f"{dialog.case_id}: expected must_retain missing: {needle!r}"
            raise AssertionError(msg)
    for needle in dialog.expected.must_absent:
        if needle in blob:
            msg = f"{dialog.case_id}: expected must_absent present: {needle!r}"
            raise AssertionError(msg)
    if not observation.baseline_ok:
        msg = f"{dialog.case_id}: observation.baseline_ok is False"
        raise AssertionError(msg)


def build_baseline_report(dialogs: list[ConversationHoldDialog] | None = None) -> dict[str, Any]:
    """Snapshot for ``evals/baselines/conversation-hold-*/baseline.json``."""
    cases = dialogs if dialogs is not None else load_all_dialogs()
    observations = [observe(dialog) for dialog in cases]
    ideal_pass = sum(1 for item in observations if item.ideal_ok)
    baseline_pass = sum(1 for item in observations if item.baseline_ok)
    by_class: dict[str, dict[str, int]] = {}
    for item in observations:
        bucket = by_class.setdefault(item.hold_class, {"total": 0, "baseline_ok": 0, "ideal_ok": 0})
        bucket["total"] += 1
        bucket["baseline_ok"] += int(item.baseline_ok)
        bucket["ideal_ok"] += int(item.ideal_ok)
    return {
        "suite": "conversation_hold",
        "recorded_on": "2026-12-01",
        "adr": "0028",
        "stage": "after-stage-3",
        "dialog_budget_tokens": FORMATTER_DIALOG_MAX_TOKENS,
        "totals": {
            "cases": len(observations),
            "baseline_ok": baseline_pass,
            "ideal_ok": ideal_pass,
            "ideal_pass_rate": round(ideal_pass / len(observations), 4) if observations else 0.0,
        },
        "by_class": by_class,
        "cases": [item.model_dump() for item in observations],
    }


def write_baseline_report(*, path: Path | None = None) -> Path:
    target = path or _BASELINE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_baseline_report()
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target
