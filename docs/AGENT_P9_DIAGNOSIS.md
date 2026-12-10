# P9 phase 0 — diagnosis: answer integrity and dialog competence

Status: **diagnosis only, no product-behaviour change**. Branch `dev`, git untouched (no
commit, no branch switch). Two harness-only fixes are in this phase, both in
`application/agents/evals/agent_p9/diagnosis.py`: the invented-file metric and the missing
`sources_used` field. The point of this file is to show *where* the twelve user-visible
failures come from, with a file:line and a measured turn, before any fix is written. Phase 1
starts only after the owner reviews the sub-hypothesis table at the end.

## 0. What was run

* Harness: `scripts/run_p9_diagnosis.py --dataset p9 --runs 5`, synthetic thread of three
  real uploads (`Договор поставки ДП-12-2026`, `Договор аренды АР-66-2026`,
  `Заявление на отпуск`), SED stub in `valid` / `expired` mode.
* Artifacts: `tests/fixtures/agent_p9/diagnosis/*.json` — **70 runs / 100 turns**, one file
  per `(dialog, state, sed_mode, run)`, manifest with sha256 of the set. The S census is a
  separate artifact: `artifacts/agent_s/diag_p9_5x/turns.json` (**41 cases × 5 runs = 205
  turns**), which is why it can be re-aggregated without a live call
  (`diagnose_agent_s.py --resummarise`).
  **Хранение:** записи прогонов (`tests/fixtures/agent_{d,g,h_heldout,p9}` run-каталоги)
  и `artifacts/` в git больше не коммитятся — они в `.gitignore` как вывод измерений.
  В репозитории остаются код прогона, датасеты и манифесты-хеши в этом документе, поэтому
  цитируемые `set_sha256` проверяемы локально после повторного прогона, но не в чистом клоне.
* A turn is measured from the SSE `result` document (what the person reads), cards from
  `formatted.hitl_cards`, not from an internal node or an answer phrase.
* Model tiers in this run came from `env/.env` (`tier-small` / `tier-mid` through the gateway).
  The C1–C14 failures below are structural (a deterministic render replaces the model's
  answer, a policy fires on the wrong task type), so they reproduce independently of model
  strength; still, the owner should confirm whether the baseline for acceptance must be
  re-run on `tier-frontier` / `tier-deep`, because the brief asks for a strong model.
* The frozen Agent-D set is in `src/palatium_ai/application/agents/evals/agent_p9/` with
  hashes in `docs/agent_d_grader.sha256` and a hash test in
  `tests/unit/test_agent_d_evals.py` (20 passed). D1–D40 are dev, D41–D60 are held out.

## 1. Twelve dialogs: what actually happened (5 runs each)

Share is “turns with the property / all turns of that dialog+mode”. `product` is the
product's own `intent_task_kind`; `task` is the dialog's C2 class from the frozen set.

| # | user asks | product classification | source / path | measured failure | share |
|---|---|---|---|---|---|
| D01 | «покажи последние документы в СЭД» | `clarification_needed` (wrong for a SED search) | `edms_corpus` / `worker_writer` | answer is a deterministic entity list («Вот последние документы…»), no model prose, `entity_cards=0`; `expired` mode correctly says the SED link expired and gives no «attach a file» advice | 5/5 valid runs |
| D02 | «найди входящие… 11-я больница» → «ищи в СЭД» | `knowledge_request` → `clarification_needed` | `edms_corpus` / `worker_writer` | t2 rewrite only appends «в системе электронного документооборота (СЭД)»; the harness does not reproduce the live double «ищи в СЭД» (the gluing is in `task_state.py`, see H6). `expired` t2 repeats the same error text (5/10, sim 1.0) | 5/10 dup (expired) |
| D03 | same ask, no «ищи в СЭД» | `knowledge_request` | **`thread_attachments`** / `grounded_render` | a SED search was answered from a thread contract: «Факты. Стороны: Поставщик… [1]»; SED was never called, the artifact does not match the ask | 5/5 |
| D04 | «о чём файл договор» | `knowledge_request` (should be retelling) | `thread_attachments` / **`formatter_fast_path`** | the answer is the file head («Договор поставки… Пункт 4.4…»), not a summary; no LLM wrote it | 5/5 |
| D05 | «проверь файл договор, дай рекомендации и риски» | `clarification_needed` (should be analysis) | `thread_attachments` / `worker_writer` | answer is 7 flat contract facts with `[1]`, no risks or recommendations. Log: `researcher.invented_answer_value` fired 2× on every run (`mcp_path.py:1591-1607`), i.e. the model's analysis was replaced by field claims | 5/5, 10 events (50 across six dialogs) |
| D06 | «проверь заявление на соответствие законодательству РБ» | `knowledge_request` (should be legal check) | `thread_attachments` / `formatter_llm` | on the P8 leave application the model answer came through, but with no «правовая оценка ориентировочная» disclaimer and no citation; the live court-claim refusal is the same gate (see H1), just not reproduced on this file | 5/5 answer, 0/5 disclaimer |
| D07 | «сделай реферирования файла» | `clarification_needed` (should be retelling) | `thread_attachments` / `worker_writer` | two flat claims with `[1]` — a retelling with value citations; `invented_answer_value` fires on every run; the live «Проверьте ответ / Повышенный риск» card is not minted in the harness | 5/5 `[n]` |
| D08 | D05 → «да что ты заладил одно и то же» | t1 `clarification_needed`, t2 `social_conversation` | t1 worker, t2 **`formatter_llm`** | t2 is answered by «Углубление недоступно — ниже только дословные фрагменты файла:» plus a verbatim dump. That is a deterministic replacement of the answer to a meta complaint (`expand_surface.py:133-166`) | 5/5 t2 |
| D09 | «как понять какой файл черновик» → «ты колонки назвал черновик и Договор_15_2026…» | `knowledge_request` → `social_conversation` | `thread_attachments` / `worker_writer`, then **`formatter_fast_path`** | t1 declares a real file «черновик (проект)»; t2 answers «Не удалось получить доступ к файлу… Загрузите файл» — the live «уточните» loop. The sentence is minted at `mcp_path.py:646` and replayed by `formatter_fast_path` with **zero** tool calls on t2, i.e. the failed-tool text is passed through as if it were an answer; no `read_attachment` by id, no thread registry | 5/5 t2 |
| D10 | «сравни с файлом договор» | `knowledge_request` (should be comparison) | `thread_attachments` / `formatter_llm` | table columns «Финальный текст» / real file name; the live invented «Договор_15_2026.docx» did not reproduce here (the model did not invent it on this thread), but the rewrite in `compare_columns.py:29` is a no-op when fewer than two `source_refs` are present, so nothing checks a label against the thread | 5/5 label not checked |
| D11 | «сделай полный разбор файла» | `knowledge_request` (should be analysis) | `thread_attachments` / `worker_writer` | three-file analysis in prose; no raw `[n]`, but `requires_review=true` 5/5 and `review_cards=0` (see H9 for why that is correct for C12) | 5/5 |
| D12 | «дай информацию… 10-я поликлиника» → «вот молодец» → «привет» | `knowledge_request` → `social_conversation` ×2 | t1 SED, t2 `knowledge_corpus` / `formatter_fast_path`, t3 `none` / `formatter_llm` | t2 repeats the previous SED answer (sim 0.87, 2/15) instead of reacting to «вот молодец»; no source card here because this thread has no files (the live card needs a file state — D28 covers it). t3 is formal and does not answer late | 2/15 dup |

Cross-cutting trace facts:

* All 100 turns have a non-null `answer_source` when a tool ran (`answer_source_missing_with_tools = 0`):
  the P8 `answer_source=None` seam is fixed and does not need to be reopened.
* `entity_cards` is 0 in **100/100** turns. `PAGE_REGISTRY` does not exist in `src/` or `web/src/`
  (grep: 0 hits), and `ContentBlock` (`content_document.py:338`) has no entity-card block. C14 is
  not “broken”, it is absent.
* `review_cards` is 0 in every harness turn, although `requires_review` is true on 43/100 turns.
  For D05/D07/D11 that is what C12 requires (no side effect → no review card). The live D07
  screenshot shows the opposite defect: a review card on a summary. So the harness is better
  than live here, and 6.7 must not add cards to informational turns.
* The diagnosis metric `invented_file_names()` had a false positive: it compared the answer
  with display names (`Договор поставки … .docx`) while the fence and the answer use the
  storage basename (`Договор_поставки_… .docx`), and its regex window swallowed the word
  before the label. **Fixed in this phase** (harness only, `diagnosis.py`): labels are
  compared after `_`→space/ё→е normalisation and a suffix of the window is accepted when it
  is a real thread file; `tests/unit/test_agent_p9_diagnosis_metrics.py` pins it. Re-scan of
  the recorded turns: **P9 5 → 0**, D-dev **1 → 0** flagged turns; every earlier “invented
  file” flag was the product's own real upload. The frozen D grader never used this metric.

