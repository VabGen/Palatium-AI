"""I9 (call-site coverage): every agent LLM call either declares a strict schema or is a
documented free-text seam.

``test_i9_structured_outputs_are_strict.py`` bans ``json_object`` and checks the closed
Literal. It could not see the other half of the invariant: an agent that calls the model
with no ``response_format`` at all re-invents its own JSON parsing and repair, which is
exactly what structured outputs exist to remove (MASTER_PLAN P2).

The AST walk below is the gate. A new call site that forgets ``response_model`` fails
here; a call site that *is* free text must be listed with its reason, so "the model
returns prose here" is a decision on record, not an oversight. Removing an agent from
``_STRUCTURED_AGENTS`` weakens the gate (I12).
"""

from __future__ import annotations

import ast

from pathlib import Path
from typing import Final

import pytest

from tests.support.invariants import read_source, relative, source_files

#: Call shapes this gate owns: the Harness method and the raw LLM port method.
_CALL_NAMES: Final[frozenset[str]] = frozenset({"call_llm", "generate"})

#: Deliberate free-text seams: ``(relative path, enclosing function)`` → reason. A call
#: here must NOT declare ``response_format="json_schema"`` — if it starts to, the entry is
#: stale and has to be removed in the same change.
_FREE_TEXT_SEAMS: Final[dict[tuple[str, str], str]] = {
    (
        "application/agents/formatter/llm_stream.py",
        "dispatch",
    ): "the Formatter writes GFM prose; its only structured path is the schema-first document call",
    (
        "application/agents/harness.py",
        "_llm_generate_once",
    ): "the port wrapper forwards response_format from its caller (value is not a literal)",
    (
        "application/agents/researcher/mcp_path.py",
        "_map_evidence_notes",
    ): "per-chunk evidence note is prose for the synthesis prompt, not a wire object",
    (
        "application/services/dialog_compact_summarizer.py",
        "_summarize_once",
    ): "dialog compaction is prose that replaces history; no machine contract",
    (
        "application/wiring.py",
        "_summarize",
    ): "attachment map stage returns a prose summary for another agent",
    (
        "infrastructure/llm/factory.py",
        "generate",
    ): "adapter: builds the provider payload from the caller's schema",
    (
        "infrastructure/llm/factory.py",
        "_generate_primary",
    ): "adapter: provider call, schema already negotiated one level up",
}

#: P2 (MASTER_PLAN §3.4): these agents must each own at least one structured call.
_STRUCTURED_AGENTS: Final[tuple[str, ...]] = (
    "application/agents/intent_classifier/agent.py",
    "application/agents/critic/agent.py",
    "application/agents/context_enricher/continuation/agent.py",
    "application/agents/memory_keeper/agent.py",
    "application/agents/text_ingestor/agent.py",
    "application/agents/analyst/agent.py",
    "application/agents/coder/agent.py",
    "application/agents/researcher/llm_research.py",
)


def _iter_calls(path: Path) -> list[tuple[str, ast.Call, ast.arguments]]:
    """Yield ``(enclosing function, call, function node)`` for the names this gate owns."""
    tree = ast.parse(read_source(path), filename=str(path))
    found: list[tuple[str, ast.Call, ast.arguments]] = []

    def walk(node: ast.AST, stack: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                walk(child, (*stack, child))
                continue
            if isinstance(child, ast.Call):
                name: str | None = None
                func = child.func
                if isinstance(func, ast.Attribute):
                    name = func.attr
                elif isinstance(func, ast.Name):
                    name = func.id
                if name in _CALL_NAMES:
                    enclosing = stack[-1] if stack else None
                    found.append(
                        (
                            enclosing.name if enclosing is not None else "<module>",
                            child,
                            enclosing.args
                            if enclosing is not None
                            else ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]),
                        )
                    )
            walk(child, stack)

    walk(tree, ())
    return found


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


def _is_schema_literal(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Constant) and value.value == "json_schema"


def _sites() -> list[tuple[str, str, ast.Call]]:
    out: list[tuple[str, str, ast.Call]] = []
    for path in source_files():
        rel = relative(path)
        if not rel.startswith("src/"):
            continue
        if "/evals/" in rel:
            continue  # the eval judges are pinned by their own contracts
        for enclosing, call, _args in _iter_calls(Path(path)):
            out.append((rel, enclosing, call))
    return out


def test_agent_calls_declare_a_strict_schema_or_are_documented_free_text() -> None:
    violations: list[str] = []
    for rel, enclosing, call in _sites():
        key = (rel.removeprefix("src/palatium_ai/"), enclosing)
        format_value = _keyword(call, "response_format")
        model_value = _keyword(call, "response_model")
        # A tool descriptor owns its own JSON schema; that is still a strict provider
        # contract (``tool_argument_builder``), so ``response_schema`` satisfies I9.
        schema_value = _keyword(call, "response_schema")
        if key in _FREE_TEXT_SEAMS:
            if _is_schema_literal(format_value):
                violations.append(f"{rel}:{call.lineno} ({enclosing}) is listed as free text but now declares a schema")
            continue
        if not _is_schema_literal(format_value) or (model_value is None and schema_value is None):
            violations.append(
                f"{rel}:{call.lineno} ({enclosing}) calls the model without response_format='json_schema' "
                "and a response_model/response_schema; declare a pydantic wire model or document the free-text seam"
            )
    assert not violations, "\n".join(violations)


def test_every_p2_agent_owns_a_structured_call() -> None:
    structured = {
        rel.removeprefix("src/palatium_ai/")
        for rel, _enclosing, call in _sites()
        if _is_schema_literal(_keyword(call, "response_format"))
    }
    assert not [agent for agent in _STRUCTURED_AGENTS if agent not in structured]


def test_free_text_seams_are_not_stale() -> None:
    """An entry whose call site disappeared makes the allowlist a hiding place."""
    observed = {(rel.removeprefix("src/palatium_ai/"), enclosing) for rel, enclosing, _call in _sites()}
    stale = sorted(key for key in _FREE_TEXT_SEAMS if key not in observed)
    assert not stale, f"stale free-text allowlist entries: {stale}"


@pytest.mark.parametrize("key,reason", sorted(_FREE_TEXT_SEAMS.items()))
def test_each_free_text_seam_has_a_reason(key: tuple[str, str], reason: str) -> None:
    assert reason.strip(), f"{key} is allowlisted without a reason"
