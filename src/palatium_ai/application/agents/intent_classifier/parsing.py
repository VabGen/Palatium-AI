# src/palatium_ai/application/agents/intent_classifier/parsing.py

"""Deterministic parsing for IntentClassifier LLM JSON output."""

from __future__ import annotations

from typing import cast

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.intent import IntentClassifierOutput, TaskKind, UnderspecificationKind
from palatium_ai.domain.agents.user_choice_intent import UserChoiceIntentPolicy
from palatium_ai.domain.llm.json_codec import loads_llm_json
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOTS
from palatium_ai.domain.policies.grounding import GroundingPolicy
from palatium_ai.domain.policies.identity_ask import IdentityAskPolicy
from palatium_ai.domain.policies.memory_mutation import MemoryMutationPolicy
from palatium_ai.domain.policies.shape import ShapeRecipePolicy
from palatium_ai.domain.policies.transform import TransformPolicy
from palatium_ai.domain.policies.types import (
    ATTACHMENT_FOCUS_DEFAULT,
    FILE_REFERENCE_DEFAULT,
    TASK_CLASS_DEFAULT,
    TASK_CLASSES,
    AttachmentFocus,
    AttachmentKind,
    AttachmentScope,
    FileReferenceKind,
    GroundingMode,
    IdentityAskAxis,
    MemoryMutationKind,
    TaskClass,
    TransformationKind,
)

#: Closed ProfileSlot labels + retired wire aliases (migrated in IdentityAskPolicy).
_VALID_IDENTITY_ASK_AXES: frozenset[str] = frozenset(
    {"none", *PROFILE_SLOTS, "name", "location", "name_and_location"},
)

_VALID_TASK_KINDS: frozenset[str] = frozenset(
    {
        "capability_discovery",
        "knowledge_request",
        # P7 step 3: accepted on the wire so a model that emits the documented label is not
        # silently defaulted. Continuity still owns the verdict — a source signal demotes
        # the label back to ``knowledge_request`` (``GeneralTaskPolicy``), so accepting it
        # here only makes the parser honest about the documented closed set.
        "general_request",
        "multi_step_workflow",
        "tool_execution",
        "response_formatting",
        "social_conversation",
        "identity_question",
        "clarification_needed",
    },
)

_VALID_UNDERSPEC: frozenset[str] = frozenset({"none", "open_text", "discrete_choice"})
_VALID_MEMORY_MUTATIONS: frozenset[str] = frozenset({"none", "save", "forget"})
_VALID_ATTACHMENT_SCOPES: frozenset[str] = frozenset({"auto", "all", "single"})
_VALID_ATTACHMENT_KINDS: frozenset[str] = frozenset({"any", "image", "document"})
_VALID_ATTACHMENT_FOCUS: frozenset[str] = frozenset({"current_uploads", "none"})