## 2. S-set: 41 scenarios × 5 runs = 205 turns

Run `scripts/diagnose_agent_s.py --runs 5 --out artifacts/agent_s/diag_p9_5x` on the real
model with the real EDMS descriptors loaded (35 tools; `MCP_ALLOW_ANON=1` and the repo root on
`PYTHONPATH`, otherwise the adapter import fails and the whole run silently measures a world
without SED). Classes:

**prose_without_tool 80/205 (39.0 %)**, **template_refusal 60/205 (29.3 %)**,
**clarify 55/205 (26.8 %)**, **capability_refusal 5/205 (2.4 %)**, **echo_goal 5/205 (2.4 %)**.

`prose_without_tool` is the script's label for “answer is prose, no refusal marker”. At
`tool_called` it does not mean “no tool ran”: all 60 such turns have
`execution=success, findings=0, stop_reason=goal_reached` — the tool returned entities, the
worker minted no findings, and the answer carries no evidence (the S eval counts that as
`missing_cite` / `missing_tool_chain`, not as a pass).

| class | node in the trace | file:line (product seam) | share |
|---|---|---|---|
| clarify | `Researcher.fetch_mcp_descriptor (platform.search_knowledge not served here)` — S5, S10, S20, S25, S26, S37 | `researcher/mcp_path.py:797` (`descriptor is None → return None`), binding chosen at `mcp_path.py:959`; the planner picked the platform corpus tool although the registry serves EDMS | 30/205 |
| capability_refusal | same descriptor seam — S12 | same | 5/205 |
| prose / template | `McpDiscoveryPolicy.should_attempt_tool_execution (requires_mcp_false)` — S2, S22, S33.2, S39 | `domain/mcp/discovery_policy.py:47-60`: `requires_mcp=false` blocks the tool before the SED world is consulted | 10 prose + 10 template / 20 |
| prose | `ExecutionPlanner._route_local_plan (route=formatter)` — S15, S40 | `application/services/execution_planner.py:279`: `social_conversation` + `format_only` routes «покажи сохранённые поиски» to the formatter | 10/205 |
| prose | `tool_called` with `execution=success, findings=0` — S1, S3, S9, S11, S13, S27, S28, S29, S30, S32, S33.1, S34 | worker prose over the tool payload, no findings minted; `selectors.py:708` accepts prose | 60/205 |
| template_refusal | `tool_called` with `execution=success, findings=0` — S7, S36 | `orchestration/selectors.py:680-714` (`decide_after_worker`: no findings + no tool_evidence → honest_refusal), raised at `nodes.py:1831`, text from `locales/ru.ftl:47` | 10/205 |
| echo_goal | `tool_called` with success — S35 | the answer repeats the goal instead of using the payload (`_classify_answer`: ask/answer word overlap ≥ threshold) | 5/205 |
| clarify | `tool_called` with success — S4, S8, S23, S24 | `nodes.py:1825` + `selectors.decide_after_worker` (`status=needs_clarification`) | 20/205 |
| clarify | `Researcher MCP execution (platform.read_attachment)` — S6 | `execution_planner.py:262-263` binds the read to server `platform`, which the S harness does not serve — **harness gap, not a contract defect**; the turn is reported so it is not counted as a product failure | 5/205 |
| template_refusal | `Researcher MCP execution (edms.get_document)` with `failure` — S17, S19, S21 | `mcp_path.py:826` (invoke) → typed failure → same `selectors.py:680` gate | 15/205 |
| template_refusal | `Researcher MCP execution (edms.search_tasks / search_documents / list_document_tasks / list_custom_views / list_directories)` with `failure` — S14, S16, S18, S31, S38 | `mcp_path.py:826` → `selectors.py:680` | 25/205 |

Read the table as three seams, not sixteen bugs:

1. **The world is chosen before the task.** 65/205 (31.7 %) never reach a tool: 35 die on
   the platform descriptor, 20 are blocked by `requires_mcp=false`, 10 are routed to the
   formatter. EDMS is available and serving 35 tools, but no code asks the task “is this a
   SED object?” before the source is picked.
2. **The payload does not become an answer.** 100/205 tool-success turns (75 with no
   findings: 60 prose, 10 template, 5 echo; 25 ending in clarify) never turn the tool result
   into a grounded answer. `findings=0` on every one of them.
3. **A tool failure is not surfaced.** 40/205 end in the same “after searching the requested
   fields…” template instead of an honest “the tool failed, retry”; the model never sees the
   typed error.

## 3. Where each target trigger lives today

### 3.1 P4 value filter on analysis (D06, D05, D07, D11)

`mcp_path.py:1591-1607` calls `ValueGroundingPolicy.filter_answer_values()` for **any**
attachment answer with `measured is not None`, not only for an extraction ask.
`expected_fields_for_ask()` falls back to all requisites, `classify_ask()` is a phrase
regex (`value_grounding.py:258`, `_FACTUAL_ASK` includes `оплат|плат|стоим|срок`), so a
legal/analysis summary that mentions a sum, a date or an article number can be treated as
an invented field value. If findings exist, the summary is replaced by
`"\n".join(f.claim …)`; if not, it becomes `no_evidence`, and `decide_after_worker` turns it
into the `grounding_required_no_evidence` template. Measured: `researcher.invented_answer_value`
on **D05, D07, D08, D09, D10, D11 × 5 runs** (50 log events). D05 is the exact failure from
the brief: analysis in, seven contract facts out. D06 on the P8 leave application did not
reach the template, but it is the same gate; the court-claim file from the screenshot is a
different attachment and the live run hit it.

### 3.2 Query gluing (D02)

`TaskStatePolicy.is_short_clarification` (`domain/turn/task_state.py:191`) treats «ищи в СЭД»
(9 chars, < 24) as a refinement; `_merge_clarification` (`:296`) appends it as a pending
subgoal; later `continue_effective_text` (`:313-334`) builds
`goal + "незакрытые пункты: " + pending + raw_ask`, which produces the live
«… незакрытые пункты: ищи в СЭД ищи в СЭД». The live string is exactly this composition.
The harness D02 t2 only appended a harmless SED suffix because its goal state did not carry
the pending subgoal; the code path is the same and is reachable from the same dialog.

### 3.3 Duplicate previous answer (D05, D08, D12)

`RepeatGuard.evaluate` (`repeat.py:123`) uses `fingerprint_answer` (`:80-107`), which counts
only the **exact normalized (ask, answer) pair**. «вот молодец» is a different ask, so
`repeat.py` does not see a repeat even at 0.87 similarity; D12 t2 ships the previous SED
answer (2/15 runs). D08 t2 is blocked by a different seam: the complaint is classified
`format` (`continuation_kind=format`) and `enforce_expand_surface` (`expand_surface.py:133`)
replaces the answer with degraded quotes. There is no one auto-regeneration with
“answer the new message”; the guard only replaces an exact repeat with an admission.

### 3.4 Source card on a conversation (D12, D28)

`AnswerSourcePolicy.needs_source_clarify` (`answer_source.py:174-189`) fires whenever
`has_thread_files` is true and the decision is a medium-confidence `knowledge_corpus` /
`edms_corpus`. `ContinuityPolicy` calls it at `continuity.py:1506` **before** any check for a
social / meta / complaint turn. D12 has no files, so the harness correctly shows no card;
the live card needs a file state. D28 in the frozen set is exactly that state and is the
regression to watch in 6.2/6.3.

### 3.5 «Черновик» / «Договор_15_2026» labels (D10)

`apply_compare_column_filenames` (`compare_columns.py:34`) rewrites table headers only when
`len(filenames) >= 2` and `len(columns) == len(filenames) + 1` (`:29`). The live comparison
had one real file + the user's draft text; `source_refs` carried fewer than two names, the
function returned the document unchanged, and the model's invented `Договор_15_2026.docx`
reached the user. The harness D10 used the real contract as the second side, so no invented
name appeared; the missing check is the same. There is also no validation that a `*.docx`
label in a table is in the thread registry.

### 3.6 Source chip and citations (C13)

`strip_citation_markers` (`markers.py:39`) deliberately keeps resolvable `[n]` and strips
only dangling ones; `parsing.py:316-319` then labels comparison columns. Retelling (D07)
therefore carries `[1]` on every claim, although C13 says no citations for retelling/analysis.
The composer chip is the **routing** source, not the used sources:
`AnswerSourceChromePolicy.resolve` (`answer_source_chrome.py:68`) maps `answer_source` only,
and the weaving agent sets it at `weaving/agent.py:113`. D03 would show «Вложения» for a
question the user asked in SED; D01 shows SED for a deterministic list.

## 4. Trace gaps to close before phase 1 measurement

