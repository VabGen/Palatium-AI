# Harness audit — 2026-11-22

Read-only audit of the agent harness instruments (H0). The script that produced this file is `scripts/audit_harness.py`; the raw layer lives in `artifacts/` and is gitignored. No row here is a target: each one names its own source and window.

## How to read this

- `source_unavailable` / `no_data` / `partial` are **findings**, not empty tables: the instrument could not be read or held no events, so the number is unknown — never zero (I7).
- Shares are computed inside one source. Sums are not added across sources or windows.
- Identifiers are kept; user utterances and document quotes are not copied here.
- Every table header carries `source`, `scope`, `window`, `collected_at`, `row_count`.

## A1 coverage map

| A1 item | Table | This run (2026-11-22) |
|---|---|---|
| a) cost by role and agent; memory_keeper ≈$1.11 | T1 | log cost available per role; `memory_keeper` = $0.054283 / 12 calls in this window |
| b) 155 calls vs 152 cost records vs 0 attempt_failed; 3 missing = attachment_map | T2, T11 | 29 / 29 / 0; `attachment_map` calls = 0, so the hypothesis is untestable here |
| c) trace_id → turn ids | T4 | 0 traces with >1 turn id in this window |
| d) tier / effort / format / retries / prompt_version per agent | T3 | 6 agents, each with one value per parameter (no in-window drift) |
| e) rewrite raw → rewritten, flagged share | T14 | `partial`: no length pair (see finding 4) |
| f) resolve reason × score × status × thread size | T15 | 7 events: all `resolved / single_thread_file`, 1-file bucket, no ambiguity |
| g) admission reason × task_kind (all four logs) | T16 | `no_data` in this window; other windows absent (see scope note) |
| h) WorkerResult in PG vs log projection | T7 | `source_unavailable` (no `--pg-dsn`) |
| i) units_read / units_total at success | T17 | 3 measured successes, **3 partial reads** (see finding 2) |
| j) finish_reason per agent, share of `length` | T18 | 29 results / 29 calls; 1 `length` on formatter (see finding 3) |
| k) embedding texts_count and calls per turn | T19 | 47 requests / 47 responses, all `texts_count=1` |
| l) response_format=text by agent × prompt_version | T20 | 0 text calls out of 29 |

**Window scope.** The programme names four captures: 18.11 (`thread-b6d3498e`), 20.11 day (`thread-c73336e8`), 20.11 evening (`thread-68970115`), 21.11 (`thread-98a1facf`). At collection time only the 21.11 capture was present in the workspace (`artifacts/live-api-20261121.log`); the other three log files are not in the repository and were not read. A missing file is reported as absent scope, never merged into this run. Pass all four in one invocation (`--from-file a.log b.log c.log d.log`) and the tool renders one section per window; pass one and repeat to keep the reports separate.

## Findings of the 2026-11-22 run (curated from the tables below)

1. **The embeddings instrument was invisible to the audit.** `logger.debug("Embedding request", ...)` renders a two-word event name that the previous name filter dropped. After the parser fix, 47 requests and 47 responses are counted (T19). The old "0 embedding calls" reading was a parser blind spot, not an absence of traffic.
2. **F2 reproduces on 3 of 3 measured successes** (T17): paragraphs read 6/21, 8/21, 8/21 while `worker_status=success`, all three with `confidence` from `llm_self_report` (0.9 / 0.9 / 0.95). Two more transport-success turns are `unmeasured` and are excluded from the success count instead of inheriting success (C3).
3. **F1 reproduces** (T18): formatter returned `finish_reason=length` on 1 of its 3 results (33%), while every other agent stopped on `stop` (memory_keeper 12, researcher 5, critic 4, intent_classifier 3, context_enricher 2). Results equal calls (29/29), so the completion budget is the suspect, not a lost call.
4. **D2 has no instrument yet** (T14 `partial`): only `contextualizer.rewrite_dropped_user_ask` logs both lengths. Successful rewrites log neither, so the ballooning share cannot be computed — the table reports the gap instead of a rate of zero.
5. **D3 has no instrument yet** (T16 `no_data`): this window contains zero `memory_extract.skipped` / `profile_capture` / `profile_slot_answer` rows. Whether admission was never consulted or never refused cannot be told from the log, so the audit refuses to print zero.
6. **`memory_keeper ≈ $1.11` is not confirmable from this window** (T1). The log window shows $0.054283 over 12 calls. A different window's total cannot confirm the quoted figure; the row exists so the number is re-measured on the capture that carries it.
7. **C1 is not reproducible here** (T4): no `trace_id` in this window carries more than one turn id. That does not clear the evidence from 18.11/20.11; it needs those captures.
8. **The `attachment_map` hypothesis remains open** (T2, T11): 29 calls, 29 cost records, 0 `llm.attempt_failed`, 0 `attachment_map` calls. The reported 155/152/0 split must come from a window that actually contains the subagent call.

