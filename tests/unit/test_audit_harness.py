"""Contracts for the read-only harness audit (Wave A1).

The audit tool is the instrument that decides whether the *other* instruments lie.
Its own failure mode is silent: one skipped physical line hides one turn, one
cross-source sum invents a number, one `getattr(..., 0)` turns "unknown" into
"zero". These tests pin the parser and the seven tables that Wave A1 requires
beyond the 2026-11-20 baseline (rewrite, resolve, memory admission, coverage,
finish_reason, embeddings, text-format).
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "audit_harness.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_harness_under_test", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit = _load()


def _ctx(module: ModuleType, events: list[ModuleType]) -> object:
    return module.Ctx(
        events=events,
        lines=[],
        collected_at="2026-11-22T00:00:00+00:00",
        log_source=module.Source("file", "ok", "test"),
        metrics=[],
        metrics_source=module.Source("metrics", "source_unavailable", "test"),
        redis={},
        redis_source=module.Source("redis", "source_unavailable", "test"),
        pg={},
        pg_source=module.Source("postgres", "source_unavailable", "test"),
        day="2026-11-21",
        container_label="fixture.log",
        skipped_lines=0,
    )


def _event(module: ModuleType, name: str, **fields: object) -> object:
    return module.Event(ts=module._parse_timestamp("2026-11-21T16:00:00+00:00"), level="info", name=name, fields=fields)


# ── parser: glue ────────────────────────────────────────────────────────────────


def test_glued_records_are_split_by_timestamp_not_by_newline() -> None:
    """One physical line holding two records must produce two events.

    Docker + a duplicated console handler concatenate records without a ``\\n``;
    splitting by newline silently drops the second record (and its turn).
    """
    glued = (
        "2026-11-21T16:31:04.421036+00:00 [debug    ] harness.llm_call"
        "             agent=critic agent_role=critic attempt=1"
        "2026-11-21T16:31:05.000000+00:00 [info     ] agent.worker.execution"
        "        worker_status=success coverage_units_read=6"
    )

    events, skipped = audit.parse_log([glued])

    assert skipped == 0
    assert [event.name for event in events] == ["harness.llm_call", "agent.worker.execution"]
    assert [event.ts.second for event in events] == [4, 5]
    assert events[1].fields["coverage_units_read"] == 6


def test_pipe_glue_and_embedded_timestamp_do_not_lose_the_second_record() -> None:
    """The C4 shape: duplicated prefixes separated by ``|``."""
    glued = (
        "2026-11-21T16:31:04.421036+00:00 [debug    ] harness.llm_call agent=a attempt=1"
        " | 2026-11-21T16:31:04.500000+00:00 [info     ] cost_tracker.record agent_role=a cost_usd=0.5"
    )

    events, _ = audit.parse_log([glued])

    assert [event.name for event in events] == ["harness.llm_call", "cost_tracker.record"]
    assert events[1].fields["cost_usd"] == 0.5


def test_multiword_event_name_without_a_dot_is_parsed() -> None:
    """``Embedding request`` has no dot; the old name filter dropped it entirely."""
    line = (
        "2026-11-21T16:31:01.576487+00:00 [debug    ] Embedding request"
        "              provider=qwen texts_count=1 model=openai/embedding-model"
    )

    event = audit.parse_line(line)

    assert event is not None
    assert event.name == "Embedding request"
    assert event.fields["texts_count"] == 1


def test_noise_lines_are_still_not_events() -> None:
    """The wider name rule must not turn uvicorn/httpcore noise into measurements."""
    events, skipped = audit.parse_log(
        [
            "Provider List: https://docs.litellm.ai/docs/providers",
            "Application startup complete.",
            "send_request_headers.started request=<Request [b'POST']>",
        ],
    )

    assert events == []
    assert skipped == 3


# ── t14 rewrite ─────────────────────────────────────────────────────────────────


def test_rewrite_table_flags_ballooning_and_keeps_the_ratio() -> None:
    """14 → 428 chars is a 30× rewrite; the detector threshold is max(2×, 48)."""
    ctx = _ctx(
        audit,
        [
            _event(audit, "contextualizer.rewrite_dropped_user_ask", task_id="t1", raw_chars=14, rewritten_chars=428),
            _event(audit, "contextualizer.rewrite_dropped_user_ask", task_id="t2", raw_chars=61, rewritten_chars=70),
            _event(audit, "harness.llm_call", agent="context_enricher", agent_role="context_enricher"),
            _event(audit, "harness.llm_call", agent="context_enricher", agent_role="context_enricher"),
            _event(audit, "harness.llm_call", agent="context_enricher", agent_role="context_enricher"),
        ],
    )

    table = audit.table_t14(ctx)

    assert table.key == "t14"
    assert table.row_count == 2
    ballooned = [row for row in table.rows if row["ballooned"] == 1]
    assert [row["task_id"] for row in ballooned] == ["t1"]
    assert table.data["flagged"] == 2
    assert table.data["ballooned"] == 1
    assert table.data["rewrite_calls"] == 3
    assert table.data["flagged_share_of_calls"] == pytest.approx(2 / 3)


def test_rewrite_table_reports_the_missing_denominator_instead_of_zero() -> None:
    """Success rewrites log no lengths: the flagged share is a lower bound, not a rate."""
    ctx = _ctx(audit, [_event(audit, "harness.llm_call", agent="context_enricher", agent_role="context_enricher")])

    table = audit.table_t14(ctx)

    assert table.status == "partial"
    assert "no length pair" in table.detail.lower()
    assert table.data["flagged"] == 0


def test_rewrite_table_reads_the_d2_instrument_on_every_rewrite() -> None:
    """D2: `rewrite_applied` is logged on success too, so the share is a rate not a bound."""
    ctx = _ctx(
        audit,
        [
            _event(
                audit,
                "contextualizer.rewrite_applied",
                task_id="t1",
                raw_chars=14,
                rewritten_chars=428,
                ballooned=True,
                requirement_dropped=False,
                effective="raw",
            ),
            _event(
                audit,
                "contextualizer.rewrite_applied",
                task_id="t2",
                raw_chars=61,
                rewritten_chars=70,
                ballooned=False,
                requirement_dropped=True,
                effective="raw",
            ),
            _event(
                audit,
                "contextualizer.rewrite_applied",
                task_id="t3",
                raw_chars=40,
                rewritten_chars=44,
                ballooned=False,
                requirement_dropped=False,
                effective="rewritten",
            ),
        ],
    )

    table = audit.table_t14(ctx)

    assert table.status == "ok"
    assert table.row_count == 3
    assert table.data["rewrites_observed"] == 3
    assert table.data["ballooned"] == 1
    assert table.data["flagged"] == 1
    assert table.data["ballooned_share_of_rewrites"] == pytest.approx(1 / 3)


# ── t15 resolve ────────────────────────────────────────────────────────────────


def test_resolve_table_marks_ambiguous_with_zero_margin_as_a_contradiction() -> None:
    ctx = _ctx(
        audit,
        [
            _event(
                audit,
                "attachment_reference.resolve",
                status="ambiguous",
                reason="several_names_in_turn_text",
                thread_file_count=3,
                candidate_count=3,
                score_top=1.0,
                score_margin=0.55,
                policy_version="v1",
            ),
            _event(
                audit,
                "attachment_reference.resolve",
                status="resolved",
                reason="single_thread_file",
                thread_file_count=1,
                candidate_count=1,
                score_top=None,
                score_margin=None,
                policy_version="v1",
            ),
        ],
    )

    table = audit.table_t15(ctx)

    assert table.key == "t15"
    assert table.row_count == 2
    ambiguous = next(row for row in table.rows if row["status"] == "ambiguous")
    assert ambiguous["score_top"] == 1.0
    assert ambiguous["score_margin"] == 0.55
    assert ambiguous["file_bucket"] == "3+"
    assert table.data["ambiguous_decisive_scores"] == 1


def test_resolve_table_without_events_is_no_data() -> None:
    table = audit.table_t15(_ctx(audit, []))

    assert table.status == "no_data"
    assert table.row_count == 0


# ── t16 memory admission ────────────────────────────────────────────────────────


def test_memory_admission_table_cross_tabs_reason_and_task_kind() -> None:
    ctx = _ctx(
        audit,
        [
            _event(audit, "memory_extract.skipped", reason="task_kind:social_conversation", task_kind="social_conversation"),
            _event(audit, "memory_extract.skipped", reason="task_kind:social_conversation", task_kind="social_conversation"),
            _event(audit, "memory_extract.skipped", reason="memory_lookup", task_kind="identity_question"),
            _event(audit, "memory_extract.profile_capture", slot="name", task_kind="social_conversation"),
            _event(audit, "memory_extract.admitted", reason="admitted", task_kind="knowledge_request"),
        ],
    )

    table = audit.table_t16(ctx)

    assert table.key == "t16"
    assert table.data["skipped"] == 3
    assert table.data["admitted"] == 2
    by_key = {(row["reason"], row["task_kind"]): row["count"] for row in table.rows}
    assert by_key[("task_kind:social_conversation", "social_conversation")] == 2
    assert by_key[("memory_lookup", "identity_question")] == 1
    # A plain admit has a reason too; without it the admitted column is "some admits".
    assert by_key[("admitted", "knowledge_request")] == 1


def test_memory_admission_without_any_event_is_no_data_not_zero() -> None:
    """No event means the instrument did not report — not "nothing was skipped"."""
    table = audit.table_t16(_ctx(audit, []))

    assert table.status == "no_data"
    assert "not a measurement of zero" in table.detail


# ── t17 coverage at success ─────────────────────────────────────────────────────


def test_partial_read_with_success_status_is_flagged() -> None:
    ctx = _ctx(
        audit,
        [
            _event(
                audit,
                "agent.worker.execution",
                turn_id="turn-1",
                transport_status="success",
                worker_status="success",
                coverage_units_read=6,
                coverage_units_total=21,
                confidence=0.9,
                confidence_source="llm_self_report",
            ),
            _event(
                audit,
                "agent.worker.execution",
                turn_id="turn-2",
                transport_status="success",
                worker_status="success",
                coverage_units_read=21,
                coverage_units_total=21,
                confidence=0.8,
                confidence_source="llm_self_report",
            ),
        ],
    )

    table = audit.table_t17(ctx)

    assert table.key == "t17"
    assert table.data["success_rows"] == 2
    assert table.data["partial_read_success"] == 1
    partial = next(row for row in table.rows if row["turn_id"] == "turn-1")
    assert partial["read_share"] == pytest.approx(6 / 21)
    assert partial["partial_read"] == 1
    # Pre-F2 window: the number is the model's own estimate, and the table says so instead of
    # letting it pass for a measurement.
    assert partial["confidence_source"] == "llm_self_report"
    assert table.data["self_report_confidence_success"] == 2
    assert table.data["coverage_scored_success"] == 0


def test_a_coverage_scored_success_shows_the_measured_number_and_keeps_the_self_report() -> None:
    """F2: after the fix the confidence column is the coverage score, not the model's guess."""
    ctx = _ctx(
        audit,
        [
            _event(
                audit,
                "agent.worker.execution",
                turn_id="turn-fixed",
                transport_status="success",
                worker_status="success",
                coverage_units_read=6,
                coverage_units_total=21,
                confidence=0.7321,
                confidence_source="coverage",
                llm_confidence=0.9,
            ),
        ],
    )

    table = audit.table_t17(ctx)

    assert table.data["coverage_scored_success"] == 1
    assert table.data["self_report_confidence_success"] == 0
    row = table.rows[0]
    assert row["confidence"] == pytest.approx(0.7321)
    assert row["llm_confidence"] == pytest.approx(0.9)
    assert row["partial_read"] == 1, "the read share is measured independently of confidence"
    assert "predate the F2 fix" in " ".join(table.notes)


