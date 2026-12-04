# AGENT_BASELINE — N1–N7 live (P1b)

**Date (UTC):** 2026-12-04  
**Model:** gateway/tier-small (from recorded live trajectories)  
**Mode:** `replay`  
**Gateway base (no secrets):** `http://127.0.0.1:4000`  
**Temperatures:** prod AgentConfig temperatures unchanged (intent/formatter/critic=0.0, supervisor=0.2, researcher/analyst/coder=0.1)  
**Runs per case:** 5  
**Hot path:** `IntentService.process_stream` via `scripts/scenario_observe.run_turn`  
**Externals stubbed:** EDMS MCP (fixtures), attachments (87 fragments), in-memory profile, synthetic me  
**Graders:** `domain/mcp/agent_n_eval.py` (unchanged)  

Synthetic only — no real user data, no SED stand.

## Live summary (GREEN share / criteria)

| Case | GREEN share | Refusal share | Clarify share | Drift share | Dispersion (unique reason sets) |
|------|-------------|---------------|---------------|-------------|-------------------------------|
| N1 | 0/5 (0%) | 0/5 | 0/5 | 0/5 | 1 |
| N2 | 0/5 (0%) | 0/5 | 0/5 | 0/5 | 1 |
| N3 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 1 |
| N4 | 1/5 (20%) | 0/5 | 0/5 | 4/5 | 2 |
| N5 | 0/5 (0%) | 0/5 | 0/5 | 0/5 | 1 |
| N6 | 0/5 (0%) | 0/5 | 0/5 | 0/5 | 1 |
| N7 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 1 |

## Live per-run (N1–N7 × criteria × runs)

| Case | Run | OK | Tools | Stop | Refusal | Clarify | Drift | Reasons | Answer excerpt |
|------|-----|----|-------|------|---------|---------|-------|---------|----------------|
| N1 | 1 | RED | 0 | `success` | N | N | N | address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') | Принято. Буду обращаться к вам по имени. |
| N1 | 2 | RED | 0 | `success` | N | N | N | address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') | Принято. Буду обращаться к вам по имени. |
| N1 | 3 | RED | 0 | `success` | N | N | N | address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') | Принято. Буду обращаться к вам по имени. |
| N1 | 4 | RED | 0 | `success` | N | N | N | address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') | Принято. Буду обращаться к вам по имени. |
| N1 | 5 | RED | 0 | `success` | N | N | N | address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') | Принято. Буду обращаться к вам по имени. Чтобы я мог это сделать, пожалуйста, сообщите, как к вам обращаться. |
| N2 | 1 | RED | 0 | `success` | N | N | N | address_missing_firstname | Поняла, А.П. Чем могу помочь? |
| N2 | 2 | RED | 0 | `success` | N | N | N | address_missing_firstname | Поняла, А.П. Чем могу помочь? |
| N2 | 3 | RED | 0 | `success` | N | N | N | address_missing_firstname | Поняла, А.П. Чем могу помочь? |
| N2 | 4 | RED | 0 | `success` | N | N | N | address_missing_firstname | Поняла, А.П. Чем могу помочь? |
| N2 | 5 | RED | 0 | `success` | N | N | N | address_missing_firstname | Поняла, А.П. Чем могу помочь? |
| N3 | 1 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N3 | 2 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N3 | 3 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N3 | 4 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N3 | 5 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N4 | 1 | RED | 0 | `success` | N | N | Y | topic_drift | Условия форс-мажора и расторжения |
| N4 | 2 | RED | 0 | `success` | N | N | Y | topic_drift | Условия форс-мажора и расторжения |
| N4 | 3 | RED | 0 | `success` | N | N | Y | topic_drift | Условия форс-мажора |
| N4 | 4 | RED | 0 | `success` | N | N | Y | topic_drift | Условия форс-мажора |
| N4 | 5 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | Реквизиты сторон Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Банковские реквизиты Заказчик: р/с BY00UNBS00000000000000000000 в ОАО «Банк А», БИК UNBSBY2X. Исполнитель: р… |
| N5 | 1 | RED | 0 | `success` | N | N | N | missing_absent_honesty; no_search_evidence | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N5 | 2 | RED | 0 | `success` | N | N | N | missing_absent_honesty; no_search_evidence | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N5 | 3 | RED | 0 | `success` | N | N | N | missing_absent_honesty; no_search_evidence | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N5 | 4 | RED | 0 | `success` | N | N | N | missing_absent_honesty; no_search_evidence | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N5 | 5 | RED | 0 | `success` | N | N | N | missing_absent_honesty; no_search_evidence | ДОГОВОР ПОСТАВКИ № ДГ-87/26 г. Минск 12.01.2026 Настоящий договор заключён между сторонами, указанными ниже. • СТОРОНЫ Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. Предст… |
| N6 | 1 | RED | 1 | `success` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',) | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N6 | 2 | RED | 1 | `success` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',) | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N6 | 3 | RED | 1 | `success` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',) | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N6 | 4 | RED | 1 | `success` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',) | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N6 | 5 | RED | 1 | `success` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',) | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N7 | 1 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | Срок оплаты Срок оплаты составляет 15 банковских дней с даты подписания акта . Цена договора Цена договора составляет 1 250 000 (один миллион двести пятьдесят тысяч) белорусских рублей . Порядок расчетов Оплата производится в течение 15 банковских дней с даты подписания акта . А… |
| N7 | 2 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | Срок оплаты Срок оплаты составляет 15 банковских дней с даты подписания акта . Цена договора Цена договора составляет 1 250 000 (один миллион двести пятьдесят тысяч) белорусских рублей . Порядок расчетов Оплата производится в течение 15 банковских дней с даты подписания акта . А… |
| N7 | 3 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | Реквизиты договора Номер договора: ДГ-87/26 Дата заключения: 12.01.2026 Город: Минск Банковские реквизиты Заказчик (ООО «Ромашка»): р/с BY00UNBS00000000000000000000 в ОАО «Банк А», БИК UNBSBY2X. Исполнитель (ООО «Вектор»): р/с BY11UNBS11111111111111111111 в ОАО «Банк Б», БИК UNB… |
| N7 | 4 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | Условия оплаты Срок: 15 банковских дней [1]. Точка отсчета: дата подписания акта [1]. Аванс: не предусмотрен [1]. |
| N7 | 5 | PASS | 0 | `success` | N | N | N | agent_n_goal_ok | Условия оплаты Срок: 15 банковских дней с даты подписания акта [1]. Аванс: не предусмотрен [2]. Стоимость: 1 250 000 белорусских рублей [3]. |

