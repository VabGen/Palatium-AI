"""Formatter presentation flags."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .base import BaseConfig

# Generation contract for the Formatter agent (010: single source for the axis).
#   legacy       — stream GFM Markdown, then parse it into ContentDocument + repair loop.
#   schema_first — ask the provider for a json_schema-constrained ContentDocument
#                  directly (no Markdown, no regex heuristics, no repair).
FormatterMode = Literal["legacy", "schema_first"]

# V2/D1 prose enforcement. ``observe`` (default) leaves unproven prose addresses in
# place and only counts them, so the false-positive rate is known before prose
# enforcement is switched on. The domain type is ``policies.link_safety.ProseMode``;
# this is the same closed set, declared here because ``core`` must not import ``domain``.
LinkProseMode = Literal["enforce", "observe"]


class FormatterConfig(BaseConfig):
    """Runtime switches for the Formatter agent."""

    formatter_mode: FormatterMode = Field(
        default="legacy",
        validation_alias="FORMATTER_MODE",
        description=(
            "legacy = stream GFM Markdown then parse into ContentDocument; "
            "schema_first = provider-enforced ContentDocument json_schema (canary via env)."
        ),
    )
    formatter_rollout_pct: int = Field(
        default=0,
        ge=0,
        le=100,
        validation_alias="FORMATTER_ROLLOUT_PCT",
        description=(
            "Sticky per-user share of the schema_first contract (two-key rollout, "
            "see core/observability/formatter_rollout.py). 0 = off (safe default: a lone "
            "FORMATTER_MODE=schema_first must not flip everyone); 1..99 = canary cohort; "
            "100 = every caller (explicit full cutover)."
        ),
    )
    formatter_shape_precheck: bool = Field(
        default=False,
        validation_alias="FORMATTER_SHAPE_PRECHECK",
        description=(
            "Experiment: when true and response_shape is explicit under schema_first, "
            "buffer generation (no block_delta), validate ShapeRecipePolicy, regenerate "
            "at most once on mismatch, then emit_content_document. Off by default — "
            "post-stream repair stays forbidden (response-shapes §8)."
        ),
    )
    formatter_link_prose_mode: LinkProseMode = Field(
        default="observe",
        validation_alias="FORMATTER_LINK_PROSE_MODE",
        description=(
            "V2/D1 prose enforcement. observe = unproven addresses in prose stay, the "
            "counter records them as observed (the false-positive rate is measured "
            "before enforce); enforce = they are removed. Images, a non-http(s)/mailto "
            "scheme, a credential-carrying URL, WidgetBlock.href and CitationRef."
            "source_ref are controlled by no mode and are always removed."
        ),
    )
