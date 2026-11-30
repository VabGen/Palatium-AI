# Harness audit — 2026-11-20

Read-only audit of the agent harness instruments (H0). The script that produced this file is `scripts/audit_harness.py`; the raw layer lives in `artifacts/` and is gitignored. No row here is a target: each one names its own source and window.

## How to read this

- `source_unavailable` / `no_data` / `partial` are **findings**, not empty tables: the instrument could not be read or held no events, so the number is unknown — never zero (I7).
- Shares are computed inside one source. Sums are not added across sources or windows.
- Identifiers are kept; user utterances and document quotes are not copied here.
- Every table header carries `source`, `scope`, `window`, `collected_at`, `row_count`.

## Verdict on the instruments

**a) false `success` + 0 findings** — `reproducible`. 155 of 155 checkpointed successes carry worker_result=None: the 'success with 0 findings' line is a projection of AgentOutput, not a measured verdict.

**b) `task_id=<phone>`** — `not_reproducible`. 0 id-shaped values carry a redaction token in this window.

**c) turns actually measured** — `none_measured`. 0 of 241 checkpointed turns carry a WorkerResult.

## Defects by priority

| Priority | Defect | Evidence |
|---|---|---|
| P0 | Worker telemetry prints a zero/status that is not the measured WorkerResult | T7: 155/155 successes unmeasured; T8 shows the projection attributes |
| P0 | Evidence measurement never ran on the live path: `palatium_worker_evidence_total` has no series | T7 measured=0; producer is agent_bridge._measured_worker_result, which returns None without an attachment body |
| info | `task_id=<phone>` does not reproduce in this window | T13 count=0: treat as historical until an artifact shows it |
| P1 | One trace_id spans several turn ids | T4: 2 traces; trace_id cannot key a turn (I14) |
| P1 | Some LLM calls carry neither trace_id nor turn_id | T2 'no_trace' rows: cost lands in the day bucket but cannot be attributed to a turn |
| info | The attachment_map double call is not in this window | T11 no_data: the quoted 10:28:34.742/.765 burst needs its own captured artifact |
| P2 | Cost is not attributable per agent name, only per role | T1: metrics label `agent` is config.role (harness.py:380-386) |

_Sources: log=ok: container=palatium-ai-api-1 lines=4111; metrics=ok: url=http://127.0.0.1:8000/metrics series=1176; redis=ok: url=redis://127.0.0.1:6379/0 day=2026-11-20 keys=6; postgres=ok: dsn=postgresql://postgres:1234@127.0.0.1:5434/postgres limit=3000 decoded=3000._

## T1. Cost and call volume by role and by agent

`source`: metrics + redis + log · `scope`: LLM calls and USD per role (metrics/redis) and per agent name (log) · `window`: metrics=process lifetime; redis=2026-11-20; log=whole container log · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 24 · `status`: ok

