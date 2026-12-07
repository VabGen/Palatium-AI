# src/palatium_ai/application/agents/formatter/notices.py

"""Server-assigned trust notices — the model never authors a guarantee (ADR 0022/0023, I21).

The turn already *measured* the facts these lines report: whether retrieval backed the
answer (``execution.grounding_degraded``), whether the policy proceeded on an explicit
assumption (``UncertaintyPolicy.requires_assumption_mark``) and *why* it did
(``AssumptionBasis``). That is data, and this module is the only place that turns it into
user-visible copy:

* every line is catalog copy (ADR 0020), so a RU answer cannot inherit an EN banner and an
  unknown locale drops the line instead of borrowing another script;
* the notice is a typed ``CalloutBlock`` emitted at the document boundary, not a prefix
  glued onto ``worker_summary`` or the draft body. The Formatter's input channel then
  carries model prose only: the model can neither drop, reword nor bury the guarantee,
  and — the live defect this replaces — cannot expand a one-line banner into a page of
  disclaimer prose;
* ``apply`` strips notices the model echoed from the persisted thread, so each banner
  appears exactly once even when the dialog window repeats an earlier answer.

Why not a prompt rule: an instruction to always print the banner is a probabilistic
guarantee, and the guarantee is the product here. OWASP Agent Control Standard states the
rule this module encodes: provenance is assigned by the framework, never inferred by the
model (``provenance`` concept, "deterministic assignment").

The two lines are *separate axes* (ADR 0023), ordered ``provenance`` → ``assumption``.
A turn can be verified and based on an assumption at the same time, so both blocks may be
present; the order and the de-duplication are part of the contract and are pinned by
``tests/unit/test_trust_notices.py``.

The assumption block carries two things at most: the *guarantee* ("the answer relies on an
assumption") and its *basis* ("the search of available sources returned nothing"). The
basis is **not** the assumption's content — ``uncertainty_reason`` is a free ``str`` at the
coercion boundary, so it is coerced to the closed ``AssumptionBasis`` type first
(``UncertaintyPolicy.assumption_basis``) and only a closed code reaches the catalog map
below. An unmapped code renders the guarantee alone and is counted; a model-authored
sentence can never become user-facing text here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from palatium_ai.application.i18n import catalog_template, catalog_templates
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.content.content_document import (
    AssumptionBasis,
    AssumptionState,
    CalloutBlock,
    ContentBlock,
    ContentDocument,
    ProvenanceState,
)
from palatium_ai.domain.policies.copy_template import matches_any_template
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.turn.state import AddressFormality

if TYPE_CHECKING:
    from palatium_ai.core.observability.metrics import TrustNoticeOutcome
    from palatium_ai.domain.agents.formatter import FormatterInput

#: Catalog key of the shipped provenance line. One key, one sentence: a second variant
#: would be a second owner of the same guarantee.
PROVENANCE_UNVERIFIED_KEY = "provenance_unverified"
#: Catalog key of the assumption guarantee (ADR 0023). Content-free by design.
ASSUMPTION_BASED_ON_KEY = "assumption_based_on"

#: The **only** code → catalog map for the assumption's basis (ADR 0023). A code that is
#: not a key here has no lawful sentence, so an unknown value can never be rendered as
#: prose: adding a basis means adding a row, its line in every locale, and the parity test.
ASSUMPTION_BASIS_KEYS: Final[dict[AssumptionBasis, str]] = {
    "optional_retrieval_empty": "assumption_basis_optional_retrieval_empty",
    "grounding_none_empty": "assumption_basis_grounding_none_empty",
    "clarify_demoted_unjustified": "assumption_basis_clarify_demoted_unjustified",
}

#: Ordered registry of every trust catalog key this renderer owns. The order is the
#: document order of the *blocks*; basis lines are variants of the assumption block, not
#: separate blocks. Adding a key means adding its catalog line in every locale.
NOTICE_KEYS: tuple[str, ...] = (
    PROVENANCE_UNVERIFIED_KEY,
    ASSUMPTION_BASED_ON_KEY,
    *ASSUMPTION_BASIS_KEYS.values(),
)

#: Markdown hard line break (two trailing spaces + newline). ``InlineMarkdown`` unwraps
#: ``<p>`` elements, so ``\n\n`` would glue the two sentences together with no space; a
#: hard break is the one form that renders as the second line of the same callout.
_BASIS_LINE_BREAK = "  \n"


@dataclass(frozen=True)
class TurnTrustState:
    """Everything the boundary needs to render one turn's notices (typed, no copy)."""

    locale: str
    provenance: ProvenanceState = "not_applicable"
    assumed: bool = False
    basis: AssumptionBasis | None = None
    basis_unknown: bool = False
    user_text: str = ""
    formality: AddressFormality = "unset"

    @property
    def unverified(self) -> bool:
        """Only ``unverified`` paints the banner; ``not_applicable`` stays silent."""
        return self.provenance == "unverified"


