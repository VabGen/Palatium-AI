# tests/unit/test_turn_trace_no_secrets.py

"""ADR 0033: turn trace never carries secrets; OTel/Langfuse down is fail-soft."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from palatium_ai.core.observability.turn_tool_ledger import (
    record_turn_tool,
    turn_tool_ledger_scope,
)
from palatium_ai.core.observability.turn_trace import (
    EVENT_NAME,
    build_turn_trace,
    emit_turn_trace,
    payload_contains_secret_marker,
    resolve_stop_reason,
)

if TYPE_CHECKING:
    import pytest

_MARKERS = (
    "bearer",
    "refreshToken",
    "refresh_token",
    "Authorization",
    "password",
    "api_key",
    "sed_token",
)


def test_build_turn_trace_strips_secret_keys_and_values() -> None:
    # Assemble synthetic JWT-shaped bait at runtime so the source tree never
    # contains a contiguous `Authorization: Bearer eyJ…` literal for secret gates.
    jwt_bait = "eyJ" + "hbGciOiJIUzI1NiJ9." + "aaa." + "bbb"
    auth_bait = "Authorization" + ": " + "Bearer " + "abc"
    note_bait = "Authorization" + ": " + "Bearer " + jwt_bait
    with turn_tool_ledger_scope():
        record_turn_tool(name="search_documents", status="allow", mcp_server="edms")
        payload = build_turn_trace(
            stop_reason="goal_reached",
            refusal_ftl_key=None,
            topic_verdict="held_or_n_a",
            user_text="найди договор; bearer=sekrit; refreshToken=rtok",
            extra={
                "bearer": "should-drop",
                "Authorization": auth_bait.removeprefix("Authorization: "),
                "refreshToken": "rtok",
                "ok_field": "safe",
                "note": note_bait,
            },
        )

    assert payload["stop_reason"] == "goal_reached"
    assert payload["tools"] == [{"name": "search_documents", "status": "allow", "mcp_server": "edms"}]
    assert payload["tool_hops"] == 1
    assert payload["ok_field"] == "safe"
    assert "bearer" not in payload
    assert "Authorization" not in payload
    assert "refreshToken" not in payload
    # Raw user ask never lands in the payload — only fingerprint.
    assert "user_text" not in payload
    assert "найди договор" not in str(payload)
    assert payload["user_text_chars"] > 0
    assert len(str(payload["user_text_sha256_16"])) == 16
    assert not payload_contains_secret_marker(payload, markers=_MARKERS)
    note = str(payload.get("note") or "")
    assert "eyJ" not in note
    assert "sekrit" not in str(payload)
    assert "rtok" not in str(payload)
    assert "<redacted>" in note or "<token>" in note


def test_emit_turn_trace_survives_otel_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """Langfuse/collector absent → structlog still writes; request path must not raise."""

    def _boom(_payload: dict[str, object]) -> None:
        raise RuntimeError("collector unreachable")

    import palatium_ai.core.observability.turn_trace as turn_trace_mod

    monkeypatch.setattr(turn_trace_mod, "_attach_otel_attributes", _boom)

    payload = build_turn_trace(
        stop_reason="budget",
        refusal_ftl_key="$budget.exhausted",
        topic_verdict="revised",
        user_text="plain ask",
        tools=[{"name": "get_document", "status": "ok"}],
        hop_count=3,
        token_prompt=10,
        token_completion=5,
        token_total=15,
        llm_calls=2,
    )
    emit_turn_trace(payload, thread_id="t1", turn_id="u1")  # must not raise
    assert resolve_stop_reason(budget_exhausted=True, refusal_reason=None, needs_user=False) == "budget"


def test_emit_without_tracer_is_structlog_only(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []

    class _FakeLogger:
        def info(self, event: str, **kwargs: object) -> None:
            captured.append({"event": event, **kwargs})

        def debug(self, *_a: object, **_k: object) -> None:
            return None

    monkeypatch.setattr(
        "palatium_ai.core.observability.turn_trace.logger",
        _FakeLogger(),
    )
    import palatium_ai.core.observability.otel as otel

    monkeypatch.setattr(otel, "get_tracer", lambda: None)
    payload = build_turn_trace(stop_reason="needs_user", user_text="hitl?")
    emit_turn_trace(payload, thread_id="th", turn_id="tu")
    assert captured
    assert captured[0]["event"] == EVENT_NAME
    blob = str(captured[0])
    assert "hitl?" not in blob
    assert not payload_contains_secret_marker(captured[0], markers=_MARKERS)


def test_tool_span_records_ledger_without_tracer(monkeypatch: pytest.MonkeyPatch) -> None:
    from palatium_ai.core.observability import gen_ai
    from palatium_ai.core.observability.gen_ai import tool_span

    monkeypatch.setattr(gen_ai, "get_tracer", lambda: None)
    with turn_tool_ledger_scope():
        with tool_span(tool_name="archive_document", mcp_server="edms", rbac_decision="deny"):
            pass
        payload = build_turn_trace(stop_reason="refusal", refusal_ftl_key="$rbac.denied")
    assert payload["tools"] == [
        {"name": "archive_document", "status": "deny", "mcp_server": "edms"},
    ]
    assert payload["refusal_ftl_key"] == "$rbac.denied"


def test_tool_chain_survives_scope_exit_for_finalize() -> None:
    """run_graph exits the ledger scope before finalize — snapshot must still feed the trace."""
    with turn_tool_ledger_scope():
        record_turn_tool(name="search_documents", status="allow", mcp_server="edms")
        record_turn_tool(name="get_document", status="ok", mcp_server="edms")
    payload = build_turn_trace(stop_reason="goal_reached")
    assert payload["tool_hops"] == 2
    tools = payload["tools"]
    assert isinstance(tools, list)
    assert [str(item.get("name")) for item in tools if isinstance(item, dict)] == [
        "search_documents",
        "get_document",
    ]