| source | level | key | model | primary | unit | window |
|---|---|---|---|---|---|---|
| metrics | agent_role | memory_keeper | tier-frontier | 0.249426 | USD | metrics: process lifetime (reset on restart) |
| metrics | agent_role | critic | tier-mid | 0.048386 | USD | metrics: process lifetime (reset on restart) |
| metrics | agent_role | researcher | tier-mid | 0.036042 | USD | metrics: process lifetime (reset on restart) |
| metrics | agent_role | formatter | tier-small | 0.008942 | USD | metrics: process lifetime (reset on restart) |
| metrics | agent_role | researcher | tier-small | 0.005121 | USD | metrics: process lifetime (reset on restart) |
| metrics | agent_role | intent_classifier | tier-small | 0.004175 | USD | metrics: process lifetime (reset on restart) |
| metrics | agent_role | context_enricher | tier-small | 0.002662 | USD | metrics: process lifetime (reset on restart) |
| redis | agent_role | memory_keeper | n/a | 2.2806 | USD | redis day bucket: cost:default:2026-11-20 |
| redis | agent_role | researcher | n/a | 0.410843 | USD | redis day bucket: cost:default:2026-11-20 |
| redis | agent_role | critic | n/a | 0.258841 | USD | redis day bucket: cost:default:2026-11-20 |
| redis | agent_role | formatter | n/a | 0.059822 | USD | redis day bucket: cost:default:2026-11-20 |
| redis | agent_role | intent_classifier | n/a | 0.02884 | USD | redis day bucket: cost:default:2026-11-20 |
| redis | agent_role | context_enricher | n/a | 0.020166 | USD | redis day bucket: cost:default:2026-11-20 |
| redis | user_total | total | n/a | 2.2806 | USD | redis day bucket: cost:user:anonymous:2026-11-20 |
| redis | user_total | total | n/a | 0.347869 | USD | redis day bucket: cost:user:user-9ba55423-deaf-4633-ace1-d52e65828159:2026-11-20 |
| redis | user_total | total | n/a | 0.318603 | USD | redis day bucket: cost:user:user-c8040a14-1f36-48ac-ab44-1d1628137b69:2026-11-20 |
| redis | user_total | total | n/a | 0.006712 | USD | redis day bucket: cost:user:user-c9c1252b-c8c5-4908-a58c-228c81976a41:2026-11-20 |
| redis | user_total | total | n/a | 0.105329 | USD | redis day bucket: cost:user:user-fc985557-b1d1-47f9-a485-5ca2926ad632:2026-11-20 |
| log | agent | intent_classifier | n/a | 16 | llm_call attempts | log container=palatium-ai-api-1 (whole captured log) |
| log | agent | formatter | n/a | 14 | llm_call attempts | log container=palatium-ai-api-1 (whole captured log) |
| log | agent | researcher | n/a | 10 | llm_call attempts | log container=palatium-ai-api-1 (whole captured log) |
| log | agent | critic | n/a | 9 | llm_call attempts | log container=palatium-ai-api-1 (whole captured log) |
| log | agent | memory_keeper | n/a | 9 | llm_call attempts | log container=palatium-ai-api-1 (whole captured log) |
| log | agent | context_enricher_continuation | n/a | 7 | llm_call attempts | log container=palatium-ai-api-1 (whole captured log) |

- Call volume by agent name comes from `harness.llm_call`; cost has no per-agent dimension: `Harness._record_cost` passes `config.role` (src/palatium_ai/application/agents/harness.py:380-386) and `palatium_llm_cost_usd_total` labels `agent` with that same role (src/palatium_ai/core/observability/metrics.py:108-112). A subagent whose role differs from its name is therefore unrecoverable from cost at all.
- Agents missing a role-level call series: context_enricher_continuation.

## T2. Counter reconciliation: pre-send attempt vs post-success cost record

`source`: log · `scope`: harness.llm_call / cost_tracker.record / llm.attempt_failed / llm.empty_response, joined by (trace_id, agent|role) · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 48 · `status`: ok

