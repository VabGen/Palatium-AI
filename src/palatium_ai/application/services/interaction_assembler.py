"""Assemble HITL interaction: policy plan → cleaned document (cards own selection).

Code layer (not LLM): exclusive menus become required choice mints; document
actions are never the client-side selector after assembly.
"""

from __future__ import annotations

from pydantic import BaseModel

from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.hitl.interaction_policy import HitlCardPlan, HitlInteractionPolicy
from palatium_ai.domain.mcp.models import ExecutionStrategy


class AssembledInteraction(BaseModel):
    """Result of InteractionAssembler before server mint."""

    model_config = {"frozen": True}

    document: ContentDocument | None = None
    plan: HitlCardPlan
    invalid: bool = False
    strip_exclusive_menu: bool = False


class InteractionAssembler:
    """Application orchestration over HitlInteractionPolicy (pure domain)."""

    @classmethod
    def assemble(
        cls,
        document: ContentDocument | None,
        *,
        requires_review: bool,
        selected_strategy: ExecutionStrategy | str | None = None,
        task_kind: str | None = None,
        requires_user_choice: bool = False,
        has_turn_attachments: bool = False,
        response_shape: str | None = None,
    ) -> AssembledInteraction:
        """Plan cards and strip exclusive menus when choice will be minted."""
        _ = cls
        plan = HitlInteractionPolicy.plan(
            document,
            requires_review=requires_review,
            selected_strategy=selected_strategy,
            task_kind=task_kind,
            requires_user_choice=requires_user_choice,
            has_turn_attachments=has_turn_attachments,
            response_shape=response_shape,
        )
        if plan.reason == "formatter_output_invalid":
            return AssembledInteraction(
                document=document,
                plan=plan,
                invalid=True,
            )

        if document is None:
            return AssembledInteraction(document=None, plan=plan)

        if plan.reason in {
            "interaction_downgraded_informational",
            "attachment_grounds_ask",
            "informational_answer",
            "catalogue_answer",
            "tool_read_answer",
        }:
            # Clear the soft choice/confirm tag so the UI does not expect cards.
            clean = document.model_copy(
                update={
                    "actions": (),
                    "meta": document.meta.model_copy(update={"interaction": "none"}),
                }
            )
            return AssembledInteraction(document=clean, plan=plan)

        # Soft clarify without mintable options yet — keep framing; synthesis may fill.
        # Do not strip actions here: attach may still promote document.actions.
        if plan.reason == "choice_options_missing":
            return AssembledInteraction(document=document, plan=plan)

        if plan.choice_actions:
            framed = HitlInteractionPolicy.document_with_choice_framing(
                document,
                choice_count=len(plan.choice_actions),
            )
            clean = framed.model_copy(update={"actions": ()})
            return AssembledInteraction(
                document=clean,
                plan=plan,
                strip_exclusive_menu=True,
            )

        # No choice mint: still strip client-side actions (server cards only).
        clean = document.model_copy(update={"actions": ()})
        return AssembledInteraction(document=clean, plan=plan)


def interaction_plan_log_fields(assembled: AssembledInteraction) -> dict[str, object]:
    """Stable structured fields for hitl.interaction_plan observability."""
    plan = assembled.plan
    return {
        "reason": plan.reason,
        "choice_actions": len(plan.choice_actions),
        "mint_quality_review": plan.mint_quality_review,
        "menu_shaped": plan.menu_shaped,
        "promoted_from": plan.promoted_from,
        "force_structural": plan.force_structural,
        "required_choice": plan.required_choice,
        "ignored_user_choice": plan.ignored_user_choice,
        "invalid": assembled.invalid,
        "strip_exclusive_menu": assembled.strip_exclusive_menu,
    }