def test_transport_success_without_measurement_is_not_a_success_row() -> None:
    """C3: ``unmeasured`` is a third state; it must not inherit success from the transport."""
    ctx = _ctx(
        audit,
        [
            _event(
                audit,
                "agent.worker.execution",
                turn_id="turn-u",
                transport_status="success",
                worker_status="unmeasured",
                confidence=1.0,
            ),
        ],
    )

    table = audit.table_t17(ctx)

    assert table.status == "no_data"
    assert table.data == {}
    assert "1 of them unmeasured" in table.detail


def test_unknown_coverage_is_labelled_not_zero() -> None:
    ctx = _ctx(
        audit,
        [
            _event(
                audit,
                "agent.worker.execution",
                turn_id="turn-3",
                transport_status="success",
                worker_status="success",
                coverage_units_read=3,
                confidence=0.5,
            ),
        ],
    )

    table = audit.table_t17(ctx)

    row = table.rows[0]
    assert row["coverage_units_total"] is None
    assert row["read_share"] is None
    assert table.data["unknown_total"] == 1


# ── t18 finish_reason ───────────────────────────────────────────────────────────


def test_finish_reason_table_computes_share_of_length_per_agent() -> None:
    ctx = _ctx(
        audit,
        [
            _event(audit, "harness.llm_result", agent="formatter", finish_reason="length", truncated=True, attempt=1),
            _event(audit, "harness.llm_result", agent="formatter", finish_reason="stop", truncated=False, attempt=1),
            _event(audit, "harness.llm_result", agent="memory_keeper", finish_reason="stop", truncated=False, attempt=1),
            _event(audit, "harness.llm_call", agent="formatter", agent_role="formatter"),
        ],
    )

    table = audit.table_t18(ctx)

    assert table.key == "t18"
    assert table.data["results"] == 3
    assert table.data["calls"] == 1
    formatter = next(row for row in table.rows if row["agent"] == "formatter")
    assert formatter["results"] == 2
    assert formatter["length"] == 1
    assert formatter["length_share"] == pytest.approx(0.5)