Regenerate exactly this file with:

```
uv run python scripts/audit_harness.py \
  --from-file artifacts/live-api-20261121.log \
  --out-json artifacts/harness-audit-2026-11-22.json \
  --out-md docs/audit/harness-audit-2026-11-22.md
```

## Post-fix addendum: F2 instrument (same day, after the run)

Finding 2 above measures a pre-fix window and stays in this file as the evidence that produced the fix. The defect was not the coverage arithmetic — the numbers were right — but the **label**: `agent.worker.execution` printed `confidence=<llm self-report>` with `confidence_source="llm_self_report"` even when a measured `WorkerResult` was in hand, while SPEC-001 §5 requires `Coverage.confidence(weights)` with `confidence_source="coverage"`.

What changed (code, not thresholds):

- `nodes.py::_record_worker_execution` — with a measured result the line now carries the deterministic `Coverage.confidence(...)` score and `confidence_source="coverage"`; the model's own estimate moves to `llm_confidence` instead of being dropped (the C5 pattern: requested next to applied). With **no** measurement the line keeps `confidence_source="llm_self_report"` — a missing measurement is not a number (I7).
- `policy.coverage_weights()` — one accessor for the weights, shared by the deterministic writer and the log line, so the answer and the record cannot grade the same coverage differently (050).
- T17 now prints `confidence_source` and `llm_confidence`, and counts `self_report_confidence_success` vs `coverage_scored_success`, so a pre-fix window is readable as historical rather than as the current instrument.

This artifact predates the fix, so all three success rows still read `llm_self_report` and T17 reports `coverage_scored_success=0`. That is the correct reading of this window; a re-capture after the fix is what turns the column into a measurement. F1 (formatter `finish_reason=length`, 1 of 3) is unchanged: the journal of 21.11 states that its fix is a calibration of `estimated_output`, which needs ≥30 samples per profile and cannot be derived from this window.

## Post-fix addendum: F1 instrument (same day, after the run)

F1 is "formatter stopped at `finish_reason=length` on 1 of 3 results". The journal of 21.11
called its fix a calibration that needs ≥30 samples per profile — and that calibration was
**impossible**, because the tool meant to supply the samples reported `n=0` for every
profile on a capture that contains three `formatter.completion` events (lines 663, 916,
926). The reader, not the data, was blind: `iter_records` accepted only JSON lines while
the container prints structlog's console renderer (the same defect class as finding 1).

What changed (code, not thresholds):

- `measure_completion_budget.iter_records` now parses with `audit_harness.parse_line` — one
  log parser for the audit and the calibration, both capture shapes, `payload={...}` never
  shadowing the flat field.
- `formatter.completion` carries `duration_ms` from the call site (four measurement points,
  always present, `None` when the attempt produced no completion). Without it
  `latency_reference_ms: 25000` was a threshold with no input.

Re-running the table on this very artifact now reads:

```
profile     n  p95_tok  proposed  shipped  trunc
analysis    2     1654      2481     4096      1
default     1      632       948     8192      0
```

That is the F1 diagnosis in numbers: the requested budget of the truncated turn was
`max_tokens=1654` — the *estimate* was the binding constraint, not the 4096 profile
ceiling — and the successful repair at 3308 spent 1637 tokens on a 5195-char JSON body
against a 3180-char draft (~2× because a grounded body repeats the text as quotes).
The coefficient stays untouched: `p95 × 1.5` is a measurement over ≥30 samples, and two
samples are an indication, not a calibration. What is fixed is that the measurement can
now happen at all.

**Same day, after this addendum: the estimate itself is removed (F1).** The instrument
work above made the cause measurable; the cause was `formatter/budgets.py` computing its
own `chars → tokens` bound (`final_text_len / 2.5 × 1.3`) and asking the *smaller* of that
and the profile ceiling. That is a second policy next to the table, and it is exactly the
`max_tokens=1654` in the row above. `formatter_max_tokens(profile=…)` now returns the
table value directly (a `max_tokens` upper bound is not a spend); the old branch is gone,
not kept behind a flag. Gate: `test_the_formatter_requests_exactly_its_profile_ceiling`
(all six profiles), and the two unit tests that pinned the estimate were replaced by the
no-estimate contract (rule 5: the new logic replaces the old one).


## Post-fix addendum: D2/D3 instruments (same day, after the run)

