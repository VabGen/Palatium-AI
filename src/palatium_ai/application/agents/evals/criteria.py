# src/palatium_ai/application/agents/evals/criteria.py

"""Success criteria per prompt: the machine-checked answer to "better than what?".

MASTER_PLAN P1 / appendix D phase 1. The criterion table existed only as prose in
``docs/hardening/appendix/D_phase_plan_and_metrics.md``, so a prompt change could be
merged without anyone restating which number it promised not to worsen. This module
turns that table into ``evals/criteria.yaml`` and validates it:

* every pinned prompt has criteria and no criteria exist for an unpinned prompt;
* a criterion points at measurement sources that exist in the tree (a grader, a
  corpus, a baseline file) — a gate whose source is missing is a wish;
* a numeric threshold is never written by hand. Gates are ``baseline`` (the recorded
  baseline under the repo tolerance), ``all`` (1.0), ``zero`` or ``tbd`` with a stated
  reason. That removes the temptation to soften a threshold: there is no threshold
  field to soften;
* an ``llm_judge`` criterion declares calibration labels, at least
  :data:`MIN_CALIBRATION_LABELS` of them (appendix D: a judge is calibrated against
  human labels, not against itself);
* a missing held-out or red-team split is a *named gap*, not a silent ``null``.

The validator is pure: it reads files, decides nothing about model output, and never
runs a gate. Execution stays with the eval runner and the determinism of CI.
"""

from __future__ import annotations

import json

from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Self

import yaml

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.application.agents.evals.prompt_revisions import AUDIT_PROMPT_REVISIONS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from palatium_ai.application.agents.evals.prompt_revisions import PromptRevision

#: Appendix D phase 1: an LLM judge is calibrated against at least this many human labels.
MIN_CALIBRATION_LABELS = 50

GateKind = Literal["baseline", "all", "zero", "tbd"]
Computation = Literal["code", "llm_judge", "human"]

_CRITERIA_PATH = Path(__file__).resolve().parents[5] / "evals" / "criteria.yaml"


class Gate(BaseModel):
    """How a criterion is judged. Closed vocabulary by design — see module docstring."""

    model_config = ConfigDict(extra="forbid")

    kind: GateKind
    #: ``baseline`` gates: JSON file with ``{"agents": {...}, "tasks": {...}}``.
    baseline_ref: str | None = None
    #: ``baseline`` gates: key inside that JSON (agent id or ``agent/task`` id).
    baseline_key: str | None = None
    #: ``tbd`` gates: why the number does not exist yet.
    reason: str | None = None

    @model_validator(mode="after")
    def _required_shape(self) -> Self:
        if self.kind == "baseline":
            if not self.baseline_ref or not self.baseline_key:
                msg = "a baseline gate needs both baseline_ref and baseline_key"
                raise ValueError(msg)
        elif self.baseline_ref is not None or self.baseline_key is not None:
            msg = f"gate {self.kind!r} must not carry baseline_ref/baseline_key"
            raise ValueError(msg)
        if self.kind == "tbd":
            if not (self.reason or "").strip():
                msg = "a tbd gate needs a non-empty reason"
                raise ValueError(msg)
        elif self.reason is not None:
            msg = f"gate {self.kind!r} must not carry a reason"
            raise ValueError(msg)
        return self


class DatasetRefs(BaseModel):
    """Where the cases for each split live.

    ``dev`` is mandatory: a criterion with no case store measures nothing. ``heldout``
    and ``redteam`` may be absent, but only with a named gap (``heldout_gap`` /
    ``redteam_gap``), so an empty split is a tracked hole and not an omission.
    """

    model_config = ConfigDict(extra="forbid")

    dev: str = Field(min_length=1)
    heldout: str | None = None
    redteam: str | None = None