def test_finish_reason_without_call_denominator_is_partial() -> None:
    ctx = _ctx(audit, [_event(audit, "harness.llm_result", agent="critic", finish_reason="stop", truncated=False)])

    table = audit.table_t18(ctx)

    assert table.status == "partial"
    assert "no harness.llm_call" in table.detail


# ── t19 embeddings ─────────────────────────────────────────────────────────────


def test_embedding_table_reports_batch_size_and_calls_per_turn() -> None:
    ctx = _ctx(
        audit,
        [
            _event(audit, "Embedding request", texts_count=1, session_id="thread-1", trace_id="tr-1"),
            _event(audit, "Embedding response received", vectors_count=1, session_id="thread-1"),
            _event(audit, "Embedding request", texts_count=1, session_id="thread-1", trace_id="tr-1"),
            _event(audit, "Embedding request", texts_count=4, session_id="thread-2", trace_id="tr-2"),
        ],
    )

    table = audit.table_t19(ctx)

    assert table.key == "t19"
    assert table.data["requests"] == 3
    assert table.data["texts_count_distribution"] == {"1": 2, "4": 1}
    assert table.data["always_single_text"] is False
    assert table.data["max_calls_per_turn"] == 2


def test_embedding_single_text_everywhere_is_true() -> None:
    ctx = _ctx(audit, [_event(audit, "Embedding request", texts_count=1, session_id="thread-1")])

    table = audit.table_t19(ctx)

    assert table.data["always_single_text"] is True


