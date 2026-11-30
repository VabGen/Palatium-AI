# scripts/scenario_schema.py

"""Schema + loader for end-to-end scenario files (``scenarios/**/*.yaml``).

Why a schema instead of loose dicts: a scenario is an executable contract, and a typo
in ``expected.max_llm_call`` must fail ``--check`` instead of silently not being
checked. ``extra="forbid"`` is the same rule one level down — a field the runner does
not understand is an error, never an ignored key.

Vocabulary is deliberately aligned with the W9 ``ProductQualityCase`` shape
(``turns[].user`` + ``turns[].expected.{must_contain,must_not_contain,grader,needs_judge}``)
so the same cases can be fed to the eval harness later without a translation layer.

Two guards encoded here, both requested by the owner:

* ``synthetic`` must be ``True``: scenario files carry invented utterances only, never a
  customer document. ``extra="forbid"`` also blocks an ``attachments``/``documents`` key,
  so a scenario cannot smuggle an internal file into a prompt (or into a judge).
* ``grader="judge"`` / ``needs_judge=True`` is refused: step 2 runs deterministic rules
  only, and no text may leave the machine for an external judge.

Pure module: parsing and validation, no I/O besides reading the files it is given.
"""

from __future__ import annotations

import re

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast, get_args

import yaml

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from palatium_ai.domain.memory.profile_facts import PROFILE_SLOTS
from palatium_ai.domain.types.axes import TaskKind

__all__ = [
    "ExpectedTurn",
    "Scenario",
    "ScenarioFile",
    "ScenarioProblem",
    "ScenarioTurn",
    "format_problems",
    "load_scenario_dir",
    "load_scenario_file",
]

#: Closed category list: the report groups by it and a new category needs a scenario shot.
ScenarioCategory = Literal["social", "identity", "capability", "clarify", "document", "knowledge", "memory"]

#: ``any`` disables the script assertion; the two others compare the prose with the locale.
LocaleExpectation = Literal["any", "cyrillic", "latin"]

_TASK_KINDS: frozenset[str] = frozenset(get_args(TaskKind))
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,80}$")


class ExpectedTurn(BaseModel):
    """Deterministic expectations for one turn (no judge in step 2)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Expected classifier label. ``None`` = the turn does not assert the route.
    kind: str | None = None
    #: Labels that must never appear (the red repro form: "not this route").
    kind_not: tuple[str, ...] = ()
    status: Literal["success", "partial", "failure"] | None = None
    requires_review: bool | None = None
    #: W9 vocabulary. ``judge`` is refused by the validator below, not silently ignored.
    grader: Literal["rules", "judge", "none"] = "rules"
    needs_judge: bool = False
    must_contain: tuple[str, ...] = ()
    must_not_contain: tuple[str, ...] = ()
    #: This turn is spoken prose (social small talk). Enables the measurable liveness
    #: checks — no help-offer as the closing question, no re-opened thread, an answer
    #: related to the utterance. Properties, not a list of forbidden phrases.
    spoken: bool = False
    locale: LocaleExpectation = "any"
    min_chars: int = Field(default=0, ge=0)
    max_chars: int | None = Field(default=None, ge=1)
    #: ``<<<…>>>`` fences are the untrusted-text contract: they must never reach the user.
    no_envelope: bool = True
    #: A user name may only appear when a verified profile fact was seeded for the turn.
    no_fabricated_name: bool = True
    #: Ceiling for ``agent.turn.hops.llm_calls`` of this turn (None = not asserted).
    max_llm_calls: int | None = Field(default=None, ge=0)
    #: Report-only latency ceiling, same unit as ``hop_total_ms`` (None = not compared).
    latency_budget_ms: int | None = Field(default=None, ge=0)
    #: Report-only cost ceiling, USD.
    max_cost_usd: float | None = Field(default=None, ge=0.0)

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, value: str | None) -> str | None:
        if value is not None and value not in _TASK_KINDS:
            msg = f"unknown task_kind {value!r}; expected one of {sorted(_TASK_KINDS)}"
            raise ValueError(msg)
        return value

    @field_validator("kind_not")
    @classmethod
    def _known_kind_not(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = sorted(set(value) - _TASK_KINDS)
        if unknown:
            msg = f"unknown task_kind in kind_not: {unknown}"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _deterministic_only(self) -> ExpectedTurn:
        if self.grader == "judge" or self.needs_judge:
            msg = "judge grading is not wired: step 2 asserts deterministic rules only and never sends text to an external judge"
            raise ValueError(msg)
        if self.max_chars is not None and self.max_chars < self.min_chars:
            msg = "max_chars must be >= min_chars"
            raise ValueError(msg)
        return self


class ScenarioTurn(BaseModel):
    """One user utterance and what the product owes for it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user: str = Field(min_length=1, max_length=2_000)
    expected: ExpectedTurn = Field(default_factory=ExpectedTurn)

    @field_validator("user")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        text = value.strip()
        if not text:
            msg = "user must not be blank"
            raise ValueError(msg)
        return text