def parse_classifier_output(raw_content: str, *, has_thread_files: bool = False) -> IntentClassifierOutput:
    """Parse JSON LLM response into IntentClassifierOutput.

    ``has_thread_files`` is the structural precondition for the ``thread_file`` axis:
    a re-read can only target a file the dialog actually holds, so the label is
    down-coerced to ``none`` otherwise (code > model prose, 055).
    """
    payload = loads_llm_json(raw_content)
    if not isinstance(payload, dict):
        msg = "Intent classifier JSON must be an object"
        raise ValueError(msg)
    task_kind = _coerce_task_kind(payload.get("task_kind"), present="task_kind" in payload)
    task_class, task_class_label_present = _coerce_task_class(payload.get("task_class"), present="task_class" in payload)
    # A confidence claim only means something about a label we kept: when the parser had
    # to default the class, the claim is discarded too (0.0 < the gate → safe path).
    task_class_confidence = (
        _coerce_task_class_confidence(payload.get("task_class_confidence")) if task_class_label_present else 0.0
    )
    requires_mcp = bool(payload.get("requires_mcp", False))
    if task_kind in {"social_conversation", "identity_question"}:
        # Neither axis is meaningful on a turn that answers from persona/profile: a
        # mislabeled MCP ask would route a stored fact through a tool (055).
        requires_mcp = False
    raw_capabilities = payload.get("candidate_capabilities", [])
    capabilities: tuple[str, ...] = (
        tuple(str(item) for item in raw_capabilities if str(item)) if isinstance(raw_capabilities, list) else ()
    )
    grounding = _coerce_grounding(payload.get("grounding"), task_kind=task_kind, capabilities=capabilities)
    grounding_reason = str(payload.get("grounding_reason") or payload.get("reason") or "")[:500]
    transformation = _coerce_transformation(payload.get("transformation"))
    file_reference = _coerce_file_reference(
        payload.get("file_reference"),
        has_thread_files=has_thread_files,
    )
    memory_mutation, memory_text, memory_key = _coerce_memory_mutation(payload)
    residual_ask = _coerce_bool_flag(payload.get("residual_ask")) and memory_mutation != "none"
    attachment_scope = _coerce_attachment_scope(payload.get("attachment_scope"))
    attachment_kind = _coerce_attachment_kind(payload.get("attachment_kind"))
    attachment_focus = _coerce_attachment_focus(payload.get("attachment_focus"))
    requires_user_choice = _coerce_bool_flag(payload.get("requires_user_choice"))
    underspecification_kind = _coerce_underspecification_kind(payload)
    if memory_mutation != "none":
        # A mutation is an execution, never a menu: the gate owns the HITL card (020).
        requires_user_choice = False
        underspecification_kind = "none"
        if not residual_ask:
            # A bare «запомни …» leaves the pipeline before generation, so the command
            # owns task_kind. A mixed ask keeps the classifier's label for its *other*
            # half: forcing tool_execution there would route the question to a tool.
            task_kind = "tool_execution"
            requires_mcp = True
    # Axis after final task_kind: a remapped mutation must not keep a location ask.
    identity_ask_axis = IdentityAskPolicy.coerce_for_task(
        task_kind=task_kind,
        identity_ask_axis=_coerce_identity_ask_axis(payload.get("identity_ask_axis")),
    )

    return UserChoiceIntentPolicy.normalize(
        IntentClassifierOutput(
            task_kind=task_kind,
            task_class=task_class,
            task_class_confidence=task_class_confidence,
            requires_mcp=requires_mcp,
            requires_user_choice=requires_user_choice,
            underspecification_kind=underspecification_kind,
            candidate_capabilities=capabilities,
            grounding=grounding,
            grounding_reason=grounding_reason,
            transformation=transformation,
            file_reference=file_reference,
            identity_ask_axis=identity_ask_axis,
            attachment_scope=attachment_scope,
            attachment_kind=attachment_kind,
            attachment_focus=attachment_focus,
            response_shape=ShapeRecipePolicy.coerce(payload.get("response_shape")),
            memory_mutation=memory_mutation,
            memory_text=memory_text,
            memory_key=memory_key,
            residual_ask=residual_ask,
            confidence=float(payload.get("confidence", 0.0)),
            reasoning=str(payload.get("reasoning", "No reasoning provided")),
        ),
    )


def _coerce_identity_ask_axis(value: object) -> IdentityAskAxis:
    if not isinstance(value, str):
        return "none"
    raw = value.strip()
    if raw not in _VALID_IDENTITY_ASK_AXES:
        return "none"
    # Migrate legacy aliases before the domain model sees them (checkpoints/logs).
    return IdentityAskPolicy.normalize(raw)


def _coerce_memory_mutation(payload: dict[str, object]) -> tuple[MemoryMutationKind, str, str]:
    """Validate the mutation axis; a label without a payload is not actionable.

    Code owns the invariant (055): a mutation always routes as a tool execution with
    a bounded statement + entry-key hint, so the gate can stage a HITL card instead of
    a worker claiming the write.
    """
    raw = payload.get("memory_mutation")
    kind: MemoryMutationKind = (
        cast("MemoryMutationKind", raw.strip()) if isinstance(raw, str) and raw.strip() in _VALID_MEMORY_MUTATIONS else "none"
    )
    if kind == "none":
        return "none", "", ""
    text = MemoryMutationPolicy.coerce_text(payload.get("memory_text"))
    if not text:
        return "none", "", ""
    return kind, text, MemoryMutationPolicy.coerce_key(payload.get("memory_key"), text=text)


def _coerce_attachment_scope(raw: object) -> AttachmentScope:
    """Unknown/absent labels fall back to ``auto`` — never to a HITL guess (055)."""
    if isinstance(raw, str) and raw.strip() in _VALID_ATTACHMENT_SCOPES:
        return cast("AttachmentScope", raw.strip())
    return "auto"