# ── t20 response_format=text ───────────────────────────────────────────────────


def test_text_format_table_groups_agent_and_prompt_version() -> None:
    ctx = _ctx(
        audit,
        [
            _event(
                audit,
                "harness.llm_call",
                agent="formatter",
                agent_role="formatter",
                response_format="text",
                prompt_version="2026-11-01",
            ),
            _event(
                audit,
                "harness.llm_call",
                agent="formatter",
                agent_role="formatter",
                response_format="text",
                prompt_version="2026-11-01",
            ),
            _event(
                audit,
                "harness.llm_call",
                agent="critic",
                agent_role="critic",
                response_format="json_schema",
                prompt_version="2026-11-01",
            ),
        ],
    )

    table = audit.table_t20(ctx)

    assert table.key == "t20"
    assert table.row_count == 1
    assert table.rows[0]["agent"] == "formatter"
    assert table.rows[0]["prompt_version"] == "2026-11-01"
    assert table.rows[0]["calls"] == 2
    assert table.data["text_calls"] == 2
    assert table.data["all_calls"] == 3


# ── provenance and cross-source discipline ─────────────────────────────────────


def test_every_required_table_carries_its_own_provenance() -> None:
    """A1: source, scope, window, collected_at, row_count in every table."""
    events = [
        _event(audit, "harness.llm_call", agent="a", agent_role="a"),
        _event(audit, "cost_tracker.record", agent_role="a", cost_usd=0.25),
    ]
    builders = [
        audit.table_t1,
        audit.table_t2,
        audit.table_t3,
        audit.table_t4,
        audit.table_t5,
        audit.table_t6,
        audit.table_t7,
        audit.table_t8,
        audit.table_t9,
        audit.table_t10,
        audit.table_t11,
        audit.table_t12,
        audit.table_t13,
        audit.table_t14,
        audit.table_t15,
        audit.table_t16,
        audit.table_t17,
        audit.table_t18,
        audit.table_t19,
        audit.table_t20,
    ]
    ctx = _ctx(audit, events)

    for builder in builders:
        table = builder(ctx)
        payload = table.as_dict()
        for key in ("source", "scope", "window", "collected_at", "row_count"):
            assert key in payload, f"{builder.__name__} lost {key}"


