# src/palatium_ai/domain/mcp/bounded_selection.py

"""ADR 0033: bounded model-driven tool selection — the admissibility rules.

The model picks *which already-admitted tool* runs next; this module only decides whether
the picked step may run at all. Nothing here performs I/O: a rejection is a value, so a
step that would invent an id (or name an actor) never reaches a tool call — the caller
falls back to the shipped pipeline instead of calling with a guessed argument.

Why the rules live in ``domain``: they are the safety half of ADR 0033 (closed tool set,
no invented ids, actor binding stays with the runtime). Keeping them pure makes every one
of those properties testable without a registry, a harness or a graph.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

#: What one selection step may ask for. ``answer`` / ``need_user`` end the loop; only
#: ``call`` is validated against the candidate set (and is the only action with a tool).
BoundedStepAction = Literal["call", "answer", "need_user"]

#: Why the bounded loop stopped. Closed set: the turn trace quotes one of these values,
#: so an operator can tell «цель достигнута» from «бюджет кончился» without reading prose.
BoundedStopReason = Literal[
    "goal_satisfied",
    "hop_budget",
    "step_budget",
    "token_budget",
    "no_evidence",
    "invalid_step",
    "needs_user",
    "no_candidates",
    "tool_error",
]

#: Why a model-picked step was not executed. Each code names a single rule, and the loop
#: falls back to the pipeline on any of them (no tool call, no invented argument).
StepRejectionCode = Literal[
    "not_a_call",
    "unknown_tool",
    "unknown_argument",
    "actor_bound_argument",
    "invented_id",
    "blank_argument",
]

#: Arguments the *runtime* binds from the authenticated actor (070). A model that could
#: set them would be asserting an identity, which is exactly the privilege escalation the
#: bearer binding exists to prevent — so a step naming one is rejected, never coerced.
ACTOR_BOUND_ARGUMENTS: frozenset[str] = frozenset(
    {
        "user_id",
        "actor_user_id",
        "org_id",
        "actor_org_id",
        "thread_id",
        "actor_thread_id",
        "conversation_id",
        "bearer",
        "authorization",
        "access_token",
        "refresh_token",
    }
)

_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)


class BoundedStepWire(BaseModel):
    """Response contract of one selection step (strict: unknown keys are a defect).

    ``assessment`` is the model's own line about what the observations already prove;
    ``goal_satisfied`` is the goal check ADR 0033 asks for before any further hop.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    assessment: str = Field(default="", max_length=800)
    goal_satisfied: bool = False
    action: BoundedStepAction = "call"
    #: ``server.tool`` — the exact ref from the candidate menu (or the bare tool name
    #: when it is unique in the menu).
    tool: str = Field(default="", max_length=160)
    arguments: dict[str, str] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=400)


@dataclass(frozen=True, slots=True)
class ToolCandidate:
    """One tool the capability index admitted for this turn (the loop's closed set).

    ``property_names`` is the descriptor's argument surface — the only keys a step may
    name. A candidate with no properties cannot be called by the loop (nothing to fill),
    which is rejected rather than guessed.
    """

    server: str
    tool: str
    description: str = ""
    property_names: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ref(self) -> str:
        """``server.tool`` — one spelling shared by the prompt, logs and validation."""
        return f"{self.server}.{self.tool}"


@dataclass(frozen=True, slots=True)
class StepRejection:
    """A step that may not run, with the rule it broke (machine code, not prose)."""

    code: StepRejectionCode
    detail: str


@dataclass(frozen=True, slots=True)
class AcceptedStep:
    """A step that passed every rule: the candidate and the arguments to send.

    ``object`` values (not ``str``) because the call seam takes ``dict[str, object]`` and
    a str-only annotation would force every caller to re-copy the mapping.
    """

    candidate: ToolCandidate
    arguments: dict[str, object]


def observation_ids(text: str) -> tuple[str, ...]:
    """UUIDs that literally appear in tool output — the only ids a step may reuse.

    The loop reads this from the *frozen* tool envelope, never from model prose: an id
    the model typed is a guess even when it looks well-formed (I1/I3, ADR 0033).
    """
    return tuple(dict.fromkeys(match.group(0).casefold() for match in _UUID_RE.finditer(text or "")))


def dedupe_candidates(candidates: Sequence[ToolCandidate]) -> tuple[ToolCandidate, ...]:
    """One row per ``server.tool``, in discovery order (the index may bind one tool twice)."""
    seen: dict[str, ToolCandidate] = {}
    for candidate in candidates:
        seen.setdefault(candidate.ref.casefold(), candidate)
    return tuple(seen.values())