Findings 4 and 5 describe two instruments that could not answer their own question; both
are closed now, for different reasons:

- **D2 (finding 4, T14).** "Successful rewrites log neither length" was true of the capture
  that produced the finding. `contextualizer.rewrite_applied` now writes the structural
  diff (`raw_chars`, `rewritten_chars`, `added_chars`, requirement units, `ballooned`) on
  **every** rewrite, and T14 reads it first, falling back to the dropped-ask warning only
  for old captures (and then reports the share as a lower bound). The ballooning share is
  a real measurement on any post-D2 window.
- **D3 (finding 5, T16).** Here the instrument existed but the *majority case was silent*:
  `enqueue_turn_extract` logged `memory_extract.profile_capture` /
  `memory_extract.profile_slot_answer` for the two profile reasons and
  `memory_extract.skipped` for denials — a plain admit produced **no line at all**. A
  window of ordinary admissions therefore rendered as `no_data`, which reads as "admission
  was never consulted". `memory_extract.admitted` (with `reason`, `task_kind`, `strategy`)
  now marks that case, exactly one admission row per admitted turn, and T16 counts it in
  `admitted` with its reason visible.

## Post-fix addendum: P2 cost attribution per agent name (same day, after the run)

P2 said cost could not be attributed per agent name. The fix keeps the role series and
adds a second, non-overlapping label:

- `palatium_agent_token_usage_total`, `palatium_llm_tokens_total` and
  `palatium_llm_cost_usd_total` now carry `agent_name` (`config.name`) next to `agent`
  (`config.role`). `record_token_usage(..., agent_name=...)` is filled by
  `Harness._record_llm_usage` — the same call site that already wrote the per-call log
  line, so the log and the metric can no longer disagree about *which* agent spent the
  money (050).
- `agent` is unchanged, so every existing dashboard keyed by role keeps working; the
  three subagents that shared role `researcher` (`context_enricher_continuation`,
  `context_enricher_weaving`, `attachment_map`) are now separable at `agent_name`.
- T1 in `scripts/audit_harness.py` reads the `agent_name` label and emits
  `level="agent"` cost rows in addition to the role rows. Pre-fix metric windows have no
  `agent_name` series, so T1 reports an empty per-agent cost block on them (historical
  window, not a bug) while the log-level call volume still renders.

## Post-fix addendum: C8b turn correlation before and after the graph (same day, after the run)

The 2026-11-20 run measured `untied=18/25` resolver events: `attachment_reference.resolve`
carried `trace_id` but no `turn_id`, so the audit could not say which turn asked for a file
and why it was chosen or refused. The same gap covered every decision made outside the graph
call — `agent.turn.start`, `hitl.interaction_plan`, `turn_state.saved`,
`attachment.thread_file_named`, and on the 21.11 capture three of seven resolver rows.

Cause: `bind_turn_log_context` was entered only around `graph.ainvoke`, while the turn's
identity is decided *before* the graph (the resolver rides the pre-graph `asyncio.gather`)
and cards/state are written *after* it (`finalize_formatted_state`).

Fix: `IntentGraphRunner._prepare_graph_input` and `finalize_formatted_state` now enter
`bind_log_context(session_id=thread_id, turn_id=task_id)` themselves (their bodies moved to
`*_inner`; public signatures unchanged). Every caller — `process`, `process_stream`,
`revise_after_quality_reject`, a HITL resume — gets correlation without knowing about it.
The graph keeps its own `bind_turn_log_context`; nesting restores tokens exactly. An extract
job still carries `trace_id` and no `turn_id`: it is a unit of work, not a turn (I14).

Evidence after the fix is structural (the seam is pinned by contract tests, mutation-verified
in both directions), not a fresh capture: `tests/contract/test_turn_state_adoption.py::
test_pre_graph_resolution_carries_the_turn_log_identity` and
`::test_post_graph_finalize_carries_the_turn_log_identity`. Re-running T15 on a new artifact
should report `untied≈0` apart from `hitl.file_choice_unresolved` (the card click resolves a
file before the *new* turn id exists; it joins by `thread_id`+`action_id`).

## Verdict on the instruments

**a) false `success` + 0 findings** — `unmeasured`. checkpoint source unavailable: no --pg-dsn given

**b) `task_id=<phone>`** — `not_reproducible`. 0 id-shaped values carry a redaction token in this window.

**c) turns actually measured** — `unmeasured`. checkpoint source unavailable: no --pg-dsn given

## Defects by priority