def _coerce_attachment_kind(raw: object) -> AttachmentKind:
    """Unknown/absent labels mean "no modality filter" — selection stays deterministic."""
    if isinstance(raw, str) and raw.strip() in _VALID_ATTACHMENT_KINDS:
        return cast("AttachmentKind", raw.strip())
    return "any"


def _coerce_attachment_focus(raw: object) -> AttachmentFocus:
    """Absent/unknown labels keep the uploads in scope (fail-safe: evidence > silence)."""
    if isinstance(raw, str) and raw.strip() in _VALID_ATTACHMENT_FOCUS:
        return cast("AttachmentFocus", raw.strip())
    return ATTACHMENT_FOCUS_DEFAULT


def _coerce_bool_flag(raw: object) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() in {"1", "true", "yes"}
    return False


def _coerce_underspecification_kind(payload: dict[str, object]) -> UnderspecificationKind:
    raw = payload.get("underspecification_kind")
    if isinstance(raw, str) and raw.strip() in _VALID_UNDERSPEC:
        return cast("UnderspecificationKind", raw.strip())
    return "none"


def _coerce_task_kind(value: object, *, present: bool = True) -> TaskKind:
    """Unknown labels take the default answer path — never a clarification (055).

    Observer only (D9-1): the substitution is counted by
    ``intent_label_defaulted_total{kind}`` with a closed set — ``absent`` (the key is not
    in the payload) or ``unknown`` (a value that is not a ``TaskKind``, including JSON
    ``null``). Routing does not change: a counter may not move the turn. The raw label
    never becomes a label or a log field — it is model text that can echo the user's
    message (020).
    """
    if isinstance(value, str) and value.strip() in _VALID_TASK_KINDS:
        return cast("TaskKind", value.strip())
    agent_metrics.record_intent_label_defaulted("unknown" if present else "absent")
    return "knowledge_request"


def _coerce_task_class(value: object, *, present: bool = True) -> tuple[TaskClass, bool]:
    """Unknown/absent class → ``general_task`` (the safe path), never a refusal.

    P9 C2: the axis feeds policy branches, so a guess must not be invented for a label
    the model did not emit. ``general_task`` keeps source verification and the LLM
    answer; only the strict field-value check (C3) is withheld. The second value says
    whether a real label survived, so the confidence claim is dropped with a default.
    """
    if isinstance(value, str) and value.strip() in TASK_CLASSES:
        return cast("TaskClass", value.strip()), True
    agent_metrics.record_intent_task_class_defaulted("unknown" if present else "absent")
    return TASK_CLASS_DEFAULT, False


def _coerce_task_class_confidence(raw: object) -> float:
    """Absent/garbage confidence is ``0.0``: below the gate, so the class is unused."""
    if isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        return min(1.0, max(0.0, float(raw)))
    if isinstance(raw, str):
        try:
            return min(1.0, max(0.0, float(raw.strip())))
        except ValueError:
            return 0.0
    return 0.0


def _coerce_grounding(
    value: object,
    *,
    task_kind: TaskKind,
    capabilities: tuple[str, ...],
) -> GroundingMode:
    """Invalid/missing → optional. Soft defaults for social/compose when omitted."""
    if task_kind == "identity_question":
        # The answer is a stored fact: retrieval cannot improve it, and a "required"
        # label would fail I2 closed on a turn that never reads a document.
        return "none"
    mode = GroundingPolicy.coerce_mode(value)
    if isinstance(value, str) and value.strip() in {"required", "optional", "none"}:
        return mode
    if task_kind == "social_conversation":
        return "none"
    caps = {c.strip().lower() for c in capabilities if c.strip()}
    if "compose" in caps:
        return "none"
    return mode


def _coerce_transformation(value: object) -> TransformationKind:
    return TransformPolicy.coerce(value)


def _coerce_file_reference(value: object, *, has_thread_files: bool) -> FileReferenceKind:
    """Unknown labels / absent thread files → ``none`` (never a storage read by guess)."""
    if not has_thread_files:
        return FILE_REFERENCE_DEFAULT
    if isinstance(value, str) and value.strip() == "thread_file":
        return "thread_file"
    return FILE_REFERENCE_DEFAULT
