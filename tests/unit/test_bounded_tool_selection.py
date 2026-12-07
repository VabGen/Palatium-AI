# tests/unit/test_bounded_tool_selection.py

"""ADR 0033: the model may pick a tool, never an identity, an invented id, or a new tool.

These are the rules that make «модель выбирает» safe: a rejected step is a value, so the
loop falls back to the pipeline instead of calling a tool with a guessed argument.
"""

from __future__ import annotations

from palatium_ai.domain.mcp.bounded_selection import (
    AcceptedStep,
    BoundedStepWire,
    StepRejection,
    ToolCandidate,
    candidate_menu,
    dedupe_candidates,
    observation_ids,
    resolve_chosen_tool,
    validate_step,
    validate_step_arguments,
)

_ATTACHMENT_ID = "7f3d2c9a-1b44-4e5f-9a10-2c8d6e5f4a3b"
_OTHER_ID = "11111111-2222-4333-8444-555555555555"

_READ_TOOL = ToolCandidate(
    server="platform",
    tool="read_attachment",
    description="Читает вложение по id",
    property_names=("attachment_id", "user_id", "max_chars"),
)
_SEARCH_TOOL = ToolCandidate(
    server="edms",
    tool="search_documents",
    description="Ищет документы",
    property_names=("query", "limit"),
)


def _wire(**overrides: object) -> BoundedStepWire:
    payload: dict[str, object] = {"action": "call", "tool": "platform.read_attachment"}
    payload.update(overrides)
    return BoundedStepWire.model_validate(payload)


def test_valid_step_is_accepted_with_observed_id() -> None:
    step = _wire(arguments={"attachment_id": _ATTACHMENT_ID, "max_chars": "48000"})
    result = validate_step(step, (_READ_TOOL, _SEARCH_TOOL), known_ids={_ATTACHMENT_ID})
    assert isinstance(result, AcceptedStep)
    assert result.candidate.ref == "platform.read_attachment"
    assert result.arguments["attachment_id"] == _ATTACHMENT_ID


def test_unknown_tool_is_rejected() -> None:
    result = validate_step(_wire(tool="platform.delete_everything"), (_READ_TOOL,), known_ids=set())
    assert isinstance(result, StepRejection)
    assert result.code == "unknown_tool"


def test_bare_tool_name_is_ambiguous_across_servers() -> None:
    twin = ToolCandidate(server="edms", tool="read_attachment", property_names=("attachment_id",))
    result = validate_step(_wire(tool="read_attachment"), (_READ_TOOL, twin), known_ids={_ATTACHMENT_ID})
    assert isinstance(result, StepRejection)
    assert result.code == "unknown_tool"
    assert "ambiguous" in result.detail


def test_bare_tool_name_is_accepted_when_unique() -> None:
    result = resolve_chosen_tool(_wire(tool="search_documents"), (_READ_TOOL, _SEARCH_TOOL))
    assert isinstance(result, ToolCandidate)
    assert result.ref == "edms.search_documents"


def test_actor_bound_argument_is_rejected() -> None:
    step = _wire(arguments={"attachment_id": _ATTACHMENT_ID, "user_id": _OTHER_ID})
    result = validate_step(step, (_READ_TOOL,), known_ids={_ATTACHMENT_ID, _OTHER_ID})
    assert isinstance(result, StepRejection)
    assert result.code == "actor_bound_argument"


def test_argument_outside_descriptor_is_rejected() -> None:
    step = _wire(arguments={"attachment_id": _ATTACHMENT_ID, "sql": "drop table"})
    result = validate_step(step, (_READ_TOOL,), known_ids={_ATTACHMENT_ID})
    assert isinstance(result, StepRejection)
    assert result.code == "unknown_argument"


def test_invented_id_is_rejected() -> None:
    step = _wire(arguments={"attachment_id": _OTHER_ID})
    result = validate_step(step, (_READ_TOOL,), known_ids={_ATTACHMENT_ID})
    assert isinstance(result, StepRejection)
    assert result.code == "invented_id"
    assert _OTHER_ID in result.detail


def test_blank_argument_is_rejected() -> None:
    result = validate_step(_wire(arguments={"attachment_id": "   "}), (_READ_TOOL,), known_ids={_ATTACHMENT_ID})
    assert isinstance(result, StepRejection)
    assert result.code == "blank_argument"


def test_tool_without_argument_surface_cannot_be_called() -> None:
    opaque = ToolCandidate(server="edms", tool="opaque")
    result = validate_step(_wire(tool="edms.opaque", arguments={"q": "x"}), (opaque,), known_ids=set())
    assert isinstance(result, StepRejection)
    assert result.code == "unknown_argument"


def test_answer_action_owes_no_tool() -> None:
    result = validate_step(_wire(action="answer", tool=""), (_READ_TOOL,), known_ids=set())
    assert isinstance(result, StepRejection)
    assert result.code == "not_a_call"


def test_observation_ids_are_unique_and_casefolded() -> None:
    text = f"id {_ATTACHMENT_ID.upper()} then {_ATTACHMENT_ID} and {_OTHER_ID}"
    assert observation_ids(text) == (_ATTACHMENT_ID, _OTHER_ID)


def test_observation_ids_ignores_non_uuid_numbers() -> None:
    assert observation_ids("ДГ-302/26 от 06.02.2026, 980400.00 BYN") == ()


def test_dedupe_keeps_one_row_per_tool() -> None:
    twin = ToolCandidate(server="platform", tool="read_attachment", description="dup")
    assert dedupe_candidates((_READ_TOOL, twin)) == (_READ_TOOL,)


def test_candidate_menu_names_every_tool_and_its_arguments() -> None:
    menu = candidate_menu((_READ_TOOL, _SEARCH_TOOL))
    assert "platform.read_attachment" in menu
    assert "attachment_id" in menu
    assert "edms.search_documents" in menu
    assert menu.count("\n") == 1


def test_validate_step_arguments_returns_accepted_value_copy() -> None:
    step = _wire(arguments={"query": "договор"})
    result = validate_step_arguments(step, _SEARCH_TOOL, known_ids=set())
    assert isinstance(result, AcceptedStep)
    assert result.arguments == {"query": "договор"}