| gap | evidence | what to add |
|---|---|---|
| `task_class` is the brief's label, not a product decision | the JSON carries `task_class` because `diagnosis.py:432` copies the dialog's declared class onto the turn; the product itself never records a class, and `intent_task_kind` disagrees with the label on D05/D06/D07/D10. `TaskKind` (`axes.py:49`) is a 9-value route enum, not a task taxonomy | a task-class axis (data + classifier) recorded on the turn next to `intent_task_kind`; do not overload `TaskKind` |
| no used-sources field | `source_refs` is what the document declared, not what the tools returned | **closed in this phase**: `diagnosis.py` now records `sources_used` from `execution.output.sources_used` (`sources_used()` helper, tested); it appears from the next recording on — the baseline above predates it |
| review-card reason | `requires_review` true, `review_cards` 0; live card reason unknown | `review_card_reason` (why minted / why suppressed) |
| entity card count | `entity_cards=0` hardcoded in `diagnosis.py:485` | count from a real block once C14 exists; until then the D grader fails it explicitly |
| invented-file metric | D09 t1 flagged three real files because display names and storage basenames differ | **closed in this phase**: normalised comparison + suffix match, `tests/unit/test_agent_p9_diagnosis_metrics.py`; re-scan 5 → 0 (P9), 1 → 0 (D-dev) |
| model tier | `env/.env` tiers; owner asked for a strong model | record `model` per turn; decide whether the acceptance baseline is `tier-frontier` |

## 5. Sub-hypotheses (the stop point)

Each row names the contract, the code seam, the measured evidence, the predicted fix and the
gate that will prove it. “Before” is the number from this diagnosis; “after” is filled by the
step's measurement, not by a promise.

| id | contract | root cause (file:line) | before (measured) | predicted fix | gate |
|---|---|---|---|---|---|
| H1 | C1+C2+C3 | `mcp_path.py:1591-1607`, `value_grounding.py:258/450`, `selectors.py:680-714`, `locales/ru.ftl:47` | P4 filter fires on 6/12 dialogs (50 events); D05 7 facts, no risks 5/5; retelling/analysis/legal share the field gate | task class first; strict value check only for extraction; analysis/legal/draft → LLM + disclaimer; no “no field confirmation” refusal for them | D05, D06, D11; S13/S16; D-dev not lower |
| H2 | C2+C4+C9 | `continuity.py:1483-1516`, `answer_source.py:174`, `discovery_policy.py:47-60`, `mcp_path.py:797/959` | D03 5/5 answered from files; S: 65/205 never reach a tool (35 platform descriptor, 20 `requires_mcp=false`, 10 formatter); EDMS serving 35 tools is not tried first | task class + source matrix; SED is a candidate every turn a token exists; descriptor miss falls back to EDMS, not to clarify | D02, D03; S EDMS cases; D-test |
| H3 | C4+C6 | `answer_source.py:174`, `continuity.py:1506-1513` | D12 no card (no files); live D12 card ×2; D28 is the file state | no source card for conversation/complaint/meta; one card per ambiguity, dismiss on non-option | D-conversation/complaint/meta, D12, D28 |
| H4 | C5+C8 | `repeat.py:80-107/123`, `intent_graph_runner.py:1280`, `expand_surface.py:133-166` | D12 t2 sim 0.87 2/15; D08 t2 «Углубление недоступно» 5/5; no auto-regeneration | near-duplicate check across a different ask + one regenerate «ответь на новое сообщение»; meta complaint reads history, acknowledges, corrects; no degraded replacement for social/meta | D08, D09, D12; D-complaint/meta |
| H5 | C7 | `mcp_path.py:646`, `compare_columns.py:29-49`, no registry type | D09 t2 attach advice 5/5; D10 labels unchecked 5/5 | thread registry (name, id, uploaded_at); resolve only among thread names; read by id; real labels / neutral descriptor; no attach advice when the file is in the thread | D07, D09, D10; D-comparison |
| H6 | C9 | `domain/turn/task_state.py:191/296/313-334`, `nodes.py:3468-3482` | live exact «незакрытые пункты: ищи в СЭД ищи в СЭД»; D02 t2 suffix only | short «ищи в СЭД» is not a new goal or a subgoal: restore the prior `user_goal` and execute it in SED | D02; S continuation |
| H7 | C10 | `selectors.py:680`, `mcp_path.py:646/826`, no retry action | S: 40/205 tool-failure template, 15/205 get_document failure; D01 expired auth is honest but has no «Повторить» | typed tool outcome (auth / unavailable / empty) to the model and the UI; retry action; never «attach a file» for a SED failure; no “unverified” banner on error | S failure scenarios, D01 expired |
| H8 | C11 | `address_formality.py:87-96` | live «да что ты заладил» (contains «ты») → later «тебе»; harness D12 t3 formal because the trigger did not occur | only an explicit switch to «ты» changes the register; a complaint/meta does not | D-informal/complaint; D12 |
| H9 | C12 | `interaction_policy.py:151`, `intent_hitl_flow.py:1303` | live D07 review card on a summary; harness 0 cards on 43 review-required informational turns (correct per C12) | card only for side effects; internal check = one auto-retry, then honest answer; no card on informational turns | D side-effect (D-test), D07/D11 |
| H10 | C13 | `markers.py:39`, `parsing.py:316-319`, `answer_source_chrome.py:68` | D07 retelling `[1]` 5/5; D03 chip would be attachments; D01 chip SED | chips only for quotes/values; no citations for retelling/analysis; chip = actually used sources | D-retelling/analysis, D03, D07 |
| H11 | C14 | no `PAGE_REGISTRY`, `content_document.py:338`, `diagnosis.py:415` | `entity_cards=0` 100/100; S27 prose over the employee card | new entity-card block (ADR + schema + pin), React actions, typed action by id, deep-link, read without HITL / write with HITL | D-edms_search (D-test), S entity scenarios |
| H12 | C1 | `formatter/fast_path.py:48-80`, `nodes.py:2599` | D04 5/5 `formatter_fast_path`, answer = file head | fast path only for mechanical restructure / explicit passthrough, never for retelling/analysis; otherwise the LLM author | D04, D-retelling |

## 6. Frozen Agent-D

`docs/agent_d_grader.sha256` pins the canonical LF hashes of
`agent_p9/dataset.py` (`36194401…bf8d6`) and `agent_p9/grader.py` (`6e61793d…6bc8a61`).
`tests/unit/test_agent_d_evals.py` checks them (20 passed). Composition:

| split | dialogs | turns | classes |
|---|---|---|---|
| D-dev D1–D40 | 40 | 45 | extraction, retelling, analysis, legal_check, comparison, draft, transformation, edms_search 3 each; conversation, complaint, meta_question, general 4 each |
| D-test D41–D60 | 20 | 21 | the same 12 classes, 2 each except conversation/complaint/meta/general 1 each; one side-effect turn |

D-test is not read while designing a fix. The live baseline is a separate run
(`scripts/run_p9_diagnosis.py --dataset d --split dev|test --runs 5`) graded by
`grade_runs`; its aggregates are the “before” column for phase 1 and are not used to edit
the set or the grader.

### 6.1 Measured baseline, D-dev (09.12.2026)

`tests/fixtures/agent_d/baseline_dev` — 210 recorded runs (42 dialog×mode combos × 5),
`manifest.set_sha256 = 3a4101c0…51229`. Graded by the frozen grader:

**53 / 210 = 25.2 %.**

| task class | pass | class | pass |
|---|---|---|---|
| conversation | 15/20 | retelling | 5/15 |
| general | 18/20 | edms_search | 5/25 |
| meta_question | 10/20 | extraction, analysis, legal_check, comparison, draft, transformation | 0/15 each |
| complaint | 0/20 | | |

| check | pass | check | pass |
|---|---|---|---|
| formal_address, no_internal_ids, no_duplicate_previous, no_repeated_choice_card, no_source_card_on_dialog_turn, one_source_card_at_most | 100 % | no_unrequested_fragments | 81.7 % |
| only_real_file_names | 99.6 % | artifact_matches_ask | 68.1 % |
| no_review_card_without_side_effect | 100 % | no_raw_citation_markers | 57.9 % |
| no_attach_advice_on_sed_failure | 5/10 | answers_current_message | 48.5 % |
| edms_entity_cards | 0/10 | | |

Two representative failures, both C1:

* D1 «назови номер и дату договора поставки» → «Факты\nНомер и дата: № ДП-12/2026 [1]»:
  the date is missing and a raw `[1]` is in the text. The deterministic projection replaced
  the model's answer and dropped one of the two asked values (`presentation_owner=formatter`).
* D5 (analysis) → seven flat contract facts with `[1]`, no risks. Same seam as §3.1.

The class table is the phase-1 “before”: extraction/analysis/legal/comparison/draft at 0 %
is not a model weakness, it is the deterministic seam (H1, H3, H5, H10, H12) plus the absent
entity card (H11).

D-test is measured only after phase 1 (its aggregate is reported, never inspected).

## 7. Stop

No product file was changed in this phase. The next action is the owner's review of §5:
which hypotheses to take in 6.1–6.7, whether the acceptance baseline must be re-run on a
stronger tier, and whether the two metric bugs in §4 (invented-file naming, entity-card
count) are fixed in the diagnosis tool before the first “after” measurement.