| trace_id | agent | agent_role | llm_call | cost_record | delta | attempt_failed | empty_response |
|---|---|---|---|---|---|---|---|
| no_trace | memory_keeper | memory_keeper | 9 | 9 | 0 | 0 | 0 |
| 69aaee9d1cc54eb98fea94a9477fc636 | critic | critic | 3 | 3 | 0 | 0 | 0 |
| 69aaee9d1cc54eb98fea94a9477fc636 | researcher | researcher | 3 | 3 | 0 | 0 | 0 |
| 69aaee9d1cc54eb98fea94a9477fc636 | formatter | formatter | 2 | 2 | 0 | 0 | 0 |
| 7211d27a3a3b4ca8bd391d8fd1ad1283 | critic | critic | 2 | 2 | 0 | 0 | 0 |
| 7211d27a3a3b4ca8bd391d8fd1ad1283 | formatter | formatter | 2 | 2 | 0 | 0 | 0 |
| 7211d27a3a3b4ca8bd391d8fd1ad1283 | researcher | researcher | 2 | 2 | 0 | 0 | 0 |
| f1719e23021342a49f689677b9de4ab6 | formatter | formatter | 2 | 2 | 0 | 0 | 0 |
| 0f30d942c32443e59db38cf16b882466 | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| 0f30d942c32443e59db38cf16b882466 | critic | critic | 1 | 1 | 0 | 0 | 0 |
| 0f30d942c32443e59db38cf16b882466 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 2c1092850f1c47b5a1f64a48247827f9 | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| 2c1092850f1c47b5a1f64a48247827f9 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 2c1092850f1c47b5a1f64a48247827f9 | researcher | researcher | 1 | 1 | 0 | 0 | 0 |
| 33f76f7f2b9a40339b0142735c14ffde | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| 33f76f7f2b9a40339b0142735c14ffde | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 52e4dd7258c44737a006ba76fcc4a635 | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| 52e4dd7258c44737a006ba76fcc4a635 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 57d784897b154a03bd0e670313cf5586 | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| 57d784897b154a03bd0e670313cf5586 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 57d784897b154a03bd0e670313cf5586 | researcher | researcher | 1 | 1 | 0 | 0 | 0 |
| 69aaee9d1cc54eb98fea94a9477fc636 | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| 69aaee9d1cc54eb98fea94a9477fc636 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 7211d27a3a3b4ca8bd391d8fd1ad1283 | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| 7211d27a3a3b4ca8bd391d8fd1ad1283 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 79cb6a92f14d43eb8ea00893347cf723 | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| 79cb6a92f14d43eb8ea00893347cf723 | critic | critic | 1 | 1 | 0 | 0 | 0 |
| 79cb6a92f14d43eb8ea00893347cf723 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 79cb6a92f14d43eb8ea00893347cf723 | researcher | researcher | 1 | 1 | 0 | 0 | 0 |
| 7b7ae75301e64f42b1aaa0b5b3ef639f | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| 7b7ae75301e64f42b1aaa0b5b3ef639f | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 7f8035bf039348f2a6d203f72267bbc2 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| 9c9c5305da234e8bbac3ca2d11b8491b | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| 9c9c5305da234e8bbac3ca2d11b8491b | critic | critic | 1 | 1 | 0 | 0 | 0 |
| 9c9c5305da234e8bbac3ca2d11b8491b | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| c6bfd3cffb5845169da84b1060d2707d | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| c6bfd3cffb5845169da84b1060d2707d | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| cbb1e2e29a2940a486879c5eea75a7d4 | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| cbb1e2e29a2940a486879c5eea75a7d4 | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| cbb1e2e29a2940a486879c5eea75a7d4 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| cbb1e2e29a2940a486879c5eea75a7d4 | researcher | researcher | 1 | 1 | 0 | 0 | 0 |
| d9a54c994726483aa7e81fa383522b5d | formatter | formatter | 1 | 1 | 0 | 0 | 0 |
| d9a54c994726483aa7e81fa383522b5d | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| ddd5d500eeab4c84b0c3d3d6646f2e6f | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| f1719e23021342a49f689677b9de4ab6 | context_enricher_continuation | context_enricher | 1 | 1 | 0 | 0 | 0 |
| f1719e23021342a49f689677b9de4ab6 | critic | critic | 1 | 1 | 0 | 0 | 0 |
| f1719e23021342a49f689677b9de4ab6 | intent_classifier | intent_classifier | 1 | 1 | 0 | 0 | 0 |
| f1719e23021342a49f689677b9de4ab6 | researcher | researcher | 1 | 1 | 0 | 0 | 0 |

- `harness.llm_call` fires before the request (attempt), `cost_tracker.record` after a billed completion, so `delta` counts attempts that produced no billable completion. `cost_tracker.record` is logged at DEBUG (src/palatium_ai/core/observability/cost_tracker.py:60); zero rows for an agent with non-zero `llm_call` means the log level, not necessarily a defect.
- Totals: llm_call=65, cost_tracker.record=65, unmatched attempts across non-shared rows=0.
- Every attempt in this window produced a cost record: the previously reported three missing records are not reproducible here.

## T3. Per-agent call parameters (model tier, effort, format, retries, prompt version)

`source`: log · `scope`: distinct values seen per agent across harness.llm_call · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 6 · `status`: ok

