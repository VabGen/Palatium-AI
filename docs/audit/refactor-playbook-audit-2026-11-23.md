# Refactoring playbook audit — 2026-11-23

Read-only verification of `CURSOR_REFACTOR_PLAYBOOK.md` against `dev` @ `e984631`
(760 Python files under `src/`, `requires-python = ">=3.14,<3.15"`).

The playbook was drafted against an older tree. Below every item is marked with the
status it actually has **today**, with the file and line that proves it. Nothing here
is a target: an item marked `WRONG` must not be implemented as written.

Statuses:

- `CONFIRMED` — the defect exists exactly as described.
- `PARTIAL` — the defect exists, but the described cause or fix is incomplete.
- `DONE` — already implemented in the repo; re-doing it would be churn.
- `WRONG` — the premise is false for this tree; the task must be dropped or rewritten.

## How this audit was produced

`grep`/read of the named symbols, their callers and their tests; every line reference
below was read, not inferred from the playbook. Where a path in the playbook does not
exist, the real path is given instead.

## Phase 0 — security and data loss

| ID | Status | Evidence |
|---|---|---|
| S-01 audit DSN leak | `CONFIRMED` | `scripts/audit_harness.py:60` literal `postgresql://postgres:1234@127.0.0.1:5434/postgres`; `:591` puts `dsn={dsn}` into `Source.detail`; `read_redis` `:567-571` echoes `url=`; `read_postgres` `:577-591` echoes the DSN on failure; no read-only session; the same literal also sits in `scripts/_diagnostics_common.py:46` and `scripts/find_trace.py:14` |
| S-02 nonce fence | `PARTIAL` | `domain/memory/tool_output.py:20-31` replaces only the exact close marker, has no nonce, and does not neutralize `<<<`; `memory_keeper/agent.py:98-100` builds `<<<UNTRUSTED_TRANSCRIPT>>>` by hand with no neutralization at all |
| S-03 HITL from model text | `CONFIRMED` | `formatter/markdown_parser.py:129` calls `_extract_hitl(raw)` with no allowlist; `:201-244` turns any `<hitl-action kind="confirm" label="…">` into `ActionSpec(requires_confirmation=True)` with `action_id=f"md-{uuid4()…}"`; JSON `actions` path is not gated either |
| S-04 markdown sanitizing | `CONFIRMED` | `domain/content/markdown_blocks.py` has no image/URL handling at all (no `image`, `img`, `http`, `javascript`, `data:` matches); no `sanitize_content_document` exists anywhere in `src/` or `scripts/` |
| S-05 memory blocks as system | `PARTIAL` | `domain/memory/known_facts.py:58-87` already splits confirmed/unconfirmed into two banks (ADR 0008), so the poisoning axis is partly closed; what is missing is fencing with a nonce and a per-block provenance marker inside `prompt_assembly.py:107-115` |
| S-06 memory keeper scope/evidence/refusal | `CONFIRMED` | `memory_keeper/config.py:30` `MEMORY_SCOPES = {"user","org","thread"}`; `memory_keeper/agent.py:117-129` returns `status="success", confidence=1.0` from the `except` branch; `memory_keeper/schema.py:18-26` `MemoryFactWire` has no `evidence_quote`/`source_role` |
| S-07 memory op queue fencing | `CONFIRMED` | `infrastructure/memory/memory_op_queue.py:315` `complete(op_id)` and `:330` `fail(op_id, error=…)` carry no attempt/lease, so a stale worker can close another attempt; `:336` does `SELECT` before the `UPDATE`; no `priority` column and no `ux_memory_ops_active`; `enqueue` (`:226`) is a plain `INSERT` without `ON CONFLICT` |
| S-08 sanitation backup durability | `CONFIRMED` | `infrastructure/memory/sanitation_backup.py:151` writes with `Path.write_text` (no temp+fsync+replace, no `"x"`, no 0600/0700); no `schema_version`; `_compare` `:235-241` compares `seq/role/content/payload/task_id` but not `id`/`created_at`; `turns_by_id()` is rebuilt inside the loop at `:222` (O(n²)) |
| S-09 skill trust | `CONFIRMED` | `application/agents/skill_hydrate.py:216-219` returns `raw[:_MAX_CHARS_PER_SKILL]` on invalid JSON, i.e. unparsed bytes reach the prompt; no trust levels (`trust` has zero matches in the module); `asyncio.gather`, per-call timeout and truncation logging are absent |
| S-10 error_message sanitizing | `CONFIRMED` | no `sanitize_error` in `src/` or `scripts/`; `error_message=str(exc)`-style text is constructed in agent boundaries |