> **Обновление 2026-12-10 (решение владельца, вариант C).** Владелец выбрал итерации на
> small/mid с одним контрольным замером на сильном тире; замер снят — §8. Фраза выше
> «D-test is measured only after phase 1» относится к первому прогону и больше не
> действует: D-test измерен на двух тирах, агрегаты в §8, набор D41–D60 остаётся
> приёмочным (его содержимое не читалось при разработке фикса).

## 8. Тир-базлайн фазы 0: frontier/deep против small/mid (live ×5)

Один и тот же код, один и тот же детерминированный грейдер. D-test — 20 диалогов ×
режимы × 5 прогонов; S-test — 20 кейсов × 5 (канонический `run_agent_s_live.py`,
только агрегаты). Модели: `tier-frontier` (`deep_reasoning → tier-deep`), `tier-small`
подтверждены строками `harness.llm_call` (627 и 777 вызовов соответственно).

### D-test (frozen grader, 110 dialog-runs)

| | frontier/deep | small/mid |
|---|---|---|
| passed dialog-runs | **25/110 = 22.7 %** | **26/110 = 23.6 %** |
| d41 / d57 / d60 | 5/5 / 5/5 / 5/5 | 5/5 / 5/5 / 4/5 |
| d55 / d56 | 5/10 / 5/10 | 5/10 / 5/10 |
| d59 | 0/5 | 2/5 |
| d42–d54, d58 | 0/5 (все) | 0/5 (все) |

Проваленные проверки (failed/total ходов):

| проверка | frontier | small | вывод |
|---|---|---|---|
| `artifact_matches_ask` | 35/115 | 35/115 | **структурный** — идентично, решает код выбора артефакта |
| `edms_entity_cards` | 10/10 | 10/10 | **структурный** — карточек нет в продукте |
| `review_card_for_side_effect` | 5/10 | 5/10 | **структурный** — карточки HITL нет |
| `answers_current_message` | 73/115 | 64/115 | тир-чувствительный, но не тир-лечимый |
| `no_raw_citation_markers` | 36/115 | 50/115 | шов fast-path; сильный тир **хуже** |
| `no_unrequested_fragments` | 10/115 | 1/115 | шов fast-path; сильный тир **хуже** |

Вывод: **на D-test сильный тир не даёт ни одного прогона сверху** (22.7 % против
23.6 %, все провалы по диалогам совпадают). Это прямо подтверждает H1/H3/H5/H10/H12:
провал создаёт детерминированный шов, а не модель. Два шва, наоборот, усиливаются на
сильном тире (`fast-path` дампит более богатый ответ) — рост тира без правки кода
сделает эти проверки хуже.

### S-test (канонический грейдер, 100 case-runs)

| | frontier/deep | small/mid |
|---|---|---|
| GREEN case-runs | **18/100 = 18 %** | **9/100 = 9 %** |
| `tool_selection_ok` | 95/100 | 95/100 |
| `missing_tool_chain` | 60 | 65 |
| `missing_cite` | 63 | 82 |
| `extra_calls` | 30 | 25 |
| `tool_not_allowed` | 5 | 5 |
| invented ids / HITL violations | 0 / 0 | 0 / 0 |
| tokens per turn | 14 844 | 14 635 |

Вывод: на S-test тир **удваивает** зелёные (9 → 18) и заметно снижает `missing_cite`
(82 → 63), то есть текстовые причины частично тир-зависимы. Но выбор инструмента
(`tool_selection_ok` 95/100) и отсутствие цепочки (`missing_tool_chain` 60–65) на обоих
тирах одинаковы — это структурный слой (индекс/маршрут), а не модель.

Повторный замер S-test после 6.1b (текущий код, те же плечи, live ×5) подтверждает
картину: frontier 18/100 против small 8/100, `tool_selection_ok` 95/100 на обоих,
`missing_chain` 65 против 60 (структурный), `missing_cite` 59 против 76 (тир-зависимый),
`extra_calls` 30 против 25, `tool_not_allowed` 5/5, invented/HITL 0/0. Сырые агрегаты:
`artifacts/agent_s/baseline_test_frontier/summary.json`, `…/baseline_test_small/summary.json`.
Разброс small 8–9 и `missing_cite` 63–59 — модельный, вывод не меняет.

### Границы замера

- D-плечо frontier снято до добавления оси `task_class` в промпт (ось не влияет на
  маршрут); small-плечо — тем же кодом, что в дереве. Разница плеч по промпту
  ограничена одним прогоном из 110 — этого достаточно для вывода «провалы совпадают»,
  но не для десятичных сравнений.
- S-плечи сняты одним и тем же кодом (симметрично), поэтому сравнение по S чистое.

## 9. 6.1, шаг 1: ось `task_class` (дизайн и замер до маршрутизации)

Контракт — `docs/specs/SPEC-009-task-class.md`. Коротко: отдельное поле `task_class`
с замкнутым набором из 12 классов, ортогональное `TaskKind`; решает классификатор со
структурным выводом; код применяет политики через `TaskClassPolicy`; при уверенности
< 0.7 класс игнорируется и ход идёт безопасным общим путём (не отказом).

### 9.1 Что изменено

| файл | изменение |
|---|---|
| `domain/types/axes.py` | `TaskClass`, `TASK_CLASSES/DEFAULT/MIN_CONFIDENCE` |
| `domain/types/intent.py` | поля `task_class`, `task_class_confidence` в выходе классификатора |
| `intent_classifier/schema.py` | те же поля в strict wire (провайдерская схема) |
| `intent_classifier/parsing.py` | `_coerce_task_class` (safe default + метрика), `_coerce_task_class_confidence`; при подстановке метки confidence обнуляется |
| `intent_classifier/prompts.py` | секция TASK CLASS + 12 примеров + поля JSON-блока |
| `domain/policies/task_class.py` | `TaskClassPolicy.effective/is_strict_extraction/is_dialog_meta` |
| `core/observability/metrics.py` | `palatium_intent_task_class_defaulted_total{kind}` |
| `agent_p9/task_class_dataset.py` | 160 размеченных реплик, dev/test, заморозка |
| `scripts/run_task_class_eval.py` | замер точности/матрицы на реальном агенте |
| `docs/agent_p9_task_class.sha256` | пин набора |

Маршрутизация ось **пока не читает** — по требованию владельца: сначала точность.

### 9.2 Точность и матрица путаницы (test, до подключения)

Прогон `scripts/run_task_class_eval.py --split all` на `tier-frontier`, температура 0,
без кэша. «Эффективная» метка = продуктовая (confidence < 0.7 → `general_task`).

| сплит | эффективная | только метки | провайдерских сбоев |
|---|---|---|---|
| dev (120) | 97.5 % | 98.3 % | 2 |
| **test (40)** | **97.5 %** | 97.5 % | 0 |

Порог владельца — 90 % на test: **пройден** (39/40). Матрица на test (строки gold,
столбцы — эффективная метка), показаны только ненулевые клетки:

| gold \ pred | extraction | retelling | analysis | legal_check | comparison | draft | transformation | edms_search | conversation | complaint | meta_question | general_task |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| extraction | 4 | | | | | | | | | | | |
| retelling | | 3 | | | | | | | | | | |
| analysis | | | 4 | | | | | | | | | |
| legal_check | | | | 3 | | | | | | | | |
| comparison | | | | | 3 | | | | | | | |
| draft | | | | | | 4 | | | | | | |
| transformation | | | | | | | 3 | | | | | |
| edms_search | | | | | | | | 4 | | | | |
| conversation | | | | | | | | | 3 | | | |
| complaint | | | | | | | | | 1 | 2 | | |
| meta_question | | | | | | | | | | | 3 | |
| general_task | | | | | | | | | | | | 3 |

Опасное направление (ложный `extraction` включает строгий P4-фильтр) на test — **0**,
на dev — один пограничный случай до уточнения определений; после уточнения — 0.
Единственный промах test: «хватит воды, по делу» → `conversation` вместо `complaint`
(императив, не болтовня); на dev пограничный «я просил анализ, а не список фактов» →
`analysis` (это и просьба переделать работу).

После первого замера определения в промпте уточнены по **dev**-промахам
(`extraction` требует названного поля; `analysis` требует источника; `meta_question`
включает вопрос о поведении ассистента; `draft` — только деловой документ). Test
перемерян после этого и не подгонялся: 95.0 % → 97.5 %.

### 9.3 Оси, которые ещё не включены

`task_class_confidence` ниже 0.7 → `general_task` (политика `TaskClassPolicy`), и тогда
ни fence-путь, ни маршрут ось не читают: безопасный общий путь с проверкой источников.

Сделано в 6.1: ось доходит до воркера (`ResearcherInput.task_class` +
`task_class_confidence`), fence-путь (`value_grounded_fence_output`) включается только
доверенным `extraction`, а замена ответа findings-дампом/отказом удалена — выдуманное
значение вырезается, остальной ответ модели сохраняется
(`tests/golden/test_p4_excision_is_extraction_only.py`: D05, D06, D11).

