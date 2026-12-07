# src/palatium_ai/domain/policies/grounded_answer.py

"""What a measured ``WorkerResult`` may legally become (A-серия, I1/I2/I11).

The Formatter owns the *shape* of the answer; it does not own the *evidence*. This
policy is the single place that answers two questions:

* may the turn be rendered from the measured findings at all
  (``decide``) — a refusal/partial must carry ``missing[]``, and a grounded shape
  cannot be invented over an empty evidence list;
* does the finished document still satisfy the requested shape without falling
  back to a heading count (``validate_shape``).

Pure domain: no I/O, no prompts, no LLM. I1 is not duplicated here — ``WorkerResult``
already refuses ``success`` without findings at construction (030.8). This policy
*reads* that measurement and decides what the writer is allowed to do with it.
"""

from __future__ import annotations

import re

from typing import Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.agents.evidence import MissingScope, WorkerResult
from palatium_ai.domain.content.content_document import (
    CalloutBlock,
    ContentDocument,
    HeadingBlock,
    KeyValueBlock,
)
from palatium_ai.domain.policies.section_labels import SectionLabelsPolicy
from palatium_ai.domain.policies.shape import ShapeRecipePolicy
from palatium_ai.domain.policies.types import (
    GROUNDING_DEFAULT,
    RESPONSE_SHAPE_DEFAULT,
    GroundingMode,
    ResponseShape,
    TaskKind,
)

#: Worker statuses whose whole purpose is to say "I could not"; they owe reasons.
_REFUSAL_STATUSES: frozenset[str] = frozenset({"no_evidence", "needs_clarification"})

#: Scannable hierarchy floor for an evidence-backed analysis. Deliberately *not* a
#: heading count: a kv panel or a titled callout is a section too.
_MIN_ANALYSIS_SECTIONS = 2

GroundedOutcome = Literal["grounded", "partial", "refusal", "no_source", "not_applicable"]


class GroundedAnswerDecision(BaseModel):
    """Whether findings may be projected into the answer document, and why."""

    model_config = {"frozen": True}

    #: True only when a deterministic renderer can build a non-empty document.
    renderable: bool
    outcome: GroundedOutcome
    #: Stable machine reason for metrics/logs (never user-facing prose).
    reason: str = Field(min_length=1, max_length=64)
    #: Reasons the turn could not assert more (already measured, never invented).
    missing: tuple[str, ...] = ()
    #: What ``missing`` covers — carried from the measurement so the renderer can say
    #: «in the document» only after a full read (``MissingScope``, H8).
    missing_scope: MissingScope = "coverage"


class GroundedShapeVerdict(BaseModel):
    """Outcome of the evidence-based shape gate (stable reason codes)."""

    model_config = {"frozen": True}

    shape: ResponseShape
    satisfied: bool
    reason: str = Field(min_length=1, max_length=64)


