"""When discrete_choice needs server-side option synthesis (HITL cards).

Code decides *that* options are required; LLM only fills labels.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from palatium_ai.domain.content import (
    ActionSpec,
    ContentDocument,
    DocumentMeta,
    ParagraphBlock,
)
from palatium_ai.domain.policies.hitl_markup import strip_hitl_markup
from palatium_ai.domain.policies.locale import ReplyLocalePolicy

if TYPE_CHECKING:
    from collections.abc import Sequence

if TYPE_CHECKING:
    from palatium_ai.domain.agents.intent import UnderspecificationKind
    from palatium_ai.domain.hitl.interaction_policy import HitlCardPlan
    from palatium_ai.domain.memory.turns import DialogTurnWindow

# Head of prior_context used to locate its source turn (prior is head-clipped, 055).
_PRIOR_NEEDLE_CHARS = 120
# Latest exchange = last user ask + the assistant reply to it.
_FRESH_EXCHANGE_TURNS = 2


class DiscreteChoiceSynthesisPolicy:
    """Pure policy: when to synthesize exclusive options for HITL mint."""

    _MIN = 2
    _MAX = 12

    @classmethod
    def fresh_prior(
        cls,
        prior_context: str | None,
        dialog: DialogTurnWindow | None,
    ) -> str | None:
        """Prior usable as option background, or None when it is stale (D6).

        Options come from the current ask; prior is admitted only when it was
        produced by the latest exchange. Older context (a document several turns
        back, bundled earlier intents) would mint choices about a previous task.
        """
        _ = cls
        prior = (prior_context or "").strip()
        if not prior or dialog is None or not dialog.turns:
            return None
        needle = prior[:_PRIOR_NEEDLE_CHARS]
        latest = dialog.turns[-_FRESH_EXCHANGE_TURNS:]
        if any(needle in turn.content for turn in latest):
            return prior
        return None

    @classmethod
    def needs_synthesis(
        cls,
        *,
        requires_user_choice: bool,
        underspecification_kind: UnderspecificationKind | str | None,
        plan: HitlCardPlan,
        has_turn_attachments: bool = False,
    ) -> bool:
        """Return whether exclusive options must be synthesized for HITL mint.

        Fenced uploads already ground summarize/extract asks — synthesizing a
        menu from a prior-topic rewrite would mint cards about the wrong file (055).
        """
        _ = cls
        if has_turn_attachments:
            return False
        if underspecification_kind == "open_text":
            return False
        if not requires_user_choice and underspecification_kind != "discrete_choice":
            return False
        # Synthesis only fills a choice the policy already found *required*: an
        # answered read-only turn is not a clarification, so there is nothing to
        # synthesize (E2E-07 — the card verdict lives in one place, 055).
        return plan.required_choice and not plan.choice_actions

    @classmethod
    def usable_actions(cls, actions: Sequence[ActionSpec]) -> tuple[ActionSpec, ...]:
        """Option actions whose label survives the protocol-markup rule (V1/S4).

        The synthesizer is an LLM: a label is *prose it wrote*, so ``<hitl-*/>`` inside it
        is our notation, never an option name — the same rule the document boundary
        applies to ``actions[]``. An option whose whole label was the tag has no name left
        to show, so it is dropped rather than padded (a blank button fakes a choice), which
        is exactly what ``gate_document_actions`` does to a document action: the card and
        the document cannot disagree about how many choices exist (050).

        ``code``-style verbatim exemption does not apply here: an option label is chrome,
        not data.
        """
        cleaned: list[ActionSpec] = []
        for action in actions:
            label = strip_hitl_markup(action.label)
            if label.strip():
                cleaned.append(action if label == action.label else action.model_copy(update={"label": label}))
        return tuple(cleaned)

    @classmethod
    def merge_actions_into_document(
        cls,
        document: ContentDocument | None,
        actions: tuple[ActionSpec, ...],
        *,
        framing_text: str | None = None,
        locale: str | None = None,
    ) -> ContentDocument:
        """Build/replace document so actions become the exclusive selector."""
        _ = cls
        # The synthesizer wrote both the labels and the framing: strip our grammar before
        # either becomes user-visible text (V1/S4). A label that was only the tag leaves no
        # option to click, and the mint below is the documented refusal for that.
        clean_actions = tuple(cls.usable_actions(actions)[: cls._MAX])
        if len(clean_actions) < cls._MIN:
            raise ValueError("synthesized actions must have at least 2 options")

        if document is None:
            resolved = ReplyLocalePolicy.normalize(locale) or "und"
            title = strip_hitl_markup(framing_text.strip())[:300] if framing_text and framing_text.strip() else None
            confidence = 0.85
        else:
            resolved = document.locale
            title = strip_hitl_markup(document.title) if document.title else None
            confidence = document.meta.confidence

        text = strip_hitl_markup((framing_text or "").strip()) or title or "…"
        # Keep light framing only — cards own the selector.
        framing_blocks = (ParagraphBlock(type="paragraph", text=text[:2000]),)
        meta = DocumentMeta(
            confidence=confidence,
            requires_review=False,
            source_refs=(),
            interaction="choice",
        )
        return ContentDocument(
            schema_version=1,
            locale=resolved,
            title=title[:300] if title else None,
            blocks=framing_blocks,
            actions=clean_actions,
            meta=meta,
        )
