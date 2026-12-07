# src/palatium_ai/domain/policies/presentation.py

"""Who owns the user-visible deliverable on one turn (single-writer contract).

The axis is orthogonal to ``StreamingContract`` and to the Formatter's generation
mode: it answers *who writes the final text*, not *how it is painted*. Exactly one
component may own it (055) — otherwise the client receives a draft and then a
rewritten answer, which is the visual replacement this wave removes.

``worker`` is eligible when the worker's answer already *is* the deliverable:
knowledge / tool / multi-step asks without a composition request. Everything that
asks for authored composition (restructure, comparison/plan layout, choice/clarify,
verbatim extraction, revision) stays ``formatter``-owned. Since A-серия (ADR-0014) an
explicit ``document_analysis``/``inventory``/``prose`` request does *not* move the
writer: those shapes are compositions of the worker's measured findings, not new
content.

The fallback to the Formatter LLM when a worker-owned turn cannot be rendered
deterministically (zero blocks, truncation, locale mismatch) is applied by the
caller — this policy only decides ownership, never quality (055).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from palatium_ai.domain.policies.types import (
    RESPONSE_SHAPE_DEFAULT,
    PresentationOwner,
    ResponseShape,
    TaskKind,
    TransformationKind,
    UnderspecificationKind,
)

#: Task kinds whose answer is written by the worker when no composition is requested.
#: ``general_request`` (P7 step 3) belongs here by construction: code review, a
#: calculation and an explanation are *authored* by the worker that reasoned them out —
#: the Formatter can only paint prior data, so handing the general turn to it would mean
#: a second writer over content nobody measured.
WORKER_OWNED_TASK_KINDS: frozenset[str] = frozenset(
    {"knowledge_request", "general_request", "tool_execution", "multi_step_workflow"},
)

#: Shapes a worker-owned turn can still render from its own measured findings (A-серия,
#: ADR-0014). They are *compositions of evidence* — section headings over findings, an
#: unordered catalogue, plain prose — not new content, so handing them to the Formatter
#: would buy a second writer for nothing. Deliberately absent: ``comparison_table`` (a
#: side-by-side layout needs a composition decision) and ``plan`` (an ordered process is
#: authored, not quoted). An explicit request for those keeps the Formatter as the writer.
WORKER_RENDERABLE_SHAPES: frozenset[str] = frozenset(
    {RESPONSE_SHAPE_DEFAULT, "document_analysis", "inventory", "prose"},
)


class PresentationOwnershipDecision(BaseModel):
    """Outcome of ``PresentationOwnershipPolicy`` for one turn."""

    model_config = {"frozen": True}

    owner: PresentationOwner
    reason: str = Field(min_length=1, max_length=128)


class PresentationOwnershipPolicy:
    """Pure decision: worker owns the answer unless the turn asks for composition."""

    @classmethod
    def decide(
        cls,
        *,
        task_kind: TaskKind | str,
        transformation: TransformationKind | str = "none",
        requires_user_choice: bool = False,
        underspecification_kind: UnderspecificationKind | str = "none",
        candidate_capabilities: tuple[str, ...] = (),
        revision_requested: bool = False,
        response_shape: ResponseShape | str = RESPONSE_SHAPE_DEFAULT,
        rollout_allows: bool = True,
    ) -> PresentationOwnershipDecision:
        """Return the single writer for the turn (deterministic, no I/O)."""
        if not rollout_allows:
            return cls._formatter("rollout_excluded")
        if task_kind not in WORKER_OWNED_TASK_KINDS:
            return cls._formatter("task_kind")
        blockers = (
            (transformation == "restructure", "restructure_requested"),
            (requires_user_choice, "requires_user_choice"),
            (underspecification_kind != "none", "underspecified"),
            (revision_requested, "revision_requested"),
            # ``response_shape`` is no longer a blanket blocker (A-серия, ADR-0014): the worker
            # can render an evidence-backed analysis/inventory/prose from its own findings, so
            # only the shapes that require authored composition keep the Formatter as writer.
            (response_shape_to_formatter(response_shape), "shape_requested"),
            (
                "verbatim_extraction" in {cap.strip().lower() for cap in candidate_capabilities},
                "verbatim_requested",
            ),
        )
        for failed, reason in blockers:
            if failed:
                return cls._formatter(reason)
        return PresentationOwnershipDecision(owner="worker", reason="eligible")

    @staticmethod
    def _formatter(reason: str) -> PresentationOwnershipDecision:
        return PresentationOwnershipDecision(owner="formatter", reason=reason)


def response_shape_to_formatter(shape: ResponseShape | str) -> bool:
    """Whether this explicit shape must be authored by the Formatter (A-серия, ADR-0014).

    ``auto`` and the evidence compositions (analysis / inventory / prose) are renderable
    from the worker's own findings, so they do not by themselves move the writer. The
    two authored layouts — ``comparison_table`` (side-by-side decision) and ``plan``
    (an ordered process nobody quoted) — do. An unknown label is already coerced to
    ``auto`` by ``ShapeRecipePolicy`` at the call site, so it lands in the renderable set.
    """
    coerced = shape if isinstance(shape, str) else RESPONSE_SHAPE_DEFAULT
    return coerced.strip() not in WORKER_RENDERABLE_SHAPES