## Phase 1 — reliability

| ID | Status | Evidence |
|---|---|---|
| R-01 formatter repair escapes fallback | `CONFIRMED` | `formatter/agent.py:701` calls `_repair_schema_document` **inside** the `except (ValidationError, LLMJSONError)` block opened at `:676`; the sibling `except Exception` at `:722` covers only the call at `:631`, so a transport failure of the repair call leaves `run()`. The repair's own `except` at `:549-562` catches only `StructuredOutputUnsupportedError/ValidationError/LLMJSONError` |
| R-02 critic loses deterministic violations | `CONFIRMED` | `critic/agent.py:194-211` returns `AgentOutput(status="failure", output=_empty_critic_output())` directly instead of `_finalize(...)`, so `no_pii_echo_without_permission` and `requires_review` from the scanner are dropped |
| R-03 verdict_source | `CONFIRMED` | no `verdict_source` field; passthrough and failure are indistinguishable downstream |
| R-04 thresholds interpolation | not verified in this pass | `critic/prompts.py` constants were not read; treat as `OPEN` until read |
| R-05 intent logs/clamp | `CONFIRMED` (clamp, logs) | `intent_classifier/parsing.py:113` `confidence=float(payload.get("confidence", 0.0))` with no clamp and no non-numeric guard; the agent has no `logger` |
| R-06 analyst material | `CONFIRMED` (sentinel) | `analyst/agent.py:84` `AnalystOutput(summary="failure", confidence=0.0)` — the failure sentinel the playbook names. Whether `input.context` carries attachment text was not verified; that stays `OPEN` |
| R-07 harness stream/verify/metrics | `CONFIRMED` | `harness.py:425` `org_id="default"`; `:940/952/967/976` use `agent._config` (via `_verify_after_run` and the timeout path); `:1210` `_prompt_version_for_role` has no `lru_cache` and hashes only `prompts.py`; `:933` calls `agent.verify(output)` without a `try/except` |
| R-08 Python 3.14 syntax | `WRONG` | `pyproject.toml:11` `requires-python = ">=3.14,<3.15"`; ruff `target-version = "py314"`. PEP 758 `except A, B:` is legal here. "Вернуть скобки" would be a regression |
| R-09 formatter watchdog | `PARTIAL` | stream timeouts exist generically in `harness.py` (`_resolve_call_timeout_seconds`, `:114-129`), but there is no separate TTFT/idle pair; the fallback hint cut and the lazy import in the fallback timer were not verified here |
| R-10 neo4j bootstrap | `PARTIAL` (path `WRONG`) | real file is `infrastructure/memory/neo4j_schema.py` (its own docstring also names a wrong path). Confirmed: backfill of `expired_at IS NULL` runs on every `ensure_memory_schema` (`:36-51`), there is no `:SchemaVersion`, no `CALL { … } IN TRANSACTIONS`, and no `org_id` index (`_INDEX_STATEMENTS` `:20-23`) |
| R-11 audit_harness dead conditions | `CONFIRMED` | `audit_harness.py:414-415` `cleaned.split("}{")`; `:847` hardcoded `"evidence_usd": 1.11`; `:2272` compares `delta == "role_not_seen_in_cost_log"` while T2 never emits that value |

## Phase 2 — error contour and typing

| ID | Status | Evidence |
|---|---|---|
| A-01 single failure mechanism | `CONFIRMED` | `_empty_critic_output` (`critic/agent.py:250`), `_empty_intent_output`, `_empty_weaver_output` and `_HarnessFailureOutput` all still exist; `AgentOutput.output` is non-optional |
| A-02 verify reason | `CONFIRMED` | `domain/agents/base.py:36` `async def verify(self, output) -> bool`; no `VerifyResult`, no subclass-coverage test |
| A-03 typed input | `CONFIRMED` (large) | `AgentInput.context: dict[str, str]`; `formatter/parsing.py:697` still parses `"true"/"false"` strings. A full migration is a multi-PR wave, not a Phase-1 slice |
| A-04 deterministic nodes | `PARTIAL` | `weaving/agent.py` still exists as an agent; `PLANNED_CONFIDENCE` was not verified here |

## Phase 3–9