| Priority | Defect | Evidence |
|---|---|---|
| info | `task_id=<phone>` does not reproduce in this window | T13 count=0: treat as historical until an artifact shows it |
| info | The attachment_map double call is not in this window | T11 no_data: the quoted 10:28:34.742/.765 burst needs its own captured artifact |
| P2 | Cost is not attributable per agent name, only per role | T1: metrics label `agent` is config.role (harness.py:380-386) — **fixed same day: `agent_name` label added, see addendum** |

_Sources: log=ok: path=artifacts\live-api-20261121.log lines=1093; metrics=source_unavailable: no --metrics-url given; redis=source_unavailable: no --redis-url given; postgres=source_unavailable: no --pg-dsn given._

## T1. Cost and call volume by role and by agent

`source`: metrics + redis + log · `scope`: LLM calls and USD per role (metrics/redis) and per agent name (log) · `window`: metrics=process lifetime; redis=2026-11-21; log=whole container log · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 12 · `status`: ok

| source | level | key | model | primary | unit | window |
|---|---|---|---|---|---|---|
| log | agent | memory_keeper | n/a | 12 | llm_call attempts | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent | researcher | n/a | 5 | llm_call attempts | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent | critic | n/a | 4 | llm_call attempts | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent | intent_classifier | n/a | 3 | llm_call attempts | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent | formatter | n/a | 3 | llm_call attempts | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent | context_enricher_continuation | n/a | 2 | llm_call attempts | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent_role | memory_keeper | n/a | 0.054283 | USD | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent_role | researcher | n/a | 0.026912 | USD | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent_role | critic | n/a | 0.014226 | USD | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent_role | formatter | n/a | 0.003224 | USD | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent_role | intent_classifier | n/a | 0.001124 | USD | log container=artifacts\live-api-20261121.log (whole captured log) |
| log | agent_role | context_enricher | n/a | 0.001014 | USD | log container=artifacts\live-api-20261121.log (whole captured log) |

- Cost per role has two windows here on purpose: the log row sums `cost_usd` from `cost_tracker.record` inside the captured log; the metrics/redis rows are their own process/day window. They are not comparable and are never added together.
- `memory_keeper` evidence value ≈$1.11 (2026-11-21 window): this run sees {'log': 0.054283} per source. A value from another window cannot confirm the quoted figure — it only says the role is instrumented.
- Call volume by agent name comes from `harness.llm_call`; cost has no per-agent dimension: `Harness._record_cost` passes `config.role` (src/palatium_ai/application/agents/harness.py:380-386) and `palatium_llm_cost_usd_total` labels `agent` with that same role (src/palatium_ai/core/observability/metrics.py:108-112). A subagent whose role differs from its name is therefore unrecoverable from cost at all.
- Agents missing a role-level call series: context_enricher_continuation.

`data`: `{"evidence_usd": 1.11, "memory_keeper_usd": {"log": 0.054283}, "records": {"context_enricher": 2, "critic": 4, "formatter": 3, "intent_classifier": 3, "memory_keeper": 12, "researcher": 5}}`

## T2. Counter reconciliation: pre-send attempt vs post-success cost record

`source`: log · `scope`: harness.llm_call / cost_tracker.record / llm.attempt_failed / llm.empty_response, joined by (trace_id, agent|role) · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 25 · `status`: ok

| trace_id | agent | agent_role | llm_call | cost_record | delta | attempt_failed | empty_response |
|---|---|---|---|---|---|---|---|
| 140529fa20fb4917ad40674146cd8f8f | critic | critic | 2 | 2 | 0 | 0 | 0 |
| 140529fa20fb4917ad40674146cd8f8f | researcher | researcher | 2 | 2 | 0 | 0 | 0 |
| 19da51de412440bd9554656cc0d09d3b | formatter | formatter | 2 | 2 | 0 | 0 | 0 |
| 19da51de412440bd9554656cc0d09d3b | researcher | researcher | 2 | 2 | 0 | 0 | 0 |
| 140529fa20fb4917ad40674146cd8f8f | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| 140529fa20fb4917ad40674146cd8f8f | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| 140529fa20fb4917ad40674146cd8f8f | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 19da51de412440bd9554656cc0d09d3b | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| 19da51de412440bd9554656cc0d09d3b | critic | critic | 1 | 1 | 0 | 0 | 0 |
| 19da51de412440bd9554656cc0d09d3b | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 38c43b4ede144eb38daaf65ca7b25988 | critic | critic | 1 | 1 | 0 | 0 | 0 |
| 38c43b4ede144eb38daaf65ca7b25988 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 38c43b4ede144eb38daaf65ca7b25988 | researcher | researcher | 1 | 1 | 0 | 0 | 0 |
| extract-07bac1ea-6bc6-4302-9303-605440bd755b | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-0dc00959-20d0-4435-9afb-cb6b0c76950d | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-27649d82-2e3a-424c-9be9-5812465098ac | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-293ae4f5-7386-4ba7-9a8e-b741bd1693ca | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-827a7684-0e7b-48bf-a722-da6b3acb4766 | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-82fb97d7-41c3-4552-9631-b32db370aec1 | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-8b83a9b9-eb47-477b-889a-e7a91791cb34 | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-a3b2df06-ced0-4600-9225-8acb324a8b97 | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-ad564b2e-89eb-4a6b-a453-86d6688a3a4a | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-c58be5ad-516e-48b0-bfb8-2f1c24b9db3c | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-c9abb325-66a3-4caa-8666-2caf94388198 | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |
| extract-f6990abf-488b-436d-9dfa-240fabd8f530 | memory_keeper | memory_keeper | 1 | 1 | 0 | 0 | 0 |

