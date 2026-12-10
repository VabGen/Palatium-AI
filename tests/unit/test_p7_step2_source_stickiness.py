"""P7 Step 2 — the answer world is decided by the ask, not by what sits in the thread.

Owner decisions (2026-12-06) this module pins:

* **A2** — ``ATTACHMENT_FOCUS_DEFAULT = none``; a thread file answers only a *referential*
  follow-up over a file-bound prior (or an explicit file signal). A bare ``kind`` label
  (``answer`` / ``format``) is not a file signal: «сделай таблицей» formats the previous
  answer, it does not re-read the contract.
* **A4** — grounding, the refusal gate and the value fast path engage only when the source
  decision needs a source (``attachment`` / ``knowledge`` / ``edms``). ``memory_facts`` and
  ``dialog_transcript`` are answered from stored/dialog text, so ``required`` there asks a
  worker for evidence the turn never meant to collect.

Each test names the metric it moves: «source-leak rate» = fence with the file on a turn
whose ask carries no file signal.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.application.agents.researcher.llm_research import value_grounded_fence_output
from palatium_ai.application.orchestration import selectors
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.researcher import ResearcherInput
from palatium_ai.domain.attachments.context import AttachmentContextBlock, AttachmentTurnContext
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.answer_source import (
    AnswerSourceInputs,
    AnswerSourcePolicy,
    information_need_for,
)
from palatium_ai.domain.policies.continuity import ContinuityPolicy
from palatium_ai.domain.types.axes import ATTACHMENT_FOCUS_DEFAULT

_NOW = datetime(2026, 12, 6, 18, 0, tzinfo=UTC)


def _intent(**overrides: object) -> IntentClassifierOutput:
    payload: dict[str, object] = {
        "task_kind": "knowledge_request",
        "requires_mcp": True,
        "grounding": "optional",
        "confidence": 0.9,
        "reasoning": "p7-step2",
    }
    payload.update(overrides)
    return IntentClassifierOutput(**payload)  # type: ignore[arg-type]


def _window() -> DialogTurnWindow:
    """A dialog that once uploaded a contract and answered from it."""
    return DialogTurnWindow(
        thread_id="thread-p7",
        turns=(
            DialogTurn(
                thread_id="thread-p7",
                role="user",
                content="перечитай файл договора",
                seq=0,
                created_at=_NOW,
            ),
            DialogTurn(
                thread_id="thread-p7",
                role="assistant",
                content="Договор аренды, срок 11 месяцев.",
                seq=1,
                created_at=_NOW,
            ),
        ),
        limit=12,
    )


# --------------------------------------------------------------------------------------
# A2 — the policy matrix: presence of a file is not a request to answer from it
# --------------------------------------------------------------------------------------


def test_a_thread_file_does_not_answer_a_fresh_question() -> None:
    """The 34.4 % leak: same thread file, ask with no file signal → knowledge world."""
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="Какие сроки хранения персональных данных?",
            has_thread_files=True,
            prior_user_file_bound=True,
            refers_to_prior=False,
        )
    )

    assert decision.source == "knowledge_corpus"
    assert decision.reason == "default_knowledge"
    assert information_need_for(decision.source) == "knowledge"


def test_a_referential_follow_up_over_a_file_bound_prior_keeps_the_file() -> None:
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="а что там про оплату?",
            has_thread_files=True,
            prior_user_file_bound=True,
            refers_to_prior=True,
        )
    )

    assert decision.source == "thread_attachments"
    assert decision.reason in {"referential_prior_file", "elliptical_prior_file"}
    assert information_need_for(decision.source) == "attachment"


def test_referential_alone_is_not_enough_when_the_prior_answer_was_not_file_bound() -> None:
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="а подробнее?",
            has_thread_files=True,
            prior_user_file_bound=False,
            refers_to_prior=True,
        )
    )

    assert decision.source == "knowledge_corpus"


def test_this_turn_upload_always_answers_its_own_ask() -> None:
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="что в этом файле?",
            has_turn_attachments=True,
            has_thread_files=True,
            refers_to_prior=False,
        )
    )

    assert decision.source == "thread_attachments"
    assert decision.reason == "this_turn_upload"


def test_an_explicit_file_signal_still_promotes_the_thread_file() -> None:
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="перечитай файл договора",
            has_thread_files=True,
            thread_file_named=True,
            prior_user_file_bound=False,
            refers_to_prior=False,
        )
    )

    assert decision.source == "thread_attachments"


def test_a_bare_format_kind_is_not_a_file_signal() -> None:
    """«сделай таблицей» after an upload: the transform formats the prior answer (H-e)."""
    contextualizer = ContextualizerOutput(
        rewritten_query="сделай таблицей",
        continuation_kind="format",
        refers_to_prior=False,
        confidence=0.9,
        reasoning="continuation shell only, no file referent",
    )

    effective = ContinuityPolicy.resolve(
        contextualizer=contextualizer,
        dialog=_window(),
        raw_intent=_intent(
            file_reference="thread_file",
            attachment_scope="single",
            grounding="required",
        ),
        user_text="сделай таблицей",
        has_thread_files=True,
        thread_file_named=False,
    )

    assert effective.answer_source != "thread_attachments"
    assert effective.file_reference != "thread_file"


def test_a_referential_format_turn_keeps_the_thread_file() -> None:
    """Same shell, but the user points back at the prior turn → the file is the referent."""
    contextualizer = ContextualizerOutput(
        rewritten_query="сделай таблицей то, что в договоре",
        continuation_kind="format",
        refers_to_prior=True,
        confidence=0.9,
        reasoning="explicit back-reference to the file answer",
    )

    effective = ContinuityPolicy.resolve(
        contextualizer=contextualizer,
        dialog=_window(),
        raw_intent=_intent(
            file_reference="thread_file",
            attachment_scope="single",
            grounding="required",
        ),
        user_text="сделай таблицей",
        has_thread_files=True,
        thread_file_named=False,
    )

    assert effective.answer_source == "thread_attachments"
    assert effective.file_reference == "thread_file"


# --------------------------------------------------------------------------------------
# A2 — the focus default itself
# --------------------------------------------------------------------------------------


def test_the_focus_default_is_fail_closed() -> None:
    assert ATTACHMENT_FOCUS_DEFAULT == "none"


def _classification(*, focus: str | None) -> IntentTaskResult:
    output = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        confidence=0.9,
        reasoning="focus under test",
    )
    if focus is not None:
        output = output.model_copy(update={"attachment_focus": focus})  # type: ignore[arg-type]
    return IntentTaskResult(
        task_id="task-p7",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=output,
    )


def _state_with_upload(*, focus: str | None) -> AgentGraphState:
    block = AttachmentContextBlock(
        attachment_id=uuid4(),
        filename="Договор.docx",
        source="attachment",
        fenced_text="Договор аренды, срок 11 месяцев.",
        action="allow",
    )
    return {  # type: ignore[return-value]
        "task_id": "task-p7",
        "thread_id": "thread-p7",
        "user_text": "что в файле про срок?",
        "untrusted_context": block.fenced_text,
        "attachment_context": AttachmentTurnContext(blocks=(block,)),
        "classification": _classification(focus=focus),
    }


def test_an_explicit_none_disowns_even_this_turns_upload() -> None:
    assert selectors.uploads_in_scope(_state_with_upload(focus="none")) is False


def test_an_explicit_current_uploads_keeps_this_turns_upload() -> None:
    assert selectors.uploads_in_scope(_state_with_upload(focus="current_uploads")) is True


def test_a_malformed_focus_label_is_not_consent() -> None:
    """The fail-closed default replaced the old «missing means yes» reading (A2)."""
    from palatium_ai.application.agents.intent_classifier.parsing import parse_classifier_output

    parsed = parse_classifier_output(
        '{"task_kind": "knowledge_request", "requires_mcp": false, "attachment_focus": "bogus", '
        '"confidence": 0.9, "reasoning": "x"}',
    )

    assert parsed.attachment_focus == "none"


# --------------------------------------------------------------------------------------
# A4 — grounding engages only when a source must answer
# --------------------------------------------------------------------------------------


def test_information_need_is_a_projection_of_the_source_decision() -> None:
    assert information_need_for("thread_attachments") == "attachment"
    assert information_need_for("knowledge_corpus") == "knowledge"
    assert information_need_for("edms_corpus") == "edms"
    assert information_need_for("memory_facts") == "none"
    assert information_need_for("dialog_transcript") == "none"
    assert information_need_for("none") == "none"


def test_a_sourceless_turn_never_requires_worker_evidence() -> None:
    """Phatic ask mislabelled as ``knowledge_request``: no source → no grounding gate."""
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(grounding="required"),
        user_text="привет",
        has_thread_files=True,
        thread_file_named=False,
    )

    assert effective.answer_source == "none"
    assert effective.grounding == "none"
    assert "A4" in effective.grounding_reason


def test_a_gate_raised_grounding_is_not_lowered_by_the_source_projection() -> None:
    """A4 lowers only what Intent declared — never a fail-closed raise by the gate.

    An empty-thread knowledge ask that Intent marked ``optional`` is raised to
    ``required`` by ``ClarificationGatePolicy`` (retrieve then refuse). Clamping that
    back to ``none`` because the source read as phatic/``none`` is how a degraded
    classification turned a no-call refusal into a free-form research pass
    (``test_intent_retry_grants_one_retry``: the turn spent a third model call).
    """
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(grounding="optional"),
        user_text="привет",
        has_thread_files=False,
        thread_file_named=False,
    )

    assert effective.grounding == "required"
    assert "A4" not in effective.grounding_reason


def test_a_transcript_answer_needs_no_source_evidence() -> None:
    """A dialog-meta ask is answered from the transcript, not from a corpus."""
    contextualizer = ContextualizerOutput(
        rewritten_query="о чем я тебя спрашивал?",
        continuation_kind="answer",
        refers_to_prior=True,
        confidence=0.9,
        reasoning="dialog meta",
    )

    effective = ContinuityPolicy.resolve(
        contextualizer=contextualizer,
        dialog=_window(),
        raw_intent=_intent(grounding="required"),
        user_text="о чем я тебя спрашивал?",
        has_thread_files=True,
        thread_file_named=False,
    )

    assert effective.answer_source == "dialog_transcript"
    assert effective.grounding == "none"


def _packet(*, answer_source: str) -> ContextPacket:
    return ContextPacket(
        task_id="t-p7",
        user_text="какой УНП у поставщика?",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer over the fence",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            capability="attachments",
            requires_tool_call=False,
            rationale="test",
        ),
        context_summary="fence",
        untrusted_context=(
            "<<<UNTRUSTED_TOOL_OUTPUT source=attachment:"
            f"{uuid4()}:Договор.docx>>>\n"
            "Поставщик: ООО «Альфа», УНП 100000111.\n"
            "<<<END_UNTRUSTED_TOOL_OUTPUT>>>"
        ),
        answer_source=answer_source or "none",  # type: ignore[arg-type]
    )


def _task_input(*, answer_source: str) -> ResearcherInput:
    return ResearcherInput(
        task_id="t-p7",
        context_packet=_packet(answer_source=answer_source),
        answer_source=answer_source,
        # P9 C3: the fence value fast path is the work product of an *extraction*; the
        # class travels with its confidence and is the only license for it (SPEC-009).
        task_class="extraction",
        task_class_confidence=0.95,
    )


def test_the_value_fast_path_reads_only_a_turn_that_needs_a_source() -> None:
    """P7-A4: engage for attachment / knowledge / edms; stop when the turn needs none."""
    from uuid import UUID

    task_id = UUID(int=1)
    own = value_grounded_fence_output(
        _task_input(answer_source="thread_attachments"),
        task_id=task_id,
        confidence_threshold=0.5,
    )
    knowledge = value_grounded_fence_output(
        _task_input(answer_source="knowledge_corpus"),
        task_id=task_id,
        confidence_threshold=0.5,
    )
    sourceless = value_grounded_fence_output(
        _task_input(answer_source="memory_facts"),
        task_id=task_id,
        confidence_threshold=0.5,
    )

    assert own is not None, "a field-worded ask over this turn's upload is the fast path"
    assert knowledge is not None, "the owner's A4 rule engages the path for a knowledge source too"
    assert sourceless is None, "a turn answered from stored facts must not mint file findings"


def test_an_unsupplied_source_keeps_the_fence_evidence() -> None:
    """Replays/fixtures carry no resolved source; the fence itself is the evidence there."""
    from uuid import UUID

    unsupplied = value_grounded_fence_output(
        _task_input(answer_source=""),
        task_id=UUID(int=1),
        confidence_threshold=0.5,
    )

    assert unsupplied is not None


def test_a_sourceless_terminal_answer_paints_no_coverage() -> None:
    """Owner rule 3: the read line appears only when the answer rests on a source."""
    from palatium_ai.application.orchestration import writer as writer_module
    from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult

    attachment_id = uuid4()
    quote = "Срок 11 месяцев."
    measured = WorkerResult(
        status="success",
        findings=(
            Finding(
                claim=quote,
                kind="fact",
                evidence=(Evidence(attachment_id=attachment_id, quote=quote),),
            ),
        ),
        read_complete=False,
        coverage=Coverage(
            unit_kind="page",
            units_total=3,
            units_read=1,
            findings_total=1,
            findings_with_evidence=1,
            requirements_total=0,
            requirements_met=0,
        ),
    )

    grounded = writer_module._honest_exit_answer(
        measured=measured,
        locale="ru-RU",
        user_text="что в договоре?",
        information_need="attachment",
    )
    sourceless = writer_module._honest_exit_answer(
        measured=measured,
        locale="ru-RU",
        user_text="что в договоре?",
        information_need="none",
    )

    grounded_text = " ".join(block.text for block in grounded.blocks if hasattr(block, "text"))
    sourceless_text = " ".join(block.text for block in sourceless.blocks if hasattr(block, "text"))
    assert "Прочитано" in grounded_text
    assert "Прочитано" not in sourceless_text


# --------------------------------------------------------------------------------------
# A4 condition (owner 2026-12-06) — the grounding gate acts on a *source* signal, not on
# the requested lexicon: a file sitting in the thread must not turn a general question
# into a hard «нет данных» refusal.
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ask",
    (
        "какая сумма налога с зарплаты 5000",
        "срок оплаты в Европе",
    ),
)
def test_factual_wording_with_a_thread_file_does_not_raise_grounding(ask: str) -> None:
    """Owner condition: the ask's lexicon alone is not consent to read the thread file.

    The document sits in the dialog, the person asks a general question, the classifier
    marked grounding ``optional``. Raising ``required`` here turns the adaptive-grounding
    licence (answer from the model's own knowledge) into a «нет данных» refusal caused by
    a file the ask never named (A2: presence is not consent).
    """
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(grounding="optional"),
        user_text=ask,
        has_thread_files=True,
        thread_file_named=False,
    )

    assert effective.grounding != "required"
    assert "empty_thread_fact_ask" not in effective.grounding_reason


def test_the_gate_does_not_raise_on_lexicon_when_a_file_sits_in_the_thread() -> None:
    """The rule at its own layer (this is what ``resolve`` wires up below).

    Before the P7 owner condition the gate raised any optional fact ask: with a thread
    file present that turned a general question into «нет данных» over a document the
    ask never named. ``dialog_holds_files`` + no source signal is exactly that state.
    """
    from palatium_ai.domain.policies.clarification import ClarificationGatePolicy

    for ask in ("какая сумма налога с зарплаты 5000", "срок оплаты в Европе"):
        gated = ClarificationGatePolicy.apply(
            _intent(grounding="optional"),
            has_prior_dialog=False,
            has_attachment_context=False,
            user_text=ask,
            explicit_source_signal=False,
            dialog_holds_files=True,
        )

        assert gated.grounding == "optional"
        assert gated.grounding_reason == ""
        assert gated.grounding_reason != "empty_thread_fact_ask"


def test_the_gate_still_raises_with_a_thread_file_when_the_turn_names_a_source() -> None:
    """The same gate state, but the ask points at a source → retrieval or refusal."""
    from palatium_ai.domain.policies.clarification import ClarificationGatePolicy

    gated = ClarificationGatePolicy.apply(
        _intent(grounding="optional"),
        has_prior_dialog=False,
        has_attachment_context=False,
        user_text="перечитай файл договора",
        explicit_source_signal=ContinuityPolicy._gate_source_signal(
            user_text="перечитай файл договора",
            file_reference="none",
            answer_source="knowledge_corpus",
        ),
        dialog_holds_files=True,
    )

    assert gated.grounding == "required"
    assert gated.grounding_reason == "empty_thread_fact_ask"


def test_the_gate_source_signal_is_structural() -> None:
    """One owner for the signals: bound file, EDMS world, source pick, doc-role, «only»."""
    signal = ContinuityPolicy._gate_source_signal

    assert signal(user_text="а что там про оплату?", file_reference="thread_file", answer_source="none")
    assert signal(user_text="что за организация?", file_reference="none", answer_source="thread_attachments")
    assert signal(user_text="найди приказ в СЭД", file_reference="none", answer_source="edms_corpus")
    assert signal(
        user_text="<<<HITL_CHOICE_RESUME action_id=srcsel_knowledge>>>",
        file_reference="none",
        answer_source="knowledge_corpus",
    )
    assert signal(user_text="что в файле про срок оплаты?", file_reference="none", answer_source="none")
    assert signal(user_text="ответь только по источнику", file_reference="none", answer_source="none")
    # Lexicon alone is not a source signal (the owner's two examples).
    assert not signal(user_text="какая сумма налога с зарплаты 5000", file_reference="none", answer_source="knowledge_corpus")
    assert not signal(user_text="срок оплаты в Европе", file_reference="none", answer_source="knowledge_corpus")


def test_an_explicit_file_reread_still_raises_grounding() -> None:
    """A doc-role mention is the «direct mention» signal: the ask points at a source."""
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(grounding="optional"),
        user_text="перечитай файл договора",
        has_thread_files=True,
        thread_file_named=False,
    )

    assert effective.grounding == "required"
    assert effective.grounding_reason == "empty_thread_fact_ask"


def test_an_empty_dialog_keeps_the_w10_fail_closed_raise() -> None:
    """No file and no prior: nothing there could answer, so retrieval-then-refusal stays."""
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(grounding="optional"),
        user_text="какая сумма налога с зарплаты 5000",
        has_thread_files=False,
        thread_file_named=False,
    )

    assert effective.grounding == "required"
    assert effective.grounding_reason == "empty_thread_fact_ask"


def test_a_filled_source_pick_still_raises_grounding() -> None:
    """The person explicitly chose the world — an empty corpus is a refusal, not memory."""
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(grounding="optional"),
        user_text="<<<HITL_CHOICE_RESUME kind=clarify action_id=srcsel_knowledge option_kind=custom>>>",
        has_thread_files=True,
        thread_file_named=False,
    )

    assert effective.grounding == "required"
    assert effective.grounding_reason == "empty_thread_fact_ask"


def test_only_from_source_is_structural() -> None:
    from palatium_ai.domain.policies.file_reference import FileReferencePolicy

    assert FileReferencePolicy.asks_only_from_source("ответь только по источнику")
    assert FileReferencePolicy.asks_only_from_source("strictly from the source, please")
    assert not FileReferencePolicy.asks_only_from_source("какая сумма налога с зарплаты 5000")
    assert not FileReferencePolicy.asks_only_from_source("срок оплаты в Европе")
