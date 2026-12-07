# src/palatium_ai/domain/policies/general_task.py

"""GeneralTaskPolicy — a self-contained ask answers from itself (P7 step 3).

The reference defect (P7 §4) is not a document answer that was wrong: it is an ask that
never needed a document being turned into a source request. «Разбери мой код», «сколько
дней в 2026 году», «объясни, что такое дедлок» are answered by the ask itself, yet a
contract that merely *sits* in the thread used to pull the turn into document work —
a source card, a grounded refusal, or a retrieval pass over an empty corpus.

Who owns the label. Code does. The classifier's ``general_request`` is advisory; this
policy derives the verdict from structural facts only and is applied in both directions:

* a source signal **demotes** a model-emitted ``general_request`` back to
  ``knowledge_request`` (fail-closed: a document ask can never escape into the general
  path because a model guessed the label);
* no source signal **promotes** a neutral ask deterministically, so the neutral path is
  reproducible without depending on a prompt revision landing in the model's output.

Source signals are the same closed predicates the rest of the domain already uses
(``FileReferencePolicy`` doc-role / exclusivity / attributive-probe sets, Intent axes),
never a scenario phrase list:

1. this turn carries a fenced upload (A2: the user's own file is the turn's payload);
2. the turn re-reads a thread file (``file_reference``/named) or a plural/singular
   scope was declared;
3. the turn refers back to a prior answer that was file-bound;
4. the ask names a doc-role («файл», «документ», «file», «doc»), a determined document
   type («the contract with Romashka» — one concrete document, not a class), or a filename;
5. the ask asks for evidence only («только по источнику»);
6. the ask is an attributive corpus probe («документ с контрагентом»);
7. the ask was *declared* to need the user's concrete data (``grounding="required"``);
8. the ask needs a tool/MCP system (``requires_mcp``);
9. the ask asks for verbatim extraction from a file;
10. the ask names an SED object or actor — corpus cue, self card («кто я / мои роли»),
    person/task lookup, document attachments, a directory, or a department roster
    («кто работает в отделе…»). These are the asks the EDMS tools exist for: they can
    never be answered from general knowledge (owner condition 2).

Any one of them keeps the turn on the document/tool path — the general path is never a
way to answer *about* a file without reading it (I2/I11 stay untouched).
"""

from __future__ import annotations

from dataclasses import dataclass

from palatium_ai.domain.mcp.edms_lexicon import (
    text_asks_document_attachments,
    text_asks_org_roster,
    text_has_directory_lookup_intent,
    text_has_employee_lookup_intent,
    text_has_task_lookup_intent,
    text_signals_edms_corpus,
    text_signals_edms_self_identity,
)
from palatium_ai.domain.policies.continuity import ATTACHMENT_EVIDENCE_CAPS
from palatium_ai.domain.policies.file_reference import FileReferencePolicy
from palatium_ai.domain.policies.types import (
    ATTACHMENT_SCOPE_DEFAULT,
    FILE_REFERENCE_DEFAULT,
    GROUNDING_DEFAULT,
)

#: Intent labels that may become ``general_request``. Every other label owns its own
#: route (formatting transforms prior text, tool_execution runs a system, clarify asks,
#: identity reads a stored fact, social speaks) and must keep it.
_CANDIDATE_KINDS: frozenset[str] = frozenset({"knowledge_request", "general_request"})

#: Capability that means «quote the file body»: a verbatim ask is document work by
#: construction, so it can never be answered from the ask itself.
_VERBATIM_CAPABILITY = "verbatim_extraction"

#: Filename-bearing asks name a document even without a doc-role («Договор.pdf»).
_EXTENSION_MARKER = "."
_NUMBER_SIGN = "№"
#: Punctuation stripped from a token before its extension is read.
_TOKEN_TRIM = ".,;:!?()[]{}«»\"'"  # noqa: S105 — punctuation set, not a credential (017)


@dataclass(frozen=True, slots=True)
class GeneralTaskInputs:
    """Structural facts Continuity already holds — no I/O, no phrase lists."""

    user_text: str = ""
    #: Intent's label. Advisory: only used to accept/refuse candidacy, never to decide.
    task_kind: str = ""
    requires_mcp: bool = False
    #: Intent's declared need for the user's concrete data (``required`` keeps document work).
    grounding: str = GROUNDING_DEFAULT
    capabilities: tuple[str, ...] = ()
    attachment_scope: str = ATTACHMENT_SCOPE_DEFAULT
    file_reference: str = FILE_REFERENCE_DEFAULT
    thread_file_named: bool = False
    has_turn_attachments: bool = False
    has_thread_files: bool = False
    prior_user_file_bound: bool = False
    refers_to_prior: bool = False


@dataclass(frozen=True, slots=True)
class GeneralTaskDecision:
    """Deterministic verdict + the one reason that produced it (observable, never silent)."""

    admitted: bool
    reason: str