def candidate_menu(candidates: Sequence[ToolCandidate]) -> str:
    """Deterministic menu text for the prompt (one line per tool, no schema dump)."""
    lines: list[str] = []
    for candidate in candidates:
        args = ", ".join(candidate.property_names) or "-"
        description = " ".join(candidate.description.split())[:240]
        lines.append(f"- {candidate.ref}: {description} (arguments: {args})")
    return "\n".join(lines)


def resolve_chosen_tool(step: BoundedStepWire, candidates: Sequence[ToolCandidate]) -> ToolCandidate | StepRejection:
    """Map the step's ``tool`` string onto exactly one candidate, else reject.

    ``server.tool`` is the canonical form. A bare name is accepted only when the menu
    holds it once — an ambiguous name is a question the loop must not answer by guessing.
    """
    requested = (step.tool or "").strip().casefold()
    if not requested:
        return StepRejection(code="unknown_tool", detail="step named no tool")
    for candidate in candidates:
        if candidate.ref.casefold() == requested:
            return candidate
    by_name = [candidate for candidate in candidates if candidate.tool.casefold() == requested]
    if len(by_name) == 1:
        return by_name[0]
    if len(by_name) > 1:
        return StepRejection(
            code="unknown_tool",
            detail=f"tool name {step.tool!r} is ambiguous across servers; use server.tool",
        )
    return StepRejection(code="unknown_tool", detail=f"tool {step.tool!r} is not in the candidate menu")


def validate_step_arguments(
    step: BoundedStepWire,
    candidate: ToolCandidate,
    *,
    known_ids: Collection[str],
) -> AcceptedStep | StepRejection:
    """Every argument must be a descriptor property, non-blank, and no invented id.

    ``known_ids`` is the set of ids observed in earlier tool output for this turn; a
    UUID-shaped argument outside it is a fabricated reference (ADR 0033: «ноль выдуманных
    id»), not a format error to be coerced.
    """
    if not candidate.property_names:
        return StepRejection(
            code="unknown_argument",
            detail=f"{candidate.ref} exposes no arguments in its descriptor",
        )
    allowed = {name.casefold() for name in candidate.property_names}
    normalised_known = {value.casefold() for value in known_ids}
    arguments: dict[str, object] = {}
    for raw_key, raw_value in step.arguments.items():
        key = str(raw_key).strip()
        folded = key.casefold()
        if not key:
            return StepRejection(code="unknown_argument", detail="argument with an empty name")
        if folded in ACTOR_BOUND_ARGUMENTS:
            return StepRejection(
                code="actor_bound_argument",
                detail=f"{candidate.ref} argument {key!r} is bound by the runtime, not the model",
            )
        if folded not in allowed:
            return StepRejection(
                code="unknown_argument",
                detail=f"{candidate.ref} has no argument {key!r} (descriptor: {', '.join(candidate.property_names)})",
            )
        value = str(raw_value).strip()
        if not value:
            return StepRejection(code="blank_argument", detail=f"{candidate.ref} argument {key!r} is blank")
        for observed in observation_ids(value):
            if observed not in normalised_known:
                return StepRejection(
                    code="invented_id",
                    detail=f"{candidate.ref} argument {key!r} names id {observed} that no observation returned",
                )
        arguments[key] = value
    return AcceptedStep(candidate=candidate, arguments=arguments)


def validate_step(
    step: BoundedStepWire,
    candidates: Sequence[ToolCandidate],
    *,
    known_ids: Collection[str],
) -> AcceptedStep | StepRejection:
    """Admissibility of one ``call`` step: action, closed tool set, arguments."""
    if step.action != "call":
        return StepRejection(code="not_a_call", detail=f"action={step.action} owes no tool call")
    chosen = resolve_chosen_tool(step, candidates)
    if isinstance(chosen, StepRejection):
        return chosen
    return validate_step_arguments(step, chosen, known_ids=known_ids)


__all__ = [
    "ACTOR_BOUND_ARGUMENTS",
    "AcceptedStep",
    "BoundedStepAction",
    "BoundedStepWire",
    "BoundedStopReason",
    "StepRejection",
    "StepRejectionCode",
    "ToolCandidate",
    "candidate_menu",
    "dedupe_candidates",
    "observation_ids",
    "resolve_chosen_tool",
    "validate_step",
    "validate_step_arguments",
]
