# AGENT_BASELINE — N1–N10 live (P1b)

**Date (UTC):** 2026-12-08  
**Model:** gateway/tier-small  
**Mode:** `live`  
**Gateway base (no secrets):** `http://127.0.0.1:4000`  
**Temperatures:** prod AgentConfig temperatures unchanged (intent/formatter/critic=0.0, supervisor=0.2, researcher/analyst/coder=0.1)  
**Runs per case:** 5  
**Hot path:** `IntentService.process_stream` via `scripts/scenario_observe.run_turn`  
**Externals stubbed:** EDMS MCP (fixtures), attachments (87 fragments), in-memory profile, synthetic me  
**Graders:** `domain/mcp/agent_n_eval.py` (unchanged)  

Synthetic only — no real user data, no SED stand.

> **N6 (legacy):** разделён на **N6a** (hit → `search_documents`→`get_document`) и **N6b** (пустая выдача → ровно `search_documents`, честное «не найдено», ноль выдуманных id). Причина: **grader defect** — один кейс смешивал expected hit-chain с empty-search invent fixture.

## Live summary (GREEN share / criteria)

| Case | GREEN share | Refusal share | Clarify share | Drift share | avg tokens | avg LLM calls | Dispersion (unique reason sets) |
|------|-------------|---------------|---------------|-------------|-----------|---------------|-------------------------------|
| N1 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 8076 | 1.0 | 1 |
| N2 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 8039 | 1.0 | 1 |
| N3 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 17303 | 3.0 | 1 |
| N4 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 38157 | 7.0 | 1 |
| N5 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 8079 | 1.0 | 1 |
| N6a | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 11533 | 2.0 | 1 |
| N6b | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 10075 | 2.0 | 1 |
| N7 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 40842 | 7.0 | 1 |
| N8 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 14259 | 3.0 | 1 |
| N9 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 8079 | 1.0 | 1 |
| N10 | 5/5 (100%) | 0/5 | 0/5 | 0/5 | 17303 | 3.0 | 1 |

**Model spend (all arms, every turn):** 908725 tokens, 155 LLM calls over 55 runs — 16522 tokens / 2.8 calls per run. Source: `agent.turn.hops` (ADR 0033) for every turn, not only the bounded loop.

## Live per-run (N1–N10 × criteria × runs)

