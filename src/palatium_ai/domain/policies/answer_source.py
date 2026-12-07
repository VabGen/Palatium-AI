# src/palatium_ai/domain/policies/answer_source.py

"""AnswerSourcePolicy — sole owner of «which world answers» (ADR 0032 / SPEC-008).

W1: pure ``resolve`` over structural inputs (shadow — Continuity/Planner still
own promote until W2–W3). No phrase-lists: reuse FileReference / DialogMeta /
edms_lexicon closed cues (055).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from palatium_ai.domain.mcp.edms_lexicon import (
    text_asks_document_attachments,
    text_asks_org_roster,
    text_has_directory_lookup_intent,
    text_has_employee_lookup_intent,
    text_has_task_lookup_intent,
    text_signals_edms_corpus,
    text_signals_edms_self_identity,
)
from palatium_ai.domain.policies.dialog_meta import DialogMetaPolicy
from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy
from palatium_ai.domain.policies.file_reference import FileReferencePolicy
from palatium_ai.domain.types.axes import (
    ANSWER_SOURCE_DEFAULT,
    ANSWER_SOURCES,
    SUBSTANTIVE_USER_PAYLOAD_CHARS,
    AnswerSource,
)

_HIGH = 0.9
_MEDIUM = 0.7

#: P7-A4: the *one* decision the grounding gate and the value fast path both read. It is
#: a projection of ``AnswerSourceDecision.source`` — not a second axis — so a turn cannot
#: require evidence in one place and not in another.
InformationNeed = Literal["none", "attachment", "knowledge", "edms"]

_SOURCE_TO_NEED: dict[str, InformationNeed] = {
    "thread_attachments": "attachment",
    "knowledge_corpus": "knowledge",
    "edms_corpus": "edms",
}


def information_need_for(source: str) -> InformationNeed:
    """What the turn needs evidence *from*; ``none`` when no source must answer it.

    ``memory_facts`` and ``dialog_transcript`` answer from stored/dialog text by template,
    so they are ``none`` for the source gates: a refusal or a coverage line over them is
    the defect A4 removes.
    """
    return _SOURCE_TO_NEED.get(source, "none")


@dataclass(frozen=True, slots=True)
class AnswerSourceInputs:
    """Facts Continuity already knows — no I/O, no LLM (W1 shadow contract)."""

    user_text: str = ""
    has_turn_attachments: bool = False
    has_thread_files: bool = False
    #: Named / absent local title promote (FileReferencePolicy.promotes_thread_file_reread).
    thread_file_named: bool = False
    #: Intent's own ``file_reference`` axis (``thread_file`` when the classifier read the ask
    #: as targeting dialog storage). A typed explicit file signal — P7-A2 keeps such a turn
    #: on the file without requiring ``refers_to_prior`` as well.
    file_reference: str = "none"
    #: Prior user turn was file-bound (elliptical deepen over uploads).
    prior_user_file_bound: bool = False
    #: This ask refers back to the prior turn (Contextualizer ``refers_to_prior``). P7-A2:
    #: a thread file answers only a *referential* turn, never a fresh question.
    refers_to_prior: bool = False
    #: Intent plurality axis (``auto`` / ``single`` / ``all``).
    attachment_scope: str = "auto"
    #: Host has EDMS MCP candidates (planner eligibility); False → knowledge fallback.
    edms_capability_available: bool = True
    #: Intent task_kind when already classified (identity_question → memory_facts).
    task_kind: str = ""
    #: P7 step 3: ``GeneralTaskPolicy`` admitted this turn as answered by its own payload
    #: (code-derived, never a prompt guess). Then no source competes — least of all a file
    #: that merely sits in the thread — so the medium ``default_knowledge`` suggestion must
    #: not mint a source card (W4) and the answer stays on model knowledge.
    general_task: bool = False


@dataclass(frozen=True, slots=True)
class AnswerSourceDecision:
    """Deterministic source verdict."""

    source: AnswerSource = ANSWER_SOURCE_DEFAULT
    reason: str = ""
    confidence: float = 0.0


class AnswerSourcePolicy:
    """Pure domain policy: answer source eligibility (no I/O)."""

    @staticmethod
    def closed_sources() -> frozenset[AnswerSource]:
        """Closed AnswerSource set — contract ratchet for tests."""
        return frozenset(ANSWER_SOURCES)

    @classmethod
    def resolve_w0_default(cls) -> AnswerSourceDecision:
        """Backward-compatible empty resolve (W0 tests)."""
        return cls.resolve(AnswerSourceInputs())

    @classmethod
    def resolve(cls, inputs: AnswerSourceInputs) -> AnswerSourceDecision:
        """Pick the answer world by precedence (SPEC-008 §4 + matrix overrides).

        Meta/identity beat sticky uploads (alive). Explicit EDMS corpus beats
        prior file-bound inherit. This-turn fence beats corpus without a cue.
        """
        ask = (inputs.user_text or "").strip()
        hitl_pick = cls._resolve_hitl_source_choice(ask)
        if hitl_pick is not None:
            return hitl_pick
        early = cls._resolve_meta_identity_phatic_edms(ask=ask, inputs=inputs)
        if early is not None:
            return early
        # P7 step 3: a self-contained ask has no competing world, so the *default*
        # knowledge answer is not a medium-confidence guess awaiting a source pick — it is
        # the answer. HIGH confidence keeps ``needs_source_clarify`` from minting the W4
        # source card over a file that merely sits in the thread.
        if inputs.general_task:
            return AnswerSourceDecision(
                source="knowledge_corpus",
                reason="general_task",
                confidence=_HIGH,
            )
        if inputs.has_turn_attachments:
            return AnswerSourceDecision(
                source="thread_attachments",
                reason="this_turn_upload",
                confidence=_HIGH,
            )
        attributive = cls._resolve_attributive_corpus(ask=ask, inputs=inputs)
        if attributive is not None:
            return attributive
        thread = cls._resolve_thread_storage(ask=ask, inputs=inputs)
        if thread is not None:
            return thread
        if not ask:
            return AnswerSourceDecision(
                source=ANSWER_SOURCE_DEFAULT,
                reason="empty_ask",
                confidence=0.0,
            )
        # P7-A2 (owner 2026-12-06): a file *sitting* in the thread is not a request to
        # answer from it. The source leak measured in P7 — 34.4 % of turns on a file state
        # answered a file-less ask from the fence — was exactly this residual: any thread
        # upload won over the corpus by mere presence. A file may answer a fresh question
        # only when the turn refers back to the prior one *and* that prior ask was
        # file-bound (the previous answer then used the file). An explicit file signal was
        # already promoted above by ``_resolve_thread_storage``.
        if inputs.has_thread_files and inputs.refers_to_prior and inputs.prior_user_file_bound:
            return AnswerSourceDecision(
                source="thread_attachments",
                reason="referential_prior_file",
                confidence=_MEDIUM,
            )
        return AnswerSourceDecision(
            source="knowledge_corpus",
            reason="default_knowledge",
            confidence=0.5,
        )

    @staticmethod
    def needs_source_clarify(
        decision: AnswerSourceDecision,
        *,
        has_thread_files: bool,
    ) -> bool:
        """True when medium corpus suggestion competes with thread uploads (W4).

        Explicit high-confidence cues (СЭД, this-turn fence, identity) never ask.
        Medium attributive / default knowledge with local uploads → source card,
        not Select files (ADR 0032).
        """
        if not has_thread_files:
            return False
        if decision.confidence >= _HIGH:
            return False
        return decision.source in {"edms_corpus", "knowledge_corpus"}

    @staticmethod
    def _resolve_hitl_source_choice(ask: str) -> AnswerSourceDecision | None:
        """Filled ``srcsel_*`` pick from a prior clarify-source card (W4)."""
        if "srcsel_" not in ask:
            return None
        from palatium_ai.domain.hitl.source_choice import SourceChoiceCardPolicy

        return SourceChoiceCardPolicy.decision_from_resume_text(ask)

    @staticmethod
    def _resolve_meta_identity_phatic_edms(
        *,
        ask: str,
        inputs: AnswerSourceInputs,
    ) -> AnswerSourceDecision | None:
        if DialogMetaPolicy.is_dialog_meta_ask(ask):
            return AnswerSourceDecision(
                source="dialog_transcript",
                reason="dialog_meta",
                confidence=_HIGH,
            )
        # Roles / department / «кто я» live in СЭД employee card, not profile slots.
        if ask and text_signals_edms_self_identity(ask):
            return AnswerSourceDecision(
                source="edms_corpus",
                reason="edms_self_identity",
                confidence=_HIGH,
            )
        if (inputs.task_kind or "").strip() == "identity_question":
            return AnswerSourceDecision(
                source="memory_facts",
                reason="identity_question",
                confidence=_HIGH,
            )
        if ask and ExtractAdmissionPolicy.is_phatic_only(ask):
            return AnswerSourceDecision(
                source="none",
                reason="phatic",
                confidence=_HIGH,
            )
        if text_signals_edms_corpus(ask):
            return AnswerSourceDecision(
                source="edms_corpus",
                reason="edms_corpus_cue",
                confidence=_HIGH,
            )
        # Closed EVAL person / task cues → SED world (not knowledge chrome).
        if ask and text_has_employee_lookup_intent(ask):
            return AnswerSourceDecision(
                source="edms_corpus",
                reason="edms_employee_lookup",
                confidence=_HIGH,
            )
        if ask and text_has_task_lookup_intent(ask):
            return AnswerSourceDecision(
                source="edms_corpus",
                reason="edms_task_lookup",
                confidence=_HIGH,
            )
        # P7 step 3 acceptance (live S30/S36): a roster, a directory, or a document's
        # attachments are SED objects. Left unrecognised, such an ask fell through to
        # ``default_knowledge`` and was answered without a single tool call.
        if ask and (text_asks_org_roster(ask) or text_has_directory_lookup_intent(ask) or text_asks_document_attachments(ask)):
            return AnswerSourceDecision(
                source="edms_corpus",
                reason="edms_object_cue",
                confidence=_HIGH,
            )
        return None

    @staticmethod
    def _resolve_attributive_corpus(
        *,
        ask: str,
        inputs: AnswerSourceInputs,
    ) -> AnswerSourceDecision | None:
        if not FileReferencePolicy.ask_is_attributive_document_probe(ask):
            return None
        if inputs.edms_capability_available:
            return AnswerSourceDecision(
                source="edms_corpus",
                reason="attributive_document_probe",
                confidence=_MEDIUM,
            )
        return AnswerSourceDecision(
            source="knowledge_corpus",
            reason="attributive_document_probe_no_edms",
            confidence=_MEDIUM,
        )

    @classmethod
    def _resolve_thread_storage(
        cls,
        *,
        ask: str,
        inputs: AnswerSourceInputs,
    ) -> AnswerSourceDecision | None:
        scope = (inputs.attachment_scope or "auto").strip()
        # P7-A2 (owner 2026-12-06): the classifier's ``thread_file`` is a claim, not
        # consent. On «сделай таблицей» it fired 5/5 over a contract the person had
        # stopped talking about (H-e). The file answers only a *typed* signal in the ask
        # itself or a referential turn whose prior ask was file-bound; otherwise the
        # later branches (named/plural/scope) still get their chance.
        if inputs.file_reference == "thread_file" and (
            FileReferencePolicy.ask_binds_thread_storage(ask) or (inputs.refers_to_prior and inputs.prior_user_file_bound)
        ):
            return AnswerSourceDecision(
                source="thread_attachments",
                reason="intent_thread_file",
                confidence=_HIGH,
            )
        if inputs.thread_file_named or scope == "all":
            return AnswerSourceDecision(
                source="thread_attachments",
                reason="named_or_plural_thread",
                confidence=_HIGH,
            )
        if scope == "single" and FileReferencePolicy.ask_binds_thread_storage(ask):
            return AnswerSourceDecision(
                source="thread_attachments",
                reason="explicit_singular_thread",
                confidence=_HIGH,
            )
        # Plural/singular bind is owned by FileReferencePolicy (attributive SoT).
        if FileReferencePolicy.ask_binds_thread_storage(ask) and (inputs.has_thread_files or inputs.thread_file_named):
            return AnswerSourceDecision(
                source="thread_attachments",
                reason="binds_thread_storage",
                confidence=_HIGH,
            )
        if cls._elliptical_thread_deepen(ask=ask, inputs=inputs):
            return AnswerSourceDecision(
                source="thread_attachments",
                reason="elliptical_prior_file",
                confidence=_MEDIUM,
            )
        return None

    @staticmethod
    def _elliptical_thread_deepen(*, ask: str, inputs: AnswerSourceInputs) -> bool:
        """Short non-phatic follow-up over a file-bound prior (SPEC S5)."""
        if not inputs.prior_user_file_bound or not inputs.has_thread_files:
            return False
        # P7-A2 (owner 2026-12-06): a short ask is not automatically a follow-up. Without
        # ``refers_to_prior`` it is a *new* question that merely happens to be short —
        # «какие сроки хранения?» in a thread that once held a contract is not a request
        # for that contract. This branch was the engine of the 34.4 % source leak.
        if not inputs.refers_to_prior:
            return False
        if not ask or len(ask) >= SUBSTANTIVE_USER_PAYLOAD_CHARS:
            return False
        if ExtractAdmissionPolicy.is_phatic_only(ask):
            return False
        return not FileReferencePolicy.ask_is_attributive_document_probe(ask)
