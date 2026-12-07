# src/palatium_ai/domain/llm/structured_output.py

"""json_schema call invariant (one place for harness and the LLM adapter).

I9 has exactly one admissible structured-output shape: ``response_format="json_schema"``
with ``strict=true``. There is no ungated fallback (``json_object`` validated nothing and
pushed repair into every caller), and no second private payload builder.

Two authorities may own the schema of one call:

* a pydantic model — an agent envelope, declared next to its prompt;
* an already-built JSON Schema — a schema whose source of truth is external, today only
  an MCP tool descriptor (``ToolArgumentBuilder``). Re-declaring it as a pydantic model
  would either lose the tool's constraints or lie about them.

They are mutually exclusive: passing both is a programmer error, not a merge.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import BaseModel

    from palatium_ai.domain.llm.models import LLMResponseFormat


def provider_schema(
    response_format: LLMResponseFormat | None,
    response_model: type[BaseModel] | None,
    response_schema: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """Return ``(schema_name, json_schema)`` for the provider, or ``None`` for text mode.

    Raises:
    ------
    ValueError
        ``json_schema`` was requested without a schema source, or with two of them, or a
        schema source was passed for a non-structured format.

    """
    if response_format != "json_schema":
        if response_model is not None or response_schema is not None:
            msg = (
                f"response_model/response_schema was passed with response_format={response_format!r}; "
                "a schema only means something with response_format='json_schema'"
            )
            raise ValueError(msg)
        return None
    if response_model is None and response_schema is None:
        msg = (
            "response_model is required when response_format is 'json_schema' "
            "(or response_schema for a schema owned outside the agent)"
        )
        raise ValueError(msg)
    if response_model is not None and response_schema is not None:
        msg = "response_model and response_schema are mutually exclusive; pass one of them"
        raise ValueError(msg)
    if response_model is not None:
        return response_model.__name__, strict_json_schema(response_model)
    if response_schema is None:  # unreachable: exclusivity is checked above
        msg = "json_schema requested without a schema source"
        raise ValueError(msg)
    return "external_schema", strict_json_schema_from_dict(response_schema)


def assert_json_schema_request(
    response_format: LLMResponseFormat | None,
    response_model: type[BaseModel] | None,
    response_schema: Mapping[str, Any] | None = None,
) -> None:
    """Harness-facing alias: raise before the adapter, never after a paid provider call."""
    provider_schema(response_format, response_model, response_schema)


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return ``model``'s JSON Schema shaped for ``strict: True`` providers.

    OpenAI / Anthropic strict mode requires every object to list all of its
    properties in ``required`` and to set ``additionalProperties: false``.
    Pydantic omits fields that carry a default from ``required`` and leaks the
    ``default`` keyword. Sending the runtime schema as-is with ``strict: True``
    made the model treat defaulted fields (e.g. ``ContentDocument.blocks``) as
    optional and drop them entirely — so we normalise here.

    This is the single point that owns the structured-output contract: pure,
    deterministic and unit-tested once.
    """
    return cast("dict[str, Any]", _strictify(model.model_json_schema()))


def strict_json_schema_from_dict(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Same normalisation for a schema owned elsewhere (an MCP tool descriptor)."""
    return cast("dict[str, Any]", _strictify(dict(schema)))


#: Keywords dropped from the wire schema because they break the *decoder*, not the contract.
#:
#: Measured against the corporate gateway (2026-12-07, deterministic across retries): a
#: string property carrying ``minLength``/``maxLength`` makes the constrained decoder stop
#: emitting ``\n`` escapes and write spaces instead. ``CoderOutput.summary`` declares
#: ``min_length=1``, so every coder draft lost every line break — the ```python / ```html
#: fences stopped being fences and the answer reached the screen as one wall of code
#: (live log ``formatter.worker_writer blocks=1`` for a two-file draft). ``title``,
#: ``description`` and numeric bounds were measured harmless and stay.
#:
#: Dropping them loses no guarantee: the completion is validated against the same pydantic
#: model (``min_length``/``max_length`` included) after the call, which is where the
#: contract was enforced anyway — the decoder only ever optimised against it.
_DECODER_HOSTILE_KEYWORDS: frozenset[str] = frozenset({"minLength", "maxLength"})


def _strictify(node: Any) -> Any:
    """Recursively enforce the strict-mode contract on a JSON Schema node.

    ``default`` is dropped (it is what makes the model skip a field), and so are
    the length keywords the gateway's decoder cannot handle (see
    ``_DECODER_HOSTILE_KEYWORDS``). Every object with explicit ``properties`` gets
    ``additionalProperties: false`` and a full ``required`` list. Map-shaped nodes
    (``additionalProperties`` as a schema, no ``properties``) are left untouched —
    forcing them to object with fixed keys would reject the free-form payload they
    exist to carry.
    """
    if isinstance(node, list):
        return [_strictify(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {key: _strictify(value) for key, value in node.items() if key != "default" and key not in _DECODER_HOSTILE_KEYWORDS}
    if result.get("type") == "object" and "properties" in result:
        result["additionalProperties"] = False
        result["required"] = list(result["properties"].keys())
    return result