| agent | calls | agent_role | model | response_format | prompt_version | max_retries | reasoning_effort | verbosity | model_distinct | response_format_distinct | prompt_version_distinct |
|---|---|---|---|---|---|---|---|---|---|---|---|
| context_enricher_continuation | 7 | context_enricher×7 | tier-small×7 | json_schema×7 | ef5a3179ef5639ed×7 | 2×7 | low×7 | None×7 | 1 | 1 | 1 |
| critic | 9 | critic×9 | tier-mid×9 | json_schema×9 | 78e8fdf508371a35×9 | 3×9 | medium×9 | None×9 | 1 | 1 | 1 |
| formatter | 14 | formatter×14 | tier-small×14 | json_schema×13, text×1 | 70ac29d6a370e377×14 | 3×14 | low×14 | medium×14 | 1 | 2 | 1 |
| intent_classifier | 16 | intent_classifier×16 | tier-small×16 | json_schema×16 | 700f1b99605e67e7×16 | 1×16 | low×16 | None×16 | 1 | 1 | 1 |
| memory_keeper | 9 | memory_keeper×9 | tier-frontier×9 | json_schema×9 | 688efab4666d3fa7×9 | 2×9 | high×9 | None×9 | 1 | 1 | 1 |
| researcher | 10 | researcher×10 | tier-mid×5, tier-small×5 | json_schema×10 | 9fbc780fd84c5f28×10 | 3×10 | medium×5, low×5 | None×10 | 2 | 1 | 1 |

- A `_distinct` value > 1 means the same agent was called with different parameters inside one window.

## T4. One trace_id → how many turn ids

`source`: log · `scope`: grouped by trace_id (contextvar), turn_id as turn identity (== checkpoint task_id) · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 2 · `status`: ok

| trace_id | task_ids | examples | events |
|---|---|---|---|
| 69aaee9d1cc54eb98fea94a9477fc636 | 2 | 56f87d73-f8b7-4d1e-b8ea-a3bbdc1dbabb, d43387e5-514b-4352-9df3-f13af5e6529a | 298 |
| 7211d27a3a3b4ca8bd391d8fd1ad1283 | 2 | 6c324291-7532-4ba7-b440-0b8a9b8adb40, a7831927-f56a-4a41-acaa-e7d1855034ab | 253 |

- traces carrying a turn_id: 25; traces with >1 turn_id: 2. A reused contextvar in a websocket session produces exactly this shape. `trace_id` must not be used as a turn key until the count is 0 (I14).

## T5. Retries: attempt > 1 and whether `llm.attempt_failed` is wired

`source`: log · `scope`: attempt counter per (agent, task_id or trace_id) plus failure/empty events · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 0 · `status`: ok

_no rows_

- llm.attempt_failed=0, llm.empty_response=0, agents retried=none.
- calls repeated with attempt=1 within one trace (a second request, not a retry): researcher×3 on d43387e5-514b-4352-9df3-f13af5e6529a, critic×3 on d43387e5-514b-4352-9df3-f13af5e6529a, memory_keeper×9 on ?, formatter×2 on 77672ccd-f81b-4356-8875-e9c80df6d99a, researcher×2 on 6c324291-7532-4ba7-b440-0b8a9b8adb40, critic×2 on 6c324291-7532-4ba7-b440-0b8a9b8adb40
- agents whose calls carry neither turn_id nor trace_id: memory_keeper — unattributable to a turn (see T2 'no_trace' rows), a correlation gap, not a retry.
- Emission sites exist in both branches: retry hook and terminal failure (src/palatium_ai/application/agents/harness.py:536-548 and 571-584). A zero here therefore means no failed attempt in the window — or a log level above WARNING, which the same check must rule out via `/metrics` `palatium_agent_errors_total`.

## T6. Scratchpad: pin score, window, storage shape

`source`: postgres + code · `scope`: memory.entries rows with entry_key=session_scratchpad plus the owning code paths · `window`: whole database snapshot at 2026-11-20T15:52:10+00:00 · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 13 · `status`: ok

| metric | value | source | note |
|---|---|---|---|
| array_rows | 345 | postgres memory.entries | — |
| double_encoded_rows | 0 | postgres memory.entries | — |
| entries_total | 701 | postgres memory.entries | — |
| rows | 345 | postgres memory.entries | — |
| scratchpad_rows_by_key | 345 | postgres memory.entries | — |
| slots_max | 8 | postgres memory.entries | — |
| slots_total | 829 | postgres memory.entries | — |
| users | 345 | postgres memory.entries | — |
| entries_per_scratchpad_row | 2.402898550724638 | postgres memory.entries | average slots per stored pad |
| pin_score_formula | score = 10000 - idx | src/palatium_ai/domain/memory/scratchpad.py:40-52 | as_memory_hits pins newest-first by a large constant offset |
| window_cap | max_slots = 8, order = order[-8:] | src/palatium_ai/domain/policies/scratchpad.py:18,51-53 | a pad over 8 slots is truncated to the newest 8 |
| storage_key | namespace=thread_namespace(thread_id), key=session_scratchpad | src/palatium_ai/application/services/session_scratchpad.py:23,69-72 | one blob per thread, slots_json as a JSON string inside the dict |
| per_fact_entry_key | none — slots have no entry_key/subject of their own | src/palatium_ai/application/services/session_scratchpad.py:69-72 | a fact can only be found through the whole pad, not by key |