class GroundedAnswerPolicy:
    """Pure decision layer between a measured worker and the single writer."""

    @classmethod
    def decide(
        cls,
        *,
        worker_result: WorkerResult | None,
        task_kind: TaskKind | str,
        grounding: GroundingMode | str = GROUNDING_DEFAULT,
        response_shape: ResponseShape | str = RESPONSE_SHAPE_DEFAULT,
        missing: tuple[str, ...] = (),
    ) -> GroundedAnswerDecision:
        """Can the document be rendered from findings? One ordered decision, no I/O."""
        shape = ShapeRecipePolicy.coerce(response_shape)
        # ``resolve`` is the one owner of "does a shape apply to this kind": a bodyless
        # turn (greeting/identity/clarification) has no document layout to satisfy.
        shape_applies = ShapeRecipePolicy.resolve(shape=shape, task_kind=task_kind) is not None
        reasons = tuple(missing)

        if worker_result is None:
            reason = "grounding_required_unmeasured" if grounding == "required" else "worker_not_measured"
            return cls._decision(renderable=False, outcome="no_source", reason=reason, missing=reasons)
        # A measured gap keeps the read-completeness the measurement claimed: the renderer
        # may only say «в документе не указано» when the scope says the body was read whole.
        scope = worker_result.missing_scope

        if worker_result.status == "failure":
            return cls._decision(
                renderable=False,
                outcome="no_source",
                reason="worker_failed",
                missing=worker_result.missing or reasons,
                missing_scope=scope,
            )

        if worker_result.status in _REFUSAL_STATUSES:
            refusal_reasons = worker_result.missing or reasons
            if not refusal_reasons:
                # Fail closed: a refusal without reasons is indistinguishable from a crash (I7).
                return cls._decision(renderable=False, outcome="refusal", reason="refusal_missing_unstated")
            return cls._decision(
                renderable=False,
                outcome="refusal",
                reason=worker_result.status,
                missing=refusal_reasons,
                missing_scope=scope,
            )

        if not cls._has_evidence(worker_result):
            # A grounded shape over no findings is a refusal, not an empty answer; an
            # optional ask may still be answered as "nothing was proven" (`no_source`).
            if grounding == "required" and shape_applies:
                return cls._decision(
                    renderable=False,
                    outcome="refusal",
                    reason="grounding_required_no_findings",
                    missing=worker_result.missing or reasons,
                    missing_scope=scope,
                )
            reason = "grounding_required_no_findings" if grounding == "required" else "no_findings"
            return cls._decision(
                renderable=False,
                outcome="no_source",
                reason=reason,
                missing=worker_result.missing or reasons,
                missing_scope=scope,
            )

        requirements_unmet = (
            worker_result.coverage.requirements_total > 0
            and worker_result.coverage.requirements_met < worker_result.coverage.requirements_total
        )
        if worker_result.status == "partial":
            return cls._decision(
                renderable=True,
                outcome="partial",
                reason="worker_partial",
                missing=worker_result.missing or reasons,
                missing_scope=scope,
            )
        if requirements_unmet:
            return cls._decision(
                renderable=True,
                outcome="partial",
                reason="requirements_unmet",
                missing=worker_result.missing or reasons,
                missing_scope=scope,
            )
        return cls._decision(renderable=True, outcome="grounded", reason="findings_present")

    @classmethod
    def validate_shape(
        cls,
        document: ContentDocument,
        *,
        worker_result: WorkerResult | None,
        shape: ResponseShape | str,
        task_kind: TaskKind | str,
        decision: GroundedAnswerDecision | None = None,
    ) -> GroundedShapeVerdict:
        """Evidence-based acceptance gate for an explicitly requested form.

        ``analysis_too_few_headings`` from :class:`ShapeRecipePolicy` stays a layout
        *diagnostic*; acceptance here is "≥1 finding with evidence and ≥2 sections".
        A refusal/partial document is accepted when it carries ``missing[]`` and a body.
        """
        resolved = ShapeRecipePolicy.coerce(shape)
        recipe = ShapeRecipePolicy.resolve(shape=resolved, task_kind=task_kind)
        if recipe is None:
            return cls._verdict(resolved, satisfied=True, reason="not_applicable")

        verdict = decision or cls.decide(
            worker_result=worker_result,
            task_kind=task_kind,
            response_shape=resolved,
        )

        if verdict.outcome in {"refusal", "partial"}:
            if not verdict.missing:
                return cls._verdict(resolved, satisfied=False, reason="missing_unstated")
            if not document.blocks:
                return cls._verdict(resolved, satisfied=False, reason="refusal_body_missing")
            return cls._verdict(resolved, satisfied=True, reason="ok")

        if not cls._has_evidence(worker_result):
            return cls._verdict(resolved, satisfied=False, reason="evidence_missing")

        if recipe.shape == "document_analysis":
            # The evidence requirement is above; the layout requirement is sections, not
            # heading count (a kv panel / titled callout counts as a section).
            if cls._section_count(document) < _MIN_ANALYSIS_SECTIONS:
                return cls._verdict(resolved, satisfied=False, reason="analysis_sections_missing")
            return cls._verdict(resolved, satisfied=True, reason="ok")

        recipe_verdict = ShapeRecipePolicy.validate(document, recipe)
        if not recipe_verdict.satisfied:
            return cls._verdict(resolved, satisfied=False, reason=recipe_verdict.reason)
        return cls._verdict(resolved, satisfied=True, reason="ok")

    @classmethod
    def prefers_worker_draft(
        cls,
        *,
        grounded_document: ContentDocument,
        worker_result: WorkerResult | None,
        task_kind: TaskKind | str,
        response_shape: ResponseShape | str = RESPONSE_SHAPE_DEFAULT,
        worker_summary: str | None,
    ) -> bool:
        """True when a thin facts-only projection must yield to the worker GFM draft.

        ADR 0014 §5: on a live legal turn the grounded path painted three fragments while
        ``worker_summary`` held a multi-section analysis. Prefer the draft when the
        projected document fails the requested shape **and** the draft itself carries
        that shape's structure (I11 — author remains the worker; Formatter only lays out).

        Applies to every structured recipe (analysis / comparison / plan / inventory),
        not only ``document_analysis``: a table ask that projected «Факты» without a
        table is the same defect as a thin analysis (alive Big-Tech completeness).
        """
        # P4: field/value-grounded findings (requirement_ids) are the answer — never defer
        # to a free-prose draft that drops ``[n]`` citations and checklist coverage.
        if worker_result is not None and any(finding.requirement_ids for finding in worker_result.findings):
            return False
        shape = ShapeRecipePolicy.coerce(response_shape)
        # ``auto`` inherits the analysis floor (historical ADR 0014 path).
        effective: ResponseShape = "document_analysis" if shape in {"document_analysis", "auto"} else shape
        recipe = ShapeRecipePolicy.resolve(shape=effective, task_kind=task_kind)
        if recipe is None:
            return False
        verdict = cls.validate_shape(
            grounded_document,
            worker_result=worker_result,
            shape=effective,
            task_kind=task_kind,
        )
        thin_kinds = cls.analysis_kinds_thin(worker_result, response_shape=effective)
        thin_projection = not verdict.satisfied
        if not (thin_projection or thin_kinds):
            return False
        return cls._draft_satisfies_shape(worker_summary, effective)

    @classmethod
    def finding_kind_count(cls, worker_result: WorkerResult | None) -> int:
        """Distinct ``Finding.kind`` values — the closed analysis taxonomy (alive wave3)."""
        _ = cls
        if worker_result is None or not worker_result.findings:
            return 0
        return len({finding.kind for finding in worker_result.findings})

    @classmethod
    def analysis_kinds_thin(
        cls,
        worker_result: WorkerResult | None,
        *,
        response_shape: ResponseShape | str = RESPONSE_SHAPE_DEFAULT,
    ) -> bool:
        """True when ``document_analysis`` findings collapse to a single kind (≥2 claims).

        Soft prompt «emit ≥2 kinds» is forbidden (055); this is the measurable gate.
        A single finding is not thin — there is nothing to diversify yet.
        """
        if ShapeRecipePolicy.coerce(response_shape) != "document_analysis":
            return False
        if worker_result is None or len(worker_result.findings) < _MIN_ANALYSIS_SECTIONS:
            return False
        return cls.finding_kind_count(worker_result) < _MIN_ANALYSIS_SECTIONS

    @staticmethod
    def _draft_heading_count(worker_summary: str | None) -> int:
        """Count Markdown ``#`` / ``##`` headings in the worker draft (structural, not length)."""
        draft = (worker_summary or "").strip()
        if not draft:
            return 0
        headings = 0
        for line in draft.splitlines():
            stripped = line.lstrip()
            if stripped.startswith(("# ", "## ")):
                headings += 1
        return headings

    @classmethod
    def draft_section_count(cls, worker_summary: str | None) -> int:
        """Authored sections in a worker draft: GFM headings plus fused bold leads.

        A writer that skips ``##`` and puts ``**Оценка:** … **Риски:** …`` in one
        paragraph has still authored sections — ``SectionLabelsPolicy`` restores them at
        the boundary, so they must count here too, or the same draft would be an analysis
        on one run and "prose" on the next (055: shape, not wording).
        """
        draft = (worker_summary or "").strip()
        if not draft:
            return 0
        fused = sum(
            _MIN_ANALYSIS_SECTIONS for paragraph in draft.split("\n\n") if SectionLabelsPolicy.has_fused_sections(paragraph)
        )
        return cls._draft_heading_count(draft) + fused

    @classmethod
    def _draft_satisfies_shape(cls, worker_summary: str | None, shape: ResponseShape) -> bool:
        """Structural GFM floor for preferring a worker draft — no char/phrase magic."""
        draft = (worker_summary or "").strip()
        if not draft:
            return False
        if shape == "document_analysis":
            return cls.draft_section_count(draft) >= _MIN_ANALYSIS_SECTIONS
        if shape == "comparison_table":
            return cls._draft_table_rows(draft) >= 2
        if shape == "plan":
            return cls._draft_ordered_items(draft) >= 2
        if shape == "inventory":
            return cls._draft_bullet_items(draft) >= 2
        return False

    @staticmethod
    def _draft_table_rows(draft: str) -> int:
        """Count GFM table body rows (lines with ``|`` after a separator)."""
        rows = 0
        seen_sep = False
        for line in draft.splitlines():
            stripped = line.strip()
            if "|" not in stripped:
                continue
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            if cells and all(set(cell) <= {"-", ":"} and cell for cell in cells):
                seen_sep = True
                continue
            if seen_sep:
                rows += 1
        return rows

    @staticmethod
    def _draft_ordered_items(draft: str) -> int:
        """Count numbered step lines (``1.`` / ``1)``), structure not wording."""
        pattern = re.compile(r"^\s*\d+[.)]\s+\S")
        return sum(1 for line in draft.splitlines() if pattern.match(line))

    @staticmethod
    def _draft_bullet_items(draft: str) -> int:
        """Count unordered list lines (``-`` / ``*``), structure not wording."""
        pattern = re.compile(r"^\s*[-*]\s+\S")
        return sum(1 for line in draft.splitlines() if pattern.match(line))

    @staticmethod
    def _has_evidence(worker_result: WorkerResult | None) -> bool:
        """True when at least one finding carries a measured anchor (I1, read-only)."""
        return worker_result is not None and any(finding.evidence for finding in worker_result.findings)

    @staticmethod
    def _section_count(document: ContentDocument) -> int:
        """Structural sections a reader can scan: heading, kv panel, titled callout."""
        count = 0
        for block in document.blocks:
            titled_callout = isinstance(block, CalloutBlock) and bool((block.title or "").strip())
            if isinstance(block, HeadingBlock | KeyValueBlock) or titled_callout:
                count += 1
        return count

    @staticmethod
    def _decision(
        *,
        renderable: bool,
        outcome: GroundedOutcome,
        reason: str,
        missing: tuple[str, ...] = (),
        missing_scope: MissingScope = "coverage",
    ) -> GroundedAnswerDecision:
        return GroundedAnswerDecision(
            renderable=renderable,
            outcome=outcome,
            reason=reason,
            missing=missing,
            missing_scope=missing_scope,
        )

    @staticmethod
    def _verdict(shape: ResponseShape, *, satisfied: bool, reason: str) -> GroundedShapeVerdict:
        return GroundedShapeVerdict(shape=shape, satisfied=satisfied, reason=reason)


__all__ = [
    "GroundedAnswerDecision",
    "GroundedAnswerPolicy",
    "GroundedOutcome",
    "GroundedShapeVerdict",
]
