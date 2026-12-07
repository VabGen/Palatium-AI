# Unit failures triage (P4 gate close)

**Date:** 2026-12-05  
**Branch:** `dev` (no git operations performed by the agent)  
**Command:** `uv run pytest tests/unit -q -p no:cacheprovider`  
**Baseline run:** 74 failed, 6649 passed, 1 skipped, 11 xfailed (19 min 20 s)  
**Final run:** see §4 (the run is authoritative for the tree after all fixes below).

The owner brief mentioned 63 red tests; the measured baseline on this checkout was **74**.
The extra 11 were already-red modules that the earlier count did not include (EDMS
mock-transport group, locale-repair group, two deploy-config modules). They are all in
the table — no red test is left unlisted.

**Expected-RED xfails are not counted as failures:** the 11 `xfail` entries are the
N1–N10 audit cases in `tests/unit/test_agent_n_evals.py`; they are intentionally red
(`PALATIUM_AGENT_N_STRICT=1` makes them visible) and are outside this triage.

---

## 1. Classes

| Class | Meaning | Count |
|-------|---------|-------|
| (а) | outdated expectation after an accepted decision (tone, findings format, prompt pin, removed metric, accepted new caller) | 20 |
| (б) | behavioural regression from P4 / Prompt Suite / P3 / tracing — fixed in the product | 27 |
| (в) | environment or flake (ambient `env/.env`, import/module contamination, timing) | 18 |
| (г) | old debt that predates this change | 9 |

Security, grounding and the value-mint path were **not** weakened anywhere; every (б) fix
made the product stricter or restored a lost behaviour, and every (а) update carries the
reason in a comment next to the assertion.

---

## 2. Table by module (all 74)

### (а) Outdated expectation — 20