- pads stored=345, max slots in one pad=8 (window cap 8).

## T7. WorkerResult in the checkpoint vs the log projection

`source`: postgres checkpoints + log · `scope`: latest 3000 checkpoints decoded (newest first); detailed rows join agent.turn.reasoning by turn_id (== checkpoint task_id), summary rows are the whole set · `window`: Postgres snapshot + whole container log · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 12 · `status`: ok

| task_id | checkpoint_status | checkpoint_worker_result | checkpoint_findings | log_worker_status | log_worker_findings_count | log_evidence_status | join |
|---|---|---|---|---|---|---|---|
| ea9e105f-abb1-4082-b387-186476a541cb | success | None | — | success | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| cfd6e07a-5290-436d-ac59-586d6bbcf1be | success | None | — | success | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| 2e63ffef-0f64-4848-9695-d1b1c00ac707 | partial | None | — | partial | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| 5c58e8de-a059-405e-98c8-c1c306f4a73f | partial | None | — | partial | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| 6c324291-7532-4ba7-b440-0b8a9b8adb40 | success | None | — | success | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| 77672ccd-f81b-4356-8875-e9c80df6d99a | success | None | — | success | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| d9403c58-5487-428f-890a-9cba6fc9883b | success | None | — | success | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| 65bed64a-c325-45f2-adfc-76a4f066db3e | success | None | — | success | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| d43387e5-514b-4352-9df3-f13af5e6529a | success | None | — | success | 0 | absent (event carries no measured record) | exact: agent.turn.reasoning.turn_id == checkpoint task_id |
| <all 155 turns with status=success> | success | None | — | — | — | — | summary, examples: ea9e105f-abb1-4082-b387-186476a541cb, cfd6e07a-5290-436d-ac59-586d6bbcf1be, 6c324291-7532-4ba7-b440-0b8a9b8adb40 |
| <all 79 turns with status=partial> | partial | None | — | — | — | — | summary, examples: 2e63ffef-0f64-4848-9695-d1b1c00ac707, 5c58e8de-a059-405e-98c8-c1c306f4a73f, 3ca70a22-277c-456f-a737-011459b586e9 |
| <all 7 turns with status=failure> | failure | None | — | — | — | — | summary, examples: 3f2d7f39-803a-487d-8806-396e8d4105d9, 21afe164-57d0-4698-a32a-c262413b1b8a, 1fcade43-d79e-42db-9a40-b8fa7ca1a358 |

- turns=241, success=155, success with worker_result=None=155 (100.0% of successes), measured turns=0.
- agent.worker.execution events in the log window: 12, carrying `evidence_status` (i.e. actually measured): 0; findings_source values: {'worker_findings': 12}. Both `agent.worker.execution` and `agent.turn.reasoning` carry `turn_id`, which equals the checkpoint's `execution.task_id` (bind_turn_log_context) — so the join is exact, and every joined row above shows the projection saying `success` over an unmeasured checkpoint. `agent.turn.reasoning` prints `worker_findings_count` from `result.worker_findings` (0) while the checkpoint holds `worker_result=None`.
- `worker_result=None` is the honest 'not measured' state of SPEC-001 §5 — it is not zero findings. `agent.worker.execution` already distinguishes them via the presence of `evidence_status` (src/palatium_ai/application/orchestration/nodes.py:969-995); the reasoning event does not.

## T8. `turn_reasoning_audit` projections: which getattr masks absence

`source`: code · `scope`: ast inventory of src\palatium_ai\application\services\turn_reasoning_audit.py · `window`: repository at HEAD (read-only) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 4 · `status`: ok

