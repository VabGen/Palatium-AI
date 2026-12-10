"""Provider schemas are the prompt contract (I9), pinned per call site.

``tests/invariants/test_i9_structured_outputs_are_strict.py`` proves the mechanism: no
``json_object`` member, no call site asking for one. This module proves the *content* of
that guarantee for every converted call site, because a schema that silently drops a key
the prompt asks for is a worse failure than none — the provider then forces the model to
omit data and the parser papers over it with a default.

Each expected field set is copied from the ``Return ONLY ... JSON`` block of the prompt the
schema belongs to. If a prompt gains a field, this test goes red on purpose: add it to the
wire model and to this list in the same change.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.context_enricher.continuation.schema import ContinuationWire
from palatium_ai.application.agents.evals.schema import DimensionScoreWire, JudgeVerdictWire, RubricVerdictWire
from palatium_ai.application.agents.intent_classifier.schema import IntentClassificationWire
from palatium_ai.application.agents.memory_keeper.schema import MemoryCandidatesWire, MemoryFactWire
from palatium_ai.application.agents.researcher.schema import ResearcherFindingWire, ResearcherSynthesisWire
from palatium_ai.application.agents.text_ingestor.schema import ContextPrefixesWire
from palatium_ai.application.services.option_synthesizer import OptionMenuWire, _MenuOptionWire
from palatium_ai.domain.agents.analyst import AnalystOutput
from palatium_ai.domain.agents.coder import CoderOutput
from palatium_ai.domain.llm.structured_output import (
    provider_schema,
    strict_json_schema,
    strict_json_schema_from_dict,
)

_WIRE_FIELDS: dict[type, set[str]] = {
    IntentClassificationWire: {
        "task_kind",
        "task_class",
        "task_class_confidence",
        "requires_mcp",
        "requires_user_choice",
        "underspecification_kind",
        "candidate_capabilities",
        "grounding",
        "grounding_reason",
        "transformation",
        "file_reference",
        "identity_ask_axis",
        "attachment_scope",
        "attachment_kind",
        "attachment_focus",
        "response_shape",
        "memory_mutation",
        "memory_text",
        "memory_key",
        "residual_ask",
        "confidence",
        "reasoning",
    },
    ContinuationWire: {
        "rewritten_query",
        "continuation_kind",
        "confidence",
        "refers_to_prior",
        "slot_filled_by_prior",
        "prior_assistant_excerpt",
        "reasoning",
    },
    ContextPrefixesWire: {"prefixes"},
    MemoryFactWire: {"text", "kind", "scope", "confidence", "evidence_quote", "source_role", "key_hint"},
    MemoryCandidatesWire: {"facts", "reasoning"},
    ResearcherFindingWire: {"claim", "quote", "kind"},
    ResearcherSynthesisWire: {"summary", "findings", "confidence", "sources_used"},
    JudgeVerdictWire: {"score", "passed", "details"},
    RubricVerdictWire: {"score", "passed", "details"},
    DimensionScoreWire: {"score", "reason"},
    _MenuOptionWire: {"action_id", "label"},
    OptionMenuWire: {"framing", "options"},
    CoderOutput: {"summary", "confidence", "language", "requires_sandbox_exec"},
    AnalystOutput: {"summary", "confidence", "findings"},
}


@pytest.mark.parametrize("wire,expected", list(_WIRE_FIELDS.items()), ids=lambda value: getattr(value, "__name__", ""))
def test_wire_schema_lists_exactly_the_prompt_fields(wire: type, expected: set[str]) -> None:
    assert set(wire.model_fields) == expected


@pytest.mark.parametrize("wire", list(_WIRE_FIELDS), ids=lambda value: getattr(value, "__name__", ""))
def test_wire_schema_is_strict_ready(wire: type) -> None:
    """Every field required, no defaults, closed objects — or ``strict: True`` is a lie."""
    schema = strict_json_schema(wire)
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["additionalProperties"] is False
    assert "default" not in str(schema)


def test_coder_wire_schema_cannot_flatten_code_fences() -> None:
    """A coder draft is multi-line by nature; the wire must not stop the decoder at ``\\n``.

    Live defect 2026-12-07: ``CoderOutput.summary`` carries ``min_length=1``, and a
    ``minLength`` in the strict schema made the gateway's constrained decoder emit spaces
    instead of newlines. The python + html fences then arrived as one unparseable line and
    the answer rendered as a single block of code (``formatter.worker_writer blocks=1``).
    """
    schema = strict_json_schema(CoderOutput)
    assert "minLength" not in str(schema)
    assert "maxLength" not in str(schema)


def test_provider_schema_requires_exactly_one_source() -> None:
    with pytest.raises(ValueError, match="response_model is required"):
        provider_schema("json_schema", None, None)
    with pytest.raises(ValueError, match="mutually exclusive"):
        provider_schema("json_schema", CoderOutput, {"type": "object"})


def test_provider_schema_refuses_a_schema_in_text_mode() -> None:
    """A schema passed without ``json_schema`` would be silently ignored — fail instead."""
    with pytest.raises(ValueError, match="response_format='text'"):
        provider_schema("text", CoderOutput, None)


def test_external_schema_keeps_the_tool_constraints() -> None:
    """The MCP descriptor owns its schema: strict-ification must not drop its enums."""
    tool_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "enum": [10, 20]},
        },
    }
    name, schema = provider_schema("json_schema", None, tool_schema) or ("", {})
    assert name == "external_schema"
    assert schema["required"] == ["query", "limit"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["limit"]["enum"] == [10, 20]


def test_external_schema_without_properties_stays_a_free_map() -> None:
    schema = strict_json_schema_from_dict({"type": "object", "additionalProperties": {"type": "string"}})
    assert "properties" not in schema
    assert "required" not in schema
    assert schema["additionalProperties"] == {"type": "string"}