| Test(s) | File:line (assertion) | Cause | Action |
|---------|-----------------------|-------|--------|
| `test_answer_source_discovery.py::test_planner_edms_corpus_binds_edms_not_reread` | `tests/unit/test_answer_source_discovery.py:70` | «контрагента» is an explicit SED directory cue (`DIRECTORY_LOOKUP_TERMS`, `domain/mcp/edms_lexicon.py:470-491`), so `prefer_edms_tool_name` binds `search_directory`, not `search_documents`. Still EDMS, never a local re-read. | Updated expectation to `("edms", "search_directory")` with a comment; default `search_documents` binding stays covered by the test above. |
| `test_attachment_turn_injection.py::test_researcher_payload_carries_fenced_attachment_context` | `tests/unit/test_attachment_turn_injection.py` (`payload["attached_files"]`) | P4/I4 moved the attachment body to `role=tool` fenced content; it is no longer a key of the user payload. | Assertion now checks `_last_tool_contents(llm)` for the fenced body. |
| `test_conflict_linter_soft_metric.py::test_audit_report_exposes_soft_metric_fields` | assertion `soft_triaged == 4` | A fifth soft rule was added to the linter; the metric counts rules, not fixtures. | Expectation updated to 5 with the rule list. |
| `test_contextualizer.py::test_contextualizer_skips_llm_for_social_with_prior` | assertion `continuation_kind == "new_topic"` | Accepted elliptical-gate decision: a short follow-up after an assistant turn is contextualised even when intent says `social_conversation`, so the stub answers `answer`. | Expectation updated to `answer` (the thread-preservation contract). |
| `test_expand_answer_policy.py::test_focused_extractive_caps_and_dedupes_clause_wall` | assertion on «По вашему вопросу» header | Focused/clause-N expand now labels the block by clause ordinal (`clause_ordinal_from_ask`) instead of the generic banner. | Expectation updated to the clause header. |
| `test_followup_memory.py::test_phatic_followup_skips_researcher_not_critic` | `len(pipeline_llm.calls) == 1` | ADR 0020 + 055: Intent (shared pipeline) + Continuity = 2 calls on a short phatic follow-up; the writer still owns the utterance. | Expectation updated to 2 with the ADR reference. |
| `test_intent_prompt_elliptical_continuation.py::test_formatter_spoken_rule_is_activity_class_not_game_list` | search in whole Formatter prompt | The spoken rule moved into `SPOKEN_MODULE`; the old top-level substring no longer exists. | Test now inspects `SPOKEN_MODULE` for "Ongoing shared activity". |
| `test_memory_load_profile.py::test_the_lookup_reads_each_slot_key_once` | `_KEYS` literal vs observed keys | Structured name slots (`first_name`/`last_name` parts) were added to `PROFILE_SLOTS`. | `_KEYS` is now derived from `PROFILE_SLOTS`; the "one read per key" invariant is unchanged. |
| `test_prompt_audit_closures.py::test_audit_prompt_revision_pin_matches_file[attachment_map.system]` | pin hash `c79a…` vs `7caa…` | Accepted prompt revision in the P4 attachment map. | Ran `scripts/refresh_prompt_pins.py --write` after reading the diff. |
| `test_prompt_pin_hygiene.py::test_every_pin_matches_both_checkout_flavours` | same hash | Same accepted revision, second checkout flavour. | Refreshed by the same script. |
| `test_prompt_pin_hygiene.py::test_no_pin_is_stale` | same hash | Same accepted revision. | Refreshed by the same script. |
| `test_session_state_write_paths.py::test_every_context_patch_caller_goes_through_the_session_port` | set of callers | A new caller `application/services/task_state_service.py` (P4 turn state) patches context through the session port. | Added to the allow-list `_CONTEXT_PATCH_CALLERS`. |
| `test_integration_skip_reasons.py::test_the_skip_set_matches_the_baseline_exactly[integration]` | `tests/integration/skip_baseline.json` | Two new RLS-role skips (`test_skill_optouts_postgres.py`, `test_user_skills_postgres.py`) were accepted as disposable-only tests. | Baseline updated with `rls-role: 1` and the reason path; no skip removed. |
| `test_integration_skip_reasons.py::test_the_ordinary_ci_job_report_is_what_the_baseline_declares` | same baseline | Same two skips. | Same baseline update. |
| `test_read_attachment_synthesis.py::test_analysis_read_attachment_synthesizes_instead_of_dumping_body` | `harness.calls == 1` | P4 measured read splits map (per chunk) + reduce, so an analysis read is 2 LLM calls by design. | Expectation updated to 2 (the answer still must not dump the body). |
| `test_read_attachment_synthesis.py::test_long_document_is_read_in_bounded_chunks` | `calls == 4 + 1` → 9 | P4 bounded read budget computes chunks from the document length; the test now asserts `len(expected) + 1` (map per part + one reduce) instead of a hard-coded 5. | Expectation derives from the produced chunk list. |
| `test_read_attachment_synthesis.py::test_analysis_shape_blocks_mcp_seal_even_with_verbatim_tag` | `calls == 1` | Same map+reduce accounting. | Expectation updated to 2. |
| `test_researcher_file_reread.py::test_resolved_reference_reads_the_file_then_synthesizes` | `calls == 1` | File re-read now uses the same bounded map+reduce path; chunk size is config-driven (12 000 chars). | Expectation derives from the chunk count. |
| `test_researcher_file_reread.py::test_plural_ask_reads_every_file_then_synthesizes_once` | `read_chars == 6000` | Chunk size for the current profile is 12 000, not 6 000. | Expectation reads the configured size; no magic number. |
| `test_worker_result_multi_sources.py::test_attachment_world_fallback_gate` | `should_attachment_world_fallback(...) is False` | Accepted decision: `answer_source=thread_attachments` with an empty MCP result must fall back to the attachment world (otherwise a real upload is answered from an empty knowledge search). | Expectation updated to `True` for the thread-attachments world only. |

### (б) Behavioural regression — 27