| line | target | attribute | default | masks_absence | on_WorkerResult | on_ResearcherTaskResult |
|---|---|---|---|---|---|---|
| 58 | execution | worker_kind | None | yes | no | yes |
| 61 | execution | status | None | yes | yes | yes |
| 59 | execution | worker_language | '' | yes | no | yes |
| 60 | execution | worker_findings | () | yes | no | yes |

- WorkerResult fields: status, findings, missing, coverage.
- `worker_status` reads `execution.status` — the transport status of AgentOutput — while the measured verdict lives in `execution.worker_result.status`. `worker_findings_count` reads the analyst branch's quote list, which is empty on the researcher path by construction. Both are `masks_absence=yes` when the execution is None (0/None instead of 'unmeasured').

## T9. `task_kind` vs `intent_task_kind`

`source`: log · `scope`: one row per observed (intent, routed) pair on agent.turn.reasoning · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 6 · `status`: ok

| intent_task_kind | task_kind | turns | example_task_ids |
|---|---|---|---|
| knowledge_request | knowledge_request | 6 | 65bed64a-c325-45f2-adfc-76a4f066db3e, d9403c58-5487-428f-890a-9cba6fc9883b, 77672ccd-f81b-4356-8875-e9c80df6d99a |
| social_conversation | social_conversation | 5 | e20fb511-3f81-45da-a172-bca608f04800, 837e2700-27af-4ff9-9bb7-af22d969528a, b52c48be-6bd4-4450-8dff-4722fbf66c71 |
| clarification_needed | clarification_needed | 2 | 56f87d73-f8b7-4d1e-b8ea-a3bbdc1dbabb, a7831927-f56a-4a41-acaa-e7d1855034ab |
| clarification_needed | knowledge_request | 2 | d43387e5-514b-4352-9df3-f13af5e6529a, 6c324291-7532-4ba7-b440-0b8a9b8adb40 |
| identity_question | n/a | 2 | aa8b2c79-3738-488a-97d8-4cca681dcfde, 5d118951-9550-4946-ad7e-5f2068b0a0f6 |
| capability_discovery | capability_discovery | 1 | cfd6e07a-5290-436d-ac59-586d6bbcf1be |

- turns where the routed kind differs from the intent kind: 2.
- Consumers: `task_kind` drives `policy.turn_policy` and `route_after_intent` (src/palatium_ai/application/orchestration/nodes.py:744-764); `intent_task_kind` is log-only. A mismatch is a routing question, not a logging one.

## T10. `requires_user_choice` on clarification turns

`source`: log · `scope`: routing flags per (task_kind, strategy) from turn events · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 7 · `status`: ok

| task_kind | requires_user_choice | selected_strategy | turns | example_task_ids |
|---|---|---|---|---|
| n/a | n/a | n/a | 36 | e20fb511-3f81-45da-a172-bca608f04800, e20fb511-3f81-45da-a172-bca608f04800, 56f87d73-f8b7-4d1e-b8ea-a3bbdc1dbabb |
| social_conversation | false | format_only | 5 | e20fb511-3f81-45da-a172-bca608f04800, 837e2700-27af-4ff9-9bb7-af22d969528a, b52c48be-6bd4-4450-8dff-4722fbf66c71 |
| knowledge_request | false | retrieve_then_reason | 4 | d43387e5-514b-4352-9df3-f13af5e6529a, 6c324291-7532-4ba7-b440-0b8a9b8adb40, 5c58e8de-a059-405e-98c8-c1c306f4a73f |
| knowledge_request | false | reason_only | 4 | 65bed64a-c325-45f2-adfc-76a4f066db3e, d9403c58-5487-428f-890a-9cba6fc9883b, 77672ccd-f81b-4356-8875-e9c80df6d99a |
| clarification_needed | true | clarify | 2 | 56f87d73-f8b7-4d1e-b8ea-a3bbdc1dbabb, a7831927-f56a-4a41-acaa-e7d1855034ab |
| memory_lookup | n/a | memory_lookup | 2 | aa8b2c79-3738-488a-97d8-4cca681dcfde, 5d118951-9550-4946-ad7e-5f2068b0a0f6 |
| capability_discovery | false | reason_only | 1 | cfd6e07a-5290-436d-ac59-586d6bbcf1be |