| ID | Status | Note |
|---|---|---|
| P-01 prompt cache tiers | `PARTIAL` | `domain/policies/prompt_assembly.py:19` already has `PromptTier = Literal["stable","context","volatile"]` and `assert_tier_invariants`; what is missing is the split of `context` into slow/fast and a cache breakpoint on history |
| I-01 intent precision | `PARTIAL` | `continuation_kind` is **not** dead: read at `intent_classifier/agent.py:85` and interpolated into the prompt; it is a `context_enricher` axis (055). `multi_step_workflow` is already marked RESERVED in `prompts.py:19` and still present in `parsing.py:32` |
| AN-01 analyst evidence | `CONFIRMED` | `analyst/agent.py` has no `Finding.evidence_quote` and no deterministic citation check |
| C-01 critic rubrics | `PARTIAL` | the schema-ordered payload change is not done; `_merge_constitution` exists and is the named hack |
| F-01 formatter dedupe | `PARTIAL` | `_run_schema_first_streaming` and `_generate_schema_document_buffered` do duplicate flow; the `_schema_first_messages` 5-tuple is real |
| F-01.4 delete legacy | `WRONG` (premise) | `legacy` is the **default**: `core/config/formatter.py:15-23`, `formatter/agent.py:237`, `intent_service.py:129`. `schema_first` rolls out through `resolve_formatter_mode` + `FORMATTER_ROLLOUT_PCT`. Deleting the legacy path now would break the default turn |
| M-01 messages parity | `DONE` (Voice, 2026-11-23) | `localized_message(locale, reason, *, user_text="", formality="unset")` (`formatter/messages.py:21-27`) reads a Fluent catalog; parity is a machine gate — `tests/unit/test_i18n_catalog_parity.py` (same keys, same placeholders, no empty values, every declared locale). Register comes from `TurnState.address_formality`, not from a second guess |
| MEM-01..03 | `OPEN` | not verified in this pass; ADR 0008/0013 already own origin/trust and fast-path promote |
| L-01..L-04 | `OPEN` | latency work must not start before measured baselines; see "Phase 8" below |
| LIVE-01..06 | `OPEN` | product decisions D-01..D-06 are still undecided; a flag with today's default is the only legal form |
| E-01..E-07 | `DONE` / `PARTIAL` | `tests/golden` (17 files), `tests/contract` (42), `tests/eval` (21), ratchet I1–I20 in `tests/invariants/ratchet.json`, workflows `prompt-evals.yml`, `agent-evals-nightly.yml`, `redteam-nightly.yml`, ADR 0012. `tests/adversarial/` does not exist — injection suites live in `tests/eval` |
| H-01..H-07 | `PARTIAL` | H-02 gate `040` cardinality is enforced by rule, not by a test; H-05 is moot (the file is `infrastructure/memory/neo4j_schema.py`, not a two-module fragment) |

## Phase Voice (ADR 0020) — 2026-11-23

The playbook's recurring repair move — «наблюдали реплику → добавили предикат/словарь под
неё» — is now a rule violation rather than a fix. Norm:
[`adr/0020-voice-model-owns-language.md`](../adr/0020-voice-model-owns-language.md):
детерминированно — гарантии (бюджет, права, идемпотентность, измеренные findings) и
системный текст в i18n-каталоге; язык, тон и понимание намерения — модель, получающая уже
собранные детерминированно `KNOWN FACTS` и `ADDRESS FORMALITY`. Новое правило на
естественный язык допустимо только с eval-кейсом, доказывающим, что контекст/промпт не
работают.

| Пункт playbook'а в прежней форме | Статус | Где факт |
|---|---|---|
| Предикат под одну реплику (`asks_about_addressing` + `render_addressing_answer`) | **удалён** | модуль и его тесты удалены; вопрос о поведении классифицируется как `social_conversation` и отвечается писателем |
| Фатика отвечается шаблоном (аргумент «дешевле одного вызова») | **заменено** | `orchestration/policy.yaml:29-39` — `max_llm_calls: 2`, `writer: formatter`; `_SOCIAL_VOICE_RULE` в обоих промптах форматтера; шаблон — только `budget_exhausted_writer` |
| Двуязычные dict-таблицы копии (`_MESSAGES`, `EXCEPTION 055`) | **заменено каталогом** | `src/palatium_ai/locales/*.ftl` (11 локалей), `application/i18n.py`, `localized_message(..., formality=)` (`formatter/messages.py:21-27`); паритет — гейт `tests/unit/test_i18n_catalog_parity.py` |
| «Политики — это гарантии» без разбора | **классифицировано** | `audit/voice-policy-audit-2026-11-23.md`: 76 файлов / 139 классов по (a) инвариант, (b) эвристика языка, (c) постправка вывода, с `file:line` и адресом замены |
| Ленивый `__getattr__` в `policies/__init__.py` как «лечение» цикла импортов | **удалён** | контракты вынесены в `domain/types/` (`axes.py`, `intent.py`); `tests/unit/test_domain_import_cycle.py` проверяет оба порядка импорта в свежем процессе |
| «Живость» оценивается на глаз | **измеряется** | `tests/eval/test_voice_liveness.py` (судья другого провайдера, ночной workflow), human A/B — `audit/voice-ab.md`, KPI `SLO-V1` в `docs/slo.md` |