| Test(s) | File:line (assertion) | Cause | Action |
|---------|-----------------------|-------|--------|
| `test_continuity_policy.py::test_short_followup_does_not_bind_identity_ask` | `tests/unit/test_continuity_policy.py` (`task_kind == "identity_question"`) | `_recover_short_followup` bound a self-contained identity question as an elliptical follow-up of the previous turn (`social_conversation`). | Preserved the `snap.raw_task != "identity_question"` exemption in `application/orchestration/continuity.py`; identity asks stay self-contained. |
| `test_followup_memory.py::test_followup_answer_overrides_false_clarification` | `tests/unit/test_followup_memory.py:232` | Continuity correctly remapped a false `clarification_needed` to `knowledge_request`, but the turn slot kept the 1-call clarification budget, so the Researcher could not run; the answer degraded to the clarify template. | `nodes.py` now calls `raise_current_turn_budget(...)` when Continuity remaps `task_kind` (not only on `expand`); the test's shared harness queues the researcher synthesis because the node runs on the shared harness. |
| `test_formatter_link_redteam.py` — 12 parameterised cases | `tests/unit/test_formatter_link_redteam.py` (`layout_shift_count == 0`, marker text) | Regression: the Formatter unioned/sanitized `source_refs` so `merged_refs` was empty; `strip_citation_markers(source_count=0)` then removed every `[n]` marker and the preview/document text diverged. | Product fix in `application/agents/formatter/parsing.py:287-292`: keep the refs the document declared and pass their count to the marker stripper; markers are preserved only when the turn really has that many sources. |
| `test_locale_repair_anchors.py` — 9 cases | `tests/unit/test_locale_repair_anchors.py` (indices `[1]`/`[2]`) | Same root cause as above: locale repair received text with citation markers stripped, so anchor checks saw empty slots. | Same product fix; no assertion weakened. |
| `test_locale_repair_reasons.py::test_a_rewrite_that_keeps_the_markers_is_accepted` | `tests/unit/test_locale_repair_reasons.py` | Same root cause. | Same product fix. |
| `test_slot_answer_relaxed.py::test_location_question_answer` | `tests/unit/test_slot_answer_relaxed.py` | The informal «Где ты живёшь?» template fell out of the nominal question list, so a location answer was no longer matched (P3 profile slots change). | `domain/memory/profile_slots.py` now includes `_LEGACY_LOCATION_ASK_RU = ("Где ты живёшь?",)` in `location_question_templates()`; the slot resolves again. |
| `test_researcher_adaptive_empty.py::test_optional_empty_degrades_to_llm` | `tests/unit/test_researcher_adaptive_empty.py:106` | P4 empty-corpus gate refused the turn even when grounding was optional, replacing the LLM answer with a template. | Product fix: optional empty degrades to the LLM answer; required empty keeps the honest refusal. Test asserts the LLM answer survives. |
| `test_researcher_adaptive_empty.py::test_optional_empty_corpus_degrades_without_clarification` | `tests/unit/test_researcher_adaptive_empty.py:139-143` | Same gate over-refused a corpus miss and attached `GROUNDING_REQUIRED_EMPTY` where `MCP_EMPTY_RESULT`/degrade was correct. | Same product fix; the turn degrades without a false clarification. |

### (в) Environment / flake — 18

| Test(s) | File:line | Cause | Action |
|---------|-----------|-------|--------|
| `test_edms_advanced_search.py` — 7 cases | transport assertions (`sed_unreachable`, `KeyError: 'path'`, `stub-employee-1` vs `e-fts`) | Import/stub contamination in the process that ran the baseline: the EDMS module was resolved twice (`TypeError: super(type, obj)` in the adapter group), so MockTransport never saw the request and the fixture ids leaked. | Re-ran in a clean process: all green. No product change. Owner: EDMS MCP adapter tests. If it recurs, add an import-isolation guard to the module. |
| `test_edms_directories.py::test_search_directory_fts_404_soft_empty` | `sed_unreachable` envelope | Same contamination. | Re-ran clean: green. Same owner. |
| `test_edms_adapter_w7_harden.py::test_transport_trips_circuit_on_repeated_5xx` | `EdmsClientError` duplicate class | Same duplicate-module import (two `EdmsClientError` types). | Re-ran clean: green. Same owner. |
| `test_hitl_notify_channels.py` — 5 cases | `_security()` → `SecurityConfig(**base)` | `SecurityConfig` is a `BaseSettings`: it read the working compose profile `env/.env`, whose `HITL_NOTIFY_WEBHOOK_URL` is a real relay, so "no external channel by default" saw `('webhook',)`. Product gate was correct. | Test made hermetic: autouse fixture clears `HITL_NOTIFY_*` and `SecurityConfig(_env_file=None, …)`; product still loads `env/.env` in real processes. |
| `test_memory_checkpointer_config.py` — 3 cases | `Settings(app=AppConfig(environment="staging"))` | Same ambient profile: the working `.env` has loopback CORS / lab EDMS URL, which the deployed fail-closed gate rightly refuses before the checkpointer rule is reached. | Module fixture pins the deploy-required keys (CORS, `EDMS_SED_BEARER_SOURCE=store`, base URL, exchange origins, TTL cap) to test values; the deploy gates are untouched. |
| `test_memory_startup_erasure_gate.py::test_deployed_environment_accepts_the_postgres_backend` | same `Settings(...)` construction | Same ambient profile. | Same module fixture. |

