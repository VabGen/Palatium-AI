# tests/invariants/test_i18_schema_failure_never_calls_without_schema.py

"""I18 — a schema refusal ends the call; it never retries without the schema (I9).

A provider that refuses ``json_schema`` must produce a typed failure the caller can route,
not a silent text-mode call whose output nobody validated. ``invalid_schema`` is the opposite
case — our own payload is wrong — and must also not be treated as "model cannot do schema",
otherwise a validator bug would degrade every structured call into free prose.

| Seam | Production point | Mutation that must turn this module red |
|---|---|---|
| refusal classifier | ``litellm_adapter.is_structured_output_unsupported`` | match on any error |
| fail-closed raise | ``litellm_adapter._raise_if_unsupported`` | fall back to ``response_format=None`` |
| formatter schema path | ``formatter/agent.py`` LLM calls | downgrade a call to ``response_format="text"`` |
| schema-failure exit | ``FormatterAgent._schema_failure_output`` | spend another free-text call there |
"""

from __future__ import annotations

import ast

import pytest

from palatium_ai.domain.llm.errors import StructuredOutputUnsupportedError
from palatium_ai.infrastructure.llm.litellm_adapter import (
    _raise_if_unsupported,
    is_structured_output_unsupported,
)
from tests.support.invariants import REPO_ROOT, read_source, relative


def test_a_provider_refusal_of_json_schema_is_typed_and_raised() -> None:
    error = RuntimeError("Unsupported parameter: 'response_format' is not supported with this model")

    assert is_structured_output_unsupported(error)
    with pytest.raises(StructuredOutputUnsupportedError):
        _raise_if_unsupported(error, response_format="json_schema")


def test_an_invalid_schema_is_our_bug_not_a_missing_capability() -> None:
    error = RuntimeError("invalid_schema: the JSON schema is not valid")

    assert not is_structured_output_unsupported(error)
    _raise_if_unsupported(error, response_format="json_schema")  # must not look like a refusal


def test_an_unrelated_error_is_not_a_schema_refusal() -> None:
    error = RuntimeError("rate limit exceeded")

    assert not is_structured_output_unsupported(error)
    _raise_if_unsupported(error, response_format="json_schema")


def test_without_a_schema_there_is_nothing_to_downgrade() -> None:
    """Text mode never raises this error, so it cannot become a hidden fallback path."""
    error = RuntimeError("Unsupported parameter: 'response_format'")

    _raise_if_unsupported(error, response_format=None)


_FORMATTER_AGENT = REPO_ROOT / "src" / "palatium_ai" / "application" / "agents" / "formatter" / "agent.py"


def _harness_calls(node: ast.AST) -> list[ast.Call]:
    """Every `self._harness.call_llm*` call inside ``node``."""
    calls: list[ast.Call] = []
    for candidate in ast.walk(node):
        if not isinstance(candidate, ast.Call):
            continue
        func = candidate.func
        if isinstance(func, ast.Attribute) and func.attr in {"call_llm", "call_llm_stream"}:
            calls.append(candidate)
    return calls


def _constant_response_format(call: ast.Call) -> str | None:
    for keyword in call.keywords:
        if keyword.arg == "response_format" and isinstance(keyword.value, ast.Constant):
            return str(keyword.value.value)
    return None


def _formatter_module() -> ast.Module:
    return ast.parse(read_source(_FORMATTER_AGENT), filename=str(_FORMATTER_AGENT))


def test_the_formatter_schema_path_never_asks_for_text() -> None:
    """Every Formatter LLM call declares ``json_schema`` — no free-prose rewrite exists.

    Mutation: change one ``response_format="json_schema"`` in ``formatter/agent.py`` to
    ``"text"`` (the prohibited schema-failure fallback) and this test turns red.
    """
    calls = _harness_calls(_formatter_module())

    assert calls, "the guard must not pass vacuously: the schema path has LLM calls"
    offenders = [call for call in calls if _constant_response_format(call) != "json_schema"]
    assert not offenders, (
        f"I18: {len(offenders)} Formatter call(s) in {relative(_FORMATTER_AGENT)} do not ask for "
        "response_format='json_schema'. A schema failure is repaired on the same schema or "
        "ends in a deterministic answer — never in a free-text rewrite."
    )


def test_a_schema_failure_costs_no_second_free_text_call() -> None:
    """The deterministic exit must not spend another model call on prose (I11/I18)."""
    methods = [
        node
        for node in ast.walk(_formatter_module())
        if isinstance(node, ast.FunctionDef) and node.name == "_schema_failure_output"
    ]

    assert len(methods) == 1, "the deterministic schema-failure exit is a named seam"
    assert _harness_calls(methods[0]) == [], (
        "I18: _schema_failure_output must render the worker draft / grounded projection "
        "deterministically; a second free-text LLM call is exactly the rejected fallback."
    )