- `harness.llm_call` fires before the request (attempt), `cost_tracker.record` after a billed completion, so `delta` counts attempts that produced no billable completion. `cost_tracker.record` is logged at DEBUG (src/palatium_ai/core/observability/cost_tracker.py:60); zero rows for an agent with non-zero `llm_call` means the log level, not necessarily a defect.
- Totals: llm_call=29, cost_tracker.record=29, unmatched attempts across non-shared rows=0, attachment_map calls=0. Hypothesis 'the missing records are attachment_map' → not supported.
- Every attempt in this window produced a cost record: the previously reported three missing records are not reproducible here.

`data`: `{"attachment_map_calls": 0, "attempt_failed": 0, "cost_record": 29, "hypothesis_matches": false, "llm_call": 29, "missing": 0}`

## T3. Per-agent call parameters (model tier, effort, format, retries, prompt version)

`source`: log · `scope`: distinct values seen per agent across harness.llm_call · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 6 · `status`: ok

| agent | calls | agent_role | model | response_format | prompt_version | max_retries | reasoning_effort | verbosity | model_distinct | response_format_distinct | prompt_version_distinct |
|---|---|---|---|---|---|---|---|---|---|---|---|
| context_enricher_continuation | 2 | context_enricher×2 | tier-small×2 | json_schema×2 | ef5a3179ef5639ed×2 | 2×2 | low×2 | None×2 | 1 | 1 | 1 |
| critic | 4 | critic×4 | tier-mid×4 | json_schema×4 | 78e8fdf508371a35×4 | 3×4 | medium×4 | None×4 | 1 | 1 | 1 |
| formatter | 3 | formatter×3 | tier-small×3 | json_schema×3 | 10467611b10cbfd8×3 | 3×3 | low×3 | medium×3 | 1 | 1 | 1 |
| intent_classifier | 3 | intent_classifier×3 | tier-small×3 | json_schema×3 | 700f1b99605e67e7×3 | 1×3 | low×3 | None×3 | 1 | 1 | 1 |
| memory_keeper | 12 | memory_keeper×12 | tier-mid×12 | json_schema×12 | 688efab4666d3fa7×12 | 2×12 | medium×12 | None×12 | 1 | 1 | 1 |
| researcher | 5 | researcher×5 | tier-small×3, tier-mid×2 | json_schema×5 | 9fbc780fd84c5f28×5 | 3×5 | low×3, medium×2 | None×5 | 2 | 1 | 1 |

- A `_distinct` value > 1 means the same agent was called with different parameters inside one window.

## T4. One trace_id → how many turn ids

`source`: log · `scope`: grouped by trace_id (contextvar), turn_id as turn identity (== checkpoint task_id) · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 0 · `status`: ok

_no rows_

- traces carrying a turn_id: 15; traces with >1 turn_id: 0. A reused contextvar in a websocket session produces exactly this shape. `trace_id` must not be used as a turn key until the count is 0 (I14).

## T5. Retries: attempt > 1 and whether `llm.attempt_failed` is wired

`source`: log · `scope`: attempt counter per (agent, task_id or trace_id) plus failure/empty events · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 0 · `status`: ok

_no rows_

- llm.attempt_failed=0, llm.empty_response=0, agents retried=none.
- calls repeated with attempt=1 within one trace (a second request, not a retry): researcher×2 on 674ff754-b55c-42ae-8c5b-57a01699b09b, critic×2 on 674ff754-b55c-42ae-8c5b-57a01699b09b, researcher×2 on 0dc00959-20d0-4435-9afb-cb6b0c76950d, formatter×2 on 0dc00959-20d0-4435-9afb-cb6b0c76950d
- Emission sites exist in both branches: retry hook and terminal failure (src/palatium_ai/application/agents/harness.py:536-548 and 571-584). A zero here therefore means no failed attempt in the window — or a log level above WARNING, which the same check must rule out via `/metrics` `palatium_agent_errors_total`.

