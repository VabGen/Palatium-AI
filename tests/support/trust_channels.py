"""Structural checks for I21 — trust state never enters a model-facing channel.

Why structural: the defect class is *ownership*, not wording. A grep for the old Russian
banner would pass the moment someone re-introduces an English one, and would fail on a
legitimate comment. These helpers ask the shape of the code instead:

* does a provider output schema declare a trust-state field?
* does a trust catalog key literal live outside the one renderer that owns it?
* does input assembly glue copy onto a model prose channel — or derive it from trust state?

Every helper is pure over ``source``/``schema`` so the invariant module can mutate a copy and
prove the check would go red (the ratchet's mutation requirement), not merely run green.
"""

from __future__ import annotations

import ast

from collections.abc import Iterator
from typing import Any

#: Field names that encode a claim about the answer's trustworthiness. A provider schema
#: listing one of these forces the model to declare it (strict schema => required).
TRUST_FIELD_PREFIXES: tuple[str, ...] = ("provenance", "assumption", "trust")
#: Fluent catalog key prefixes owned by the notice renderer.
TRUST_CATALOG_PREFIXES: tuple[str, ...] = ("provenance_", "assumption_")
#: The only module allowed to mention those keys.
RENDERER_MODULE = "palatium_ai.application.agents.formatter.notices"
#: Prose channels that reach the Formatter prompt (identity, not styling).
MODEL_CHANNEL_NAMES: frozenset[str] = frozenset(
    {"worker_summary", "previous_answer", "prior_context", "final_text", "user_content"}
)
#: Names that, used in input assembly, mean "trust copy is being poured into the model".
RENDERER_SYMBOLS: frozenset[str] = frozenset(
    {"TrustNotices", "NOTICE_KEYS", "PROVENANCE_UNVERIFIED_KEY", "ASSUMPTION_BASED_ON_KEY"}
)
#: Symbols/attributes whose value *is* the trust state. A model prose channel derived from
#: them has the same defect as a prefix: the model becomes the author of the guarantee.
TRUST_STATE_SYMBOLS: frozenset[str] = frozenset(
    {
        "UncertaintyPolicy",
        "requires_assumption_mark",
        "provenance",
        "assumption",
        "assumption_basis",
        "uncertainty_disposition",
        "uncertainty_reason",
    }
)


def _walk_schema(node: Any, path: str) -> Iterator[tuple[str, str]]:
    """Yield ``(json_path, property_name)`` for every declared property in a schema."""
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            for name, subschema in properties.items():
                yield f"{path}.{name}" if path else str(name), str(name)
                yield from _walk_schema(subschema, f"{path}.{name}" if path else str(name))
        for key, value in node.items():
            if key == "properties":
                continue
            yield from _walk_schema(value, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _walk_schema(item, f"{path}[{index}]")


def schema_trust_fields(schema: dict[str, Any]) -> list[str]:
    """Dotted paths of every trust-state property declared anywhere in ``schema``."""
    return [path for path, name in _walk_schema(schema, "") if name.lower().startswith(TRUST_FIELD_PREFIXES)]


def python_trust_key_literals(source: str) -> list[str]:
    """String constants that name a trust catalog key (works on one file's source)."""
    tree = ast.parse(source)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith(TRUST_CATALOG_PREFIXES)
    ]


def response_model_names(source: str) -> list[str]:
    """``Name`` values passed as ``response_model=`` (the provider schema per call)."""
    tree = ast.parse(source)
    return [
        keyword.value.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "response_model" and isinstance(keyword.value, ast.Name)
    ]


def _mentions_renderer(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id in RENDERER_SYMBOLS:
            return True
        if isinstance(child, ast.Attribute) and child.attr in RENDERER_SYMBOLS:
            return True
        if isinstance(child, ast.ImportFrom) and child.module == RENDERER_MODULE:
            return True
        if isinstance(child, ast.Import) and any(alias.name == RENDERER_MODULE for alias in child.names):
            return True
    return False


def _glues_onto_same_channel(node: ast.AST, target: str) -> bool:
    """True when the RHS concatenates/formats the channel's own value into itself."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return any(isinstance(child, ast.Name) and child.id == target for child in ast.walk(node))
    if isinstance(node, ast.JoinedStr):
        return any(
            isinstance(child, ast.FormattedValue)
            and any(isinstance(inner, ast.Name) and inner.id == target for inner in ast.walk(child.value))
            for child in node.values
        )
    return False


def _assignment_of(node: ast.AST) -> tuple[list[str], ast.AST | None] | None:
    """Targets and RHS of an assignment-like node (``None`` for any other statement)."""
    if isinstance(node, ast.Assign):
        return [target.id for target in node.targets if isinstance(target, ast.Name)], node.value
    if isinstance(node, (ast.AnnAssign, ast.AugAssign)) and isinstance(node.target, ast.Name):
        return [node.target.id], node.value
    return None


def input_channel_mutations(source: str) -> list[str]:
    """Assignments that pour non-model text into a model prose channel.

    Two shapes are the real defect and both are caught:

    * prefix glue — ``worker_summary = disclaimer + worker_summary`` (the ADR 0022 bug
      and the ADR 0023 mark before it);
    * ownership — a renderer symbol or trust catalog key used while building the channel,
      even as a plain assignment.
    """
    tree = ast.parse(source)
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom) and _mentions_renderer(node):
            violations.append(f"imports the trust renderer at line {node.lineno}")
            continue
        parsed = _assignment_of(node)
        if parsed is None:
            continue
        targets, value = parsed
        if value is None:
            continue
        violations.extend(
            f"{target} at line {node.lineno}: {reason}"
            for target in targets
            if target in MODEL_CHANNEL_NAMES
            for reason in _channel_violations(node, value, target)
        )
    return violations


def _channel_violations(node: ast.AST, value: ast.AST, target: str) -> list[str]:
    reasons: list[str] = []
    if isinstance(node, ast.AugAssign):
        reasons.append("+= …")
    if _glues_onto_same_channel(value, target):
        reasons.append("prefixed from itself")
    if _mentions_renderer(value):
        reasons.append("receives trust renderer output")
    if _derived_from_trust_state(value):
        reasons.append("derived from trust state")
    return reasons


def _derived_from_trust_state(node: ast.AST) -> bool:
    """True when the RHS reads provenance/assumption state or the policy that assigns it."""
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id in TRUST_STATE_SYMBOLS:
            return True
        if isinstance(child, ast.Attribute) and child.attr in TRUST_STATE_SYMBOLS:
            return True
    return False


def catalog_key_outside_renderer(relative_path: str, source: str) -> list[str]:
    """Trust key literals in a file that is not the renderer (path is repo-relative POSIX)."""
    keys = python_trust_key_literals(source)
    if not keys:
        return []
    if relative_path.replace("\\", "/").endswith("application/agents/formatter/notices.py"):
        return []
    return [f"{relative_path}: {key}" for key in keys]


__all__ = [
    "MODEL_CHANNEL_NAMES",
    "RENDERER_MODULE",
    "RENDERER_SYMBOLS",
    "TRUST_CATALOG_PREFIXES",
    "TRUST_FIELD_PREFIXES",
    "catalog_key_outside_renderer",
    "input_channel_mutations",
    "python_trust_key_literals",
    "response_model_names",
    "schema_trust_fields",
]
