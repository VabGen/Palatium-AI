# src/palatium_ai/application/agents/formatter/shape_rules.py

"""One registry for ``response_shape`` (D3): prompt text + deterministic check (055).

Before this module the two Formatter prompts carried the shape rules *twice*, written in
different words ("≥2 `##` sections each with a distinct icon" in Markdown vs "EVERY
HeadingBlock gets a distinct semantic icon" in the schema path), and the deterministic
checker (``ShapeRecipePolicy``) knew a third version. The model therefore received
contradictory instructions and the answer drifted between runs (D2).

The registry is the only place a shape is described:

- ``markdown`` — the rule as it appears in ``FORMATTER_SYSTEM_PROMPT`` (legacy path);
- ``schema`` — the same rule as it appears in ``FORMATTER_SCHEMA_PROMPT`` (typed path);
- ``check`` — the *code* verdict, delegated to ``ShapeRecipePolicy`` so the grader and
  the runtime precheck cannot disagree about what "a plan" means.

Prompt text stays a static constant (030): the tuples are composed at import time and
never assembled per request.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from palatium_ai.domain.content.content_document import ContentDocument
from palatium_ai.domain.policies.shape import ShapeRecipePolicy
from palatium_ai.domain.types.axes import ResponseShape

#: Why ``auto`` has no rule of its own: the composition is chosen from the content, so
#: a checker would have to invent the intent it is supposed to verify.
_AUTO_MARKDOWN: Final[str] = """- auto → structure from content (comparison→table, process→steps, metadata fields→
  key-value panel, analysis→headed sections+icons, short reply→prose);
  never all-paragraph dumps."""

_AUTO_SCHEMA: Final[str] = """- auto → choose composition (comparison→table, process→steps, metadata fields→kv,
  analysis→headed sections+icons, short reply→prose); never all-paragraph dumps."""


def _check(document: ContentDocument, *, shape: ResponseShape) -> list[str]:
    """Violations of the shape contract; empty list means the document complies."""
    recipe = ShapeRecipePolicy.resolve(shape=shape, task_kind=None)
    if recipe is None:
        return []
    verdict = ShapeRecipePolicy.validate(document, recipe)
    return [] if verdict.satisfied else [verdict.reason]


@dataclass(frozen=True, slots=True)
class ShapeRule:
    """One ``response_shape`` value: how both prompts describe it and how code judges it."""

    shape: ResponseShape
    markdown: str
    schema: str

    def check(self, document: ContentDocument) -> list[str]:
        """Stable reason codes (empty = compliant) — the code grader and runtime share it."""
        return _check(document, shape=self.shape)


SHAPE_RULES: Final[tuple[ShapeRule, ...]] = (
    ShapeRule(
        shape="auto",
        markdown=_AUTO_MARKDOWN,
        schema=_AUTO_SCHEMA,
    ),
    ShapeRule(
        shape="comparison_table",
        markdown="""- comparison_table → ONE GFM pipe table with an attribute column plus one column per
  compared file (at least 2 item columns) and at least 2 data rows, plus at most one
  sentence for the takeaway; a separate verdict or recommendation is its own `##`
  heading + paragraph, never fused into that takeaway. Side column headers MUST be
  the uploaded file basenames from source_refs / fences (never generic Draft / File
  (docx) / File A/B / draft labels). A comparison is always a table: bullets carry
  recommendations, not compared attributes.""",
        schema="""- comparison_table → ONE `table` block with an attribute column plus one column per
  compared file (at least 2 item columns) and at least 2 rows, plus at most one short
  `paragraph` for the takeaway; a separate verdict or recommendation is its own
  `heading` + `paragraph`, never fused into that takeaway. Side `columns` MUST be
  uploaded file basenames from source_refs (never generic draft/docx/File A labels).
  A comparison is always a table: `list` blocks carry recommendations, not compared
  attributes.""",
    ),
    ShapeRule(
        shape="document_analysis",
        markdown="""- document_analysis → ≥2 `##` sections; heading icons per the ICON POLICY only;
  passport / terms / deadlines as key-value bold-label bullets (short key left of
  `:`); part→content as oriented kv or `| part | content |` table with localised
  headers (never content|part);
  catalogues / compositions as unordered bullets (`- **Title** body`), never
  numbered process steps; requirements as nested lists; risks as `> [!WARNING]`;
  advice (when supported) closes with `<icon name="check"/>` heading + checklist
  bullets (checks/dots — not `1. **…**` step chrome) — never a paragraph dump.""",
        schema="""- document_analysis → ≥2 `heading` sections; `icon` per the ICON POLICY only;
  passport / terms / deadlines as `kv` (short `label`, content `value`); part→content
  maps as oriented `kv` or `table` part|content (never content|part); catalogues /
  compositions as unordered `list` with `emphasis` (never `steps`); requirements as
  nested `list` (`level`); risks as `callout` (warning/danger); advice (when
  supported) closes with `heading`(`icon`=`check`) + unordered checklist
  (`icon`=`check` on items) — never one paragraph dump and never number-badge
  chrome for inventories.""",
    ),
    ShapeRule(
        shape="inventory",
        markdown="""- inventory → ONE unordered bullet list (≥2 items). Prefer `- **Title** body` or
  plain `- item`; never numbered steps, never a dump of sibling paragraphs.""",
        schema="""- inventory → ONE unordered `list` (≥2 items); never `steps`, never sibling
  `paragraph` dumps that should have been bullets.""",
    ),
    ShapeRule(
        shape="plan",
        markdown="""- plan → Steps form only (≥2 bold-title items, one list; never ordered list).""",
        schema="""- plan → one `steps` block (≥2 items); never ordered `list` / plain paragraphs.""",
    ),
    ShapeRule(
        shape="prose",
        markdown="- prose → paragraphs only: no headings, tables, lists or step structure.",
        schema="- prose → `paragraph` blocks only: no headings, tables or step structures.",
    ),
)

_BY_SHAPE: Final[dict[str, ShapeRule]] = {rule.shape: rule for rule in SHAPE_RULES}


def shape_rule(shape: str) -> ShapeRule | None:
    """Lookup by label; unknown labels are the caller's ``auto`` decision, not a guess."""
    return _BY_SHAPE.get(shape)


def render_shape_section(*, for_schema: bool) -> str:
    """The ``## RESPONSE SHAPE`` block both prompts embed (one text, two audiences)."""
    header = "## RESPONSE SHAPE (input field response_shape; overrides style_hint structure)\n"
    lines = "\n".join(rule.schema if for_schema else rule.markdown for rule in SHAPE_RULES)
    return header + lines + "\nLocale and faithfulness rules always win over the shape."


__all__ = ["SHAPE_RULES", "ShapeRule", "render_shape_section", "shape_rule"]