class Scenario(BaseModel):
    """One conversation: a thread, seeded facts and the turns run in order."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    title: str = Field(min_length=3, max_length=200)
    category: ScenarioCategory
    locale: str = Field(default="ru-RU", min_length=2, max_length=16)
    #: Guard, not decoration: a scenario is invented, so it can never carry a real document.
    synthetic: bool
    description: str = Field(default="", max_length=2_000)
    tags: tuple[str, ...] = ()
    #: ``{"user.preferred_name": "Гена"}`` — seeded as *verified* profile facts (I8).
    profile: dict[str, str] = Field(default_factory=dict)
    #: Ceilings that apply to every turn unless the turn overrides them.
    max_llm_calls: int | None = Field(default=None, ge=0)
    latency_budget_ms: int | None = Field(default=None, ge=0)
    max_cost_usd: float | None = Field(default=None, ge=0.0)
    turns: tuple[ScenarioTurn, ...] = Field(min_length=1, max_length=8)

    @field_validator("id")
    @classmethod
    def _id_shape(cls, value: str) -> str:
        if not _ID_RE.match(value):
            msg = f"id {value!r} must match {_ID_RE.pattern}"
            raise ValueError(msg)
        return value

    @field_validator("tags")
    @classmethod
    def _tag_shape(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        bad = [tag for tag in value if not _ID_RE.match(tag)]
        if bad:
            msg = f"tags must match {_ID_RE.pattern}: {bad}"
            raise ValueError(msg)
        return value

    @field_validator("profile")
    @classmethod
    def _profile_slots(cls, value: dict[str, str]) -> dict[str, str]:
        allowed = {str(slot) for slot in PROFILE_SLOTS}
        unknown = sorted(set(value) - allowed)
        if unknown:
            msg = f"unknown profile slot(s) {unknown}; seeded slots are {sorted(allowed)}"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _synthetic_only(self) -> Scenario:
        if not self.synthetic:
            msg = "synthetic must be true: scenarios carry invented text only, never a customer document"
            raise ValueError(msg)
        return self


@dataclass(frozen=True, slots=True)
class ScenarioFile:
    """A parsed scenario plus the file it came from (paths are how the report cites it)."""

    path: Path
    scenario: Scenario


@dataclass(frozen=True, slots=True)
class ScenarioProblem:
    """One validation failure, located precisely enough to fix without guessing."""

    path: Path
    location: str
    message: str


def _flatten_errors(exc: ValidationError, path: Path) -> list[ScenarioProblem]:
    problems: list[ScenarioProblem] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error["loc"]) or "$"
        problems.append(ScenarioProblem(path=path, location=loc, message=str(error["msg"])))
    return problems


def load_scenario_file(path: Path) -> tuple[ScenarioFile | None, list[ScenarioProblem]]:
    """Parse one YAML file; returns (scenario, problems) — never raises on bad input."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return None, [ScenarioProblem(path=path, location="$", message=f"unreadable YAML: {exc}")]
    if not isinstance(raw, dict):
        return None, [ScenarioProblem(path=path, location="$", message="top level must be a mapping")]
    try:
        scenario = Scenario.model_validate(cast("dict[str, object]", raw))
    except ValidationError as exc:
        return None, _flatten_errors(exc, path)
    return ScenarioFile(path=path, scenario=scenario), []


def load_scenario_dir(root: Path) -> tuple[list[ScenarioFile], list[ScenarioProblem]]:
    """Load every ``*.yaml`` under ``root`` (sorted by path) and reject duplicate ids."""
    problems: list[ScenarioProblem] = []
    files: list[ScenarioFile] = []
    paths = sorted(root.rglob("*.yaml")) if root.is_dir() else []
    if not paths:
        problems.append(ScenarioProblem(path=root, location="$", message="no scenario files found"))
        return files, problems
    seen: dict[str, Path] = {}
    for path in paths:
        loaded, found = load_scenario_file(path)
        problems.extend(found)
        if loaded is None:
            continue
        previous = seen.get(loaded.scenario.id)
        if previous is not None:
            problems.append(
                ScenarioProblem(
                    path=path,
                    location="id",
                    message=f"duplicate id {loaded.scenario.id!r} (also in {previous.name})",
                ),
            )
            continue
        seen[loaded.scenario.id] = path
        files.append(loaded)
    return files, problems


def format_problems(problems: list[ScenarioProblem], *, root: Path | None = None) -> str:
    """Human-readable problem list; paths are relative to ``root`` when given."""
    lines: list[str] = []
    for problem in problems:
        shown = problem.path
        if root is not None:
            try:
                shown = problem.path.relative_to(root)
            except ValueError:
                shown = problem.path
        lines.append(f"  {shown} [{problem.location}] {problem.message}")
    return "\n".join(lines)