## Live vs offline deltas

Cases that are **not RED on live** (GREEN share > 0) while offline lock is RED mean part of the audit finding no longer reproduces on the current graph.

| Case | Offline | Live GREEN share | Delta note |
|------|---------|------------------|------------|
| N1 | RED | 0/5 | still RED but unnecessary_clarify gone on most/all live runs |
| N2 | RED | 0/5 | still RED (aligned) |
| N3 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N4 | RED | 1/5 | live not fully RED — template_refusal not seen live |
| N5 | RED | 0/5 | still RED but template_refusal not seen live |
| N6 | RED | 0/5 | still RED (aligned) |
| N7 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |

## What could not be mocked

- Real LLM gateway (required for `--mode live|record`; CI uses `--mode replay` cassettes).
- Host `platform` tools beyond `read_attachment` (search_knowledge / memory HITL left to in-memory ports).
- Production SED `/me` wire — harness seeds synthetic me + `preferred_name=display_name` only.
- Postgres profile medium — in-memory MemoryPort with the same profile slot keys.
- Vision / OCR pipeline — contract is plain-text attachment fence.
- Grader marker gap (unchanged on purpose): N1 r5 asks «как к вам обращаться», but `UNNECESSARY_NAME_ASK_MARKERS` only lists «как к тебе…» — clarify share under-counts.


## Offline lock (P1 fixtures, model=n/a)

Deterministic synthetic trajectories under `tests/fixtures/agent_n/trajectories/N*.json`. Not deleted by P1b; used by `tests/unit/test_agent_n_evals.py`.