Что этот раздел добавляет в процесс (и чего в playbook не было):

1. **Порядок лечения** фиксирован: контекст → промпт → модель → правило. Правило — только
   последним и только с eval-кейсом; «постправка вывода» (категория (c)) не считается
   исправлением вовсе.
2. **Системная строка — это каталог**, а не `dict` рядом с местом вызова; перевод
   отсутствующих локалей делается офлайн с маркером `# needs-review`
   (`docs/specs/i18n.md`), рантайм-перевод моделью запрещён.
3. **Аудит политик — чек-лист ревью**: новый класс в `domain/policies/` обязан попасть в
   (a)/(b)/(c), иначе он не проходит ревью по 050.
4. **Никаких новых списков пользовательских фраз в прод-коде.** Реплики владельца живут
   только в тестах/eval.

Что **нельзя** делать во имя голоса (иначе это ослабление, а не фикс):

- удалять `MetaAnswerPolicy` как «лишний детерминизм» — это tripwire формы (I20), а не
  второй писатель; без него отчёт вместо реплики снова станет «зелёным»;
- логировать текст транскрипта/ответа ради «оценки тона» — 020 запрещает, оценка идёт
  судьёй на синтетических сценариях;
- поднимать `max_llm_calls`/`latency_budget_ms` строки без пере-съёмки baseline
  (`meta.ceilings` в снапшоте пинят таблицу своей эпохи — см. запись SPEC-004 §8 в
  `docs/slo.md`).

## What must not be implemented as written

1. **R-08** — the target interpreter is 3.14; PEP 758 is legal. Drop the task.
2. **R-10 path** — use `infrastructure/memory/neo4j_schema.py`.
3. **F-01.4 (delete legacy)** — blocked until `FORMATTER_ROLLOUT_PCT` reaches 100 and stays there.
4. **I-01 "remove dead `continuation_kind`"** — it is a live axis; removing it breaks 055.
5. **Inserting `.cursor/rules/refactor.mdc` with `alwaysApply: true`** — duplicates 000/050/075/077 (050: a duplicated prohibition is itself an antipattern). The process rules already exist.
6. **DoD `pyright`** — not a gate in this repo. The gate is `ruff check`, `ruff format --check`, `mypy --strict`, `pytest`, `scripts/check_invariant_ratchet.py --run`, `tests/contract`.
7. **"One task = one branch = one PR" executed by the agent** — `branching.mdc` forbids the agent from creating branches or commits; the branch/PR is a human step.

## Re-prioritized backlog

Order is by blast radius, not by the playbook's week numbering.

1. **P0 security (this slice)**: S-01, S-03, S-06. Then the rest of S-02 (nonce fence, shared helper, MemoryKeeper transcript).
2. **P0 data**: S-07 (fencing + atomic fail + dedupe), S-08 (durable backup + verification).
3. **P1 reliability**: R-01, R-02, R-05, R-03, R-04, R-06, R-07, R-09, R-11, S-09, S-10.
4. **P2 structure**: A-01, A-02, P-01, I-01 step 1, C-01 step 1, F-01 dedupe, M-01 parity/register.
5. **Later / needs an owner decision**: F-01.4 legacy deletion, A-03 full typed input, L-01..L-04, LIVE-01..06, D-01..D-06.

## Definition of Done used for the PRs

- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run mypy .`
- `uv run pytest -q`
- `uv run python scripts/check_invariant_ratchet.py --run`
- `uv run pytest tests/contract -q`
- `uv run pytest tests/golden -q`

Every "ПРОВЕРИТЬ" item that was touched is answered with a file:line in the PR
description; items that could not be verified are listed there as open.