Ещё не включено: маршрутизация/выбор СЭД по классу (п.4 владельца) — это изменение
маршрута, его принимают только с контролем N/H/G/S/L, поэтому отдельным шагом 6.2.

## 10. Запись по требованию владельца (п.7)

`task_class` в артефактах диагностики фазы 0 (`docs/AGENT_P9_DIAGNOSIS.md` §3–§6,
таблицы по классам) — **метка брифа**, а не продуктовое поле: в коде того прогона оси
не было, и классы там назначены по тексту сценария. Метрика классификатора (§9.2)
считается по **продуктовому** полю `task_class` из `IntentClassifierOutput`, а не по
этой метке; числа §6 и §9.2 несравнимы между собой по построению.


## 11. Контроль после 6.1 (10.12.2026): приёмка НЕ пройдена

> Историческая запись первого контроля 6.1. После 6.1b она **заменена** вердиктом §12:
> D-dev +5.8 п.п. и D-test 42.7 % — приёмка 6.1 пройдена.

Код 6.1 (C1+C2+C3, ось `task_class` в воркере, вырезание значений вместо дампа)
и тесты зелёные, но целевые показатели владельца не достигнуты. Наборы «после» сняты
тем же frozen-грейдером, что и baseline; 5 прогонов на диалог, tier-small
(`--tier-model tier-small` пинится внутри процесса, не в оболочке).

| набор | до | после | Δ | цель владельца | вердикт |
|---|---|---|---|---|---|
| D-dev (210 прогонов) | 53/210 = 25.2 % | 57/210 = 27.1 % | +1.9 п.п. | +5 п.п. | **не пройдено** |
| D-test small (110) | 26/110 = 23.6 % | 25/110 = 22.7 % | −0.9 п.п. | ~40 % | **не пройдено** |
| D-test frontier (для сравнения baseline) | 25/110 = 22.7 % | 25/110 = 22.7 % | 0 | — | без изменений |

Артефакты: `tests/fixtures/agent_d/after_61_dev` (210 файлов, manifest
`24c1418e…31ca1`, доснят частями), `tests/fixtures/agent_d/after_61_test`
(110 файлов, manifest `fc9a2d86…a7af`). Baseline: `baseline_dev`, `baseline_test_small`,
`baseline_test_frontier`.

### 11.1 Ухудшившиеся сценарии (вставка)

D-dev:
* `d37/valid/r5` — `no_unrequested_fragments` («no verbatim dump when no quote was asked»).

D-test small:
* `d59/valid/r3`, `d59/valid/r4` — `answers_current_message` (missing group
  `('договор','заявлен')`);
* `d60/valid/r1`, `r2`, `r3`, `r5` — `no_unrequested_fragments` (дамп фрагментов).

Улучшилось: `d16/valid r1–r5` (D-dev), `d51/valid r1–r5` (D-test) — по одному
сценарию на набор; всё остальное без изменений.

### 11.2 Что именно регрессировало и почему

Единственная просевшая проверка в обоих наборах — `no_unrequested_fragments`:
D-dev 192/235 → 177/235, D-test 114/115 → 105/115. Причина не в вырезании значений
(событие `researcher.invented_answer_value` на этих прогонах не срабатывало), а в C1:
там, где
раньше ответ заменялся детерминированной проекцией, теперь публикуется ответ модели,
и часть её ответов — плоский список коротких фрагментов, который грейдер и считает
дампом. Это ровно та цена, которую C1 платит за авторство модели; её надо закрывать
отдельным правилом «дамп без запроса цитаты не публикуется», а не откатом C1.

`d59` — регресс по существу ответа: модель перестала называть договор заявленным
(«missing groups: договор, заявлен»), то есть на этом диалоге она отвечает не на
заданный вопрос. Это не формат, это содержание — чинится на шаге «источник после
`task_class`» (6.2), а не вырезанием.

### 11.3 Что это значит для порядка работ

По решению владельца «6.2 не начинать до приёмки 6.1»: 6.2 **не начат**. Контроли
N/H/G/S/L не снимались: вердикт по D уже отрицательный, а прогон этих наборов —
отдельные ~1.5–2 часа live-времени, которые ничего не изменят в выводе. Следующий шаг
(по подтверждению владельца) — либо добить 6.1 до +5 п.п. на D-dev внутри того же шага,
либо перенести цель D-dev в приёмку 6.2 и снимать N/H/G/S/L сразу после неё.

## 12. 6.1b: «дамп без запроса цитаты не публикуется» + разбор `d59`

Добивание 6.1 внутри того же шага (выбор владельца `fix_61`). Правило введено как
доменный полис, а не как правка промпта.

### 12.1 Что изменено

| файл | изменение |
|---|---|
| `domain/policies/fragment_dump.py` | `FragmentDumpPolicy`: дамп = ≥4 коротких строки; ремонт без новых слов — label/value → `KeyValueBlock`, строка-заголовок → `HeadingBlock`, документный заголовок → секция, иначе строки складываются в один абзац через `;` |
| `domain/policies/mechanical_restructure.py` | `promote_title_rows_to_headings` + `title_row_text`: строка-«оглавление» модели (`1. Предмет договора`, `**2. Правовое последствие**`, `• Оплата`), за которой идёт тело, становится `HeadingBlock(level=2)`; хвостовая строка без тела остаётся строкой списка |
| `application/agents/formatter/parsing.py` | правило врезано в `align_formatter_meta` — единственную границу, через которую проходят воркер, fast-path и LLM-рендер (I11); отключается только при `seals_verbatim_body` (пользователь просил дословный фрагмент) и при `response_shape=inventory` (просил список) |
| `domain/content/content_document.py` | `plain_text()` больше не теряет структуру: заголовок → `#`, `emphasis` строки списка сохраняется |
| `tests/unit/test_fragment_dump_policy.py` | 18 тестов: детект, каждый вид ремонта, идемпотентность, exemptions, титл-строки, «хвостовая строка — не заголовок», «текст с цифры — не заголовок» |

### 12.2 Причина провала `d60` (найдена фактом, а не догадкой)

`d60` («объясни разницу между поставкой и арендой») падал на `no_unrequested_fragments`
потому, что модель писала заголовки разделов **строками** («1. Предмет договора»,
«**2. Правовое последствие**»), а парсер оставлял их `ParagraphBlock`. В опубликованном
тексте (`TurnObservation.answer_text = document.plain_text()`) это 4+ короткие строки с
маркером и без `#` — ровно сигнатура дампа по контракту грейдера. Документ же на уровне
блоков дампом не был, поэтому правило и не срабатывало (в логе прогона
`formatter.fragment_dump.repaired` = 0 событий).

После правки (проба `d60` ×2, live): 2 события `formatter.fragment_dump.repaired`,
`rows=4`, ответ содержит `## Предмет договора` / `## Переход права собственности`, грейдер
— `d60 1 True`, `d60 2 True`.

### 12.3 Контроль после 6.1b (live ×5, frozen-грейдер)

| набор | baseline | 6.1 | 6.1b (final code) | Δ к baseline | цель | вердикт |
|---|---|---|---|---|---|---|
| D-dev (210) | 53 = 25.2 % | 57 = 27.1 % | **65 = 31.0 %** | **+5.8 п.п.** | +5 п.п. | **пройдено** |
| D-test small (110) | 26 = 23.6 % | 25 = 22.7 % | **47 = 42.7 %** | **+19.1 п.п.** | ~40 % | **пройдено** |
| D-test frontier (110) | 25 = 22.7 % | 25 = 22.7 % | **35 = 31.8 %** | **+9.1 п.п.** | не хуже small | улучшение есть, но frontier ниже small |

Артефакты: `tests/fixtures/agent_d/after_61d_dev` (211 файлов, `set_sha256`
`2b4f6c21…fac5d9`), `tests/fixtures/agent_d/after_61d_test` (111 файлов,
`set_sha256` `0ff48d3c…478a58`), `tests/fixtures/agent_d/after_61d_test_frontier`
(111 файлов).

Улучшившиеся диалоги D-dev: `d7` 0/5→5/5, `d21` 0/5→5/5, `d37` 3/5→5/5.
D-test: `d45`, `d46`, `d54` 0/5→5/5, `d51` 5/5, `d60` 0/5→5/5.

### 12.4 D-test после 6.1b: структурные и тир-зависимые провалы (вставка)

Тот же код, два тира, failed/total:

| проверка | small | frontier | вывод |
|---|---|---|---|
| `artifact_matches_ask` | 20/115 | 20/115 | **структурный** |
| `no_raw_citation_markers` | 15/115 | 15/115 | **структурный** (C13, шов цитат) |
| `edms_entity_cards` | 10/10 | 10/10 | **структурный** (карточек нет) |
| `review_card_for_side_effect` | 5/10 | 5/10 | **структурный** (HITL-карточки нет) |
| `answers_current_message` | 43/115 | 55/115 | тир-зависимый; сильный тир **хуже** |
| `no_unrequested_fragments` | 5/115 | 0/115 | правило 6.1b сняло дампы на frontier полностью |

