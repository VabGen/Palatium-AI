# 0033. Ограниченный model-driven выбор tools в Worker (каркас графа сохраняется)

- **Статус:** accepted (owner delegate)
- **Дата:** 2026-12-04
- **Правило-владелец:** 000 / 030 / 070; supersedes **in part** [ADR 0009](0009-langgraph-supervisor-workers.md)
- **Старт реализации:** после P4 (N-серия + TaskState / tool chain)

## Контекст

Аудит [`docs/AGENT_AUDIT.md`](../AGENT_AUDIT.md) и eval-серия **N1–N7**
(`domain/mcp/agent_n_eval.py`) показали, что закрытый граф LangGraph (ADR 0009)
хорошо держит HITL, RBAC и budget, но **жёсткий** tool-routing в Worker не покрывает
живые цепочки СЭД (search → get_document, удерживание цели, честный отказ без
выдуманных id). Prompt-only «лечилки» и точечные if в Continuity/Planner сужают
дыру, но не дают контрактного цикла выбора tools.

Нужно зафиксировать: граф остаётся **каркасом безопасности**; внутри Worker
модель может выбирать tools в **ограниченном** цикле — не полный отказ от графа
и не мульти-агентный rewrite.

## Решение

1. **Топология без смены ADR 0009:** Intent → … → Worker → Critic → Formatter
   остаётся SoT. Worker получает **кандидатный** набор tools из CapabilityIndex /
   ToolPolicy, а не открытый каталог MCP.
2. **Bounded tool loop** внутри Worker: модель выбирает следующий tool из
   отфильтрованных кандидатов; цикл останавливается по цели / budget /
   needs_user / refusal (закрытый `stop_reason`).
3. **Шесть условий включения** (все обязательны; иначе флаг выключен):

   | # | Условие |
   |---|---|
   | 1 | **CapabilityIndex** — единственный фильтр кандидатов (не «все tools сервера»). |
   | 2 | **HITL / ToolPolicy / set B / actor-bearer** неизменны (020/070; ADR 0030/0031). |
   | 3 | **Budget per-intent** в `policy.yaml` + остановка по цели (не бесконечный ReAct). |
   | 4 | **Feature-flag** и поэтапное включение **по интентам** с мгновенным откатом. |
   | 5 | **Критерий перехода:** N-серия не хуже baseline; **ноль** выдуманных document id / значений. |
   | 6 | **Старт после P4** (TaskState + hydrate chain + topic verifier уже в дереве). |

4. **Observability:** на каждый ход — компактный turn-trace (имена tools, hops,
   stop_reason, FTL-ключ отказа, topic verdict, токены) в OTel/audit **без** bearer /
   refreshToken / сырого user text (только хеш/длина). См. § Prod env checklist.

## Рассмотренные альтернативы

- **Полный отказ от графа / один ReAct-агент** — отвергнуто: ломает HITL pins,
  JIT context, closed RBAC и воспроизводимый hot path (ADR 0009).
- **Мульти-агент / Swarm / nested spawn** — отвергнуто: caps ADR 0009 запрещают
  nested agent spawn; смена топологии без выигрыша для EDMS/MCP контрактов.

## Последствия

- Проще: Worker закрывает живые СЭД-цепочки без раздувания Continuity if-ов.
- Дороже: нужен флаг, per-intent budget, golden N-серии и turn-trace до раскатки.
- Не меняет: set B tools, actor-bound SED bearer, HITL approval cards.
- Долг: поэтапный rollout по интентам после P4; откат = выключить флаг.
- **Реализовано (2026-12-05, P5):** `knowledge_request` за флагом
  `ORCHESTRATION_BOUNDED_TOOL_SELECTION` (off по умолчанию). Сравнение x5 live:
  N 55/55 vs 55/55, H 20/100 vs 20/100, новых выдуманных значений/id нет; N6a +1 хоп
  в пределах потолка. Отчёт — `docs/AGENT_P5_BOUNDED_TOOL_SELECTION.md`.
  Флаг не включается по умолчанию: выигрыша по качеству на серии пока нет.

## Связь

- Supersedes **in part** ADR 0009 (выбор tools внутри Worker; топология графа — нет).
- Не supersede ADR 0032 (`answer_source` — мир ответа, не руки).