class Criterion(BaseModel):
    """One measurable property of one prompt."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    computation: Computation
    gate: Gate
    evidence: tuple[str, ...] = ()
    calibration_labels: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _judge_needs_calibration(self) -> Self:
        if self.computation == "llm_judge" and self.gate.kind != "tbd":
            labels = self.calibration_labels or 0
            if labels < MIN_CALIBRATION_LABELS:
                msg = (
                    f"llm_judge criterion {self.name!r} is gated but declares {labels} calibration labels; "
                    f"appendix D requires at least {MIN_CALIBRATION_LABELS}"
                )
                raise ValueError(msg)
        elif self.computation != "llm_judge" and self.calibration_labels is not None:
            msg = f"criterion {self.name!r} is {self.computation!r}, so it cannot carry calibration_labels"
            raise ValueError(msg)
        return self


class PromptCriteria(BaseModel):
    """The criteria block for one pinned prompt."""

    model_config = ConfigDict(extra="forbid")

    prompt_id: str = Field(min_length=1)
    pin: str = Field(min_length=1)
    datasets: DatasetRefs
    metrics: tuple[Criterion, ...] = Field(min_length=1)
    heldout_gap: str | None = None
    redteam_gap: str | None = None


class CriteriaDocument(BaseModel):
    """``evals/criteria.yaml`` as a whole."""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    #: YAML parses an unquoted ``2026-11-25`` into a date; the loader accepts both forms.
    updated_on: date
    prompts: tuple[PromptCriteria, ...] = Field(min_length=1)


def load_criteria(path: Path | None = None) -> CriteriaDocument:
    """Parse ``evals/criteria.yaml`` (or ``path``) into the model, refusing extra keys."""
    target = _CRITERIA_PATH if path is None else path
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        msg = f"{target}: criteria must be a mapping"
        raise TypeError(msg)
    return CriteriaDocument.model_validate(raw)


def _exists(repo_root: Path, relative: str) -> bool:
    return (repo_root / relative).is_file()


def _baseline_keys(repo_root: Path, relative: str) -> tuple[str, ...]:
    payload = json.loads((repo_root / relative).read_text(encoding="utf-8"))
    keys: list[str] = []
    for section in ("agents", "tasks"):
        raw = payload.get(section, {})
        if isinstance(raw, dict):
            keys.extend(str(name) for name in raw)
    return tuple(keys)


def validate_criteria(
    document: CriteriaDocument,
    *,
    repo_root: Path,
    revisions: Sequence[PromptRevision] = AUDIT_PROMPT_REVISIONS,
) -> tuple[str, ...]:
    """Return every problem with ``document``; empty tuple means it is consistent.

    Problems are strings rather than exceptions so one CI failure lists all of them
    instead of the first one.
    """
    problems: list[str] = []
    by_prompt = {revision.prompt_id: revision for revision in revisions}
    seen: set[str] = set()
    for entry in document.prompts:
        revision = by_prompt.get(entry.prompt_id)
        if revision is None:
            problems.append(f"{entry.prompt_id}: not in AUDIT_PROMPT_REVISIONS")
            continue
        if entry.prompt_id in seen:
            problems.append(f"{entry.prompt_id}: duplicated entry")
            continue
        seen.add(entry.prompt_id)
        problems.extend(_validate_entry(entry, revision=revision, repo_root=repo_root))
    problems.extend(f"{prompt_id}: pinned prompt has no criteria" for prompt_id in sorted(set(by_prompt) - seen))
    return tuple(problems)


def _validate_entry(entry: PromptCriteria, *, revision: PromptRevision, repo_root: Path) -> tuple[str, ...]:
    problems: list[str] = []
    if entry.pin != revision.relative_path:
        problems.append(
            f"{entry.prompt_id}: pin {entry.pin!r} != registry path {revision.relative_path!r}",
        )
    if entry.datasets.heldout is None and not (entry.heldout_gap or "").strip():
        problems.append(f"{entry.prompt_id}: held-out split is absent without a named gap")
    if entry.datasets.redteam is None and not (entry.redteam_gap or "").strip():
        problems.append(f"{entry.prompt_id}: red-team split is absent without a named gap")
    for split, relative in (
        ("dev", entry.datasets.dev),
        ("heldout", entry.datasets.heldout),
        ("redteam", entry.datasets.redteam),
    ):
        if relative is not None and not _exists(repo_root, relative):
            problems.append(f"{entry.prompt_id}: {split} dataset {relative!r} does not exist")
    names = [metric.name for metric in entry.metrics]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        problems.append(f"{entry.prompt_id}: duplicate metric name(s): {', '.join(duplicates)}")
    for metric in entry.metrics:
        problems.extend(_validate_metric(entry.prompt_id, metric, repo_root=repo_root))
    return tuple(problems)


def _validate_metric(prompt_id: str, metric: Criterion, *, repo_root: Path) -> tuple[str, ...]:
    problems: list[str] = []
    label = f"{prompt_id}/{metric.name}"
    if not metric.evidence:
        problems.append(f"{label}: no evidence path, so the gate cannot be reproduced")
    problems.extend(
        f"{label}: evidence {relative!r} does not exist" for relative in metric.evidence if not _exists(repo_root, relative)
    )
    gate = metric.gate
    if gate.kind == "baseline" and gate.baseline_ref is not None and gate.baseline_key is not None:
        if not _exists(repo_root, gate.baseline_ref):
            problems.append(f"{label}: baseline {gate.baseline_ref!r} does not exist")
        else:
            keys = _baseline_keys(repo_root, gate.baseline_ref)
            if gate.baseline_key not in keys:
                problems.append(f"{label}: baseline key {gate.baseline_key!r} not in {gate.baseline_ref!r}")
    return tuple(problems)


def criteria_by_prompt(document: CriteriaDocument) -> Mapping[str, PromptCriteria]:
    """Convenience index for callers that need one prompt's block."""
    return {entry.prompt_id: entry for entry in document.prompts}


__all__ = [
    "MIN_CALIBRATION_LABELS",
    "Computation",
    "CriteriaDocument",
    "Criterion",
    "DatasetRefs",
    "Gate",
    "GateKind",
    "PromptCriteria",
    "criteria_by_prompt",
    "load_criteria",
    "validate_criteria",
]