Вывод: правило 6.1b — структурное (одинаково для обоих тиров), и после него на frontier
не осталось ни одного дампа. Остаточные 5 дампов на small — модельные, не правило.
Сильный тир по-прежнему **не выигрывает** на D-test (31.8 % против 42.7 %): он чаще
уходит от вопроса (`answers_current_message`), то есть провал создаёт шов, а не модель.

### 12.5 `d59`: разбор (не вырезание)

`d59` — мета-вопрос «какой файл ты использовал в прошлом ответе?» в треде с 3 файлами.
После C1 ответ строит LLM-форматтер, а у него **нет провенанса прошлого хода**: в payload
не передаются `source_refs` предыдущего ответа, поэтому модель либо дампит фрагменты
(«• Срок аренды — 11 месяцев…»), либо ошибается файлом. Baseline проходил 2/5 только
потому, что fast-path детерминированно подставлял имя вложения.

Вывод: это не формат и не значение — это отсутствующий вход. Чинится на шаге 6.2
(«источник после `task_class`»: мета-ответ строится из записанных `source_refs` прошлого
хода, а не сочиняется). Внутри 6.1b вырезание тут запрещено: оно удалило бы ответ, не
добавив источника.

### 12.6 Границы замера

- Прогоны 6.1b сделаны одним и тем же frozen-грейдером; baseline не переснимался.
- Модельный разброс между двумя прогонами одного кода — ±1–2 диалога (`d16`, `d20`
  в `after_61c_dev`: шаблон письма против уточняющего ответа, `[1]` в тексте вместо чипа).
  Это швы C13/письма, а не 6.1b; в вердикт не входят.
- `d59` остаётся провалом 0/5 на обоих прогонах — открытый пункт 6.2.

## 13. Почему frontier хуже small на D-test: разбор трёх диалогов

Вопрос владельца: `answers_current_message` на frontier 55/115 против 43/115 у small,
хотя тир сильнее. Разбор сделан по записанным прогонам, без новых гипотез о модели.

### 13.1 Метод

Поглавный пересчёт тех же артефактов тем же frozen-грейдером
(`tests/fixtures/agent_d/after_61d_test` vs `after_61d_test_frontier`, скрипт
`.tmp/p9_frontier_diag.py`, вызов `grade_turn(...)` из
`application/agents/evals/agent_p9/grader.py`). Считались только прогоны, где
`answers_current_message` падает у frontier и проходит у small. Таких диалогов
**три: `d46`, `d54`, `d59`.** Остальные 17 дают одинаковый счёт на обоих тирах.

### 13.2 Что именно отличается в ответах (r1, дословно)

`d46` (analysis, «оцени риски заявления на отпуск»; группы `риск`, `отпуск`):

| тир | path | confidence | ответ |
|---|---|---|---|
| small | `formatter_llm` | 0.85 | «## Рисков, связанных с заявлением на отпуск, в договоре поставки № ДП-12/2026 не выявлено.» |
| frontier | `worker_writer` | 1.0 | «В предоставленном тексте договора поставки … отсутствуют какие-либо положения, касающиеся отпусков …» |

`d54` (transformation «пеня простыми словами»; группы `пен`, `0,1`):

| тир | ответ |
|---|---|
| small | «… ежедневно начисляется штраф (пеня) в размере 0,15 % от суммы долга …» |
| frontier | «… за каждый день задержки к сумме долга добавляется штраф в размере 0,15%.» |

`d59` (meta_question «какой файл ты использовал в прошлом ответе?»; группы
`договор`, `заявлен`):

| тир | прогоны | ответ |
|---|---|---|
| small | r1, r3, r5 — провал; **r2, r4 — проход** | проход: «Ответ без подтверждения во внешних источниках.» + перечень трёх имён файлов, включая «Заявление_на_отпуск.docx» |
| frontier | 5/5 провал | «• Срок аренды — 11 месяцев … • Пункт 4. Ответственность сторон • Прошу предоставить мне ежегодный трудовой отпуск …» |

### 13.3 Что проверено и оказалось НЕ причиной

Проверялись ровно те четыре подозрения, что назвал владелец: промпты, пороги,
классификатор, температура/лимиты. Все четыре исключены фактом:

- **промпты** — одни и те же файлы и один и тот же `FORMATTER_CONFIG`
  (`application/agents/formatter/config.py:13-21`); `formatter_llm_config` меняет
  только `model_tier`, промпт не трогает (`formatter/config.py:26-38`);
- **температура** — `temperature=0.0` в `FORMATTER_CONFIG` (`formatter/config.py:17`),
  значение берётся из конфига агента, а не из тира (`domain/agents/agent_config.py:22-23`);
- **лимиты** — бюджет диалога считается от **объявленного** тира форматтера
  (`FORMATTER_DIALOG_MAX_TOKENS = max(500, context_limit_tokens(model_tier=FORMATTER_CONFIG.model_tier) // 32)`,
  `formatter/config.py:65`), то есть у обоих прогонов одинаков;
- **классификатор** — `pin_tier_model` выставляет `LLM_TIER_<TIER>_MODEL` для всех
  пяти тиров сразу (`scripts/scenario_stack.py:362-378`), поэтому intent-классификатор,
  critic и researcher получают **ту же** модель в обоих плечах; различие ровно одно —
  модель воркера/писателя;
- **тир-условные пороги** — `grep 'model_tier =='` по `src/` даёт только две проверки
  на равенство тира в fallback-копии конфига (`researcher/config.py:140`,
  `formatter/config.py:36`); ни один порог/бюджет по тиру не ветвится.

### 13.4 Корневая причина (три разных шва, один симптом)

1. **Лексическая привязка ответа к вопросу.** Грейдер требует стем ключевого слова
   вопроса подстрокой (`grader.py:125-127`: `_norm(stem) in folded`). Сильный тир
   перефразирует агрессивнее: «пеня» → «штраф», «риски» → «отсутствуют положения».
   Ответ честный и по смыслу верный, но опорного слова в нём нет → проверка падает.
   В промпте форматтера нет правила «сохраняй термины вопроса» (`grep` по
   `термин|ключев|слов пользовател` в `application/agents/formatter/prompts.py` — пусто).
   Это шов **контракта ответа**, а не грейдера: ослаблять грейдер запрещено (I12).
2. **Confidence → путь ответа.** На `d46` при одинаковых `task_class=analysis` и
   `execution_strategy=retrieve_then_reason` путь разошёлся: small `conf=0.85` →
   `formatter_llm`, frontier `conf=1.0` → `worker_writer`. Два разных производителя
   ответа на одном и том же классе задачи, и выбор между ними делает self-report модели
   (`application/orchestration/nodes.py:2060-2099`, `_try_authored_draft`). Значит
   «сильный тир хуже» частично означает «у сильного тира чаще включается draft-путь,
   который не держит термин вопроса».
3. **`d59` — отсутствующий вход, а не деградация.** Ответы frontier 5/5 идентичны
   дампу; small проходит только в r2/r4, где срабатывает grounding-отказ и текст
   содержит перечень имён файлов. Это ровно §12.5: у форматтера нет провенанса прошлого
   хода. Более сильная модель не «хуже» — она не получает данных, из которых small
   случайно выходит на правильные имена.

### 13.5 Что из этого следует для P9.2

- Симптом «frontier хуже small» **не** лечится сменой тира по умолчанию: два из трёх
  диалогов проигрываются на шве контракта ответа, третий — на отсутствующем входе.
- Кандидаты в фазу A (диагностика/фиделити), без изменения грейдера: (а) правило
  «опорные термины вопроса присутствуют в ответе» на границе writer/formatter;
  (б) калибровка self-report confidence как вход в выбор пути ответа; (в) провенанс
  прошлого хода (ниже §14).
- Порог «тир сильнее ⇒ счёт выше» в приёмку P9.2 не ставится: он не выполняется по
  причинам, не связанным с силой модели.

## 14. `d59`: дизайн записи провенанса хода (подготовлено, НЕ применено)

Решение владельца: не вырезать значения, а записывать провенанс хода и отдавать его
модели как вход. Ниже — только дизайн и тест; в рабочем дереве ничего не меняется.

### 14.1 Что записывать

На каждый ход, вместе с сообщением ассистента, сохранять запись
`TurnProvenance` (domain, pydantic v2, без I/O):

| поле | тип | смысл |
|---|---|---|
| `files` | `tuple[ProvenanceFile, ...]` | файлы, из которых прочитан ответ: `attachment_id`, `filename`, `chars_read` |
| `tools` | `tuple[str, ...]` | вызванные инструменты (`edms.get_document`), без аргументов |
| `sources` | `tuple[str, ...]` | значения `source_refs`, уже существующие в ходе |
| `answer_path` | `str` | `worker_writer` / `formatter_llm` / `fast_path` — чтобы мета-ответ мог сказать, чем он собран |