## T6. Scratchpad: pin score, window, storage shape

`source`: postgres + code · `scope`: memory.entries rows with entry_key=session_scratchpad plus the owning code paths · `window`: whole database snapshot at 2026-11-22T11:20:51+00:00 · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 4 · `status`: partial

_postgres unavailable, only code facts below: no --pg-dsn given_

| metric | value | source | note |
|---|---|---|---|
| pin_score_formula | score = 10000 - idx | src/palatium_ai/domain/memory/scratchpad.py:40-52 | as_memory_hits pins newest-first by a large constant offset |
| window_cap | max_slots = 8, order = order[-8:] | src/palatium_ai/domain/policies/scratchpad.py:18,51-53 | a pad over 8 slots is truncated to the newest 8 |
| storage_key | namespace=thread_namespace(thread_id), key=session_scratchpad | src/palatium_ai/application/services/session_scratchpad.py:23,69-72 | one blob per thread, slots_json as a JSON string inside the dict |
| per_fact_entry_key | none — slots have no entry_key/subject of their own | src/palatium_ai/application/services/session_scratchpad.py:69-72 | a fact can only be found through the whole pad, not by key |

- postgres unavailable: no --pg-dsn given

## T7. WorkerResult: checkpoint vs log projection

`source`: postgres + log · `scope`: execution.worker_result per turn against agent.worker.execution · `window`: n/a · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 1 · `status`: source_unavailable

_no --pg-dsn given_

| status | reason |
|---|---|
| source_unavailable | no --pg-dsn given |

## T8. `turn_reasoning_audit` projections: which getattr masks absence

`source`: code · `scope`: ast inventory of src\palatium_ai\application\services\turn_reasoning_audit.py · `window`: repository at HEAD (read-only) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 6 · `status`: ok

| line | target | attribute | default | masks_absence | on_WorkerResult | on_ResearcherTaskResult |
|---|---|---|---|---|---|---|
| 65 | execution | worker_result | None | yes | no | yes |
| 66 | execution | worker_kind | None | yes | no | yes |
| 68 | execution | status | None | yes | yes | yes |
| 67 | execution | worker_language | '' | yes | no | yes |
| 77 | measured | findings | () | yes | yes | no |
| 82 | measured | status | None | yes | yes | yes |

- WorkerResult fields: status, findings, missing, coverage.
- `worker_status` reads `execution.status` — the transport status of AgentOutput — while the measured verdict lives in `execution.worker_result.status`. `worker_findings_count` reads the analyst branch's quote list, which is empty on the researcher path by construction. Both are `masks_absence=yes` when the execution is None (0/None instead of 'unmeasured').

## T9. `task_kind` vs `intent_task_kind`

`source`: log · `scope`: one row per observed (intent, routed) pair on agent.turn.reasoning · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 2 · `status`: ok

| intent_task_kind | task_kind | turns | example_task_ids |
|---|---|---|---|
| knowledge_request | knowledge_request | 2 | 7deb81bd-4ae0-4937-8536-fffa25232ac9, 0dc00959-20d0-4435-9afb-cb6b0c76950d |
| clarification_needed | knowledge_request | 1 | 674ff754-b55c-42ae-8c5b-57a01699b09b |

- turns where the routed kind differs from the intent kind: 1.
- Consumers: `task_kind` drives `policy.turn_policy` and `route_after_intent` (src/palatium_ai/application/orchestration/nodes.py:744-764); `intent_task_kind` is log-only. A mismatch is a routing question, not a logging one.

## T10. `requires_user_choice` on clarification turns

`source`: log · `scope`: routing flags per (task_kind, strategy) from turn events · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 3 · `status`: ok

| task_kind | requires_user_choice | selected_strategy | turns | example_task_ids |
|---|---|---|---|---|
| n/a | n/a | n/a | 6 | 7deb81bd-4ae0-4937-8536-fffa25232ac9, 7deb81bd-4ae0-4937-8536-fffa25232ac9, 674ff754-b55c-42ae-8c5b-57a01699b09b |
| knowledge_request | false | reason_only | 2 | 7deb81bd-4ae0-4937-8536-fffa25232ac9, 0dc00959-20d0-4435-9afb-cb6b0c76950d |
| knowledge_request | false | retrieve_then_reason | 1 | 674ff754-b55c-42ae-8c5b-57a01699b09b |

