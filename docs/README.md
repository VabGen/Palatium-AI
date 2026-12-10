# Документация Palatium AI

| Документ | Для кого |
|----------|----------|
| **[../START.md](../START.md)** | **Стартовая инструкция**: setup + `$PROFILE` + 3 режима + шпаргалка |
| **[max-pro-level-tz.md](max-pro-level-tz.md)** | Архитектурное ТЗ MAX PRO LEVEL 2026 (целевая картина; норматив — `.cursor/rules/`) |
| **[handbook.md](handbook.md)** | Полный путь: clone → env → Poetry/Docker → API → ops |
| **[docker.md](docker.md)** | Сборка и запуск в Docker (пошагово) |
| **[runbook.md](runbook.md)** | **Операторский runbook**: диагностика по симптому, фиксы, полный сброс |
| **[secrets.md](secrets.md)** | Секреты: локально, CI, Vault |
| **[ops-readiness.md](ops-readiness.md)** | Чеклист staging/prod после Weeks 0–8 remediation |
| **[agent-evals.md](agent-evals.md)** | Agent evals: PR baseline, cassette, nightly llm_judge |
| **[adr/README.md](adr/README.md)** | ADR: зачем, формат, шаблон и реестр архитектурных решений (правило `086`) |
| **[specs/README.md](specs/README.md)** | SPEC-001…006: контракты инвариантов I1–I12, волны P0-1…P0-6, решения владельца (норма — `005`) |
| **[specs/i18n.md](specs/i18n.md)** | i18n-каталог системного текста: Fluent, fallback по скрипту, регистр из `TurnState`, паритет-гейт, офлайн-перевод с `# needs-review` (ADR 0020) |
| **[slo.md](slo.md)** | SLO поведения агента: инвариант → метрика → цель → статус (`not measured` ≠ выполнено); инфраструктурные SLI — в `deploy/observability/SLO.md` |
| **[global-retention.md](global-retention.md)** | **Global retention**: env `RETENTION_*`, CLI, классы W0–W3, dry-run→execute, диагностика |
| **[adr/0002-global-retention-scheduler.md](adr/0002-global-retention-scheduler.md)** | ADR: global retention — out-of-band CronJob + узкая DB-роль |
| **[../.cursor/plans/global-retention.md](../.cursor/plans/global-retention.md)** | План Global Data Retention W0–W6: политики, scheduler, GDPR/152-ФЗ (актуально на 2026-10-05) |
| **[../.cursor/plans/memory-max-pro.md](../.cursor/plans/memory-max-pro.md)** | План Memory MAX PRO: hybrid cortex, LOCKED решения, волны M0–M8 (актуально на 2026-10-06) |
| **[../.cursor/plans/context-memory-dialog-2026.md](../.cursor/plans/context-memory-dialog-2026.md)** | План Context·Dialog·Memory post-M8: prompt tiers, ASI-06 origin ceiling, memory-as-tools, AGENTS.md, HITL skill_manage (proposed 2026-11-03) |
| **[adr/0003-postgres-checkpointer-session-ttl.md](adr/0003-postgres-checkpointer-session-ttl.md)** | ADR: short-term = Postgres checkpointer + retention TTL |
| **[adr/0004-hybrid-memory-not-neo4j-only.md](adr/0004-hybrid-memory-not-neo4j-only.md)** | ADR: Postgres medium + bi-temporal Neo4j; reject Neo4j-only Cortex |
| **[adr/0005-content-document-response-shapes.md](adr/0005-content-document-response-shapes.md)** | ADR: единый `ContentDocument` + ось `response_shape`; reject per-scenario схем |
| **[adr/0006-canvas-server-authoritative-documents.md](adr/0006-canvas-server-authoritative-documents.md)** | ADR: Canvas = server-authoritative `ContentDocument`; reject Yjs CRDT |
| **[adr/0007-vision-image-parts.md](adr/0007-vision-image-parts.md)** | ADR: vision как `ImagePart` сообщения; OCR остаётся; алиас `vision-tier`, без fallback |
| **[adr/0008-memory-origin-trust-ceiling.md](adr/0008-memory-origin-trust-ceiling.md)** | ADR: origin/trust ceiling на medium (ASI-06); proposed до soak CMD1 (2026-11-03) |
| **[adr/0009-langgraph-supervisor-workers.md](adr/0009-langgraph-supervisor-workers.md)** | ADR: LangGraph Supervisor→workers→Critic; почему не Swarm/Agents SDK (2026-11-10) |
| **[adr/0010-agents-audit-w1-w6-closure.md](adr/0010-agents-audit-w1-w6-closure.md)** | ADR: закрытие аудита agents W1–W6 — baseline refresh, PII fail-soft, reserve triggers (2026-11-10) |
| **[../.cursor/plans/prompt-audit-backlog-2026.md](../.cursor/plans/prompt-audit-backlog-2026.md)** | CTCO/liveliness/dials: CI pin DONE; §2 conflict-linter @VabGen due 2026-12-05; затем role A/B → uncertainty → multi-turn → lean-cut (2026-11-16) |
| **[adr/0011-observability-cost-contracts.md](adr/0011-observability-cost-contracts.md)** | ADR: observability / cost / contracts W7–W8 — LLM chokepoint, freshness, retry, caps (2026-11-10) |
| **[adr/0012-product-quality-evals.md](adr/0012-product-quality-evals.md)** | ADR: product-quality evals W9 — semantic / context / multi-turn / formatter (2026-11-10) |
| **[adr/0013-memory-scope-and-curation.md](adr/0013-memory-scope-and-curation.md)** | ADR: memory scope (`use_memory`) + verified fast-path promote / HITL clear (W11, 2026-11-12) |
| **[adr/0014-evidence-is-projected-not-generated.md](adr/0014-evidence-is-projected-not-generated.md)** | ADR: evidence проецируется из `WorkerResult`, а не генерируется моделью; schema-fail не меняет контракт (A-серия, 2026-11-20) |
| **[adr/0015-answer-shape-is-server-owned.md](adr/0015-answer-shape-is-server-owned.md)** | ADR: ответ первой строкой; форма (`prose`/`inventory`/анализ) выполняется проекцией из измерения; каталог навыков компрессией, без тихой потери (2026-11-21) |
| **[adr/0016-skill-search-full-index-retrieval.md](adr/0016-skill-search-full-index-retrieval.md)** | ADR: `skill_search` — read-only retrieval по полному индексу навыков, детерминированный fallback при overflow каталога (2026-11-21) |
| **[adr/0017-wide-table-becomes-cards-on-phone.md](adr/0017-wide-table-becomes-cards-on-phone.md)** | ADR: широкая таблица (>4 колонок) на телефоне — стопка карточек с подписью колонки вместо бокового скролла; порог один с lint `table_too_wide` (2026-11-21) |
| **[adr/0018-docx-export-parity.md](adr/0018-docx-export-parity.md)** | ADR: DOCX — проекция тех же `ContentBlock`, что и PDF; fail-closed 503 вместо чужого формата (2026-11-21) |
| **[adr/0019-memory-extractor-evidence-and-scope.md](adr/0019-memory-extractor-evidence-and-scope.md)** | ADR: memory extractor — цитата из реплики `user`, tier'ы `user`/`thread` без `org`, отказ ≠ success, PII через `classify_for_write` (S-06, 2026-11-23) |
| **[adr/0020-voice-model-owns-language.md](adr/0020-voice-model-owns-language.md)** | ADR: детерминированно — гарантии и системный текст; язык, тон, понимание намерения — модель; пере-ратификация I20, i18n-каталог, аудит политик (Voice, 2026-11-23) |
| **[adr/0021-pending-file-choice-answered-in-words.md](adr/0021-pending-file-choice-answered-in-words.md)** | ADR: ответ на карточку выбора файла словами — `TurnState.pending_file_choice` на один ход, выбор только по списку карточки, имя/ординал/текст файла как свидетельство (B2, 2026-11-23) |
| **[adr/0022-provenance-is-server-assigned.md](adr/0022-provenance-is-server-assigned.md)** | ADR: провенанс ответа назначает сервер — `DocumentMeta.provenance` + каталожный `CalloutBlock` на границе документа; текст модели больше не носит гарантию, L1 не переигрывает непроверенный ответ (2026-11-23) |
| **[adr/0023-assumption-is-server-assigned.md](adr/0023-assumption-is-server-assigned.md)** | ADR: допущение — вторая ось доверия (`DocumentMeta.assumption`), каталожный блок первым кадром стрима; основание — закрытый `AssumptionBasis` → `assumption_basis_*` в 11 локалях, метрика `trust_notice_total`; пометка в теле удалена, ход с допущением не кэшируется (решение отложено до замера), `legacy_markdown` deprecated; I21 (2026-11-24) |
| **[adr/0028-conversation-first-writer.md](adr/0028-conversation-first-writer.md)** | ADR: диалог — истина писателя; шаблон social retired; I13/I20 на honest_exit / keep+review (2026-12-01) |
| **[adr/0029-server-python-code-execute.md](adr/0029-server-python-code-execute.md)** | ADR: серверный Python Run через HITL-bound one-shot sandbox; coder остаётся draft-only (2026-12-01) |
| **[../.cursor/plans/conversation-first-writer.md](../.cursor/plans/conversation-first-writer.md)** | План: этапы 1–4 conversation-first writer (стабилизация → evals → I23 → tier/HITL) |
| **[../evals/baselines/conversation-hold-2026-12-01/SUMMARY.md](../evals/baselines/conversation-hold-2026-12-01/SUMMARY.md)** | Baseline этапа 2: что видит писатель на длинных диалогах (9 кейсов, ideal 7/9) |
| **[../.cursor/plans/grounded-answer-projection.md](../.cursor/plans/grounded-answer-projection.md)** | План A0–A5: детерминированный рендер findings → `ContentDocument`, evidence-гейт формы, `lead`-кадр (2026-11-20) |
| **[../.cursor/plans/canvas-vision-phase-7.md](../.cursor/plans/canvas-vision-phase-7.md)** | План Phase 7: Canvas закрыт решением, vision заблокирован открытыми вопросами (2026-10-25) |
| **[../.cursor/plans/response-shapes.md](../.cursor/plans/response-shapes.md)** | План: ось формы ответа, `ShapeRecipePolicy`, волны 1–4 (актуально на 2026-10-19) |
| **[grounding-mvp-deferrals.md](grounding-mvp-deferrals.md)** | Adaptive Grounding MVP: осознанные deferrals + критерий возврата + staging A/B gate (2026-10-14) |
| **[formatter-schema-first.md](formatter-schema-first.md)** | Formatter: schema_first-контракт, two-key canary `FORMATTER_ROLLOUT_PCT`, метрики A/B, откат, backtest правил lint, few-shot по форме, бюджет длины и серверный diff ревизии (2026-10-16, W5–W7 — 2026-10-24) |
| **[internal-vocabulary.md](internal-vocabulary.md)** | Служебные имена полей (`attachment_context`, `prior_context`, …) не попадают в ответ и HITL-карточку: две линии защиты, точки применения, как добавить термин (2026-10-16) |
| **[source-citation-highlight.md](source-citation-highlight.md)** | W3b-2: подсветка места в тексте источника — `CitationRef.source_id`, координатное пространство `safe_text`, quote-first локатор, `POST …/citation-locate`, UI `SourcePanel` (реализовано 2026-10-24) |
| **[design/file-preview-projection.md](design/file-preview-projection.md)** | Kimi-parity правая панель: DOCX/XLSX/CSV/MD/TXT как проекция `ContentBlock` на сервере (`GET /api/attachments/{id}/preview`), коды `notes`, 415/422 → скачивание; срезы B–E (2026-12-07) |
| **[../.cursor/plans/file-reread.md](../.cursor/plans/file-reread.md)** | План: ось `file_reference=thread_file` + детерминированный резолв файла из треда, rollout `ATTACHMENTS_FILE_REREAD_PCT` (2026-10-16) |
| **[audit/latency-audit.md](audit/latency-audit.md)** | Аудит скорости ответа: карта `/intents/process`, узкие места, план P0–P2 (актуально на 2026-10-01) |
| **[audit/m5-verification.md](audit/m5-verification.md)** | Верификация M5 против Graphiti: таблица гарантий bi-temporal, находки F1–F6 с классификацией (2026-10-20, live-аддендум 2026-10-21) |
| **[audit/m3-verification.md](audit/m3-verification.md)** | Верификация M3 (`SKIP LOCKED`) против Mem0/Letta: гарантии очереди, находки E1–E7 с классификацией (2026-10-20) |
| **[audit/refactor-playbook-audit-2026-11-23.md](audit/refactor-playbook-audit-2026-11-23.md)** | Верификация `CURSOR_REFACTOR_PLAYBOOK.md` против текущего `dev`: статус каждого пункта с file:line, список «не делать» (R-08, F-01.4, I-01 `continuation_kind`), пере-приоритизированный backlog (2026-11-23) |
| **[audit/harness-audit-2026-11-20.md](audit/harness-audit-2026-11-20.md)** | H0: аудит приборов harness (13 таблиц, вердикт «ложный success/0», `<phone>`, доля замеренных ходов) на окне живого контейнера + Postgres (2026-11-20) |
| **[audit/dialog-audit-2026-11-20.md](audit/dialog-audit-2026-11-20.md)** | C0–C14: read-only аудит контракта диалога (rewrite contextualizer vs. ответ, `profile_slot`, артефакт/«Все файлы», резолвер, trace, severity); вердикт по главной гипотезе, дефекты P0–P2; C0: «28 SyntaxError» = PEP 758 под Python 3.13, 0 под 3.14 (2026-11-20) |
| **[audit/e2e-bug-report.md](audit/e2e-bug-report.md)** | Живой E2E UI-аудит памяти (Playwright): сценарии, баги, приоритеты, план исправления (2026-10-21) |
| **[audit/voice-policy-audit-2026-11-23.md](audit/voice-policy-audit-2026-11-23.md)** | Phase Voice: аудит 76 файлов / 139 классов политик по (a) инвариант, (b) эвристика языка, (c) постправка вывода с `file:line` и адресом замены (ADR 0020, 2026-11-23) |
| **[audit/voice-ab.md](audit/voice-ab.md)** | Voice A/B: протокол human A/B (шаблон против писателя, слепой порядок, правило вердикта), машинная половина ночного судьи и KPI доли шаблонных ответов (ADR 0020, 2026-11-23) |
| **[architecture/streaming.md](architecture/streaming.md)** | SSE-контракт `/intents/process/stream`: события, TTFT, fast path (актуально на 2026-10-09) |
| **[embedded-assistant.md](embedded-assistant.md)** | Embeddable-виджет `<palatium-assistant>`: контракт событий, темизация, доставка, §9 — интеграционный пакет и чек-лист приёмки для команды СЭД |
| **[integration/INTEGRATION_CONTRACT.md](integration/INTEGRATION_CONTRACT.md)** | Draft-контракт Palatium ↔ Канцлер NEXT (endpoints/Permission/scope/auth) по сверке JavaEdms; на подтверждение команде СЭД (актуально на 2026-11-03) |
| **[integration/edms/BUSINESS_LOGIC_CONTRACT.md](integration/edms/BUSINESS_LOGIC_CONTRACT.md)** | W0 SoT-факты JavaEdms для EDMS MCP (auth/search/archive/employees) + open questions |
| **[EDMS_API_CATALOG.md](EDMS_API_CATALOG.md)** | W8-audit: инвентарь публичных API Канцлера (JavaEdms) + рекомендации READ_TOOL/HITL/FORBIDDEN |
| **[EDMS_API_PLAYBOOK_DRAFT.md](EDMS_API_PLAYBOOK_DRAFT.md)** | W8-audit: намерения пользователя → цепочки API + риски |
| **[EDMS_API_WAVES.md](EDMS_API_WAVES.md)** | W8-audit: кандидаты read-tools W8 и HITL-write W9 |
| **[integration/edms/TOOL_CATALOG.md](integration/edms/TOOL_CATALOG.md)** | Закрытый W1 набор EDMS tools (набор B) + HITL/endpoints |
| **[EDMS_STAND_PROBE.md](EDMS_STAND_PROBE.md)** / **[EDMS_FIXTURE_DIFF.md](EDMS_FIXTURE_DIFF.md)** | Факты стенда после browser-capture + diff к W1 моделям; import: `uv run python scripts/edms_capture_import.py …` из корня репо (`PYTHONPATH=<root>` если другой cwd) |
| **[EDMS_DTO_FIELD_MAP.md](EDMS_DTO_FIELD_MAP.md)** | Wire-поля W1 + колонка «подтверждено записанным ответом» |
| **[integration/edms/PAGE_REGISTRY.md](integration/edms/PAGE_REGISTRY.md)** | Скелет реестра страниц СЭД для будущего page-context |
| **[integration/edms/EVAL_SET.md](integration/edms/EVAL_SET.md)** | Eval-фразы → ожидаемые цепочки EDMS tools |
| **[adr/0030-edms-mcp-thin-adapter.md](adr/0030-edms-mcp-thin-adapter.md)** | ADR: тонкий EDMS MCP-адаптер; reject fat AI MCP (2026-12-02) |
| **[adr/0031-edms-embed-token-exchange.md](adr/0031-edms-embed-token-exchange.md)** | ADR: embed auth exchange Канцлер→Palatium + server SED bearer (2026-12-03) |
| **[adr/0032-answer-source-routing.md](adr/0032-answer-source-routing.md)** | ADR: ось `answer_source` — мир ответа; SPEC-008 / W0–W5 (2026-12-03) |
| **[adr/0033-bounded-model-driven-tool-selection.md](adr/0033-bounded-model-driven-tool-selection.md)** | ADR: bounded model-driven tools в Worker; граф = safety scaffold (supersedes 0009 in part, 2026-12-04) |
| **[adr/0034-answer-channel-vs-turn-metadata.md](adr/0034-answer-channel-vs-turn-metadata.md)** | ADR: ответ пользователю = `blocks`, метаданные (`findings`, `confidence`) = отдельный канал `turn_meta` (proposed, 2026-12-04) |
| **[adr/0035-skills-catalog-single-source.md](adr/0035-skills-catalog-single-source.md)** | ADR: каталог навыков = `skills/procedural` + read-only `GET /api/skills`; reject browser-mock (2026-12-05) |
| **[adr/0036-skill-catalog-budget-and-russian-descriptions.md](adr/0036-skill-catalog-budget-and-russian-descriptions.md)** | ADR: 81 навык — бюджет каталога 8000, русское описание как контракт маршрутизации, скрипты паков копируются (2026-12-05) |
| **[adr/0037-skill-reference-body-then-reference.md](adr/0037-skill-reference-body-then-reference.md)** | ADR: `skill_reference` отдаёт тело `SKILL.md`, затем `reference.md` — правила не выпадают из окна гидратации (2026-12-05) |
| **[adr/0038-vendored-skill-scripts-lint-scope.md](adr/0038-vendored-skill-scripts-lint-scope.md)** | ADR: скрипты skill-паков — вендорный код, исключён из стилевого линта и закрыт провенанс/compile/syntax-гейтом (2026-12-05) |
| **[adr/0039-runtime-dependency-closure.md](adr/0039-runtime-dependency-closure.md)** | ADR: замыкание runtime-зависимостей — module-level импорт в `src/` обязан быть core-зависимостью; `check_declared_deps` в CI (2026-12-05) |
| **[adr/0040-generated-document-attachments.md](adr/0040-generated-document-attachments.md)** | ADR: экспортированный PDF/DOCX — вложение треда (`origin`, `source_task_id`), список файлов читается с сервера (2026-12-07) |
| **[adr/0041-xlsx-export-and-chart-raster.md](adr/0041-xlsx-export-and-chart-raster.md)** | ADR: XLSX — третий носитель, `ChartBlock` → PNG без matplotlib, `openpyxl` в core (2026-12-07) |
| **[adr/0042-deterministic-general-request-routing.md](adr/0042-deterministic-general-request-routing.md)** | ADR: детерминированная маршрутизация general-запроса (proposed) |
| **[adr/0043-document-tools-vs-connectors.md](adr/0043-document-tools-vs-connectors.md)** | ADR: документные инструменты (PDF/Excel/Word) — своя функция; Gmail/Calendar/Drive/Outlook/Email — коннекторы за OAuth, пинами и HITL (proposed) |
| **[adr/0045-agentic-tool-loop-in-researcher.md](adr/0045-agentic-tool-loop-in-researcher.md)** | ADR: agentic tool loop в Researcher — шаг v2 (`json_schema`), повторы/лимиты, ошибки как наблюдения, проекции с ref, СЭД недоверен (write только HITL), бюджет хода shadow, planner → подсказка (proposed, 2026-12-09) |
| **[PROMPT_SUITE_AUDIT.md](PROMPT_SUITE_AUDIT.md)** | Аудит промптов (Фаза 0, `dev`@`e6db1fa`): замеры и доли блоков, матрица владельцев, путь стриминга, подтверждение F1–F12, новые N1–N6, статус фаз 1–2 и решения владельца |
| **[style/PROMPT_STYLE_SPEC.md](style/PROMPT_STYLE_SPEC.md)** | Спека подачи ответа (Kimi-анатомия, скелеты, иконки, длина, запрещённые формы) + маппинг на код и тесты; образцы — `style/kimi_samples/` |
| **[specs/SPEC-008.md](specs/SPEC-008.md)** | SPEC: Answer Source Routing — матрица S1–S10, волны cutover |
| **[frontend/FRONTEND_AUDIT.md](frontend/FRONTEND_AUDIT.md)** | Аудит `web/` vs канон `web-embed-assistant`: Track I закрыт; ложные gap’ы (MF/WS→SSE/HITL-via-event) отведены (актуально на 2026-11-03) |
| **[frontend/kimi-brand.md](frontend/kimi-brand.md)** | Kimi Brand Book + agent SoT; план редизайна [`.cursor/plans/kimi-full-redesign.md`](../.cursor/plans/kimi-full-redesign.md) (актуально на 2026-11-06) |
| **[kimi-knowledge/INDEX.md](kimi-knowledge/INDEX.md)** | Локальное зеркало kimi.ai (use-cases / capabilities / showcases); правило [`.cursor/rules/kimi-product-knowledge.mdc`](../.cursor/rules/kimi-product-knowledge.mdc); fetch: `scripts/fetch_kimi_docs.py` |
| **[../deploy/observability/README.md](../deploy/observability/README.md)** | Observability-стек: Prometheus / Grafana / Loki / Alertmanager + SLO |
| **[../env/.env.example](../env/.env.example)** | Канон env + чеклист первого подъёма |

Витрина продукта (коротко, «нужно ли качать»): [../README.md](../README.md)