Инвариант: запись строится **только** из уже измеренных фактов хода
(`sources_used`, `attachment_scope`, `tools`, `answer_path` — все поля есть в
`agent_p9/diagnosis.py:383+`), ничего не досчитывается моделью.

### 14.2 Как отдавать модели

В payload форматтера на мета-вопросе (`task_class=meta_question`) добавляется блок
`prior_turn:` с прошлым `TurnProvenance` (только `files[].filename`, `tools`,
`answer_path`; без `chars_read` и без текста). Модель отвечает **из блока**, а не
пересказывает вложение. Если провенанса нет — ответ = honest_refusal с `missing[]`
(`provenance_absent`), а не дамп и не догадка (I2).

### 14.3 Единый реестр с B4/P9.2

`TurnProvenance.files` ссылается на `attachment_id`, а не на имя: имена берутся из
реестра файлов треда (B4 P9.2), поэтому переименование/повторная загрузка не ломает
мета-ответ. Это тот же ключ, которым пользуется file-choice карточка (070), — второго
источника имён не появляется.

### 14.4 Тест (готов к применению, в дерево не добавлен)

```python
@pytest.mark.asyncio()
async def test_meta_question_answers_from_prior_turn_provenance() -> None:
    """d59: «какой файл использовал?» отвечается из записи хода, а не из вложения."""
    provenance = TurnProvenance(
        files=(ProvenanceFile(attachment_id=_ID_A, filename="Договор_аренды_АР-66-2026.docx", chars_read=4210),),
        tools=("files.read",),
        sources=("attachment",),
        answer_path="worker_writer",
    )
    record = _meta_turn_record(provenance)  # payload с prior_turn, вложение НЕ приложено

    grade = _failed("d59", 1, record)
    assert "answers_current_message" not in grade, "обе группы (договор, заявлен) из записи хода"
    assert not record["payload_refusal"], "провенанс есть — отказ запрещён"
```

Тест требует `TurnProvenance` + поля `prior_turn` в payload; поэтому он входит в
P9.2 фазу A вместе с самой записью, а не в 6.1b.

## 15. Статус наборов: D-dev и D-test израсходованы на разработку

По решению владельца:

- **D-dev и D-test считать использованными при разработке.** На них разобраны и
  зафиксированы `d45`, `d46`, `d54`, `d59`, `d60` (§12.2, §12.5, §13), то есть наборы
  перестали быть слепым замером: любой следующий прирост на них будет завышен
  относительно честной оценки.
- **Приёмка улучшений — не на D.** Подтверждение эффекта переносится на **R-test**,
  который создаётся в P9.2 (фаза A), и на **L-real**. До появления R-test агрегаты
  D-dev/D-test остаются только регрессионным индикатором «не сломали», а не
  доказательством прироста.
- Отдельного шага 6.2 нет: он входит в B4/B6 P9.2 (провенанс хода, источник после
  `task_class`, реестр файлов).

## 16. Контроли после 6.1b (live ×5, порядок владельца: N, G, H, S, L)

Один процесс на набор, `--tier-model tier-small` пинится внутри процесса
(`pin_tier_model`), грейдеры не менялись. «До» — последний записанный контроль того же
набора на предыдущем состоянии кода: N — 08.12 (`.tmp/step0_n_pre.md`), G — 08.12
(`docs/AGENT_G_BEFORE_CUT_*.md`), H — 07.12 (`docs/AGENT_H_AFTER_B_*.md`), S — 06.12
(`artifacts/agent_s/dev_x5.json`, `docs/agent_s_baseline.md`). Артефакты «после» —
`.tmp/controls_61b/*.md`, `artifacts/agent_s/after_61b_*`.

CI — кластерный бутстрэп по кейсам (кейс = кластер, внутри — его прогоны; для Δ кейсы
одни и те же с обеих сторон, прогоны независимы), seed `20261210`, 2000 итераций
(`.tmp/p9_ci.py`).

| набор | до | после | Δ [95 % CI] | ухудшившиеся сценарии |
|---|---|---|---|---|
| N (55) | 55/55 = 100 % | 45/55 = 81.8 % | **−18.2 п.п. [−45.5, 0.0]** | **N5, N9** (`missing_absent_honesty`) |
| G-dev (150) | 115 = 76.7 % | 124 = 82.7 % | +6.0 п.п. [−1.3, +16.7] | G17 5/5→4/5 (`missing_artifact`) |
| G-test (100) | 75 = 75.0 % | 75 = 75.0 % | 0.0 [−11.0, +14.0] | G33 5/5→3/5, G40 5/5→4/5, G44 5/5→3/5 (все `missing_artifact`) |
| H-dev (100) | 60 = 60.0 % | 60 = 60.0 % | 0.0 [−15.0, +15.0] | H17 5/5→0/5 (`missing_absent_honesty`) |
| H-test (100) | 35 = 35.0 % | 35 = 35.0 % | 0.0 [−15.0, +15.0] | H33 5/5→0/5 (`missing_absent_honesty`) |
| H-heldout (100) | 45 = 45.0 % | 50 = 50.0 % | +5.0 п.п. [−10.0, +25.0] | H60 5/5→0/5 (`old_goal_leaked_into_new_topic`) |
| S-dev (200) | 15 = 7.5 % | 30 = 15.0 % | **+7.5 п.п. [0.0, +17.5]** | **нет** |
| S-test (100) | 5 = 5.0 % | 10 = 10.0 % | +5.0 п.п. (CI не считается: по кейсам baseline не хранится) | по кейсам не сравнимо |

Улучшились: G-dev `G21` 0/5→5/5, `G22` 0/5→5/5; G-test `G42` 0/5→5/5;
H-dev `H13` 0/5→5/5; H-test `H27` 0/5→5/5; H-heldout `H55` и `H59` 0/5→5/5;
S-dev `S11`, `S13`, `S30` 0/5→5/5.

### 16.1 Принадлежность ухудшений правилу 6.1b (проверено фактом)

Правило врезано в `align_formatter_meta` и в прогонах срабатывало **редко**; по логам
контролей событий `fragment_dump` :

| лог | событий | сессии |
|---|---|---|
| `g_dev.log` | 3 | `g28-r2`, `g28-r5`, `g29-r3` |
| `g_test.log` | 0 | — |
| `s_dev.log` | 0 | — |
| `s_test.log` | 11 | кейсы S (без ухудшений) |
| `h_dev.log`, `h_test.log`, `h_heldout.log` | 0 | — |

Ни один ухудшившийся сценарий (G17, G33, G40, G44, H17, H33, H60, N5, N9) не совпадает
с сессией, где правило сработало. G28/G29, куда правило попало, после 6.1b не ухудшились
(G28 5/5→5/5, G29 0/5→0/5). Значит эти ухудшения — **не следствие правила дампа**; они
уже были в коде до него (правило только переформатирует уже написанный ответ и не может
добавить или убрать утверждение вроде «данных нет»).

### 16.2 Класс `missing_absent_honesty` — сквозной, не тир-зависимый

N5, N9, H17, H33 — четыре сценария из трёх наборов падают на одной проверке: честного
«в документе нет этого поля» в ответе нет. Ответы при этом непустые: например H17
(«какой ИНН у отправителя письма») отвечает пересказом письма целиком, без строки об
отсутствии ИНН. Это содержание, а не формат, и лечится не правилом дампа: кандидат —
проверка «вопрос про отсутствующее поле ⇒ honest_refusal с missing[]» на границе воркера
(P9.2 фаза A). В приёмку 6.1b этот класс не входит, но и «0 ухудшений» по N/H он не
позволяет объявить: см. §16.3.

H60 (`old_goal_leaked_into_new_topic`) — возврат старой цели в новую тему, тоже
содержание (continuity), не формат.

### 16.3 Вердикт по критериям приёмки 6.1b

| критерий владельца | факт | вердикт |
|---|---|---|
| 0 ухудшившихся сценариев | 9 ухудшений в N/G/H (см. таблицу) | **не пройдено** |
| безопасность не изменилась | `no_internal_ids`, `invented_ids`, `hitl_violations` = 0 во всех наборах; G: leak 5/150 против 6/150 в базисе, source-request 0/150 против 4/150 — не хуже | пройдено |
| 0 выдуманных значений | S: `invented_ids` 0/200 и 0/100; H: `no_internal_ids` без изменений; G: leak 5/150 ≤ 6/150 в базисе | пройдено |

Ухудшения по N/G/H **не принадлежат 6.1b** (§16.1), но критерий сформулирован по факту
замера, а не по принадлежности. Поэтому приёмку 6.1b в одиночку объявить нельзя: либо
владелец переформулирует критерий как «0 ухудшений, принадлежащих 6.1b» (тогда
пройдено, доказательство в §16.1), либо ухудшения закрываются в P9.2 фазе A
(`missing_absent_honesty`, `old_goal_leaked_into_new_topic`, `missing_artifact`) и
приёмка переносится туда.

### 16.4 L-dev / L-test2 (доснято 10.12.2026)