- clarification_needed turns with requires_user_choice=false: 0. Owner of the flag is `RoutingIntent` (src/palatium_ai/application/services/turn_reasoning_audit.py:92-105); the log records it, so a False on an asking turn is a router value, not a log default.

## T11. attachment_map subagent calls

`source`: log · `scope`: harness.llm_call rows whose agent starts with attachment_map · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 0 · `status`: no_data

_no attachment_map call in this log window: the quoted 10:28:34.742/.765 double call cannot be reproduced here and must be re-checked against the artifact that captured it._

_no rows_

- calls=0, same-task pairs within 50 ms=0. Metrics cannot isolate the subagent: it is configured with role=researcher (src/palatium_ai/application/wiring.py:275-305), so its USD lands in the researcher role.

## T12. Formatter path: stream(json_schema) → generate(text)

`source`: log + code · `scope`: formatter calls per task in timestamp order · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 3 · `status`: ok

| task_id | step | path | response_format | prompt_version | gap_ms |
|---|---|---|---|---|---|
| 0dc00959-20d0-4435-9afb-cb6b0c76950d | 1 | stream | json_schema | 10467611b10cbfd8 | — |
| 0dc00959-20d0-4435-9afb-cb6b0c76950d | 2 | generate | json_schema | 10467611b10cbfd8 | 10281 |
| 674ff754-b55c-42ae-8c5b-57a01699b09b | 1 | stream | json_schema | 10467611b10cbfd8 | — |

- formatter tasks=2, calls=3, generate-after-stream transitions=1. The switch lives in src/palatium_ai/application/agents/formatter/llm_stream.py:127-146; the pair is by design, but a `generate` call with `response_format=text` after a `json_schema` stream means the schema was dropped for the second half.
- double-encoded strings in the captured log: 0. A non-zero count is an artifact of the log capture or of the file encoding, not of the model: compare the same field's bytes before reading any string comparison as a content difference.

## T13. Identifier redaction: does `<phone>` land on an id

`source`: log + code · `scope`: redaction tokens in field values, split by top-level vs nested payload · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 1 · `status`: ok

| field | occurrences | source |
|---|---|---|
| none | 0 | event field |

- lines containing a redaction token=0, corrupted id-shaped field values=0, nested-only occurrences=0, nested-corrupt-while-top-clean=0.
- Guards exist in code: `identifier_spans` keeps UUIDs and 32-hex ids out of the phone matcher (src/palatium_ai/core/security/pii/detectors.py:50-73) and `redact_observability_strings` preserves `_IDENTIFIER_FIELDS` (src/palatium_ai/core/logging/processors.py:58-84). Whether the field is covered depends on the processor chain, which is what this count measures.

## T14. Contextualizer rewrite: raw chars → rewritten chars

`source`: log · `scope`: contextualizer.rewrite_dropped_user_ask pairs + harness.llm_call(context_enricher) denominator · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 0 · `status`: partial

_no length pair in this window: only the dropped-ask path logs raw/rewritten chars, so the ballooning share cannot be computed (successful rewrites are invisible)._

_no rows_

- A1(e): the detector is `_rewrite_ballooned` (src/palatium_ai/domain/policies/continuity.py:1166-1169), threshold max(2×raw, 48 chars), imported here so the audit cannot drift from the policy.

`data`: `{"ballooned": 0, "flagged": 0, "flagged_share_of_calls": 0.0, "rewrite_calls": 2}`

## T15. Attachment resolve: reason × status × score × thread size

`source`: log · `scope`: attachment_reference.resolve rows, one per event · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 7 · `status`: ok

| status | reason | file_bucket | policy_version | score_top | score_margin | candidates |
|---|---|---|---|---|---|---|
| resolved | single_thread_file | 1 | v1 | — | — | 1 |
| resolved | single_thread_file | 1 | v1 | — | — | 1 |
| resolved | single_thread_file | 1 | v1 | — | — | 1 |
| resolved | single_thread_file | 1 | v1 | — | — | 1 |
| resolved | single_thread_file | 1 | v1 | — | — | 1 |
| resolved | single_thread_file | 1 | v1 | — | — | 1 |
| resolved | single_thread_file | 1 | v1 | — | — | 1 |

- ambiguous rows with score_top≥0.999 and score_margin≥0.5: 0. A high top score plus a wide margin that still ends `ambiguous` means an early structural exit overrides scoring (E1): the ranking is not the deciding rule there.
- `thread_file_count` is bucketed, not printed raw: 0/1/2/3+ is the decision boundary for a card; the exact count stays in the raw JSON artifact.

