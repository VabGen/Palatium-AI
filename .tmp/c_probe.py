"""Deterministic acceptance probes for P7 step 3 (B), owner conditions (c)."""

from __future__ import annotations

from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.policies.continuity import ContinuityPolicy


def intent(file_reference: str = "none", grounding: str = "optional") -> IntentClassifierOutput:
    return IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        requires_user_choice=False,
        underspecification_kind="none",
        candidate_capabilities=(),
        grounding=grounding,
        grounding_reason="probe",
        file_reference=file_reference,
        attachment_scope="auto",
        attachment_focus="none",
        confidence=0.9,
        reasoning="probe",
    )


def route(
    ask: str,
    *,
    file_reference: str = "none",
    has_thread_files: bool = False,
    has_turn_attachments: bool = False,
    prior_user_file_bound: bool = False,
):
    return ContinuityPolicy.resolve(
        contextualizer=ContextualizerOutput(
            rewritten_query=ask,
            continuation_kind="new_topic",
            confidence=0.9,
            refers_to_prior=False,
            reasoning="probe",
        ),
        dialog=None,
        raw_intent=intent(file_reference=file_reference),
        has_turn_attachments=has_turn_attachments,
        user_text=ask,
        thread_file_named=False,
        has_thread_files=has_thread_files,
    )


CASES = (
    ("c1 общий вопрос без файла", "Расскажи о договорах аренды вообще", {}),
    (
        "c2 файл в треде, file_reference=thread_file",
        "Какие условия в договоре",
        {"file_reference": "thread_file", "has_thread_files": True},
    ),
    (
        "c2b файл в треде, классификатор не увидел файла",
        "Какие условия в договоре",
        {"has_thread_files": True},
    ),
    (
        "c3 «дай ответ на предыдущий вопрос» (без маркера)",
        "Дай ответ на предыдущий вопрос",
        {"has_thread_files": True},
    ),
)

for label, ask, kwargs in CASES:
    out = route(ask, **kwargs)
    print(f"{label}")
    print(f"  ask: {ask!r}")
    print(
        "  task_kind={} grounding={} file_reference={} clarify={}".format(
            out.task_kind,
            out.grounding,
            out.file_reference,
            out.clarify_answer_source,
        )
    )