- clarification_needed turns with requires_user_choice=false: 0. Owner of the flag is `RoutingIntent` (src/palatium_ai/application/services/turn_reasoning_audit.py:92-105); the log records it, so a False on an asking turn is a router value, not a log default.

## T11. attachment_map subagent calls

`source`: log · `scope`: harness.llm_call rows whose agent starts with attachment_map · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 0 · `status`: no_data

_no attachment_map call in this log window: the quoted 10:28:34.742/.765 double call cannot be reproduced here and must be re-checked against the artifact that captured it._

_no rows_

- calls=0, same-task pairs within 50 ms=0. Metrics cannot isolate the subagent: it is configured with role=researcher (src/palatium_ai/application/wiring.py:275-305), so its USD lands in the researcher role.

## T12. Formatter path: stream(json_schema) → generate(text)

`source`: log + code · `scope`: formatter calls per task in timestamp order · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 14 · `status`: ok

| task_id | step | path | response_format | prompt_version | gap_ms |
|---|---|---|---|---|---|
| 4259e279-934c-4376-83ab-820c2bcbaeba | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| 56f87d73-f8b7-4d1e-b8ea-a3bbdc1dbabb | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| 6c324291-7532-4ba7-b440-0b8a9b8adb40 | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| 77672ccd-f81b-4356-8875-e9c80df6d99a | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| 77672ccd-f81b-4356-8875-e9c80df6d99a | 2 | generate | text | 70ac29d6a370e377 | 9307 |
| 837e2700-27af-4ff9-9bb7-af22d969528a | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| a7831927-f56a-4a41-acaa-e7d1855034ab | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| b52c48be-6bd4-4450-8dff-4722fbf66c71 | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| cfd6e07a-5290-436d-ac59-586d6bbcf1be | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| d43387e5-514b-4352-9df3-f13af5e6529a | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| d9403c58-5487-428f-890a-9cba6fc9883b | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| e0f185a7-59c3-4492-9b4d-2229852c051c | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| e20fb511-3f81-45da-a172-bca608f04800 | 1 | stream | json_schema | 70ac29d6a370e377 | — |
| ea9e105f-abb1-4082-b387-186476a541cb | 1 | stream | json_schema | 70ac29d6a370e377 | — |

- formatter tasks=13, calls=14, generate-after-stream transitions=1. The switch lives in src/palatium_ai/application/agents/formatter/llm_stream.py:127-146; the pair is by design, but a `generate` call with `response_format=text` after a `json_schema` stream means the schema was dropped for the second half.
- double-encoded strings in the captured log: 0. A non-zero count is an artifact of the log capture or of the file encoding, not of the model: compare the same field's bytes before reading any string comparison as a content difference.

## T13. Identifier redaction: does `<phone>` land on an id

`source`: log + code · `scope`: redaction tokens in field values, split by top-level vs nested payload · `window`: whole container log (palatium-ai-api-1) · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 1 · `status`: ok

| field | occurrences | source |
|---|---|---|
| none | 0 | event field |

- lines containing a redaction token=0, corrupted id-shaped field values=0, nested-only occurrences=0, nested-corrupt-while-top-clean=0.
- Guards exist in code: `identifier_spans` keeps UUIDs and 32-hex ids out of the phone matcher (src/palatium_ai/core/security/pii/detectors.py:50-73) and `redact_observability_strings` preserves `_IDENTIFIER_FIELDS` (src/palatium_ai/core/logging/processors.py:58-84). Whether the field is covered depends on the processor chain, which is what this count measures.

---

## H0.5: `memory_keeper` tier moved to the policy default

`source`: metrics + redis + log (before) · `scope`: agent_role=memory_keeper · `window`: process lifetime and Redis day bucket `cost:default:2026-11-20` as of the H0 collection · `collected_at`: 2026-11-20T15:52:10+00:00 · `row_count`: 9 calls

| | before | after |
|---|---|---|
| `model_tier` | `frontier` (concrete model `tier-frontier`) | `mid` (abstract `standard`) |
| `reasoning_effort` | `high` (literal on the frontier tier) | `medium` (derived by `ReasoningEffortPolicy.for_model_tier`) |
| cost, `palatium_llm_cost_usd_total{agent_role="memory_keeper"}` | 0.249426 USD (process lifetime) | not measured yet — the running container still holds the old image |
| cost, Redis `cost:default:2026-11-20` | 2.2806 USD (day bucket, ≈4× researcher 0.4108 + critic + formatter) | same key, after redeploy |
| calls | 9, all `tier-frontier`, `max_retries=2`, prompt_version `688efab4666d3fa7` | unchanged |