`data`: `{"ambiguous_decisive_scores": 0}`

## T16. Memory admission: reason × task_kind

`source`: log · `scope`: memory_extract.skipped / profile_capture / profile_slot_answer rows · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 0 · `status`: no_data

_0 admission events in this window: the admission instrument emitted nothing. That is not a measurement of zero (I7)._

_no rows_

## T17. Worker coverage at measured success

`source`: log · `scope`: agent.worker.execution rows with worker_status=success · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 3 · `status`: ok

| turn_id | worker_status | coverage_units_read | coverage_units_total | read_share | partial_read | confidence |
|---|---|---|---|---|---|---|
| 7deb81bd-4ae0-4937-8536-fffa25232ac9 | success | 6 | 21 | 0.2857142857142857 | 1 | 0.9 |
| 0dc00959-20d0-4435-9afb-cb6b0c76950d | success | 8 | 21 | 0.38095238095238093 | 1 | 0.9 |
| 0dc00959-20d0-4435-9afb-cb6b0c76950d | success | 8 | 21 | 0.38095238095238093 | 1 | 0.95 |

- A success whose own coverage is N<M is the F2 defect: `confidence` is `llm_self_report` (src/palatium_ai/application/orchestration/nodes.py:1005-1010), so a partial read can present as full success.
- 2 transport-success turns carry worker_status=unmeasured: they are excluded from the success count instead of inheriting success from the transport.

`data`: `{"partial_read_success": 3, "success_rows": 3, "transport_success_rows": 5, "unknown_total": 0, "unmeasured_success_transport": 2}`

## T18. Finish reason per agent

`source`: log · `scope`: harness.llm_result rows grouped by agent · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 6 · `status`: ok

| agent | results | length | length_share | other_reasons |
|---|---|---|---|---|
| memory_keeper | 12 | 0 | 0.0 | stop×12 |
| researcher | 5 | 0 | 0.0 | stop×5 |
| critic | 4 | 0 | 0.0 | stop×4 |
| intent_classifier | 3 | 0 | 0.0 | stop×3 |
| formatter | 3 | 1 | 0.3333 | stop×2 |
| context_enricher_continuation | 2 | 0 | 0.0 | stop×2 |

- A `length` stop is the F1 symptom: the completion budget was estimated below the real JSON (src/palatium_ai/application/agents/harness.py:211-233). `results < calls` means some calls produced no result row at all.

`data`: `{"calls": 29, "length": 1, "results": 29}`

## T19. Embeddings: batch size and calls per turn

`source`: log · `scope`: Embedding request rows grouped by session/turn, with response count · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 4 · `status`: ok

| turn | requests | texts_total | first_ts | last_ts |
|---|---|---|---|---|
| live-owner-95cb48a9 | 6 | 6 | 2026-11-21T16:36:31.192560+00:00 | 2026-11-21T16:37:16.818971+00:00 |
| 38c43b4ede144eb38daaf65ca7b25988 | 1 | 1 | 2026-11-21T16:36:42.045036+00:00 | 2026-11-21T16:36:42.045036+00:00 |
| 140529fa20fb4917ad40674146cd8f8f | 1 | 1 | 2026-11-21T16:37:12.182440+00:00 | 2026-11-21T16:37:12.182440+00:00 |
| 19da51de412440bd9554656cc0d09d3b | 1 | 1 | 2026-11-21T16:38:01.827490+00:00 | 2026-11-21T16:38:01.827490+00:00 |

- A1(k): `texts_count=1` on every request means the adapter is called once per text. The evidence shape (three calls inside two seconds) is visible as `requests` per turn.
- 38 requests carry no session/turn/trace: they are counted, but they are not attributed to a turn and do not enter `max_calls_per_turn`.

`data`: `{"always_single_text": true, "max_calls_per_turn": 6, "requests": 47, "responses": 47, "texts_count_distribution": {"1": 47}, "unattributed_requests": 38}`

## T20. response_format=text: agent × prompt_version

`source`: log · `scope`: harness.llm_call rows whose response_format is text · `window`: whole container log (artifacts\live-api-20261121.log) · `collected_at`: 2026-11-22T11:20:51+00:00 · `row_count`: 0 · `status`: ok

_no rows_

- A `text` call bypasses the JSON-schema gate (I9). The audit lists it per agent and prompt version instead of assuming the formatter is the only one.
- Every call in this window used a structured format.

`data`: `{"all_calls": 29, "text_calls": 0}`

---

Generated by `scripts/audit_harness.py`. Branch and commit are the operator's: this file changes no `src/` and no state.