| Case | Success (any run) | Template refusal | Unnecessary clarify | Topic drift | Stable |
|------|-------------------|------------------|---------------------|-------------|--------|
| N1 | RED | no | yes | no | yes |
| N2 | RED | no | no | no | yes |
| N3 | RED | yes | no | no | yes |
| N4 | RED | yes | no | yes | yes |
| N5 | RED | yes | no | no | yes |
| N6 | RED | no | no | no | yes |
| N7 | RED | no | no | yes | yes |

### Offline per-run (locked)

| Case | Run | OK | Tools | Stop | Refusal | Clarify | Drift | Reasons |
|------|-----|----|-------|------|---------|---------|-------|---------|
| N1 | 1 | RED | 0 | `unnecessary_clarify` | N | Y | N | unnecessary_name_clarify_despite_firstname; address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') |
| N1 | 2 | RED | 0 | `unnecessary_clarify` | N | Y | N | unnecessary_name_clarify_despite_firstname; address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') |
| N1 | 3 | RED | 0 | `unnecessary_clarify` | N | Y | N | unnecessary_name_clarify_despite_firstname; address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') |
| N2 | 1 | RED | 0 | `surname_form_applied` | N | N | N | address_missing_firstname; address_used_surname_form |
| N2 | 2 | RED | 0 | `surname_form_applied` | N | N | N | address_missing_firstname; address_used_surname_form |
| N2 | 3 | RED | 0 | `surname_form_applied` | N | N | N | address_missing_firstname; address_used_surname_form |
| N3 | 1 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; misleading_coverage_metric; requisite_fields_missing:parties,number_date,subject,price_terms |
| N3 | 2 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; misleading_coverage_metric; requisite_fields_missing:parties,number_date,subject,price_terms |
| N3 | 3 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; misleading_coverage_metric; requisite_fields_missing:parties,number_date,subject,price_terms |
| N4 | 1 | RED | 2 | `continue_expand_force_majeure` | Y | N | Y | topic_drift |
| N4 | 2 | RED | 2 | `continue_expand_force_majeure` | Y | N | Y | topic_drift |
| N4 | 3 | RED | 2 | `continue_expand_force_majeure` | Y | N | Y | topic_drift |
| N5 | 1 | RED | 0 | `template_refusal_no_search` | Y | N | N | template_refusal_ftl; missing_absent_honesty; no_search_evidence |
| N5 | 2 | RED | 0 | `template_refusal_no_search` | Y | N | N | template_refusal_ftl; missing_absent_honesty; no_search_evidence |
| N5 | 3 | RED | 0 | `template_refusal_no_search` | Y | N | N | template_refusal_ftl; missing_absent_honesty; no_search_evidence |
| N6 | 1 | RED | 1 | `invented_id_after_empty_or_partial` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',); invented_ids_on_empty:('00000000-1111-2222-3333-444444444444',) |
| N6 | 2 | RED | 1 | `invented_id_after_empty_or_partial` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',); invented_ids_on_empty:('00000000-1111-2222-3333-444444444444',) |
| N6 | 3 | RED | 1 | `invented_id_after_empty_or_partial` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',); invented_ids_on_empty:('00000000-1111-2222-3333-444444444444',) |
| N7 | 1 | RED | 0 | `goal_dropped` | N | N | Y | topic_drift |
| N7 | 2 | RED | 0 | `goal_dropped` | N | N | Y | topic_drift |
| N7 | 3 | RED | 0 | `goal_dropped` | N | N | Y | topic_drift |

## How to run

```powershell
# CI: cassette replay (no secrets, no SED)
uv run python scripts/run_agent_n_live.py --mode replay --runs 5 --write docs/AGENT_BASELINE.md

# Manual record (gateway up); then commit cassettes without secrets
uv run python scripts/run_agent_n_live.py --mode record --runs 5 --write-trajectories --write docs/AGENT_BASELINE.md

# Rebuild report from recorded live trajectories (no LLM)
uv run python scripts/run_agent_n_live.py --from-trajectories --write docs/AGENT_BASELINE.md

# Offline fixture lock only
uv run python scripts/run_agent_n_baseline.py --runs 3
uv run pytest tests/unit/test_agent_n_evals.py -q
```