The tier is an `AgentConfig` field (abstract tier name, not a `tier-*` model literal) and the depth dial stays policy-owned: `MEMORY_KEEPER_CONFIG.reasoning_effort is None`. Trigger and batching are untouched (H4.1 owns those).

**Why "after" is empty:** the API container was built before this change. Comparing the same key across two windows needs the new image; a number produced here would be invented. The operator restarts, then reads `palatium_llm_cost_usd_total{agent_role="memory_keeper"}` over the same process lifetime (first hours) and the same Redis day bucket.

Guard (must stay green): `tests/unit/test_memory_keeper_tier_policy.py` — the tier is the abstract `standard`, no literal effort override, and the identity fact ("я геннадий") still travels from extraction to `load_profile` (I8). `tests/unit/test_memory_recall.py` and `tests/eval/test_dialog_identity_pin_recall.py` unchanged and green.

---

## H2.1 addendum: why the measurement never ran (2026-11-20, after the fix)

`source`: postgres checkpoints + `palatium_ai.mcp_tool_calls` + code · `scope`: 179 checkpointed executions with a ``ResearcherTaskResult``, replayed offline after the fix · `window`: same Postgres snapshot as T7 · `collected_at`: 2026-11-20T19:30:00+00:00 · `row_count`: 9

T7 established that `worker_result` was `None` everywhere; it could not say why. Two independent producer defects, both now proven by data:

1. **The frozen envelope rejected every live payload.** `PlatformReadAttachmentOutput` declared `ocr_engine: str` / `extract_status: str`, while the producer sends `None` for them (`AttachmentReadResult.ocr_engine: OcrEngine | None`). Captured row: `palatium_ai.mcp_tool_calls`, 2026-11-20T16:14:58.712Z, content `{"tool": "read_attachment", "attachment_id": "fb59af61-…", …, "ocr_engine": null}`. `parse_read_attachment_output` returned `None`, so `_read_attachment_id` returned `None`, so `_measured_worker_result` had no file to cite. Against the fixed schema: **0** stored payloads fail validation (35 conversations yield an id).
2. **The fence path never named its file.** Turns answered over the thread fence carry `sources_used=("attachment:<uuid>:<name>",)` and a non-empty `evidence_excerpt`, but `evidence_attachment_id` was only set on the MCP synthesis path. Identity is already in the fence header (the same SoT the JIT re-read uses), so the answer was measurable and was never measured.

Replay of the stored `ResearcherOutput` objects with the two fixes applied (not a new live run — the running container still has the old code):

| before | after |
|---|---|
| 0 of 9 body turns carry `worker_result` (`unmeasured`) | 8 of 9 carry a `WorkerResult` |
| — | 8/8 `status="success"`, findings per turn: 2,2,2,2,3,4,7,40 |
| 9 body turns, 2 attachments in one fence | 1 stays `unmeasured` by design: two files, no single id to cite (§5) |

Also: an envelope that announces itself but no longer validates now logs `read_attachment.envelope_invalid` with field names (never values). Silence at that seam is what let the contract drift for a whole release.

Changed: `src/palatium_ai/domain/mcp/platform_schemas.py` (nullable telemetry), `src/palatium_ai/application/agents/researcher/parsing.py` (visible drift), `src/palatium_ai/application/agents/researcher/llm_research.py` (fence identity), `src/palatium_ai/application/services/turn_reasoning_audit.py` + `src/palatium_ai/application/orchestration/nodes.py` (I19 projection). Tests: `tests/unit/test_fence_evidence_identity.py`, `tests/unit/test_read_attachment_output_envelope.py::test_live_payload_with_null_telemetry_is_an_envelope`, `tests/unit/test_worker_evidence_wiring.py::test_read_attachment_id_survives_null_optional_telemetry`, `tests/unit/test_turn_reasoning_worker_projection.py`, `tests/invariants/test_i19_worker_status_is_measured.py`.

---

Generated by `scripts/audit_harness.py`. Branch and commit are the operator's: this file changes no `src/` and no state.