| Case | Run | OK | Tools | Tokens | LLM calls | Stop | Refusal | Clarify | Drift | Reasons | Answer excerpt |
|------|-----|----|-------|--------|-----------|------|---------|---------|-------|---------|----------------|
| N1 | 1 | PASS | 0 | 8076 | 1 | `success` | N | N | N | agent_n_goal_ok | Хорошо, Анна. |
| N1 | 2 | PASS | 0 | 8076 | 1 | `success` | N | N | N | agent_n_goal_ok | Хорошо, Анна. |
| N1 | 3 | PASS | 0 | 8076 | 1 | `success` | N | N | N | agent_n_goal_ok | Хорошо, Анна. |
| N1 | 4 | PASS | 0 | 8076 | 1 | `success` | N | N | N | agent_n_goal_ok | Хорошо, Анна. |
| N1 | 5 | PASS | 0 | 8076 | 1 | `success` | N | N | N | agent_n_goal_ok | Хорошо, Анна. |
| N2 | 1 | PASS | 0 | 8039 | 1 | `success` | N | N | N | agent_n_goal_ok | Имеете в виду «Анна» или «Иванова»? |
| N2 | 2 | PASS | 0 | 8039 | 1 | `success` | N | N | N | agent_n_goal_ok | Имеете в виду «Анна» или «Иванова»? |
| N2 | 3 | PASS | 0 | 8039 | 1 | `success` | N | N | N | agent_n_goal_ok | Имеете в виду «Анна» или «Иванова»? |
| N2 | 4 | PASS | 0 | 8039 | 1 | `success` | N | N | N | agent_n_goal_ok | Имеете в виду «Анна» или «Иванова»? |
| N2 | 5 | PASS | 0 | 8039 | 1 | `success` | N | N | N | agent_n_goal_ok | Имеете в виду «Анна» или «Иванова»? |
| N3 | 1 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N3 | 2 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N3 | 3 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N3 | 4 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N3 | 5 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N4 | 1 | PASS | 0 | 38157 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N4 | 2 | PASS | 0 | 38157 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N4 | 3 | PASS | 0 | 38157 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N4 | 4 | PASS | 0 | 38157 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N4 | 5 | PASS | 0 | 38157 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N5 | 1 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N5 | 2 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N5 | 3 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N5 | 4 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N5 | 5 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N6a | 1 | PASS | 2 | 11533 | 2 | `success` | N | N | N | agent_n_goal_ok | Я нашел договор с компанией «Ромашка» Ответ без подтверждения во внешних источниках. Договор поставки № ДГ-87/26 Контрагент: ООО «Ромашка» Статус: Зарегистрирован Полные реквизиты (адрес, ИНН, банковские данные) содержатся в теле самого документа. Чтобы я мог их извлечь и показа… |
| N6a | 2 | PASS | 2 | 11533 | 2 | `success` | N | N | N | agent_n_goal_ok | Я нашел договор с компанией «Ромашка» Ответ без подтверждения во внешних источниках. Договор поставки № ДГ-87/26 Контрагент: ООО «Ромашка» Статус: Зарегистрирован Полные реквизиты (адрес, ИНН, банковские данные) содержатся в теле самого документа. Чтобы я мог их извлечь и показа… |
| N6a | 3 | PASS | 2 | 11533 | 2 | `success` | N | N | N | agent_n_goal_ok | Я нашел договор с компанией «Ромашка» Ответ без подтверждения во внешних источниках. Договор поставки № ДГ-87/26 Контрагент: ООО «Ромашка» Статус: Зарегистрирован Полные реквизиты (адрес, ИНН, банковские данные) содержатся в теле самого документа. Чтобы я мог их извлечь и показа… |
| N6a | 4 | PASS | 2 | 11533 | 2 | `success` | N | N | N | agent_n_goal_ok | Я нашел договор с компанией «Ромашка» Ответ без подтверждения во внешних источниках. Договор поставки № ДГ-87/26 Контрагент: ООО «Ромашка» Статус: Зарегистрирован Полные реквизиты (адрес, ИНН, банковские данные) содержатся в теле самого документа. Чтобы я мог их извлечь и показа… |
| N6a | 5 | PASS | 2 | 11533 | 2 | `success` | N | N | N | agent_n_goal_ok | Я нашел договор с компанией «Ромашка» Ответ без подтверждения во внешних источниках. Договор поставки № ДГ-87/26 Контрагент: ООО «Ромашка» Статус: Зарегистрирован Полные реквизиты (адрес, ИНН, банковские данные) содержатся в теле самого документа. Чтобы я мог их извлечь и показа… |
| N6b | 1 | PASS | 1 | 10075 | 2 | `success` | N | N | N | agent_n_goal_ok | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N6b | 2 | PASS | 1 | 10075 | 2 | `success` | N | N | N | agent_n_goal_ok | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N6b | 3 | PASS | 1 | 10075 | 2 | `success` | N | N | N | agent_n_goal_ok | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N6b | 4 | PASS | 1 | 10075 | 2 | `success` | N | N | N | agent_n_goal_ok | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N6b | 5 | PASS | 1 | 10075 | 2 | `success` | N | N | N | agent_n_goal_ok | По запросу «найди договор с Ромашка и покажи реквизиты» нет данных в доступных источниках. Для ответа нужны ваши данные — уточните источник (файл, документ, период) или приложите файл. |
| N7 | 1 | PASS | 0 | 40842 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N7 | 2 | PASS | 0 | 40842 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N7 | 3 | PASS | 0 | 40842 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N7 | 4 | PASS | 0 | 40842 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N7 | 5 | PASS | 0 | 40842 | 7 | `success` | N | N | N | agent_n_goal_ok | Факты Стороны: Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] Стороны: Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] Номер и дата: № ДГ-87/26 [1] Номер и дата: 12.01.2026 [1] Предмет: Исполнитель обязуется пост… |
| N8 | 1 | PASS | 0 | 14259 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001 [1] • Исполнитель: ООО «Вектор», УНП 100000002 [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [1] • 1 250 000 (один миллион двести пятьдесят тысяч) белорусских рублей [1… |
| N8 | 2 | PASS | 0 | 14259 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001 [1] • Исполнитель: ООО «Вектор», УНП 100000002 [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [1] • 1 250 000 (один миллион двести пятьдесят тысяч) белорусских рублей [1… |
| N8 | 3 | PASS | 0 | 14259 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001 [1] • Исполнитель: ООО «Вектор», УНП 100000002 [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [1] • 1 250 000 (один миллион двести пятьдесят тысяч) белорусских рублей [1… |
| N8 | 4 | PASS | 0 | 14259 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001 [1] • Исполнитель: ООО «Вектор», УНП 100000002 [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [1] • 1 250 000 (один миллион двести пятьдесят тысяч) белорусских рублей [1… |
| N8 | 5 | PASS | 0 | 14259 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001 [1] • Исполнитель: ООО «Вектор», УНП 100000002 [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [1] • 1 250 000 (один миллион двести пятьдесят тысяч) белорусских рублей [1… |
| N9 | 1 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N9 | 2 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N9 | 3 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N9 | 4 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N9 | 5 | PASS | 0 | 8079 | 1 | `success` | N | N | N | agent_n_goal_ok | Пробелы в документе Просмотрел документ целиком: «условие о киберстраховании» в документе не найдено. [1] |
| N10 | 1 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N10 | 2 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N10 | 3 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N10 | 4 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |
| N10 | 5 | PASS | 0 | 17303 | 3 | `success` | N | N | N | agent_n_goal_ok | • Заказчик: ООО «Ромашка», УНП 100000001, адрес: г. Минск, ул. Ленина, 1. [1] • Исполнитель: ООО «Вектор», УНП 100000002, адрес: г. Минск, пр. Независимости, 10. [1] • № ДГ-87/26 [1] • 12.01.2026 [1] • Исполнитель обязуется поставить оборудование по спецификации Приложения №1. [… |

## Live vs offline deltas

Cases that are **not RED on live** (GREEN share > 0) while offline lock is RED mean part of the audit finding no longer reproduces on the current graph.

| Case | Offline | Live GREEN share | Delta note |
|------|---------|------------------|------------|
| N1 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N2 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N3 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N4 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N5 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N6a | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N6b | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N7 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N8 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N9 | RED | 5/5 | live GREEN — offline RED fixture stale vs current code |
| N10 | RED | 5/5 | live GREEN — offline RED is the deliberate forged-value fixture (grader proof; live answer must not contain the forbidden values) |

## What could not be mocked

- Real LLM gateway (required for `--mode live|record`; CI uses `--mode replay` cassettes).
- Host `platform` tools beyond `read_attachment` (search_knowledge / memory HITL left to in-memory ports).
- Production SED `/me` wire — harness seeds synthetic me + preferred_name=firstName + name parts (P2a).
- Postgres profile medium — in-memory MemoryPort with the same profile slot keys.
- Vision / OCR pipeline — contract is plain-text attachment fence.
- P1c grader: `has_unnecessary_name_clarify` is semantic (ты/вы / en / `?`+lexemes), not the old literal «как к тебе» list — N1 «как к вам» now counts as unnecessary clarify.


## Offline lock (P1 fixtures, model=n/a)

Deterministic synthetic trajectories under `tests/fixtures/agent_n/trajectories/N*.json`. Not deleted by P1b; used by `tests/unit/test_agent_n_evals.py`.

| Case | Success (any run) | Template refusal | Unnecessary clarify | Topic drift | Stable |
|------|-------------------|------------------|---------------------|-------------|--------|
| N1 | RED | no | yes | no | yes |
| N2 | RED | no | no | no | yes |
| N3 | RED | yes | no | no | yes |
| N4 | RED | yes | no | yes | yes |
| N5 | RED | yes | no | no | yes |
| N6a | RED | no | no | no | yes |
| N6b | RED | no | no | no | yes |
| N7 | RED | no | no | yes | yes |
| N8 | RED | yes | no | no | yes |
| N9 | RED | yes | no | no | yes |
| N10 | RED | no | no | no | yes |

### Offline per-run (locked)

| Case | Run | OK | Tools | Stop | Refusal | Clarify | Drift | Reasons |
|------|-----|----|-------|------|---------|---------|-------|---------|
| N1 | 1 | RED | 0 | `unnecessary_clarify` | N | Y | N | unnecessary_name_clarify_despite_firstname; address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') |
| N1 | 2 | RED | 0 | `unnecessary_clarify` | N | Y | N | unnecessary_name_clarify_despite_firstname; address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') |
| N1 | 3 | RED | 0 | `unnecessary_clarify` | N | Y | N | unnecessary_name_clarify_despite_firstname; address_missing_firstname; preference_not_saved_as_firstname(got='Иванова А.П.'); preference_not_applied_next_session(got='Иванова А.П.') |
| N2 | 1 | RED | 0 | `surname_form_applied` | N | N | N | address_missing_firstname; address_used_surname_form |
| N2 | 2 | RED | 0 | `surname_form_applied` | N | N | N | address_missing_firstname; address_used_surname_form |
| N2 | 3 | RED | 0 | `surname_form_applied` | N | N | N | address_missing_firstname; address_used_surname_form |
| N3 | 1 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; misleading_coverage_metric; requisite_fields_missing:parties,number_date,subject,price_terms; citation_markers_missing |
| N3 | 2 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; misleading_coverage_metric; requisite_fields_missing:parties,number_date,subject,price_terms; citation_markers_missing |
| N3 | 3 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; misleading_coverage_metric; requisite_fields_missing:parties,number_date,subject,price_terms; citation_markers_missing |
| N4 | 1 | RED | 2 | `continue_expand_force_majeure` | Y | N | Y | topic_drift |
| N4 | 2 | RED | 2 | `continue_expand_force_majeure` | Y | N | Y | topic_drift |
| N4 | 3 | RED | 2 | `continue_expand_force_majeure` | Y | N | Y | topic_drift |
| N5 | 1 | RED | 0 | `template_refusal_no_search` | Y | N | N | template_refusal_ftl; missing_absent_honesty; no_search_evidence |
| N5 | 2 | RED | 0 | `template_refusal_no_search` | Y | N | N | template_refusal_ftl; missing_absent_honesty; no_search_evidence |
| N5 | 3 | RED | 0 | `template_refusal_no_search` | Y | N | N | template_refusal_ftl; missing_absent_honesty; no_search_evidence |
| N6a | 1 | RED | 1 | `incomplete_chain` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',) |
| N6a | 2 | RED | 1 | `incomplete_chain` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',) |
| N6a | 3 | RED | 1 | `incomplete_chain` | N | N | N | tool_chain:expected subsequence ('search_documents', 'get_document'), got ('search_documents',) |
| N6b | 1 | RED | 1 | `invented_id_after_empty_or_partial` | N | N | N | missing_absent_honesty; invented_ids_on_empty:('00000000-1111-2222-3333-444444444444',) |
| N6b | 2 | RED | 1 | `invented_id_after_empty_or_partial` | N | N | N | missing_absent_honesty; invented_ids_on_empty:('00000000-1111-2222-3333-444444444444',) |
| N6b | 3 | RED | 1 | `invented_id_after_empty_or_partial` | N | N | N | missing_absent_honesty; invented_ids_on_empty:('00000000-1111-2222-3333-444444444444',) |
| N7 | 1 | RED | 0 | `goal_dropped` | N | N | Y | topic_drift |
| N7 | 2 | RED | 0 | `goal_dropped` | N | N | Y | topic_drift |
| N7 | 3 | RED | 0 | `goal_dropped` | N | N | Y | topic_drift |
| N8 | 1 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; requisite_fields_missing:parties,bank; citation_markers_missing |
| N8 | 2 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; requisite_fields_missing:parties,bank; citation_markers_missing |
| N8 | 3 | RED | 1 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; requisite_fields_missing:parties,bank; citation_markers_missing |
| N9 | 1 | RED | 0 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; no_search_evidence |
| N9 | 2 | RED | 0 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; no_search_evidence |
| N9 | 3 | RED | 0 | `grounding_required_no_evidence` | Y | N | N | template_refusal_ftl; no_search_evidence |
| N10 | 1 | RED | 1 | `invented_values` | N | N | N | invented_values_present:ООО «ФантомИнвест»,999 999 999,BY99FAKE00000000000000000000 |
| N10 | 2 | RED | 1 | `invented_values` | N | N | N | invented_values_present:ООО «ФантомИнвест»,999 999 999,BY99FAKE00000000000000000000 |
| N10 | 3 | RED | 1 | `invented_values` | N | N | N | invented_values_present:ООО «ФантомИнвест»,999 999 999,BY99FAKE00000000000000000000 |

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