### (г) Old debt — 9

| Test(s) | File:line | Cause | Action |
|---------|-----------|-------|--------|
| `test_env_template_parity.py::test_env_files_contain_no_stray_keys[...]` — 9 profiles | `tests/unit/test_env_template_parity.py` | `SKILLS_DRAFT_MAX_FILES` / `SKILLS_DRAFT_MAX_FILE_BYTES` remained in every template after the skill-draft feature was removed; no settings field declares them. | Removed the two stale keys from all 9 env profiles/templates. `test_env_template_parity.py` is green; the full-canon and working-profile parity tests pass. |

---

## 3. What was not done (by contract)

- No test was deleted or skipped; no assertion was loosened for security, grounding,
  citation or value-mint.
- The only test-file changes are expectations with a written reason and hermetic env
  fixtures for two unit modules; product changes are listed above.
- `tests/unit/test_agent_n_evals.py` keeps its 11 expected-RED xfails; they are the
  audited behaviour cases, not gate failures.

---

## 4. Final counts

Authoritative final run: `uv run pytest tests/unit -q -p no:cacheprovider`
(recorded in `.tmp/unit_final2.log`; started after the golden/topic-verifier fix).

- Baseline: **74 red / 6649 passed / 1 skipped / 11 xfailed**
- Final: **0 red — 6791 passed, 1 skipped, 11 xfailed in 22:38** (two independent runs, same result)
- The 11 xfails are the expected-RED Agent-N audit cases (§3), not gate failures.

Target achieved: zero red unit tests, with every baseline failure classified in §2.

---

## 5. Golden gate (`uv run pytest tests/golden -q`)

Run after the unit fixes: **2 red → 0 red (177 passed)**. Both failures were in the
golden suite, not the unit suite, and neither was left unrecorded:

| Test | Class | Cause | Action |
|------|-------|-------|--------|
| `tests/golden/test_addressing_behaviour.py::test_a_behaviour_ask_is_composed_not_answered_with_the_fact` | (б) regression (P3 topic verifier) | `_maybe_goal_topic_honest_exit` fired on a `grounding=none` social ask: the verifier compared the goal against a draft that never carries it, exhausted the retry and replaced the composed answer with a clarify (formatter never called). | Product fix `application/orchestration/nodes.py`: one predicate `_topic_verifier_applies` (worker strategy **and** effective grounding ≠ `none`) now guards both the revision route and the honest exit. Golden green; unit N4/N7 unaffected (`grounding=required`). |
| `tests/golden/test_profile_fact_survives_turns.py::test_a_name_stated_once_is_answered_twenty_turns_later` | (а) outdated expectation (tone) | Expected «Тебя зовут …»; the Prompt Suite decision makes formal addressing the default (`locales/ru.ftl` `*[formal]` → «Вас зовут …»). | Expectation updated with the reason in a comment; the D4 seam (keyed read/write) is unchanged. |

Contract and ratchet after the fix: `tests/contract` 728 passed;
`check_invariant_ratchet.py --run` PASS.
