"""I9 — structured LLM output is ``response_format=json_schema`` with ``strict=true``.

``json_object`` is banned: it validates nothing, so a model can return a well-formed object
with missing fields and every caller has to re-invent its own repair. The gate is both
structural (the literal has no such member) and call-site level (nothing may ask for it).
"""

from __future__ import annotations

import ast

from typing import get_args

from palatium_ai.domain.llm.models import LLMResponseFormat
from tests.support.invariants import read_source, relative, source_files


def test_response_format_has_no_json_object_member() -> None:
    assert "json_object" not in get_args(LLMResponseFormat), (
        "I9: the closed list must stop offering json_object — with it in the Literal every new "
        "call site can pick the ungated path and still type-check"
    )


def _json_object_call_sites() -> list[str]:
    """``response_format="json_object"`` passed to any call, found via the AST (not grep).

    Grep would also match docstrings and error messages that legitimately explain *why*
    ``json_object`` is banned; the invariant is about calls, so the check parses calls.
    """
    sites: list[str] = []
    for path in source_files():
        tree = ast.parse(read_source(path), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg != "response_format":
                    continue
                value = keyword.value
                if isinstance(value, ast.Constant) and value.value == "json_object":
                    sites.append(f"{relative(path)}:{node.lineno}")
    return sites


def test_no_call_site_requests_json_object() -> None:
    sites = _json_object_call_sites()
    assert not sites, (
        f"I9: response_format='json_object' at {sites}. Declare a pydantic model and pass "
        "response_model — the adapter turns it into a strict json_schema (strict=true)."
    )