class GeneralTaskPolicy:
    """Pure domain policy: is this turn answered by its own payload?"""

    @classmethod
    def resolve(cls, inputs: GeneralTaskInputs) -> GeneralTaskDecision:
        """``admitted`` only when the ask carries its own payload and points at no source."""
        signal = cls.source_signal(inputs)
        if signal:
            return GeneralTaskDecision(False, signal)
        if (inputs.task_kind or "").strip() not in _CANDIDATE_KINDS:
            return GeneralTaskDecision(False, f"task_kind={(inputs.task_kind or '').strip() or 'absent'}")
        return GeneralTaskDecision(True, "self_contained")

    @classmethod
    def source_signal(cls, inputs: GeneralTaskInputs) -> str:
        """Empty when no source is engaged; otherwise the closed reason that blocks the path.

        One place for the signals, mirroring ``ContinuityPolicy._gate_source_signal``:
        the promote and the gate must agree about what a «source» is, or a turn could be
        general for routing and grounded for refusal at the same time.
        """
        return cls._axis_signal(inputs) or cls._ask_signal((inputs.user_text or "").strip())

    @staticmethod
    def _axis_signal(inputs: GeneralTaskInputs) -> str:
        """Signals the Intent axes already carry (no text inspection).

        ``attachment_focus`` is deliberately *not* one of them. ``current_uploads`` is the
        classifier's label for «the fenced uploads belong in the prompt», and it rides on
        turns that carry no upload at all (live 2026-12-07: «Объясни разницу между HTTP и
        HTTPS» → ``current_uploads`` with zero attachments). Reading it as a source signal
        gave the model a veto over the neutral path — the exact capture this policy
        removes.

        ``has_turn_attachments`` alone is **not** a signal either, for the same reason one
        level up: an upload is a *grounding* payload (A2/I6 — the file is fenced and
        rehydrated), not a statement that the ask is *about* the file. «Сколько будет 23%
        от 1800?» with a contract attached is a calculation, and «Сделай интерактивный
        пример» with a contract attached is a demo; blocking both on the fence alone
        re-created the P7 defect in the opposite direction (G37 5/5 → 0/5 on the frozen
        G-test baseline, 2026-12-07). What makes a turn document work is the ask pointing
        at a document — the closed text signals below — or an ask whose answer *is* prose
        about the upload (``draft`` / ``summarize``: the same capability set the A2
        attachment clamp raises grounding for, so the two never disagree).
        """
        if inputs.has_turn_attachments and ATTACHMENT_EVIDENCE_CAPS & {cap.strip().lower() for cap in inputs.capabilities}:
            return "turn_upload"
        if inputs.file_reference == "thread_file" or inputs.thread_file_named:
            return "thread_file_bound"
        if inputs.attachment_scope in {"single", "all"}:
            return "attachment_scope"
        if inputs.prior_user_file_bound and inputs.refers_to_prior:
            return "referential_over_file"
        if inputs.grounding == "required":
            return "declared_required"
        if inputs.requires_mcp:
            return "requires_mcp"
        caps = {cap.strip().lower() for cap in inputs.capabilities if cap.strip()}
        if _VERBATIM_CAPABILITY in caps:
            return "verbatim_extraction"
        return ""

    @classmethod
    def _ask_signal(cls, ask: str) -> str:
        """Signals the ask's own wording carries (doc-role, exclusivity, filename, SED)."""
        if not ask:
            return "empty_ask"
        if FileReferencePolicy.asks_only_from_source(ask):
            return "only_from_source"
        # The attributive probe is tested before the plain doc-role: its own predicate
        # always contains a doc-role word, so the reverse order would hide which of the
        # two fired («документ с контрагентом» is a corpus probe, not a thread re-read).
        if FileReferencePolicy.ask_is_attributive_document_probe(ask):
            return "attributive_document"
        # A typed document with a determiner («the contract with Romashka») is one
        # concrete document even though the ask carries no generic role word — the EN
        # EDMS ask never reached the tool path because of exactly this gap (S60).
        if FileReferencePolicy.ask_names_specific_document_type(ask):
            return "specific_document_type"
        if FileReferencePolicy.ask_engages_file_identity(ask):
            return "doc_role_mention"
        if (
            text_signals_edms_corpus(ask)
            or text_signals_edms_self_identity(ask)
            or text_has_employee_lookup_intent(ask)
            or text_has_task_lookup_intent(ask)
            or text_asks_document_attachments(ask)
            or text_has_directory_lookup_intent(ask)
            or text_asks_org_roster(ask)
        ):
            return "edms_cue"
        if cls._names_a_file(ask):
            return "filename_in_ask"
        return ""

    @staticmethod
    def _names_a_file(ask: str) -> bool:
        """True when the ask carries a ``name.ext`` token or an explicit «№» identifier.

        Structural (no vocabulary): a token whose tail matches a supported document
        extension identifies a document, and a number sign introduces one.

        The tail is case-folded before the lookup: the registry is lower-case, while a
        user may type ``Отчёт.PDF`` / ``Договор.DOCX``. Without the fold, a capitalised
        extension was *not* a source signal and the ask was promoted to ``general_request``
        — a fail-closed hole in exactly the guard this policy exists for (P7 step 3,
        owner condition 2: a question about a file can never take the neutral path).
        """
        if _NUMBER_SIGN in ask:
            return True
        from palatium_ai.domain.attachments.policies import supported_document_extensions

        extensions = supported_document_extensions()
        for raw in ask.split():
            token = raw.strip(_TOKEN_TRIM)
            dot = token.rfind(_EXTENSION_MARKER)
            if dot <= 0:
                continue
            if token[dot:].casefold() in extensions:
                return True
        return False


__all__ = ["GeneralTaskDecision", "GeneralTaskInputs", "GeneralTaskPolicy"]