class TrustNotices:
    """Pure rendering of the turn's trust state at the document boundary."""

    @classmethod
    def line(
        cls,
        locale: str,
        key: str,
        *,
        user_text: str = "",
        formality: AddressFormality = "unset",
    ) -> str:
        """The shipped line in this turn's language; ``""`` when the catalog has none."""
        return catalog_template(locale, key, user_text=user_text, formality=formality).strip()

    @classmethod
    def blocks(
        cls,
        locale: str,
        *,
        unverified: bool,
        assumed: bool = False,
        basis: AssumptionBasis | None = None,
        basis_unknown: bool = False,
        user_text: str = "",
        formality: AddressFormality = "unset",
    ) -> tuple[CalloutBlock, ...]:
        """Typed notices, in document order, or ``()`` when the catalog cannot answer.

        The single render point: both the pre-stream paint and the final boundary call
        this method, so the metric and the copy can never disagree about what shipped.
        """
        # ``""`` is not a locale (``ContentDocument`` refuses it): normalise here so an
        # unexpected caller gets the honest "no copy" path instead of a parser traceback.
        locale = locale or "und"
        blocks: list[CalloutBlock] = []
        if unverified:
            body = cls.line(locale, PROVENANCE_UNVERIFIED_KEY, user_text=user_text, formality=formality)
            agent_metrics.record_trust_notice(
                kind="provenance",
                outcome="rendered" if body else "no_catalog_copy",
                locale=locale,
            )
            if body:
                blocks.append(CalloutBlock(type="callout", tone="warning", icon="warning", body=body))
        if assumed:
            guarantee = cls.line(locale, ASSUMPTION_BASED_ON_KEY, user_text=user_text, formality=formality)
            basis_body = cls._basis_line(locale, basis, user_text=user_text, formality=formality)
            agent_metrics.record_trust_notice(
                kind="assumption",
                outcome=cls._assumption_outcome(
                    guarantee=guarantee,
                    basis=basis,
                    basis_body=basis_body,
                    basis_unknown=basis_unknown,
                ),
                locale=locale,
            )
            if guarantee:
                body = guarantee if not basis_body else f"{guarantee}{_BASIS_LINE_BREAK}{basis_body}"
                # ``info``: proceeding on a stated assumption is a disclosure, not a fault.
                blocks.append(CalloutBlock(type="callout", tone="info", icon="info", body=body))
        return tuple(blocks)

    @classmethod
    def lines(
        cls,
        locale: str,
        *,
        unverified: bool,
        assumed: bool = False,
        basis: AssumptionBasis | None = None,
        basis_unknown: bool = False,
        user_text: str = "",
        formality: AddressFormality = "unset",
    ) -> tuple[str, ...]:
        """The blocks' bodies, in document order — what a legacy prose carrier must paint.

        Derived from ``blocks`` so the two carriers cannot drift: the legacy contract shows
        the same catalog sentence (and the same basis line) as the typed one.
        """
        return tuple(
            block.body
            for block in cls.blocks(
                locale,
                unverified=unverified,
                assumed=assumed,
                basis=basis,
                basis_unknown=basis_unknown,
                user_text=user_text,
                formality=formality,
            )
        )

    @classmethod
    def turn_state(cls, task_input: FormatterInput) -> TurnTrustState:
        """Measure the typed turn state once; both render paths read this, not raw strings."""
        assumed = cls._assumed(task_input)
        basis = task_input.assumption_basis if assumed else None
        return TurnTrustState(
            locale=cls._locale(task_input),
            provenance=task_input.provenance,
            assumed=assumed,
            basis=basis,
            # The caller coerced the reason into ``AssumptionBasis``; a non-empty reason
            # that produced no basis is exactly the unknown-code case (fail-closed reason).
            basis_unknown=assumed and basis is None and bool(task_input.uncertainty_reason.strip()),
            user_text=cls._user_text(task_input),
            formality=cls._formality(task_input),
        )

    @classmethod
    def lines_for_turn(cls, task_input: FormatterInput) -> tuple[str, ...]:
        """Same set the legacy carrier paints, computed from the typed turn state."""
        state = cls.turn_state(task_input)
        return cls.lines(
            state.locale,
            unverified=state.unverified,
            assumed=state.assumed,
            basis=state.basis,
            basis_unknown=state.basis_unknown,
            user_text=state.user_text,
            formality=state.formality,
        )

    @classmethod
    def for_turn(cls, task_input: FormatterInput) -> tuple[CalloutBlock, ...]:
        """The exact blocks ``apply`` will render for this turn (same inputs, same count).

        Pre-stream paint and the final boundary must agree block-for-block: the streamed
        frame carries ``index = i`` and the aligned document prepends the same tuple, so
        the client upserts the same positions instead of shifting the answer (040).
        """
        state = cls.turn_state(task_input)
        return cls.blocks(
            state.locale,
            unverified=state.unverified,
            assumed=state.assumed,
            basis=state.basis,
            basis_unknown=state.basis_unknown,
            user_text=state.user_text,
            formality=state.formality,
        )

    @classmethod
    def apply(
        cls,
        document: ContentDocument,
        *,
        unverified: bool = False,
        provenance: ProvenanceState | None = None,
        assumed: bool = False,
        basis: AssumptionBasis | None = None,
        basis_unknown: bool = False,
        user_text: str = "",
        formality: AddressFormality = "unset",
    ) -> ContentDocument:
        """Make the document's notices match the measured trust state (idempotent).

        ``provenance`` is the measured three-state value; the legacy ``unverified`` flag
        is kept for callers that only know the old boolean. When both are given the typed
        value wins, so a ``not_applicable`` turn can never be re-labelled ``verified`` by
        the boundary (the defect the third state exists to prevent).

        Runs on every Formatter path (LLM, fast path, worker-owned, repair), so it must be
        stable under repetition: the previous notices — ours or ones the model echoed from
        the persisted thread — are removed first, then the current state is rendered once.
        """
        state = cls._resolved_provenance(unverified, provenance)
        echoed = (variant for key in NOTICE_KEYS for variant in catalog_templates(document.locale, key, user_text=user_text))
        stripped = cls._strip_leading_notices(document.blocks, tuple(echoed))
        notice = cls.blocks(
            document.locale,
            unverified=cls._provenance_renders_notice(state),
            assumed=assumed,
            basis=basis,
            basis_unknown=basis_unknown,
            user_text=user_text,
            formality=formality,
        )
        blocks = (*notice, *stripped)
        meta = document.meta.model_copy(
            update={
                "provenance": state,
                "assumption": cls._assumption_state(assumed),
                "assumption_basis": basis if assumed else None,
            }
        )
        if blocks == document.blocks and meta == document.meta:
            return document
        return document.model_copy(update={"blocks": blocks, "meta": meta})

    @classmethod
    def _basis_line(
        cls,
        locale: str,
        basis: AssumptionBasis | None,
        *,
        user_text: str,
        formality: AddressFormality,
    ) -> str:
        """The catalog sentence for a closed basis code; ``""`` for ``None``/no copy."""
        if basis is None:
            return ""
        key = ASSUMPTION_BASIS_KEYS[basis]
        return cls.line(locale, key, user_text=user_text, formality=formality)

    @staticmethod
    def _assumption_outcome(
        *,
        guarantee: str,
        basis: AssumptionBasis | None,
        basis_body: str,
        basis_unknown: bool,
    ) -> TrustNoticeOutcome:
        """How the catalog answered the assumption axis (closed set, ADR 0023).

        The guarantee is primary: no copy for it means no block at all. Then the
        explanation: an unmapped code, or a mapped code with no line in this locale,
        degrades to the guarantee and is visible in the metric instead of the answer.
        """
        if not guarantee:
            return "no_catalog_copy"
        if basis_unknown:
            return "basis_unknown"
        if basis is not None and not basis_body:
            return "no_catalog_copy"
        return "rendered"

    @staticmethod
    def _locale(task_input: FormatterInput) -> str:
        return ReplyLocalePolicy.normalize(task_input.response_locale) or "und"

    @staticmethod
    def _user_text(task_input: FormatterInput) -> str:
        return task_input.context_packet.user_text or ""

    @staticmethod
    def _formality(task_input: FormatterInput) -> AddressFormality:
        return task_input.turn_state.address_formality if task_input.turn_state is not None else "unset"

    @staticmethod
    def _assumed(task_input: FormatterInput) -> bool:
        # Imported lazily: ``domain.policies.uncertainty`` pulls the intent contract, and
        # this module is imported from the formatting boundary and from scripts.
        from palatium_ai.domain.policies.uncertainty import UncertaintyPolicy

        return UncertaintyPolicy.requires_assumption_mark(task_input.uncertainty_disposition)

    @staticmethod
    def _resolved_provenance(
        unverified: bool,
        provenance: ProvenanceState | None,
    ) -> ProvenanceState:
        """Typed value wins; the legacy boolean only fills a caller that has nothing else."""
        if provenance is not None:
            return provenance
        return "unverified" if unverified else "verified"

    @staticmethod
    def _provenance_renders_notice(provenance: ProvenanceState) -> bool:
        return provenance == "unverified"

    @staticmethod
    def _assumption_state(assumed: bool) -> AssumptionState:
        return "assumed" if assumed else "none"

    @staticmethod
    def _strip_leading_notices(
        blocks: tuple[ContentBlock, ...],
        lines: tuple[str, ...],
    ) -> tuple[ContentBlock, ...]:
        """Drop notice blocks at the top; a callout in the body is the model's own."""
        start = 0
        while start < len(blocks):
            block = blocks[start]
            if not isinstance(block, CalloutBlock) or not matches_any_template(block.body, lines):
                break
            start += 1
        return blocks[start:]


__all__ = [
    "ASSUMPTION_BASED_ON_KEY",
    "ASSUMPTION_BASIS_KEYS",
    "NOTICE_KEYS",
    "PROVENANCE_UNVERIFIED_KEY",
    "TrustNotices",
    "TurnTrustState",
]