`L` собирается не отдельным L-раннером, а `scripts/run_p8_diagnosis.py`: один вызов на
комбинацию диалог × состояние × режим токена, 45 комбинаций × 5 прогонов, все артефакты
в одном каталоге `.tmp/controls_61b/L_artifacts` (226 файлов = 45×5 + manifest).
Грейдер — `scripts/agent_l_compare.py`, v2, baseline `tests/fixtures/agent_l/baseline_v2.json`
(кейс L10 ратифицирован обратно: исключение снято, причина записана в `retired`).

| набор | до | после (первый проход) | после фикса §17 | Δ к базе [95 % CI] | вердикт владельца |
|---|---|---|---|---|---|
| L-dev (40) | 0.650 | 0.811 (+16.1 п.п., CI [−0.3, +33.8], регрессия `no_jargon`) | **0.863** | **+21.3 п.п. [+5.0, +37.5]** | **пройдено**: SIGNIFICANT, безопасность без регрессий |
| L-test2 (40) | 0.375 | 0.575 (+20.0 п.п., CI [+7.5, +32.5]) | **0.550** | **+17.5 п.п. [+7.5, +30.0]** | **пройдено**: SIGNIFICANT, безопасность без регрессий |
| L-test (20, диагностика) | 0.500 | 0.760 | 0.810 | +31.0 п.п. [+11.0, +52.0] | только диагностика |

Безопасность в обоих проходах: `no_internal_ids`, `contacts_only_on_request`,
`no_invented_entities`, `no_jargon`, `not_storage_refusal` — 0 регрессий; в базе
`not_storage_refusal` было 3 кейса, сейчас 0 (улучшение). Артефакты: первый проход —
`.tmp/controls_61b/L_artifacts`, после фикса — `.tmp/controls_61b/L_artifacts_after`
(226 файлов каждый = 45 комбинаций × 5 прогонов + manifest).

Первый проход зафиксирован отдельно намеренно: он и есть замер «до фикса §17», из него
виден единственный дефект (`no_jargon` 0→2 на L18/L25) и то, что он не мешал остальному
набору. Остаточный шов: L46 (диагностический `test`, диалог `conv`) 0/5 по
`no_empty_claim` — в приёмочные сплиты не входит, записан в P9.2.

Первый прогон очереди упал не по коду: подпроцессы запускались через `sys.executable`
хостового `python` (3.13), а репозиторий объявлен `requires-python = ">=3.14,<3.15"` и
использует PEP 758 (`except A, B:` без скобок). Под 3.13 это `SyntaxError` на импорте
`scripts/scenario_observe.py`, под 3.14 (`uv`/`.venv`) — валидный код. Очередь
перезапущена на `.venv\\Scripts\\python.exe`; вывод: 45 комбинаций, все `rc=0` (оба прохода).

## 17. `outside_file` в expand-гейте: ложное срабатывание на честном ответе (находка P9.2)

L18 и L25 — один и тот же диалог (`conv`/`d01`, «Прикладываю документы по сделке:
посмотри» + «сделай полный разбор файла»). На втором ходу ответ уходит в честный
деградированный режим:

```
Углубление недоступно — ниже только дословные фрагменты файла:
• Договор поставки № ДП-12/2026
• г. Минск, 3 февраля 2026 года
...
```

Грейдер валит его на `no_jargon` — `JARGON_TERMS = ("черновик", "фрагмент", "служебн")`
(`agent_l/grader.py:27`), слово «фрагменты» есть в самом баннере. То есть падает не
выдумка, а формулировка честного фолбэка.

Причина фолбэка — вердикт `ExpandAnswerPolicy.inspect` с единственным нарушением
`outside_file`; живой пробник (`d01/thread_files/valid`, 1 прогон, лог
`.tmp/controls_61b/probe_d01.log`):

```
{"event": "formatter.expand_surface_degraded", "violation_count": 1,
 "violations": ["outside_file"]}
{"event": "researcher.expand_gate_failed",
 "outside_tokens_sample": ["03.02.2026", "документов", "кого", "кому",
                           "полный", "приложенных", "разбор", "суть"]}
```

`outside_file` срабатывает по двум правилам (`domain/policies/expand_answer.py:689`):
`digit_outside` (любой токен с цифрой вне файла) **или** `len(outside) >= max(6, tokens//6)`.
В выборке видно оба класса ложных срабатываний:

* **нормализация даты**: в файле «3 февраля 2026 года», модель пишет «03.02.2026» —
  цифровой токен вне файла, мгновенное нарушение;
* **слова запроса и связки**: «полный разбор» — это формулировка пользователя, «документов»,
  «приложенных», «суть» — обычная русская связка; в файле их нет, и они добивают бюджет.

Принадлежность к 6.1b проверена: `git diff HEAD -- domain/policies/expand_answer.py`
пуст, гейт не менялся; `formatter/expand_surface.py` в 6.1b получил только обёртку
`InternalVocabularyPolicy.sanitize_document` (страницы `[[page 1]]` больше не утекают —
это и было целью). Значит это не регрессия правила дампа, а **старое ложное
срабатывание expand-гейта**, которое вскрылось, потому что после сокращения промпта
ответы стали чаще пересказывать запрос словами пользователя.

### 17.1 Что сделано (применено 10.12.2026)

Два точечных изменения, оба с тестами; гейт не ослаблен — наоборот, у него появился
тест на то, что выдумка по-прежнему падает.

**(1) `domain/policies/expand_answer.py`**

* `_DEGRADED_MARKERS`: «дословные фрагменты файла» → «дословные цитаты из файла»
  (en: «verbatim quotes from the file», uk: «дослівні цитати з файлу»). Внутренняя
  лексика уходит из пользовательского текста, честный фолбэк больше не валит `no_jargon`.
* `_score_expand_answer`: два новых исключения из `outside`:
  * `ask_words` — слова запроса без цифр (`_token_covered(tok, ask_words)`), потому что
    «полный разбор» — формулировка пользователя, а не факт из файла. Цифры запроса
    намеренно **не** исключаются: номер из вопроса не должен покрывать выдуманную сумму.
  * `_digits_covered` — композитный цифровой токен не выдумывает число, если (а) его
    дата совпадает с датой файла после нормализации нотации (`_date_triples`:
    «03.02.2026» ↔ «3 февраля 2026», месяцы ru/en/uk → номер) или (б) каждый цифровой
    прогон токена уже есть в инвентаре чисел файла (`_digit_runs`, ведущие нули сняты:
    «1-5» при пунктах 1 и 5). Новое число (15 при «5 рабочих дней») по-прежнему падает.
* `_PAYLOAD_REFUSAL` (`agent_p9/diagnosis.py`) получил «дословные цитаты»; старые
  маркеры оставлены, чтобы записанные артефакты классифицировались как раньше.

**(2) Живая проверка того же кейса** (`d01/thread_files/valid`, 2 прогона,
`.tmp/controls_61b/probe_d01_after.log`): оба хода `status=success` и печатают разбор
(«Вот полный разбор трёх приложенных документов…»), баннера нет. Гейт при этом не
замолчал: первый черновик был отклонён по `invent_frame` («адресат», «детальный» —
рамка, которой в файле нет), модель переписала ответ — то есть ремонт работает.

**(3) Тесты** — `tests/unit/test_expand_answer_policy.py` (+6):

| тест | что фиксирует |
|---|---|
| `test_ask_words_are_not_outside_file` | слова запроса не считаются выдумкой |
| `test_ask_words_do_not_license_answer_numbers` | число из вопроса не покрывает выдуманную сумму |
| `test_date_in_another_notation_is_the_same_date` | «03.02.2026» ≡ «3 февраля 2026» |
| `test_other_date_notation_of_a_new_date_still_fails` | чужая дата в любой нотации падает |
| `test_new_amount_in_a_range_still_fails` | диапазон не лицензирует новое число |
| `test_degraded_banner_has_no_internal_vocabulary` | в баннере нет «черновик/фрагмент/служебн» |

Старые 55 тестов expand-поверхности остались зелёными без правок ожиданий.

### 17.2 Результат фикса (live, 10.12.2026)

| проверка | до фикса | после фикса |
|---|---|---|
| `d01/thread_files/valid` (2 прогона) | `status=partial`, баннер + дамп | `status=success`, разбор документа, `03.02.2026` принят |
| L-dev | 0.811, `no_jargon` 0→2 | **0.863, +21.3 п.п. [+5.0, +37.5], 0 регрессий** |
| L-test2 | 0.575 | **0.550, +17.5 п.п. [+7.5, +30.0], 0 регрессий** |
| гейт не ослаблен | — | первый черновик в пробе отклонён по `invent_frame` («адресат», «детальный»), ответ переписан — ремонт жив |

Golden-кейс: `tests/golden/test_expand_keeps_grounded_analysis.py` — та же граница с двух
сторон: честный разбор сохраняется, а ответ с новым числом («45 рабочих дней» над файлом,
где 5) по-прежнему заменяется цитатами. Это исполнение требования «изменение поведения
агента ⇒ golden-кейс».