def test_cost_by_role_from_the_log_is_its_own_row_and_never_added_to_redis() -> None:
    """A1: shares inside a source are allowed; sums between sources are not."""
    ctx = _ctx(
        audit,
        [
            _event(audit, "cost_tracker.record", agent_role="memory_keeper", cost_usd=0.6),
            _event(audit, "cost_tracker.record", agent_role="memory_keeper", cost_usd=0.51),
            _event(audit, "cost_tracker.record", agent_role="critic", cost_usd=0.1),
        ],
    )
    # Redis says something else for the same role: the two must stay apart.
    ctx.redis = {"keys": ["cost:role:2026-11-21"], "hashes": {"cost:role:2026-11-21": {"memory_keeper": 1.11}}}
    ctx.redis_source = audit.Source("redis", "ok", "test")

    table = audit.table_t1(ctx)

    log_row = next(
        row for row in table.rows if row["source"] == "log" and row["level"] == "agent_role" and row["key"] == "memory_keeper"
    )
    redis_row = next(
        row for row in table.rows if row["source"] == "redis" and row["level"] == "agent_role" and row["key"] == "memory_keeper"
    )
    assert log_row["primary"] == pytest.approx(1.11)
    assert redis_row["primary"] == pytest.approx(1.11)
    assert table.data["memory_keeper_usd"] == {"log": pytest.approx(1.11), "redis": pytest.approx(1.11)}


def test_multiple_log_files_are_separate_runs_without_cross_totals(tmp_path: Path) -> None:
    """Four logs are four windows: the report must not add them together."""
    first = tmp_path / "18-11.log"
    second = tmp_path / "20-11.log"
    first.write_text(
        "2026-11-18T10:00:00+00:00 [info     ] memory_extract.skipped reason=task_kind:social_conversation"
        " task_kind=social_conversation\n",
        encoding="utf-8",
    )
    second.write_text(
        "2026-11-20T10:00:00+00:00 [info     ] memory_extract.skipped reason=memory_lookup task_kind=identity_question\n",
        encoding="utf-8",
    )
    out_md = tmp_path / "report.md"
    out_json = tmp_path / "report.json"

    code = audit.main(
        [
            "--from-file",
            str(first),
            str(second),
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
            "--quiet",
        ],
    )

    artifact = json.loads(out_json.read_text(encoding="utf-8"))
    assert code == 0
    assert len(artifact["runs"]) == 2
    assert {run["meta"]["log_window"] for run in artifact["runs"]} == {str(first), str(second)}
    first_rows = artifact["runs"][0]["tables"]["t16"]["rows"]
    second_rows = artifact["runs"][1]["tables"]["t16"]["rows"]
    assert [(row["reason"], row["count"]) for row in first_rows] == [("task_kind:social_conversation", 1)]
    assert [(row["reason"], row["count"]) for row in second_rows] == [("memory_lookup", 1)]
    text = out_md.read_text(encoding="utf-8")
    assert str(first) in text
    assert str(second) in text
