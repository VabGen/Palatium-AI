"""W7.1: transformation is allow-listed only for closed TransformationKind values."""

from __future__ import annotations

from palatium_ai.domain.policies.subagent_context import (
    ALLOWED_HANDOFF_TRANSFORMATION_VALUES,
    assert_fresh_handoff_context,
    invalid_handoff_scalar_values,
)


def _base() -> dict[str, str]:
    return {
        "context_packet_json": "{}",
        "_parent_role": "context_enricher",
        "_parent_context_chars": "10",
        "_task_id": "t1",
        "_thread_id": "th",
        "_user_id": "u",
        "_org_id": "",
    }


def test_closed_transformation_values_match_axis() -> None:
    assert {
        "none",
        "restructure",
        "expand",
        "shorten",
        "rewrite",
    } == ALLOWED_HANDOFF_TRANSFORMATION_VALUES


def test_each_closed_transformation_passes_fresh_handoff() -> None:
    for value in sorted(ALLOWED_HANDOFF_TRANSFORMATION_VALUES):
        ctx = {**_base(), "transformation": value}
        assert assert_fresh_handoff_context(ctx) == []


def test_unknown_transformation_value_is_rejected() -> None:
    ctx = {**_base(), "transformation": "parent_dump_smuggle"}
    assert "transformation" in invalid_handoff_scalar_values(ctx)
    assert "transformation" in assert_fresh_handoff_context(ctx)


def test_parent_dump_keys_still_cut() -> None:
    ctx = {
        **_base(),
        "transformation": "expand",
        "messages": "full parent transcript",
        "tool_results": "[{}]",
    }
    dirty = assert_fresh_handoff_context(ctx)
    assert "messages" in dirty
    assert "tool_results" in dirty


def test_unknown_handoff_key_still_cut() -> None:
    ctx = {**_base(), "transformation": "expand", "raw_parent_blob": "x"}
    assert "raw_parent_blob" in assert_fresh_handoff_context(ctx)


def test_raw_user_text_is_allowlisted_for_expand_ask() -> None:
    ctx = {**_base(), "transformation": "expand", "raw_user_text": "подробнее про неустойку"}
    assert assert_fresh_handoff_context(ctx) == []
