"""G12 seam: the measured trust state must cross the Formatter agent boundary.

The live defect (2026-12-09, P8 step 4 item 2). ``build_formatter_input`` stamped
``verified`` from ``tool_evidence`` (a successful ``edms.get_current_user``), the Formatter
took the LLM path, and the published document carried ``provenance='not_applicable'`` —
the *field default*, not a measurement. The stamp stopped at
``formatter_to_agent_input``: the ``AgentInput.context`` wire carried neither
``provenance`` nor the assumption axes, so ``decode_formatter_input`` rebuilt the input
from defaults and ``TrustNotices.apply`` rendered the default at the trust boundary.

The contract pinned here:

* the node's stamp reaches the document on the LLM path (not only on the fast/worker
  paths, which never cross the wire);
* the assumption axis (ADR 0023) crosses the same wire — it was dropped silently;
* a value outside the closed set decodes to ``not_applicable``, never ``verified``:
  a typo cannot earn a guarantee (ADR 0022).
"""

from __future__ import annotations

from typing import Any

from palatium_ai.application.agents.formatter.parsing import align_formatter_meta, decode_formatter_input
from palatium_ai.application.orchestration.agent_bridge import formatter_to_agent_input
from palatium_ai.application.orchestration.node_inputs import build_formatter_input
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.researcher import ResearcherOutput, ResearcherTaskResult
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock, ProvenanceState


def _tool_execution() -> ResearcherTaskResult:
    """A read tool that executed and returned a non-empty payload (measured evidence)."""
    return ResearcherTaskResult(
        task_id="task-1",
        agent_role="researcher",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=ResearcherOutput(
            summary='{"employee_id": "…", "roles": ["Делопроизводитель"]}',
            confidence=0.9,
            tool_evidence=("edms.get_current_user",),
        ),
        tool_evidence=("edms.get_current_user",),
    )


def _state(**extra: object) -> dict[str, Any]:
    state: dict[str, Any] = {
        "task_id": "task-1",
        "user_text": "кто я в СЭД?",
        "thread_id": "thread-1",
        "response_locale": "ru-RU",
        "classification": IntentTaskResult(
            task_id="task-1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            requires_review=False,
            output=IntentClassifierOutput(
                task_kind="knowledge_request",
                requires_mcp=True,
                candidate_capabilities=("edms",),
                confidence=0.9,
                reasoning="Self-card question routed to the SED.",
            ),
        ),
        "execution": _tool_execution(),
    }
    state.update(extra)
    return state


def _document() -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="Вы — Ковалёв Алексей Сергеевич."),),
        meta=DocumentMeta(confidence=0.9),
    )


def _wire(task_input: Any) -> dict[str, str]:
    agent_input = formatter_to_agent_input(task_input, trace_id="trace-1", thread_id="thread-1")
    return agent_input.context


# ── The node measures ``verified`` from the tool payload (already true before the seam) ──


def test_a_read_tool_payload_is_stamped_verified_at_the_node() -> None:
    state = _state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    assert task_input.provenance == "verified"


# ── The measurement survives the wire and lands on the document ──────────────────────────


def test_the_measured_label_survives_the_agent_wire() -> None:
    """Before the fix the decoded input fell back to ``not_applicable`` (G12)."""
    state = _state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    decoded = decode_formatter_input(_wire(task_input))

    assert decoded.provenance == "verified"


def test_every_closed_state_round_trips_unchanged() -> None:
    state = _state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    for value in ("verified", "unverified", "not_applicable"):
        stamped = task_input.model_copy(update={"provenance": value})
        assert decode_formatter_input(_wire(stamped)).provenance == value


def test_the_boundary_writes_the_measured_label_to_the_document() -> None:
    """The regression in one assertion: ``align_formatter_meta`` wrote the default."""
    state = _state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    decoded = decode_formatter_input(_wire(task_input))
    document = align_formatter_meta(_document(), decoded)

    assert document.meta.provenance == "verified"


# ── Fail closed: a value outside the owner's vocabulary earns nothing ────────────────────


def test_an_unknown_label_decodes_to_not_applicable_never_verified() -> None:
    state = _state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]
    context = _wire(task_input)
    context["provenance"] = "probably_fine"

    decoded = decode_formatter_input(context)

    assert decoded.provenance == "not_applicable"
    assert align_formatter_meta(_document(), decoded).meta.provenance == "not_applicable"


def test_a_missing_label_is_not_a_verified_one() -> None:
    """An older in-flight turn has no key: "no check applied", not a guarantee."""
    state = _state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]
    context = _wire(task_input)
    context.pop("provenance")

    assert decode_formatter_input(context).provenance == "not_applicable"


# ── The same wire carried the assumption axis; it was dropped the same way ───────────────


def _assumption_state() -> dict[str, Any]:
    classification = _state()["classification"]
    assert classification.output is not None
    return {
        **_state(),
        "classification": classification.model_copy(
            update={
                "output": classification.output.model_copy(
                    update={
                        "uncertainty_disposition": "default_with_mark",
                        "uncertainty_reason": "clarify_demoted_unjustified",
                    }
                )
            }
        ),
    }


def test_the_assumption_axis_survives_the_same_wire() -> None:
    state = _assumption_state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    decoded = decode_formatter_input(_wire(task_input))

    assert decoded.uncertainty_disposition == "default_with_mark"
    assert decoded.assumption_basis == "clarify_demoted_unjustified"
    assert decoded.uncertainty_reason == "clarify_demoted_unjustified"


def test_the_boundary_paints_the_assumption_notice_it_was_given() -> None:
    """§4 notice (ADR 0023) is live on the LLM path only if the axis crosses the wire."""
    state = _assumption_state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    decoded = decode_formatter_input(_wire(task_input))
    document = align_formatter_meta(_document(), decoded)

    assert document.meta.assumption == "assumed"
    assert document.meta.assumption_basis == "clarify_demoted_unjustified"


def test_an_unknown_disposition_switches_the_assumption_axis_off() -> None:
    state = _assumption_state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]
    context = _wire(task_input)
    context["uncertainty_disposition"] = "unknown"

    decoded = decode_formatter_input(context)

    assert decoded.uncertainty_disposition is None
    assert align_formatter_meta(_document(), decoded).meta.assumption == "none"


def test_a_typed_label_is_still_a_measurement_not_free_text() -> None:
    """The closed set is the type's own vocabulary, so a decoder cannot drift from it."""
    state = _state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]
    context = _wire(task_input)

    decoded = decode_formatter_input(context)

    assert isinstance(decoded.provenance, str)
    assert decoded.provenance in ("verified", "unverified", "not_applicable")
    # No second copy of the vocabulary on the wire: the value is the Literal itself.
    from palatium_ai.domain.policies.provenance import PROVENANCE_STATES

    assert set(PROVENANCE_STATES) == {"verified", "unverified", "not_applicable"}


def _render(*, provenance: ProvenanceState) -> ContentDocument:
    state = _state()
    task_input = build_formatter_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]
    stamped = task_input.model_copy(update={"provenance": provenance})
    return align_formatter_meta(_document(), decode_formatter_input(_wire(stamped)))


def test_only_unverified_paints_the_notice_on_this_path() -> None:
    """The label and the banner stay one render point: no notice on ``verified``/``n/a``."""
    assert _render(provenance="verified").blocks[0].type == "paragraph"
    assert _render(provenance="not_applicable").blocks[0].type == "paragraph"
    assert _render(provenance="unverified").blocks[0].type == "callout"
